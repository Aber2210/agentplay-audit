"""Shared primitives for the :mod:`agentplay.materialize` package.

Session types, cache roots, private-file writers, cache stamps/digests and
warning de-duplication live here so every per-agent materializer can share them
without importing the package facade.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import tempfile
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from .. import store

logger = logging.getLogger("agentplay.materialize")


_warned: set[str] = set()
_WARNED_CAP = 4096
_warn_lock = threading.Lock()


def _reset_warnings_for_tests() -> None:
    """Clear process-wide ``_warn_once`` dedup state (test isolation hook)."""
    with _warn_lock:
        _warned.clear()


def _warn_once(key: str, message: str, *args: object) -> None:
    """Log ``message`` at WARNING once per ``key``, bounded and thread-safe.

    A transcript source that cannot be read hides every session in it, so the user
    should hear about it once, not once per session or per rescan. The de-duplication
    set is capped so a long-lived viewer process scanning many broken/churning paths
    cannot grow it without bound.
    """
    with _warn_lock:
        if key in _warned:
            return
        if len(_warned) >= _WARNED_CAP:
            _warned.clear()
        _warned.add(key)
        logger.warning(message, *args)


def _warn_unreadable_db(agent: str, db_path: Path, exc: Exception) -> None:
    """One WARNING per broken ``agent`` database; the path is shown home-relative."""
    try:
        shown = "~/" + db_path.relative_to(Path.home()).as_posix()
    except ValueError:
        shown = db_path.name
    reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else exc
    _warn_once(
        f"{agent}:{db_path}",
        "%s: cannot read %s (%s); its sessions are skipped",
        agent,
        shown,
        reason,
    )


def cache_root() -> Path:
    """Where decoded transcripts are cached, resolved at call time.

    Resolved per call rather than at import, so ``AGENTPLAY_HOME`` set after this
    module is imported (a test fixture, an embedding process) is still honoured.
    """
    return store.root() / "cache"


class AgentKind(StrEnum):
    CLAUDE_CODE = "claude-code"
    CODEX = "codex"
    OPENCODE = "opencode"
    CURSOR = "cursor"
    KIRO = "kiro"
    COPILOT = "copilot"
    TRAE = "trae"


@dataclass(frozen=True)
class HomeSpec:
    """One agent home directory to read from."""

    kind: AgentKind
    path: Path

    @property
    def label(self) -> str:
        """Cache sub-directory for this home: its name, plus a short digest when
        the home is not directly under ``$HOME`` so two homes never collide."""
        name = self.path.name or self.path.anchor.strip("/") or "root"
        parent = self.path.parent
        try:
            home = Path.home()
            if parent == home or parent == home.resolve():
                return name
        except (OSError, RuntimeError):
            pass
        digest = hashlib.blake2s(str(parent).encode("utf-8"), digest_size=3).hexdigest()
        return f"{name}-{digest}"


@dataclass
class Session:
    """A materialized session file."""

    agent: AgentKind
    home_label: str
    abs_path: Path
    rel_path: Path
    size_bytes: int
    mtime: datetime
    turns: int = 0
    cwd: Path | None = None
    secret_findings: list = field(default_factory=list)


def _safe_component(value: object, fallback: str) -> str:
    """A single, filesystem-safe path component: no separators or ``.``/``..`` traversal, so an
    absolute or dotted opencode id can't escape the cache root when joined with ``/``."""
    text = str(value or fallback)
    for sep in ("/", "\\", "\x00"):
        text = text.replace(sep, "_")
    return text.strip(". ") or fallback


