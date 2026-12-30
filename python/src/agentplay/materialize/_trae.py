"""Trae materializer: NDJSON per session from workspaceStorage ``state.vscdb``."""

from __future__ import annotations

import contextlib
import json
import math
import re
import shutil
import sqlite3
import tempfile
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from ._common import (
    AgentKind,
    HomeSpec,
    Session,
    _read_stamp,
    _safe_component,
    _warn_unreadable_db,
    _write_private,
    _write_stamp,
    cache_root,
    logger,
)

# ----- Discovery: Trae (ByteDance IDE) ---------------------------------------
# Trae keeps its agent conversations in a SQLCipher-encrypted SQLite store
# (`ModularData/ai-agent/database.db`) that cannot be read offline, BUT the
# per-workspace `User/workspaceStorage/<hash>/state.vscdb` (plain SQLite) holds
# a `memento/icube-ai-agent-storage` key whose value is a JSON blob:
#
#     {"list": [{"sessionId", "createdAt": ms, "updatedAt": ms,
#                "messages": [{"role", "content", "turnIndex",
#                              "agentTaskContent": {"proposal",
#                               "guideline": {"planItems":
#                                [{"toolName", "thought"}]}}}]}],
#      "currentSessionId"}
#
# We synthesize one NDJSON per session — a `trae_session` header line then
# `{timestamp, payload}` events — mirroring the kiro pattern so scan,
# redaction, and dedup are all unchanged downstream. Agent detection sniffs
# the header type. Plan items become `tool_call` payloads (Trae's blob records
# the plan without its results, so a call closes immediately; `finish` is
# kept as the terminal task tool).

TRAE_MEMENTO_KEY = "memento/icube-ai-agent-storage"


def trae_cache_root() -> Path:
    return cache_root() / "trae"


def _trae_workspace_path(ws_dir: Path) -> str | None:
    """The workspace root from `workspaceStorage/<hash>/workspace.json`.

    Best-effort: VS Code writes `{"folder": "file:///d%3A/..."}` (URI-encoded)
    or `{"workspace": ...}` for multi-root workspaces. None when absent.
    """
    path = ws_dir / "workspace.json"
    try:
        body = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None
    if not isinstance(body, dict):
        return None
    raw = body.get("folder")
    if not isinstance(raw, str) or not raw:
        return None
    from urllib.parse import unquote, urlparse

    parsed = urlparse(raw)
    if parsed.scheme == "file":
        path = unquote(parsed.path)
        # Windows writes file:///C:/repo (strip the drive-leading slash), but a
        # POSIX file:///Users/x/repo must keep its root slash.
        if re.match(r"^/[A-Za-z]:", path):
            path = path[1:]
        return path or None
    return unquote(raw) or None


def _trae_read_blob(db_path: Path) -> list[dict] | None:
    """Read the icube agent-storage blob from a COPY of one state.vscdb.

    The live db is WAL-journaled and often locked by the running IDE, so the
    db (+ its -wal/-shm sidecars) is copied to a temp dir first — the same
    copy-then-read discipline the Cursor store reader uses. Returns the blob's
    `list` of sessions — empty when the workspace simply never used the panel —
    or None when the db could not be read. Callers must not treat the two the
    same: "unreadable" is transient and must stay unstamped so it is retried.
    """
    if not db_path.is_file():
        return None
    with tempfile.TemporaryDirectory(prefix="agentplay-trae-") as tmp:
        tmp_dir = Path(tmp)
        copy = tmp_dir / "state.vscdb"
        try:
            shutil.copyfile(db_path, copy)
            for suffix in ("-wal", "-shm"):
                sidecar = db_path.with_name(db_path.name + suffix)
                if sidecar.is_file():
                    shutil.copyfile(sidecar, tmp_dir / ("state.vscdb" + suffix))
        except OSError as exc:
            _warn_unreadable_db("trae", db_path, exc)
            return None
        try:
            con = sqlite3.connect(str(copy))
            try:
                row = con.execute(
                    "SELECT value FROM ItemTable WHERE key = ?", (TRAE_MEMENTO_KEY,)
                ).fetchone()
            finally:
                con.close()
        except sqlite3.Error as exc:
            _warn_unreadable_db("trae", db_path, exc)
            return None
    if not row or not isinstance(row[0], str):
        return []  # no key: the panel was never opened in this workspace
    try:
        blob = json.loads(row[0])
    except ValueError:
        return None
    if not isinstance(blob, dict):
        return None
    listing = blob.get("list")
    if listing is None:
        return []
    if not isinstance(listing, list):
        return None
    return [s for s in listing if isinstance(s, dict)]


