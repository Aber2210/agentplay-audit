"""The local map store: ``~/.agentplay/maps`` plus a JSON index.

Layout (override the root with ``AGENTPLAY_HOME``)::

    ~/.agentplay/
      index.json              session_id -> index row (summary, hash, source mtime)
      maps/<key>.json         one agentplay/v1 document per session
      cache/<agent>/...       decoded transcripts for database-backed agents

Builds are incremental: a session is rebuilt only when its transcript's mtime
changed since the stored build (or ``--rebuild`` is passed).
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

INDEX_VERSION = 1


def root() -> Path:
    return Path(os.environ.get("AGENTPLAY_HOME") or Path.home() / ".agentplay")


# Serializes index writers inside one process (file locks are not reliable for
# two handles of the same process on Windows); the OS file lock below covers
# other processes.
_PROCESS_INDEX_LOCK = threading.RLock()
_LOCK_TIMEOUT_S = 10.0
_IO_RETRY_TIMEOUT_S = 2.0


def _retry_on_permission(fn: Any, timeout: float = _IO_RETRY_TIMEOUT_S) -> Any:
    """Retry a file operation on transient PermissionError (sharing collisions)."""
    deadline = time.monotonic() + timeout
    delay = 0.02
    while True:
        try:
            return fn()
        except PermissionError:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise
            time.sleep(min(delay, remaining))
            delay = min(delay * 1.5, 0.2)


def _read_text(path: Path) -> str:
    """Read UTF-8 text allowing concurrent ``os.replace`` writers on Windows.

    Python's builtin ``open`` omits ``FILE_SHARE_DELETE`` on Windows, so a reader
    holding a handle open causes concurrent atomic replaces of that path to fail
    with ``PermissionError``. Open with delete-sharing on Windows and retry
    transient sharing violations on all platforms.
    """
    def _once() -> str:
        if os.name == "nt":
            import ctypes
            import msvcrt
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateFileW.restype = wintypes.HANDLE
            kernel32.CreateFileW.argtypes = [
                wintypes.LPCWSTR,
                wintypes.DWORD,
                wintypes.DWORD,
                wintypes.LPVOID,
                wintypes.DWORD,
                wintypes.DWORD,
                wintypes.HANDLE,
            ]
            handle = kernel32.CreateFileW(
                str(path),
                0x80000000,  # GENERIC_READ
                0x1 | 0x2 | 0x4,  # FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE
                None,
                3,  # OPEN_EXISTING
                0x80,  # FILE_ATTRIBUTE_NORMAL
                None,
            )
            invalid = wintypes.HANDLE(-1).value
            if handle is None or handle == invalid:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                fd = msvcrt.open_osfhandle(int(handle), os.O_RDONLY)
            except BaseException:
                kernel32.CloseHandle(handle)
                raise
            with os.fdopen(fd, "r", encoding="utf-8") as fh:
                return fh.read()
        return path.read_text(encoding="utf-8")

    return _retry_on_permission(_once)


def _try_lock(fh: Any) -> None:
    if os.name == "nt":
        import msvcrt

        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(fh: Any) -> None:
    if os.name == "nt":
        import msvcrt

        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def _exclusive_index_lock(base: Path, timeout: float = _LOCK_TIMEOUT_S):
    """Advisory lock over ``<base>/index.lock`` shared by every writer process.

    A dedicated lock file rather than the index itself: the index is replaced
    atomically (new inode) on every save, which would strand a lock on the old file.
    """
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = base / "index.lock"
    fh = _retry_on_permission(lambda: open(lock_path, 'a+b'), timeout=timeout)
    locked = False
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                _try_lock(fh)
                locked = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise OSError(f"could not lock {lock_path} within {timeout}s") from None
                time.sleep(0.05)
        yield
    finally:
        try:
            if locked:
                _unlock(fh)
        finally:
            fh.close()


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        _retry_on_permission(lambda: os.replace(tmp, path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# What `map_key` produces. A key read back from the index is checked against it,
# so a hand-edited or planted index can't point a read outside `maps/`.
_KEY_RE = re.compile(r"[A-Za-z0-9._-]{1,80}-[0-9a-f]{10}")


def map_key(session_id: str) -> str:
    """Filesystem-safe, collision-free file stem for a session id."""
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", session_id)[:80]
    digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:10]
    return f"{safe}-{digest}"


class ReindexRefused(RuntimeError):
    """Raised when a rebuild would wipe a non-empty index because maps/ looks empty."""


# Fields that exist only in the index: nothing in a map document can reproduce them, so
# a rebuild has to carry them across from the row it replaces. `taskTitles` is prompt
# text (the viewer renders task names from it), `sourcePath` is where prompt images are
# read from, and `sourceMtime`/`builtWith` are what `is_fresh` compares -- losing those
# turns every session into "needs rebuilding" and re-reads the whole store (R-4 / N-03).
INDEX_ONLY_FIELDS = (
    "sessionTitle", "taskTitles", "sourcePath", "sourceMtime",
    "builtWith", "bytesGz", "pathMode", "updatedAt", "endedAt", "buildRevision",
)

# Budget for taskTitles (positional list of per-turn labels, see _with_task_titles):
# at most 200 entries and 200 characters per label, so a huge prompt list cannot
# bloat index.json without bound. Positions stay intact (truncate, never drop middle).
_MAX_TASK_TITLES = 200
_MAX_TASK_TITLE_CHARS = 200

# Valid directory names directly under cache/ for cache status/clear.
_CACHE_AGENT_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
# Reparse point flag (covers Windows junctions and directory symlinks).
_REPARSE_FLAG = 0x400
_CACHE_MAX_DEPTH = 32


def _sanitize_task_titles_row(row: Any) -> None:
    if not isinstance(row, dict):
        return
    titles = row.get("taskTitles")
    if not isinstance(titles, list):
        return
    clean = [t[:_MAX_TASK_TITLE_CHARS] if isinstance(t, str) else t for t in titles[:_MAX_TASK_TITLES]]
    if clean != titles:
        row["taskTitles"] = clean


def _numeric_mtime(row: dict[str, Any]) -> float | None:
    val = row.get("sourceMtime") if isinstance(row, dict) else None
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    f = float(val)
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return f


def _is_stale_mtime(disk_row: dict[str, Any], new_row: dict[str, Any]) -> bool:
    disk_mt = _numeric_mtime(disk_row)
    new_mt = _numeric_mtime(new_row)
    return disk_mt is not None and new_mt is not None and disk_mt > new_mt


def _validate_cache_agent(agent: str | None) -> None:
    if agent is None:
        return
    if (
        not isinstance(agent, str)
        or not _CACHE_AGENT_RE.fullmatch(agent)
        or "/" in agent
        or "\\" in agent
        or ".." in agent
    ):
        raise ValueError(f"invalid cache agent name: {agent!r}")


def _is_link_like_lstat(path: Path, st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & _REPARSE_FLAG)


def _cache_entry_stats(path: Path, depth: int = 0) -> tuple[int, int]:
    """(files, bytes) for regular files under ``path``, never entering links/junctions."""
    if depth > _CACHE_MAX_DEPTH:
        return 0, 0
    try:
        st = path.lstat()
    except OSError:
        return 0, 0
    if _is_link_like_lstat(path, st):
        return 0, 0
    if stat.S_ISREG(st.st_mode):
        return 1, st.st_size
    if not stat.S_ISDIR(st.st_mode):
        return 0, 0
    files = size = 0
    try:
        with os.scandir(path) as it:
            entries = list(it)
    except OSError:
        return 0, 0
    for entry in entries:
        try:
            est = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        p = Path(entry.path)
        if _is_link_like_lstat(p, est):
            continue
        if stat.S_ISREG(est.st_mode):
            files += 1
            size += est.st_size
        elif stat.S_ISDIR(est.st_mode) and depth < _CACHE_MAX_DEPTH:
            f, b = _cache_entry_stats(p, depth + 1)
            files += f
            size += b
    return files, size


def _delete_cache_entry(path: Path, depth: int = 0) -> tuple[int, bool]:
    """Delete ``path`` without following links/junctions; return (bytes freed, removed).

    Regular file bytes are counted from lstat right before unlinking in the same
    single pass (no extra tree walk). Symlink/junction targets are never touched.
    """
    if depth > _CACHE_MAX_DEPTH:
        return 0, False
    try:
        st = path.lstat()
    except OSError:
        return 0, False
    if _is_link_like_lstat(path, st) or not stat.S_ISDIR(st.st_mode):
        freed = st.st_size if stat.S_ISREG(st.st_mode) else 0
        try:
            os.unlink(path)
            return freed, True
        except OSError:
            pass
        # Windows directory symlinks / junctions are removed with rmdir, not unlink.
        try:
            os.rmdir(path)
            return 0, True
        except OSError:
            return 0, False
    freed = 0
    try:
        with os.scandir(path) as it:
            children = [Path(e.path) for e in it]
    except OSError:
        return 0, False
    for child in children:
        child_freed, _ = _delete_cache_entry(child, depth + 1)
        freed += child_freed
    try:
        os.rmdir(path)
    except OSError:
        # Non-empty leftovers (e.g. locked file) keep the directory; contents already freed.
        return freed, False
    return freed, True


def cache_status(base: Path | None = None, *, agent: str | None = None) -> dict:
    """Summarize ``<base>/cache`` as ``{"cacheRoot": ..., "agents": {name: {files, bytes}}}``.

    Never follows symlinks or junctions. When ``agent`` is given only that key is
    returned (``{"files": 0, "bytes": 0}`` if absent). Raises ``ValueError`` on an
    invalid agent name.
    """
    _validate_cache_agent(agent)
    root_dir = Path(base) if base is not None else root()
    cache_root = root_dir / "cache"
    agents: dict[str, dict[str, int]] = {}
    if agent is not None:
        f, b = _cache_entry_stats(cache_root / agent)
        agents[agent] = {"files": f, "bytes": b}
    else:
        try:
            with os.scandir(cache_root) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            entries = []
        for entry in entries:
            p = Path(entry.path)
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if _is_link_like_lstat(p, st) or not stat.S_ISDIR(st.st_mode):
                continue
            f, b = _cache_entry_stats(p)
            agents[entry.name] = {"files": f, "bytes": b}
    return {"cacheRoot": str(cache_root), "agents": agents}


def clear_cache(base: Path | None = None, *, agent: str | None = None) -> dict:
    """Clear ``<cache_root>/<agent>`` or every entry directly under ``<cache_root>``.

    Only removes entries inside ``cache_root``; symlinks/junctions are unlinked
    (or rmdir'd as reparse points) without touching their targets. Nothing outside
    ``cache_root`` (maps/, index.json, account.json) is touched. Returns
    ``{"cacheRoot": ..., "cleared": sorted(names), "bytesFreed": n}``.
    """
    _validate_cache_agent(agent)
    root_dir = Path(base) if base is not None else root()
    cache_root = root_dir / "cache"
    cleared: list[str] = []
    freed_total = 0
    try:
        root_st = cache_root.lstat()
    except OSError:
        return {"cacheRoot": str(cache_root), "cleared": [], "bytesFreed": 0}
    # A cache/ link itself is never followed into an external directory.
    if _is_link_like_lstat(cache_root, root_st) or not stat.S_ISDIR(root_st.st_mode):
        return {"cacheRoot": str(cache_root), "cleared": [], "bytesFreed": 0}

    if agent is not None:
        targets = [(agent, cache_root / agent)]
    else:
        try:
            with os.scandir(cache_root) as it:
                names = sorted(e.name for e in it)
        except OSError:
            names = []
        targets = [(name, cache_root / name) for name in names]

    for name, target in targets:
        try:
            target.lstat()
        except OSError:
            continue
        freed, _ = _delete_cache_entry(target)
        freed_total += freed
        cleared.append(name)
    return {"cacheRoot": str(cache_root), "cleared": sorted(cleared), "bytesFreed": freed_total}

class Store:
    """Read/write access to the local index and map files."""

    def __init__(self, base: Path | None = None) -> None:
        self.base = base or root()
        self.maps_dir = self.base / "maps"
        self.index_path = self.base / "index.json"
        self._index: dict[str, dict[str, Any]] | None = None
        self._index_stamp: tuple[int, int] | None = None
        # Deep copy of the rows this instance last read from or saved to disk:
        # the merge base for three-way merges under the write lock.
        self._base_snapshot: dict[str, dict[str, Any]] | None = None
        # Rows in _index that came from a map scan rather than an explicit local
        # write: on save they only fill missing sids and never replace a commit.
        self._scan_only: set[str] = set()
        # Guards this instance's lazy load / rebuild / row updates.
        self._lock = threading.RLock()
        # Set when the index file was unusable and the rows came from maps/.
        # Callers that report "you have no sessions" must not do so after a rebuild
        # that found nothing: empty index + non-empty maps/ is a data problem, not
        # an empty store (REVIEW-2026-11-12-tpir.md F-03).
        self.index_recovered = False
        self.index_files_skipped = 0

    # ------------------------------------------------------------------ index
    @property
    def index(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            if self._index is None:
                # Capture disk stamp BEFORE reading: recording a newer stamp with an
                # older in-memory snapshot would make save_index skip its merge.
                read_stamp = self._disk_stamp()
                text: str | None = None
                for attempt in range(2):
                    try:
                        text = _read_text(self.index_path)
                        break
                    except FileNotFoundError:
                        if attempt == 1:
                            break
                        # On Windows a concurrent os.replace can briefly make the
                        # destination name disappear; re-check under the writer lock
                        # so we do not mistake a rename window for a missing index.
                        try:
                            with _PROCESS_INDEX_LOCK, _exclusive_index_lock(self.base, timeout=2.0):
                                text = _read_text(self.index_path)
                            break
                        except OSError:
                            continue
                if text is None:
                    recovered = self._recover_missing_index()
                    if self._index is None:
                        self._index = recovered
                        self._base_snapshot = {}
                        self._index_stamp = read_stamp
                    return self._index
                try:
                    raw = json.loads(text)
                    version = raw.get("version") if isinstance(raw, dict) else None
                    if version != INDEX_VERSION:
                        # Unknown version is not "no sessions"; treat it as damage, or
                        # every record silently disappears on the next read.
                        raise ValueError(f"unknown index version {version!r}")
                    sessions = raw.get("sessions", {})
                    if not isinstance(sessions, dict):
                        raise ValueError("index 'sessions' is not an object")
                except ValueError as exc:
                    # Genuine parse/shape corruption only (never transient OSError).
                    index = self._rebuild_index(exc)
                    return self._index if self._index is not None else index

                # Keep the pre-repair disk rows as our merge baseline: rows we
                # intentionally drop (bad/alias/duplicate) are then deletions in the
                # three-way merge, while concurrent writers' additions survive.
                # json.loads already produced a fresh, exclusively owned object
                # graph, so only the merge base needs a deep copy -- not the live
                # index too (cold load does at most one full-table deepcopy).
                self._base_snapshot = copy.deepcopy(sessions)
                index, repaired = self._drop_bad_rows(sessions)
                index, id_mismatch = self._drop_mismatched_id_rows(index)
                repaired = repaired or id_mismatch
                index, merged = self._drop_alias_rows(index)
                repaired = repaired or merged
                before_keys = set(index)
                index = self._reconcile_orphans(index)
                self._scan_only.update(set(index) - before_keys)
                changed = repaired or (set(index) != before_keys)
                self._index = index
                self._index_stamp = read_stamp
                if changed:
                    # Persist the repair under the cross-process lock via merge so a
                    # concurrent writer between read and save is never clobbered.
                    self.save_index(merge=True)
            return self._index

    def _drop_bad_rows(self, sessions: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], bool]:
        """Drop index rows that are not objects instead of crashing on them.

        A row reaches this shape only from a hand-edited index or another tool, but
        `rows()` sorts on `row.get(...)`, so one string row used to take every
        command down with an AttributeError.
        """
        bad = [sid for sid, row in sessions.items() if not isinstance(row, dict)]
        if not bad:
            return sessions, False
        print(f"agentplay: dropped {len(bad)} malformed index row(s)", file=sys.stderr)
        return {sid: row for sid, row in sessions.items() if isinstance(row, dict)}, True

    def _drop_mismatched_id_rows(self, index: dict[str, dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], bool]:
        """Drop rows whose explicit `sessionId` contradicts their index key.

        A hand-edited or foreign row such as `sessions["s_evil"] = {"sessionId": "s2", ...}`
        asks `get("s_evil")` to serve `s2`'s map. `_reconcile_orphans` cannot be relied on
        to pop it (it only pops duplicates when `_scan_maps` rebuilt the target row, which
        skips maps missing `totals`). Because `_base_snapshot` holds the pre-drop rows,
        the repair merge below also removes the bogus row from `index.json`.
        """
        bad = [
            sid
            for sid, row in index.items()
            if isinstance(row, dict)
            and row.get("sessionId") is not None
            and row.get("sessionId") != sid
        ]
        if not bad:
            return index, False
        for sid in bad:
            print(f"agentplay: dropped index row {sid} whose sessionId differs from its key", file=sys.stderr)
        bad_set = set(bad)
        return {sid: row for sid, row in index.items() if sid not in bad_set}, True

    def _drop_alias_rows(self, index: dict[str, dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], bool]:
        """Keep one row per map file when two ids point at the same one.

        A hand-edited or foreign index can list `sess-a` next to `SESS-A` with the same
        `key`. The map is one session, so the row whose id actually derives the key wins
        and the alias goes. Cheap: no file access, one dict lookup per row (N-01).
        """
        seen: dict[str, str] = {}
        drop: list[str] = []
        for sid, row in index.items():
            if not isinstance(row, dict):
                continue
            key = row.get("key")
            if not isinstance(key, str) or not key:
                continue
            holder = seen.get(key)
            if holder is None:
                seen[key] = sid
                continue
            if key == map_key(sid) and key != map_key(holder):
                drop.append(holder)
                seen[key] = sid
            else:
                drop.append(sid)
        if not drop:
            return index, False
        for sid in drop:
            print(f"agentplay: dropped duplicate row {sid} that pointed at the same map", file=sys.stderr)
        drop_set = set(drop)
        return {sid: row for sid, row in index.items() if sid not in drop_set}, True

    def _reconcile_orphans(self, index: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """Add rows for map files the index does not point at.

        `put` writes the map before `save_index`, so a crash in between leaves a map
        with no row: unreachable through `list`/`export`, and invisible to the
        rebuild path because `index.json` itself is still valid. File count versus
        row count is the cheap trigger; only a mismatch pays for a scan.

        Only files whose stem is not already a known key are worth parsing. A file
        that can *never* be indexed (unparseable, or a name `_KEY_RE` rejects) keeps
        the trigger true forever, and re-parsing the whole store on every command
        costs O(maps) with no message (N-16).
        """
        files = self._map_files()
        # A row whose key does not derive from its own id is stale or foreign even when the
        # counts happen to match; without this it is never revisited and `list` keeps the
        # foreign id (N-01). The check is O(rows) string work, no file access.
        stale = any(
            isinstance(row, dict)
            and isinstance(row.get("key"), str)
            and row["key"] != map_key(str(sid))
            for sid, row in index.items()
        )
        if len(files) <= len(index) and not stale:
            return index
        # A row may only mask a file when its index id derives that file name. Otherwise
        # a hand-edited or foreign row whose `key` points at someone else's map hides a
        # real orphan from the scan, and the map never becomes visible again (NC-3).
        known = {
            row["key"]
            for sid, row in index.items()
            if isinstance(row, dict)
            and isinstance(row.get("key"), str)
            and row.get("key") == map_key(str(sid))
        }
        candidates = [path for path in files if path.stem not in known]
        if not candidates:
            return index
        rebuilt, _ = self._scan_maps(candidates)
        added = {sid: row for sid, row in rebuilt.items() if sid not in index}
        if not added:
            return index
        by_key: dict[str, list[str]] = {}
        for existing_sid, existing_row in index.items():
            if isinstance(existing_row, dict) and isinstance(existing_row.get("key"), str):
                by_key.setdefault(existing_row["key"], []).append(existing_sid)
        for sid, row in added.items():
            key = row.get("key")
            for other in by_key.get(key, []) if isinstance(key, str) else []:
                if other != sid:
                    # Same file, two ids (hand-edited or foreign index): keep the id the
                    # map itself carries, or the session shows up twice and `put` never
                    # heals it (N-01).
                    index.pop(other, None)
                    print(
                        f"agentplay: dropped duplicate row {other} that pointed at the same map",
                        file=sys.stderr,
                    )
        index.update(added)
        print(f"agentplay: re-added {len(added)} map(s) that had no index row", file=sys.stderr)
        return index

    def _map_files(self) -> list[Path]:
        try:
            return sorted(self.maps_dir.glob("*.json"))
        except OSError:
            return []

    def _recover_missing_index(self) -> dict[str, dict[str, Any]]:
        """No index file at all: rebuild when maps/ still holds maps, else start empty.

        Rebuilding an absent index matters because the maps are only reachable
        through it: an interrupted write (or an older build that moved the file
        aside before writing a new one) leaves every map on disk orphaned.
        """
        if not self._map_files():
            return {}
        return self._rebuild_index(FileNotFoundError(self.index_path.name), missing=True)

    def _rebuild_index(
        self, exc: BaseException, *, missing: bool = False
    ) -> dict[str, dict[str, Any]]:
        """Do not silently treat a damaged index as empty.

        `map_key(sid)` derives the file name from the session id, so without an
        index the maps on disk are unreachable: an empty index is data loss, not
        an empty store. Keep the damaged bytes, rebuild from `maps/`, persist the
        result (otherwise the *next* run is empty again), and say so on stderr.
        """
        backup = None if missing else self._preserve_index_bytes()
        rebuilt, skipped = self._scan_maps()
        self.index_recovered = True
        self.index_files_skipped = skipped
        self._index = rebuilt  # so save_index() persists what we derived
        self._scan_only = set(rebuilt)
        # Merge the rebuilt rows into whatever valid index a concurrent writer may
        # have created while we were scanning maps/; never clobber new commits.
        saved = self._save_rebuilt(merge=True)
        what = f"{self.index_path.name} is missing" if missing else f"index unreadable ({exc})"
        where = f"; damaged file kept as {backup.name}" if backup else ""
        note = f"; {skipped} map file(s) unreadable" if skipped else ""
        tail = "" if saved else "; could not write a new index (read-only store?)"
        print(
            f"agentplay: {what}; rebuilt {len(rebuilt)} session(s) from maps/{where}{note}{tail}",
            file=sys.stderr,
        )
        return rebuilt

    def _preserve_index_bytes(self) -> Path | None:
        """Copy the damaged index aside, leaving the original path readable.

        Copy rather than rename: a rename opens a window where no index exists,
        and a crash inside that window strands every map in `maps/`.
        """
        try:
            raw = self.index_path.read_bytes()
            stamp = str(int(self.index_path.stat().st_mtime))
        except OSError:
            return None
        backup = self.index_path.with_name(f"index.json.corrupt-{stamp}")
        try:
            _atomic_write(backup, raw)
        except OSError:
            return None  # a failed backup must not stop the rebuild
        return backup

    def reindex(self, *, force: bool = False) -> tuple[int, int, int]:
        """Rebuild the whole index from `maps/` and persist it.

        The reconcile path is deliberately cheap (it only looks at files no row
        explains), so it cannot repair every shape of index damage -- a row whose key
        points at another session's file can still hide a map from it. This is the
        "start over from what is actually on disk" entry point, and the answer to a
        store that looks wrong in ways no single command accounts for.
        """
        previous = dict(self.index)
        files = self._map_files()
        if not files and previous and not force:
            # An empty (or unmounted, or unreadable) maps/ is far more likely than "the
            # user really has no sessions". Wiping the index here is exactly the silent
            # data loss this command is supposed to repair (N-02).
            raise ReindexRefused(
                f"maps/ has no map files but the index lists {len(previous)} session(s); "
                "refusing to wipe it. Pass --force if maps/ really is empty."
            )
        rebuilt, skipped = self._scan_maps()
        for session_id, row in rebuilt.items():
            old_row = previous.get(session_id)
            if isinstance(old_row, dict):
                for field in INDEX_ONLY_FIELDS:
                    if old_row.get(field) not in (None, "", [], {}):
                        row[field] = old_row[field]
        # `_scan_maps` yields exactly one row per file, so the rebuilt index cannot hold
        # two ids for the same map: whichever id the document carries wins.
        self._index = rebuilt
        self.index_recovered = True
        self.index_files_skipped = skipped
        self.save_index(merge=False)
        dropped = [sid for sid in previous if sid not in rebuilt]
        return len(rebuilt), skipped, len(dropped)

    def _save_rebuilt(self, *, merge: bool = True) -> bool:
        try:
            self.save_index(merge=merge)
        except OSError:
            return False
        return True

    def _read_disk_rows(self) -> dict[str, dict[str, Any]]:
        """Rows currently in ``index.json``, or ``{}`` when absent/unreadable/wrong version."""
        try:
            raw = json.loads(_read_text(self.index_path))
        except (FileNotFoundError, ValueError):
            return {}
        if not isinstance(raw, dict) or raw.get("version") != INDEX_VERSION:
            return {}
        sessions = raw.get("sessions")
        if not isinstance(sessions, dict):
            return {}
        return {sid: row for sid, row in sessions.items() if isinstance(sid, str) and isinstance(row, dict)}

    def _scan_maps(self, paths: list[Path] | None = None) -> tuple[dict[str, dict[str, Any]], int]:
        """Index rows for every readable map in `maps/`, plus an unreadable count.

        `paths` narrows the scan to specific files; the reconcile path passes only
        the ones that could not be explained by an existing row.
        """
        from . import builder  # deferred import: keeps store importable without builder

        rebuilt: dict[str, dict[str, Any]] = {}
        skipped = 0
        for path in self._map_files() if paths is None else paths:
            try:
                doc = json.loads(_read_text(path))
                session = doc.get("session") if isinstance(doc, dict) else None
                sid = str((session or {}).get("id") or "")
                # A stem `get()` would refuse is not worth an index row: the row
                # would resolve to nothing and look like a corrupt entry.
                if not sid or not _KEY_RE.fullmatch(path.stem):
                    skipped += 1
                    continue
                started = str(session.get("startedAt") or "")
                rebuilt[sid] = {
                    **builder.summary(doc),
                    "sessionId": sid,
                    "sessionDate": started[:10],
                    "sessionTitle": None,
                    "contentHash": builder.content_hash(doc),
                    "key": path.stem,
                }
                # Provenance lives in the map document, so a rebuilt index can still
                # tell an imported map from one this machine built.
                prov = doc.get("provenance")
                if isinstance(prov, dict) and prov.get("source") == "import":
                    rebuilt[sid]["imported"] = str(prov.get("file") or "imported")
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                skipped += 1
        return rebuilt, skipped

    def _disk_stamp(self) -> tuple[int, int] | None:
        # Size as well as mtime: Windows file times tick about every 15 ms, so two
        # writes in a row can share an mtime.
        try:
            st = self.index_path.stat()
        except OSError:
            return None
        return st.st_mtime_ns, st.st_size

    def reload_if_changed(self) -> bool:
        """Drop the cached index when index.json changed underneath us.

        The server holds one Store for its lifetime, and `agentplay view` now scans
        in a background thread, so the index it serves would otherwise be whatever
        existed at startup.

        Explicit rather than a check inside `index`: `build_all` does many `put`s
        before a single `save_index`, and reloading between them would discard
        every pending row.
        """
        with self._lock:
            if self._index is None:
                return False
            stamp = self._disk_stamp()
            if stamp is None or stamp == self._index_stamp:
                return False
            self._index = None
            return True

    def save_index(self, *, merge: bool = True) -> None:
        """Persist the index under thread and cross-process locks.

        With ``merge=True`` a three-way merge against the rows this instance last
        read from or saved to disk is applied to the latest on-disk rows *inside*
        the cross-process lock: concurrent writers' additions and updates survive,
        and rows we added, updated (including in-place edits) or removed are applied.
        """
        if self._index is None:
            _ = self.index
        for r in (self._index or {}).values():
            _sanitize_task_titles_row(r)
        with self._lock, _PROCESS_INDEX_LOCK, _exclusive_index_lock(self.base):
            index = self._index or {}
            if merge:
                disk = self._read_disk_rows()
                base = self._base_snapshot or {}
                result = dict(disk)
                for sid in base.keys() - index.keys():
                    result.pop(sid, None)
                for sid, row in index.items():
                    if sid in base and row == base[sid]:
                        continue
                    if sid in self._scan_only:
                        # Scan-derived shell rows only fill gaps; they never replace
                        # a row another writer committed.
                        if sid not in result:
                            result[sid] = row
                        continue
                    prev_disk = result.get(sid)
                    if isinstance(prev_disk, dict) and _is_stale_mtime(prev_disk, row):
                        # Another writer already committed a build from a newer source.
                        continue
                    base_row = base.get(sid)
                    if isinstance(prev_disk, dict) and isinstance(base_row, dict):
                        merged = dict(prev_disk)
                        for k in base_row.keys() - row.keys():
                            merged.pop(k, None)
                        for k, v in row.items():
                            if k not in base_row or base_row[k] != v:
                                merged[k] = v
                        result[sid] = merged
                    else:
                        result[sid] = row
                index = result
                self._index = index
            body = json.dumps({"version": INDEX_VERSION, "sessions": index}, separators=(",", ":"), allow_nan=False)
            _atomic_write(self.index_path, body.encode("utf-8"))
            self._base_snapshot = copy.deepcopy(index)
            self._scan_only.clear()
            self._index_stamp = self._disk_stamp()

    def is_fresh(
        self,
        session_id: str,
        source_mtime: float,
        built_with: str | None = None,
        path_mode: str | None = None,
        build_revision: int | None = None,
    ) -> bool:
        row = self.index.get(session_id)
        if not row:
            return False
        if row.get("imported"):
            return True  # an imported map has no local transcript to rebuild from
        try:
            # Python JSON roundtrips IEEE-754 doubles exactly, so equality is exact
            # (the old 0.5s tolerance dropped last-second transcript appends).
            built_mtime = float(row["sourceMtime"])
            src_mtime = float(source_mtime)
        except (KeyError, TypeError, ValueError):
            return False
        if built_mtime != src_mtime or src_mtime != src_mtime:
            return False
        # A map built by another version is rebuilt once: redaction fixes (and any
        # other change to what a map holds) must reach maps already on disk.
        if built_with is not None and row.get("builtWith") != built_with:
            return False
        # Code-level rule changes bump MAP_BUILD_REVISION without a package bump.
        if build_revision is not None and row.get("buildRevision") != build_revision:
            return False
        # Asking for another path mode (say dirs_only after a relative build) must
        # re-redact maps already on disk, not only new sessions.
        if path_mode is not None and (row.get("pathMode") or "relative") != path_mode:
            return False
        return (self.maps_dir / f"{row['key']}.json").is_file()

    # ------------------------------------------------------------------ maps
    def map_exists(self, session_id: str) -> bool:
        """Whether a map file for this session is on disk, index row or no row.

        `get()` answers "can I read it", which is not the same question: a map whose
        row was lost is unreadable *and* present, and overwriting it destroys the
        only copy (N-11).
        """
        return (self.maps_dir / f"{map_key(session_id)}.json").is_file()

    def read_map(self, session_id: str) -> dict[str, Any] | None:
        """The map document for a session, whether or not the index has a row for it.

        `get()` resolves through the row, so it cannot answer for an orphan — which
        is exactly the case where the caller must not overwrite what is on disk
        (N-17).
        """
        try:
            doc = json.loads((self.maps_dir / f"{map_key(session_id)}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, AttributeError):
            return None
        return doc if isinstance(doc, dict) else None

    def adopt(self, session_id: str, row: dict[str, Any]) -> None:
        """Give an existing map a row without rewriting the map.

        Used when an import finds the same bytes already on disk with no row: the
        file is fine and the index lost it, so only the index changes. Rewriting the
        map would reset its provenance for nothing.
        """
        with self._lock:
            self.index[session_id] = {**row, "key": map_key(session_id)}
            self._scan_only.discard(session_id)

    def put(self, doc: dict[str, Any], row: dict[str, Any], *, guard_stale: bool = True) -> bool:
        """Store one map document and its index row.

        Returns True when staged, or False when ``guard_stale`` skipped the write
        because ``index.json`` on disk already has a strictly larger numeric
        ``sourceMtime`` for the same session (a slower process arriving late with
        an older transcript). Callers that ignore the return value are unaffected;
        rows without a numeric ``sourceMtime`` (e.g. imports) are never blocked.
        """
        sid = doc["session"]["id"]
        if not isinstance(sid, str) or not sid:
            raise ValueError("map session.id must be a non-empty string")
        key = map_key(sid)
        # Resolve the index *before* the map lands: reading it afterwards would see
        # the file we are about to write and mistake a first-run store for one that
        # needs a rebuild from maps/.
        with self._lock:
            index = self.index
            if guard_stale and _numeric_mtime(row) is not None:
                with _PROCESS_INDEX_LOCK, _exclusive_index_lock(self.base):
                    disk_row = self._read_disk_rows().get(sid)
                    if disk_row is not None and _is_stale_mtime(disk_row, row):
                        index[sid] = copy.deepcopy(disk_row)
                        if self._base_snapshot is not None:
                            self._base_snapshot[sid] = copy.deepcopy(disk_row)
                        self._scan_only.discard(sid)
                        return False
            payload = _canonical(doc)
            _atomic_write(self.maps_dir / f"{key}.json", payload)
            staged = {**row, "key": key}
            _sanitize_task_titles_row(staged)
            index[sid] = staged
            self._scan_only.discard(sid)
            return True

    def get(self, session_id: str) -> dict[str, Any] | None:
        row = self.index.get(session_id)
        if not isinstance(row, dict):
            return None
        row_sid = row.get("sessionId")
        if row_sid is not None and row_sid != session_id:
            return None
        key = row.get("key")
        if not isinstance(key, str) or not _KEY_RE.fullmatch(key):
            return None
        try:
            maps = self.maps_dir.resolve()
            target = (maps / f"{key}.json").resolve()
            if not target.is_relative_to(maps):  # e.g. a symlink planted in maps/
                return None
            doc = json.loads(_read_text(target))
        except (OSError, ValueError):
            return None
        if not isinstance(doc, dict):
            return None
        session = doc.get("session")
        if not isinstance(session, dict) or session.get("id") != session_id:
            return None
        return doc

    def rows(self) -> list[dict[str, Any]]:
        """Index rows, newest first."""
        return sorted(self.index.values(), key=lambda r: str(r.get("startedAt") or ""), reverse=True)

    def docs(self, *, since: str | None = None, main_only: bool = True) -> Iterator[dict[str, Any]]:
        """Stored map documents, newest first.

        Args:
            since: ISO date (YYYY-MM-DD); skip sessions that started earlier.
            main_only: skip subagent and helper sessions (their work is already
                inside the parent map).
        """
        for row in self.rows():
            if since and (row.get("startedAt") or "")[:10] < since:
                continue
            if main_only and row.get("role") in ("subagent", "helper"):
                continue
            doc = self.get(row["sessionId"])
            if doc is not None:
                yield doc


def _canonical(doc: dict[str, Any]) -> bytes:
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