def _new_tmp_file(path: Path) -> Path:
    """Create a unique private temp file beside ``path`` for an atomic ``os.replace``.

    A fixed ``<name>.tmp`` collides when two processes materialize the same session
    concurrently: one replaces or deletes the other's half-written temp file.
    ``tempfile.mkstemp`` creates an unpredictable, owner-only file in the same
    directory, so each writer replaces ``path`` only with its own complete bytes.
    """
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        os.close(fd)
    except OSError:
        # Do not swallow close failure or leak the temp file/fd state to callers:
        # unlink our own temp file best-effort and let callers' OSError path handle it.
        with contextlib.suppress(OSError):
            Path(name).unlink(missing_ok=True)
        raise
    return Path(name)


def _write_bytes_private(path: Path, data: bytes) -> None:
    """Write `data` to an already-created parent dir as 0600.

    A materialized transcript holds the session's full text. `write_bytes` would
    leave it at 0644 under a default umask, readable by any other local account;
    `store.py` already writes maps 0600, so this matches it.
    """
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)


def _write_private(path: Path, data: bytes) -> None:
    """Atomically write `data` to `path`, readable by this user only.

    A materialized transcript holds the session's full text (prompts, tool
    output, pasted secrets), so it gets the same 0600 treatment as the map
    files in `store.py` instead of the 0644 a plain `write_bytes` inherits from
    the umask. On a shared machine another local account could otherwise read
    it.
    """
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        tmp_path = _new_tmp_file(path)
        _write_bytes_private(tmp_path, data)
        os.replace(tmp_path, path)
    except OSError as exc:
        logger.debug("materialize write failed %s: %s", path, exc)
        if tmp_path is not None:
            with contextlib.suppress(OSError):
                tmp_path.unlink()


def prune_orphan_jsonl(root: Path, expected_rel: set[str]) -> int:
    """Remove cached ``*.jsonl`` files (and their ``.digest`` sidecars) no longer in ``expected_rel``.

    ``expected_rel`` holds POSIX relative paths under ``root`` for sessions still in
    the source store. Only regular ``.jsonl`` files under ``root`` are touched (never
    subdirectories, never non-JSONL files, never links). Callers pass this only after
    a complete source scan so partial failures never wipe valid cache.
    """
    if not root.is_dir():
        return 0
    removed = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        # Never descend into directory symlinks/junctions inside the cache root.
        dirnames[:] = [d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))]
        for fname in filenames:
            if not fname.endswith(".jsonl"):
                continue
            p = Path(dirpath) / fname
            if p.is_symlink():
                continue
            try:
                rel = p.relative_to(root).as_posix()
            except ValueError:
                continue
            if rel in expected_rel:
                continue
            with contextlib.suppress(OSError):
                p.unlink()
                removed += 1
            with contextlib.suppress(OSError):
                p.with_name(p.name + ".digest").unlink()
    return removed



def _try_file_lock(fh: object) -> None:
    if os.name == "nt":
        import msvcrt

        fh.seek(0)  # type: ignore[attr-defined]
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
    else:
        import fcntl

        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)  # type: ignore[attr-defined]


def _unlock_file(fh: object) -> None:
    if os.name == "nt":
        import msvcrt

        fh.seek(0)  # type: ignore[attr-defined]
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined]
    else:
        import fcntl

        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)  # type: ignore[attr-defined]


@contextlib.contextmanager
def materialize_lock(lock_path: Path, timeout: float = 60.0) -> Iterator[None]:
    """Cross-process advisory mutex on a dedicated lock file inside the cache dir.

    Uses ``msvcrt.locking`` on Windows and ``flock`` on POSIX (stdlib only).
    Holders that materialize eagerly inside the block release the lock as soon
    as the cache + stamp are consistent, so waiting processes can immediately
    re-check the stamp and single-flight skip their own decode.
    """
    lock_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fh = None
    open_deadline = time.monotonic() + timeout
    while True:
        try:
            fh = open(lock_path, "a+b")
            break
        except PermissionError:
            if time.monotonic() >= open_deadline:
                raise
            time.sleep(0.05)
    locked = False
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                _try_file_lock(fh)
                locked = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"could not lock {lock_path} within {timeout}s"
                    ) from None
                time.sleep(0.05)
        yield
    finally:
        try:
            if locked:
                _unlock_file(fh)
        finally:
            fh.close()


