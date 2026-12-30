"""Kiro materializer: merge each session directory into one NDJSON transcript."""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from ._common import (
    AgentKind,
    HomeSpec,
    Session,
    _new_tmp_file,
    _safe_component,
    _write_bytes_private,
    cache_root,
    logger,
)

#
# A Kiro session is a DIRECTORY, not a file: sessions/<ws-hash>/<session-id>/ holds
# session.json (metadata) + messages.jsonl (event log), and sub-agent runs land in
# sub-executions/<execution-id>.jsonl. We synthesize one NDJSON per session — a
# `kiro_session` header line then the raw events, merged by timestamp — mirroring
# the cursor_store/opencode pattern so scan, redaction, and dedup are all
# unchanged downstream. Agent detection sniffs the header type.

def kiro_cache_root() -> Path:
    return cache_root() / "kiro"


def _kiro_cwd(session_meta: dict) -> Path | None:
    """The session's primary workspace root (``workspacePaths[0]``), else None.

    None means the session records no workspace, so it carries no cwd.
    """
    paths = session_meta.get("workspacePaths")
    if isinstance(paths, list) and paths:
        first = paths[0]
        if isinstance(first, str) and first.strip():
            return Path(first)
    return None


def _kiro_read_events(path: Path) -> list[dict]:
    """Parse one Kiro JSONL event log; unparseable/non-dict lines are dropped."""
    events: list[dict] = []
    try:
        data = path.read_bytes()
    except OSError:
        return events
    for raw_line in data.split(b"\n"):
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            obj = json.loads(raw_line)
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            continue
        if isinstance(obj, dict):
            events.append(obj)
    return events


def _kiro_source_mtime(messages_mtime: float, session_dir: Path) -> float:
    """Latest mtime across every file `_kiro_synthesize` reads for this session.

    That is ``messages.jsonl`` plus any ``sub-executions/*.jsonl``. The cache
    freshness guard compares against this so a sub-agent file updated after
    ``messages.jsonl`` still triggers re-synthesis — comparing against
    ``messages.jsonl`` alone would serve a cache missing those sub-agent events.
    A missing/unreadable ``sub-executions/`` dir falls back to ``messages_mtime``.
    """
    latest = messages_mtime
    sub_exec_dir = session_dir / "sub-executions"
    if sub_exec_dir.is_dir():
        try:
            for sub_file in sub_exec_dir.iterdir():
                if sub_file.suffix != ".jsonl":
                    continue
                with contextlib.suppress(OSError):
                    latest = max(latest, sub_file.stat().st_mtime)
        except OSError:
            pass
    return latest


def _kiro_synthesize(session_meta: dict, messages_path: Path, session_dir: Path) -> bytes | None:
    """Build one session's NDJSON: `kiro_session` header + events, merged by timestamp.

    Sub-execution (sub-agent) events are merged inline so the whole conversation —
    including sub-agent tool calls - travels as a single file.

    Returns None when the session has no ``turn_end`` event: an empty or
    metadata-only session has nothing worth replaying.
    """
    events = _kiro_read_events(messages_path)
    sub_exec_dir = session_dir / "sub-executions"
    if sub_exec_dir.is_dir():
        try:
            sub_files = sorted(p for p in sub_exec_dir.iterdir() if p.suffix == ".jsonl")
        except OSError:
            sub_files = []
        for sub_file in sub_files:
            events.extend(_kiro_read_events(sub_file))

    # Stable sort on timestamp: equal/absent timestamps keep file order (main
    # stream first, then each sub-execution in name order).
    events.sort(key=lambda e: str(e.get("timestamp") or ""))

    has_turns = any(
        isinstance(e.get("payload"), dict) and e["payload"].get("type") == "turn_end"
        for e in events
    )
    if not has_turns:
        return None

    # Marker key LAST so it always wins: if a future session.json carries its own
    # `type`, spreading it after would clobber the `kiro_session` marker and the
    # agent detection would fail to recognise the transcript (dropping it).
    header = {**session_meta, "type": "kiro_session"}
    lines = [json.dumps(header, separators=(",", ":"))]
    lines.extend(json.dumps(e, separators=(",", ":")) for e in events)
    return ("\n".join(lines) + "\n").encode()


