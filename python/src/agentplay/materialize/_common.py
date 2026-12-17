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
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from .. import store

logger = logging.getLogger("agentplay.materialize")


def _hook(name: str) -> Any:
    """Resolve a hook that tests override on the public ``agentplay.materialize`` facade.

    Tests monkeypatch names such as ``_write_bytes_private``, ``_trae_read_blob`` or
    ``_warned`` on the package itself. Callers here look those names up on the
    facade at call time instead of binding the originals at import, so an override
    is honoured after the implementation moved into submodules.
    """
    return getattr(sys.modules[__package__], name)


_warned: set[str] = set()


def _warn_once(key: str, message: str, *args: object) -> None:
    """Log ``message`` at WARNING the first time ``key`` is seen in this process.

    A transcript source that cannot be read hides every session in it, so the user
    should hear about it once, not once per session or per rescan.
    """
    warned: set[str] = _hook("_warned")
    if key not in warned:
        warned.add(key)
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


def _sqlite_ro_uri(db: Path) -> str:
    """Read-only, immutable SQLite URI. Percent-encode the path so a home dir containing
    ``?`` or ``#`` (URI delimiters) doesn't make SQLite open the wrong file."""
    from urllib.parse import quote

    return f"file:{quote(str(db))}?mode=ro&immutable=1"


def _safe_component(value: object, fallback: str) -> str:
    """A single, filesystem-safe path component: no separators or ``.``/``..`` traversal, so an
    absolute or dotted opencode id can't escape the cache root when joined with ``/``."""
    text = str(value or fallback)
    for sep in ("/", "\\", "\x00"):
        text = text.replace(sep, "_")
    return text.strip(". ") or fallback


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
    tmp_path = path.with_name(path.name + ".tmp")
    try:
        _hook("_write_bytes_private")(tmp_path, data)
        os.replace(tmp_path, path)
    except OSError as exc:
        logger.debug("materialize write failed %s: %s", path, exc)
        with contextlib.suppress(OSError):
            tmp_path.unlink()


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
    payload = json.dumps({"db": db_stamp, "files": sorted(files)}, separators=(",", ":"))
    with contextlib.suppress(OSError):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        _hook("_write_bytes_private")(path, payload.encode("utf-8"))


def _write_digest(path: Path, text: str) -> None:
    """Best-effort atomic write of a cached transcript's verification sidecar."""
    tmp_path = path.with_name(path.name + ".tmp")
    try:
        _hook("_write_bytes_private")(tmp_path, (text + "\n").encode("ascii"))
        os.replace(tmp_path, path)
    except OSError:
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