def _read_stamp(path: Path, db_stamp: str) -> set[str] | None:
    """The file names a warm cache holds, or None when the cache is stale.

    The stamp is only ever `<mtime>:<size>` plus the file names it produced, and
    it is read with a hard 4 KB ceiling: a local process that can write the
    cache directory could otherwise steer the decoder away from the real db (or
    make it read an unbounded file) by planting a stamp.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            raw = fh.read(4096)
    except OSError:
        return None
    try:
        doc = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(doc, dict) or doc.get("db") != db_stamp:
        return None
    files = doc.get("files")
    if not isinstance(files, list) or not all(isinstance(f, str) and "/" not in f for f in files):
        return None
    return set(files)


def _write_stamp(path: Path, db_stamp: str, files: list[str]) -> None:
    """Atomically write a cache stamp; a torn stamp would never parse anyway, but a
    half-written one racing another reader/writer must not be observed."""
    payload = json.dumps({"db": db_stamp, "files": sorted(files)}, separators=(",", ":"))
    tmp_path: Path | None = None
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp_path = _new_tmp_file(path)
        _write_bytes_private(tmp_path, payload.encode("utf-8"))
        os.replace(tmp_path, path)
    except OSError:
        if tmp_path is not None:
            with contextlib.suppress(OSError):
                tmp_path.unlink()


def _write_digest(path: Path, text: str) -> None:
    """Best-effort atomic write of a cached transcript's verification sidecar."""
    tmp_path: Path | None = None
    try:
        tmp_path = _new_tmp_file(path)
        _write_bytes_private(tmp_path, (text + "\n").encode("ascii"))
        os.replace(tmp_path, path)
    except OSError:
        if tmp_path is not None:
            with contextlib.suppress(OSError):
                tmp_path.unlink()


def _pin_cache_mtime(path: Path, epoch_ms: float) -> bool:
    """Set a materialized cache file's mtime, and CONFIRM it took.

    Other readers use this file's filesystem mtime as the session's timestamp, so a
    failed pin is not cosmetic: the file keeps the moment it was written, the
    session re-qualifies for the look-back window, and the unchanged-content guard
    then prevents any later run from correcting it.

    The result is checked rather than assumed because some filesystems accept
    `utime` and quietly ignore it — a silent no-op would look identical to
    success and reintroduce the bug it exists to prevent.

    Args:
        path: The materialized cache file.
        epoch_ms: Target modification time, epoch milliseconds.

    Returns:
        True when the file's mtime now matches the target within a second.
        False on any failure, so the caller can report it instead of skipping
        the next write for a file whose timestamp is wrong.
    """
    try:
        when = float(epoch_ms) / 1000
        # `< 0`, not `<= 0`. Epoch zero is a real — if bizarre — modification
        # time, and the RESTORE path can legitimately carry it; rejecting it
        # would leave that file with its write time, which is the one outcome
        # this helper exists to prevent. "No timestamp at all" is the caller's
        # question, and every caller already tests it before calling.
        if when < 0:
            return False
        # Upper bound too: the timestamps come from a hand-rolled protobuf walk
        # of a possibly hot/corrupt db, and `os.utime` happily ACCEPTS an
        # insane value (year 316-million). Once pinned, the file's real mtime
        # is insane as well, and the discovery loop's `st.st_mtime` fallback,
        # the guard for exactly this corruption, would raise instead of
        # saving the session. A year of clock skew is the generous ceiling;
        # beyond it the value is corruption, not a date, and the caller's
        # warning path is the right outcome.
        if when > time.time() + 365 * 86400:
            return False
        os.utime(path, (when, when))
        return abs(path.stat().st_mtime - when) <= 1
    except (OSError, OverflowError, TypeError, ValueError):
        return False