def _trae_ms_to_iso(value: object) -> str:
    """Epoch-millis int (or ISO string passthrough) -> ISO 8601 UTC, "" on junk."""
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, int | float):
        if isinstance(value, float) and not math.isfinite(value):
            return ""
        try:
            return datetime.fromtimestamp(value / 1000, tz=UTC).isoformat()
        except (OverflowError, OSError, ValueError):
            return ""
    if isinstance(value, str) and value:
        return value
    return ""


def _trae_synthesize(session: dict, workspace_path: str | None) -> bytes | None:
    """One session's NDJSON: `trae_session` header + events. None when empty."""
    messages = session.get("messages")
    if not isinstance(messages, list) or not messages:
        return None

    lines: list[str] = [
        json.dumps(
            {
                "type": "trae_session",
                "id": session.get("sessionId"),
                "createdAt": _trae_ms_to_iso(session.get("createdAt")),
                "updatedAt": _trae_ms_to_iso(session.get("updatedAt")),
                "workspacePath": workspace_path,
            },
            separators=(",", ":"),
        )
    ]
    for message in messages:
        if not isinstance(message, dict):
            continue
        ts = _trae_ms_to_iso(message.get("timestamp")) or _trae_ms_to_iso(
            session.get("updatedAt")
        )
        role = message.get("role")
        if role == "user":
            content = message.get("content")
            lines.append(
                json.dumps(
                    {"timestamp": ts, "payload": {"type": "user", "content": content}},
                    separators=(",", ":"),
                )
            )
            continue
        if role != "assistant":
            continue
        # Trae's assistant text often lives in `agentTaskContent.proposal`,
        # not `content` (which is usually "").
        task = message.get("agentTaskContent")
        task = task if isinstance(task, dict) else {}
        content = message.get("content")
        if not (isinstance(content, str) and content):
            content = task.get("proposal")
        if isinstance(content, str) and content:
            lines.append(
                json.dumps(
                    {"timestamp": ts, "payload": {"type": "assistant", "content": content}},
                    separators=(",", ":"),
                )
            )
        guideline = task.get("guideline")
        guideline = guideline if isinstance(guideline, dict) else {}
        plan_items = guideline.get("planItems")
        if isinstance(plan_items, list):
            for item in plan_items:
                if not isinstance(item, dict):
                    continue
                tool_name = item.get("toolName")
                if not isinstance(tool_name, str) or not tool_name:
                    continue
                lines.append(
                    json.dumps(
                        {
                            "timestamp": ts,
                            "payload": {
                                "type": "tool_call",
                                "toolName": tool_name,
                                "args": {"thought": item.get("thought", "")},
                                "status": "done",
                            },
                        },
                        separators=(",", ":"),
                    )
                )
    return ("\n".join(lines) + "\n").encode() if len(lines) > 1 else None