def find_kiro_candidates(home: HomeSpec, *, cache_root: Path | None = None) -> Iterator[Session]:
    """Yield a Session per Kiro session, synthesizing an NDJSON transcript.

    ``home.path`` is the Kiro home (holds ``sessions/``). Each session is materialized
    to ``<cache_root>/<ws-hash>/<session-id>.jsonl`` and that file becomes the Session's
    ``abs_path``, mirroring ``find_cursor_store_candidates``.

    The cache is only rewritten when ``messages.jsonl`` is newer than it, so a re-run
    over unchanged sessions costs a stat() rather than a full re-synthesis.
    """
    sessions_root = home.path / "sessions"
    if not sessions_root.is_dir():
        logger.debug("kiro: no sessions dir under %s", home.path)
        return
    root = cache_root or kiro_cache_root()
    try:
        ws_hash_dirs = sorted(p for p in sessions_root.iterdir() if p.is_dir())
    except OSError as exc:
        logger.debug("kiro: cannot list %s: %s", sessions_root, exc)
        return

    for ws_hash_dir in ws_hash_dirs:
        ws_hash = _safe_component(ws_hash_dir.name, "unknown")
        try:
            session_dirs = sorted(p for p in ws_hash_dir.iterdir() if p.is_dir())
        except OSError:
            continue
        for session_dir in session_dirs:
            session_json_path = session_dir / "session.json"
            messages_path = session_dir / "messages.jsonl"
            if not session_json_path.is_file() or not messages_path.is_file():
                continue
            try:
                session_meta = json.loads(session_json_path.read_bytes())
            except (OSError, json.JSONDecodeError, ValueError):
                logger.debug("kiro: bad session.json in %s", session_dir)
                continue
            if not isinstance(session_meta, dict):
                continue
            try:
                messages_mtime = messages_path.stat().st_mtime
            except OSError:
                continue
            # Freshness is judged against every file the synthesis reads — not
            # just messages.jsonl. Sub-executions are merged in too, and a
            # sub-agent file updated after messages.jsonl would otherwise leave
            # the cache "fresh" while missing those events.
            source_mtime = _kiro_source_mtime(messages_mtime, session_dir)

            session_id = _safe_component(session_meta.get("id") or session_dir.name, "session")
            rel = Path(ws_hash) / f"{session_id}.jsonl"
            abs_path = root / rel
            cwd = _kiro_cwd(session_meta)

            fresh = False
            with contextlib.suppress(OSError):
                fresh = abs_path.stat().st_mtime >= source_mtime
            if not fresh:
                data = _kiro_synthesize(session_meta, messages_path, session_dir)
                if data is None:
                    continue
                # Atomic: freshness is judged by mtime, so a torn write would
                # otherwise look fresh and never be rewritten.
                tmp_path: Path | None = None
                try:
                    abs_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    tmp_path = _new_tmp_file(abs_path)
                    _write_bytes_private(tmp_path, data)
                    os.replace(tmp_path, abs_path)
                except OSError as exc:
                    logger.debug("kiro materialize failed %s: %s", abs_path, exc)
                    if tmp_path is not None:
                        with contextlib.suppress(OSError):
                            tmp_path.unlink()
                    continue
            try:
                st = abs_path.stat()
            except OSError:
                continue
            yield Session(
                agent=AgentKind.KIRO,
                home_label=home.label,
                abs_path=abs_path,
                rel_path=rel,
                size_bytes=st.st_size,
                # messages.jsonl mtime, not the cache file's: the cache is rewritten
                # on re-synthesis and would otherwise report every session as "just now".
                mtime=datetime.fromtimestamp(messages_mtime, tz=UTC),
                cwd=cwd,
                secret_findings=[],
            )
