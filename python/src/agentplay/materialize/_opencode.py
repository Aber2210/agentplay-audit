"""opencode materializer: one NDJSON transcript per session from ``opencode.db``."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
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
    _new_tmp_file,
    _pin_cache_mtime,
    _safe_component,
    _warn_unreadable_db,
    _write_bytes_private,
    _write_digest,
    cache_root,
    logger,
    prune_orphan_jsonl,
)

#
# opencode (sst/opencode, v1.17+) stores everything in a single SQLite db at
# ``<data-dir>/opencode.db`` — no per-session file. A session is one ``session`` row (which
# carries ``directory`` = cwd) plus rows in ``message`` / ``part``. To ride the same file-based
# pipeline as Claude Code / Codex, we synthesize one NDJSON transcript per session (one line per
# message, its parts merged in) and materialize it under this cache root; the rest of the pipeline
# (secret + PII scrub, manifest, dedup) then treats it like any other transcript file.

def opencode_cache_root() -> Path:
    return cache_root() / "opencode"


def _opencode_db(home: Path) -> Path | None:
    """The opencode SQLite db under ``home`` (``opencode.db``, or an ``opencode-<channel>.db``)."""
    db = home / "opencode.db"
    if db.is_file():
        return db
    others = sorted(home.glob("opencode*.db"))
    return others[0] if others else None


def _opencode_json(raw: str) -> dict:
    # TypeError guards a SQL NULL data column (json.loads(None) raises TypeError, not ValueError).
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {"value": obj}
    except (json.JSONDecodeError, TypeError, ValueError):
        return {}


def _opencode_fetch_parts(con: sqlite3.Connection, message_ids: list[str]) -> dict[str, list[object]]:
    """Fetch parts for many messages in bounded batches, preserving per-message order."""
    grouped: dict[str, list[object]] = {}
    for start in range(0, len(message_ids), 500):
        chunk = message_ids[start : start + 500]
        if not chunk:
            continue
        marks = ",".join("?" for _ in chunk)
        for message_id, data in con.execute(
            f"SELECT message_id, data FROM part WHERE message_id IN ({marks}) "
            "ORDER BY time_created, id",
            chunk,
        ):
            grouped.setdefault(message_id, []).append(data)
    return grouped


def _opencode_synthesize(con: sqlite3.Connection, session_id: str) -> bytes:
    """One NDJSON line per message (parts merged), ordered by creation time. b'' if empty."""
    lines: list[str] = []
    messages = con.execute(
        "SELECT id, data FROM message WHERE session_id = ? ORDER BY time_created, id",
        (session_id,),
    ).fetchall()
    parts_by_message = _opencode_fetch_parts(con, [msg_id for msg_id, _ in messages])
    for msg_id, msg_data in messages:
        parts = parts_by_message.get(msg_id, [])
        record = {
            "id": msg_id,
            "sessionID": session_id,
            "message": _opencode_json(msg_data),
            "parts": [_opencode_json(p) for p in parts],
        }
        lines.append(json.dumps(record, separators=(",", ":")))
    return ("\n".join(lines) + "\n").encode() if lines else b""


def find_opencode_candidates(
    home: HomeSpec, *, cache_root: Path | None = None
) -> Iterator[Session]:
    """Yield a Session per opencode session, materializing each into an NDJSON transcript.

    ``home.path`` is the opencode data dir (holds ``opencode.db``). Each session is synthesized
    to ``<cache_root>/<home_label>/<project_id>/<session_id>.jsonl`` and that file becomes the
    Session's ``abs_path`` - so scanning, redaction, and dedup are all unchanged.
    """
    db = _opencode_db(home.path)
    if db is None:
        logger.debug("Skipping %s (no opencode db)", home.path)
        return
    root = (cache_root or opencode_cache_root()) / home.label
    # Copy db(+wal+shm) to a private temp dir first. Opening the live db with
    # `immutable=1` ignores its `-wal` file entirely (hiding every message still
    # in the WAL), while a direct live open can contend with the running agent.
    # `mode=ro` WITHOUT `immutable=1` on the copy reads the copied WAL cleanly.
    with tempfile.TemporaryDirectory(prefix="agentplay-opencode-") as tmp:
        tmp_dir = Path(tmp)
        copy = tmp_dir / "opencode.db"
        try:
            shutil.copyfile(db, copy)
            for suffix in ("-wal", "-shm"):
                side = db.with_name(db.name + suffix)
                if side.is_file():
                    shutil.copyfile(side, tmp_dir / ("opencode.db" + suffix))
        except OSError as exc:
            _warn_unreadable_db("opencode", db, exc)
            return
        try:
            con = sqlite3.connect(f"{copy.resolve().as_uri()}?mode=ro", uri=True)
        except sqlite3.Error as exc:
            _warn_unreadable_db("opencode", db, exc)
            return
        try:
            con.row_factory = sqlite3.Row
            try:
                rows = con.execute(
                    "SELECT id, project_id, directory, time_updated FROM session"
                ).fetchall()
            except sqlite3.Error as exc:
                _warn_unreadable_db("opencode", db, exc)
                return
            expected_rel = {
                (Path(_safe_component(s["project_id"], "unknown")) / f"{_safe_component(s['id'], 'session')}.jsonl").as_posix()
                for s in rows
            }
            for s in rows:
                # A schema mismatch (missing message/part table) raises sqlite3.Error mid-generator;
                # contain it per-session so one bad db doesn't abort the whole run.
                try:
                    data = _opencode_synthesize(con, s["id"])
                except sqlite3.Error as exc:
                    logger.debug("opencode synthesize failed for session %s: %s", s["id"], exc)
                    continue
                if not data:
                    continue
                # Sanitize both components: an absolute or ``..``-laden project_id/session id would
                # otherwise let ``root / rel`` write outside the cache (Path drops the left side on an
                # absolute right side).
                rel = Path(_safe_component(s["project_id"], "unknown")) / (
                    f"{_safe_component(s['id'], 'session')}.jsonl"
                )
                abs_path = root / rel
                # Same contract as the Cursor composer cache: other readers use
                # these files' mtimes as the session's timestamp, so a file is only
                # rewritten when its bytes change. An unconditional rewrite would
                # stamp every OpenCode session "now" and re-qualify all of them for
                # the look-back window on every run.
                updated_ms = s["time_updated"] or 0
                # Same contract as the composer materializer: an undatable session
                # must keep the timestamp it already had rather than gaining the
                # write time, which would re-qualify it for the look-back window.
                try:
                    prior_mtime = abs_path.stat().st_mtime if abs_path.is_file() else None
                except OSError:
                    prior_mtime = None
                # A sidecar record (content digest + cache stat) lets an unchanged
                # cache file be verified without reading the whole transcript back
                # into memory on every scan, while a replaced/rewritten cache file
                # (different mtime or size) still falls back to the byte compare.
                # Caches written before the sidecar existed fall back to the byte
                # compare once and then gain the sidecar.
                digest = hashlib.blake2b(data, digest_size=16).hexdigest()
                digest_path = abs_path.with_name(abs_path.name + ".digest")
                try:
                    st = abs_path.stat()
                except OSError:
                    st = None
                unchanged = False
                verified = False
                if st is not None and st.st_size == len(data):
                    try:
                        record = digest_path.read_text(encoding="ascii").split()
                    except (OSError, UnicodeDecodeError):
                        record = []
                    if len(record) == 3 and record[0] == digest:
                        verified = record[1] == str(st.st_mtime_ns) and record[2] == str(st.st_size)
                    unchanged = verified
                    if not unchanged:
                        try:
                            unchanged = abs_path.read_bytes() == data
                        except OSError:
                            unchanged = False
                tmp_path: Path | None = None
                try:
                    if not unchanged:
                        abs_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                        tmp_path = _new_tmp_file(abs_path)
                        _write_bytes_private(tmp_path, data)
                        os.replace(tmp_path, abs_path)
                except OSError as exc:
                    logger.debug("opencode materialize failed %s: %s", abs_path, exc)
                    if tmp_path is not None:
                        with contextlib.suppress(OSError):
                            tmp_path.unlink()
                    continue
                if not updated_ms:
                    if prior_mtime is not None and not _pin_cache_mtime(abs_path, prior_mtime * 1000):
                        logger.debug(
                            "opencode: could not restore the previous cache mtime "
                            "for %s; this undated session will be re-read on the "
                            "next run until it can",
                            abs_path,
                        )
                elif not _pin_cache_mtime(abs_path, updated_ms):
                    logger.debug(
                        "opencode: could not pin cache mtime for %s; this session "
                        "will be re-read on the next run until it can",
                        abs_path,
                    )
                if not verified:
                    try:
                        fresh = abs_path.stat()
                    except OSError:
                        fresh = None
                    if fresh is not None:
                        _write_digest(digest_path, f"{digest} {fresh.st_mtime_ns} {fresh.st_size}")
                directory = s["directory"]
                try:
                    mtime = datetime.fromtimestamp(updated_ms / 1000, tz=UTC)
                except (OverflowError, OSError, TypeError, ValueError):
                    # A corrupt time_updated skips the timestamp, not the session or the run.
                    try:
                        mtime = datetime.fromtimestamp(abs_path.stat().st_mtime, tz=UTC)
                    except OSError:
                        continue
                yield Session(
                    agent=AgentKind.OPENCODE,
                    home_label=home.label,
                    abs_path=abs_path,
                    rel_path=rel,
                    size_bytes=len(data),
                    mtime=mtime,
                    cwd=Path(directory) if directory else None,
                    secret_findings=[],
                )
            # Runs only when the scan loop above exhausts normally (not on early
            # generator close or abort): sessions deleted from the DB leave no cache.
            prune_orphan_jsonl(root, expected_rel)
        finally:
            con.close()