def find_trae_candidates(home: HomeSpec, *, cache_root: Path | None = None) -> Iterator[Session]:
    """Yield a Session per Trae session decoded from workspaceStorage state.vscdbs.

    ``home.path`` is the Trae data dir (holds ``User/workspaceStorage/``). Each
    session is materialized to ``<cache_root>/<home-label>/<session-id>.jsonl``.
    The cache is only rewritten when the source db is newer than it.
    """
    ws_root = home.path / "User" / "workspaceStorage"
    if not ws_root.is_dir():
        logger.debug("trae: no workspaceStorage under %s", home.path)
        return
    root = cache_root or trae_cache_root()
    try:
        ws_dirs = sorted(p for p in ws_root.iterdir() if p.is_dir())
    except OSError as exc:
        logger.debug("trae: cannot list %s: %s", ws_root, exc)
        return

    for ws_dir in ws_dirs:
        db_path = ws_dir / "state.vscdb"
        try:
            db_stat = db_path.stat()
        except OSError:
            continue
        # Live Trae state.vscdb appends to `-wal` without changing the main db
        # file's mtime or size until a checkpoint runs; a stamp from main db alone
        # (and `int(mtime)` second-truncation on top of it) serves stale sessions.
        wal_path = db_path.with_name(db_path.name + "-wal")
        try:
            wal_stat = wal_path.stat() if wal_path.is_file() else None
        except OSError:
            wal_stat = None
        db_mtime = max(db_stat.st_mtime, wal_stat.st_mtime if wal_stat is not None else 0.0)
        workspace_path = _trae_workspace_path(ws_dir)
        ws_label = _safe_component(ws_dir.name, "workspace")
        out_dir = root / home.label / ws_label
        stamp_path = out_dir / ".stamp"
        db_stamp = (
            f"{db_stat.st_mtime_ns}:{db_stat.st_size}:"
            f"{wal_stat.st_mtime_ns if wal_stat is not None else 0}:"
            f"{wal_stat.st_size if wal_stat is not None else 0}"
        )

        # Warm cache: the stamp records which db version the cached NDJSON came
        # from AND which files it produced, so an unchanged db is never decoded
        # again. Reading the db first (the old order) copied and decoded every
        # workspace on every run, which is what made the "incremental" build
        # quadratic in workspace count — and most workspaces never opened the
        # agent panel, so a stamp that was only written when sessions existed
        # never covered them.
        expected = _read_stamp(stamp_path, db_stamp)
        if expected is not None:
            cached = {p.name for p in out_dir.glob("*.jsonl")}
            stale = cached - expected
            if stale:
                # Files this db version did not produce: a session that was
                # deleted, or a rewrite that shrank the db. Left in place they
                # make the set comparison below fail on every run, so the
                # workspace is decoded again forever.
                for name in stale:
                    with contextlib.suppress(OSError):
                        (out_dir / name).unlink()
                cached -= stale
            if cached == expected:
                for name in sorted(cached):
                    abs_path = out_dir / name
                    try:
                        st = abs_path.stat()
                    except OSError:
                        continue
                    yield Session(
                        agent=AgentKind.TRAE,
                        home_label=home.label,
                        abs_path=abs_path,
                        rel_path=Path(home.label) / ws_label / name,
                        size_bytes=st.st_size,
                        mtime=datetime.fromtimestamp(db_mtime, tz=UTC),
                        cwd=Path(workspace_path) if workspace_path else None,
                        secret_findings=[],
                    )
                continue

        sessions = _trae_read_blob(db_path)
        if sessions is None:
            # Unreadable (locked, hot, or a shape we do not recognise) is not
            # the same as "this workspace has no sessions". Stamping it would
            # hide those sessions until the db changes again.
            logger.debug("trae: could not read %s; leaving it unstamped", db_path)
            continue
        produced: list[str] = []
        failed = False
        for session in sessions:
            session_id = _safe_component(session.get("sessionId"), "session")
            rel = Path(home.label) / ws_label / f"{session_id}.jsonl"
            abs_path = root / rel
            fresh = False
            with contextlib.suppress(OSError):
                fresh = abs_path.stat().st_mtime >= db_mtime
            if not fresh:
                data = _trae_synthesize(session, workspace_path)
                if data is None:
                    continue
                _write_private(abs_path, data)
                # `_write_private` swallows its own errors, and a previous
                # copy of the file is still there when it does: "a file
                # exists" proves nothing. The bytes are deterministic for a
                # given db, so a size mismatch means this write did not land.
                try:
                    wrote = abs_path.stat().st_size == len(data)
                except OSError:
                    wrote = False
                if not wrote:
                    # Skip this session, keep the rest of the workspace, and
                    # suppress the stamp below so it is retried next run.
                    failed = True
                    continue
            produced.append(abs_path.name)
            try:
                st = abs_path.stat()
            except OSError:
                continue
            yield Session(
                agent=AgentKind.TRAE,
                home_label=home.label,
                abs_path=abs_path,
                rel_path=rel,
                size_bytes=st.st_size,
                mtime=datetime.fromtimestamp(db_mtime, tz=UTC),
                cwd=Path(workspace_path) if workspace_path else None,
                secret_findings=[],
            )
        if failed:
            continue
        _write_stamp(stamp_path, db_stamp, produced)
