"""Cursor CLI/agent materializer: one NDJSON transcript per ``store.db`` session."""

from __future__ import annotations

import contextlib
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
    cache_root,
    logger,
)

# ----- Discovery: Cursor store.db -------------------------------------------
#
# Cursor's CLI/agent surfaces persist each session as its own SQLite file, under one of
# two routes in the Cursor home: ``chats/<workspace-hash>/<session-uuid>/store.db`` or
# ``acp-sessions/<session-uuid>/store.db`` (+ sibling ``meta.json``). Format
# (reverse-engineered):
#
#   meta table   key '0' -> HEX-encoded JSON {agentId, latestRootBlobId, name, mode, createdAt(ms)}
#   blobs table  content-addressed (id = sha256): root blob = protobuf; repeated field 1 =
#                32-byte child blob ids IN CONVERSATION ORDER; field 9 = workspace file://
#                URI; field 22 = surface ("cli"); field 26 = updatedAt ms; field 27 = IANA
#                timezone. Child blobs = JSON messages {role, content, providerOptions, id}.
#
# The dbs are WAL-mode and often hot: recent data lives in store.db-wal, and an
# immutable=1 read of the bare file can see EMPTY tables. So each read copies
# db(+wal/+shm) to a temp dir first — never the live files. As with opencode, each
# session is synthesized into an NDJSON transcript (header line + one line per message)
# and materialized under a cache root so the rest of the pipeline treats it like any
# other transcript file.

def cursor_store_cache_root() -> Path:
    return cache_root() / "cursor-store"

# Root-blob protobuf field numbers (see module docstring above).
_CURSOR_F_CHILD_ID = 1
_CURSOR_F_CONTEXT = 5
_CURSOR_F_WORKSPACE_URI = 9
_CURSOR_F_SURFACE = 22
_CURSOR_F_UPDATED_AT = 26
_CURSOR_F_TIMEZONE = 27
# Context-stats sub-fields (nested in field 5).
_CURSOR_F_CTX_USED = 1
_CURSOR_F_CTX_WINDOW = 2


def _cursor_read_varint(data: bytes, i: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        byte = data[i]
        i += 1
        value |= (byte & 0x7F) << shift
        shift += 7
        if not byte & 0x80:
            return value, i


def _cursor_parse_protobuf(data: bytes) -> list[tuple[int, int, object]]:
    """Minimal protobuf wire decode: [(field, wire_type, value), ...].

    Only wire types 0/1/2/5 (all the root blob uses). Stops at the first malformed
    byte and returns what parsed so far — never raises.
    """
    out: list[tuple[int, int, object]] = []
    i, n = 0, len(data)
    try:
        while i < n:
            tag, i = _cursor_read_varint(data, i)
            fnum, wire = tag >> 3, tag & 7
            if wire == 0:
                value, i = _cursor_read_varint(data, i)
            elif wire == 1:
                value, i = data[i : i + 8], i + 8
            elif wire == 2:
                length, i = _cursor_read_varint(data, i)
                if i + length > n:
                    break
                value, i = data[i : i + length], i + length
            elif wire == 5:
                value, i = data[i : i + 4], i + 4
            else:  # groups (3/4) / invalid — can't know the length, stop here
                break
            out.append((fnum, wire, value))
    except IndexError:
        pass  # truncated varint at end of buffer
    return out


def _cursor_decode_meta(raw: object) -> dict | None:
    """meta.value is hex-encoded JSON (text or bytes). None if undecodable."""
    if isinstance(raw, bytes):
        raw = raw.decode("ascii", errors="replace")
    if not isinstance(raw, str):
        return None
    try:
        decoded = json.loads(bytes.fromhex(raw.strip()))
    except ValueError:
        return None
    return decoded if isinstance(decoded, dict) else None


def _cursor_utf8(value: bytes) -> str | None:
    try:
        return value.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _cursor_uri_to_path(uri: str) -> str | None:
    """``file:///Users/x/proj`` -> ``/Users/x/proj``; None for a non-``file`` URI."""
    from urllib.parse import unquote, urlparse

    parsed = urlparse(uri)
    if parsed.scheme != "file" or not parsed.path:
        return None
    return unquote(parsed.path)


def _cursor_fetch_blobs(con: sqlite3.Connection, ids: list[str]) -> dict[str, object]:
    """Fetch child blobs in bounded batches instead of one query per message."""
    out: dict[str, object] = {}
    for start in range(0, len(ids), 500):
        chunk = ids[start : start + 500]
        if not chunk:
            continue
        marks = ",".join("?" for _ in chunk)
        for blob_id, data in con.execute(
            f"SELECT id, data FROM blobs WHERE id IN ({marks})", chunk
        ):
            out[blob_id] = data
    return out


def _cursor_read_copied(db: Path) -> tuple[dict, list[dict]] | None:
    """Decode a (temp-copied) store.db -> (header, ordered messages). Raises sqlite3.Error."""
    con = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)
    try:
        row = con.execute("SELECT value FROM meta WHERE key='0'").fetchone()
        if row is None:
            return None
        meta = _cursor_decode_meta(row[0])
        if meta is None:
            return None

        header: dict = {
            "agentId": meta.get("agentId"),
            "name": meta.get("name") if isinstance(meta.get("name"), str) else None,
            "createdAt": meta.get("createdAt") if isinstance(meta.get("createdAt"), int) else None,
            "updatedAt": None,
            "surface": None,
            "timezone": None,
            "cwd": None,
            "contextUsed": None,
            "contextWindow": None,
        }

        root_id = meta.get("latestRootBlobId")
        root = None
        if isinstance(root_id, str):
            hit = con.execute("SELECT data FROM blobs WHERE id=?", (root_id,)).fetchone()
            root = hit[0] if hit else None
        if not isinstance(root, bytes):
            return header, []  # meta-only session; caller skips it (zero messages)

        child_ids: list[str] = []
        for fnum, wire, value in _cursor_parse_protobuf(root):
            if fnum == _CURSOR_F_CHILD_ID and wire == 2 and len(value) == 32:
                child_ids.append(value.hex())
            elif fnum == _CURSOR_F_CONTEXT and wire == 2:
                for sub_f, sub_w, sub_v in _cursor_parse_protobuf(value):
                    if sub_w != 0:
                        continue
                    if sub_f == _CURSOR_F_CTX_USED:
                        header["contextUsed"] = sub_v
                    elif sub_f == _CURSOR_F_CTX_WINDOW:
                        header["contextWindow"] = sub_v
            elif fnum == _CURSOR_F_WORKSPACE_URI and wire == 2:
                path = _cursor_uri_to_path(_cursor_utf8(value) or "")
                if path:
                    header["cwd"] = path
            elif fnum == _CURSOR_F_SURFACE and wire == 2:
                header["surface"] = _cursor_utf8(value)
            elif fnum == _CURSOR_F_UPDATED_AT and wire == 0:
                header["updatedAt"] = value
            elif fnum == _CURSOR_F_TIMEZONE and wire == 2:
                header["timezone"] = _cursor_utf8(value)

        blobs = _cursor_fetch_blobs(con, child_ids)
        messages: list[dict] = []
        for cid in child_ids:
            if cid not in blobs:
                continue  # child blob missing — skip it, keep the rest of the conversation
            try:
                msg = json.loads(blobs[cid])
            except (TypeError, ValueError):
                continue
            if isinstance(msg, dict) and "role" in msg:
                messages.append(msg)
        return header, messages
    finally:
        con.close()


def _cursor_read_store_db(db_path: Path) -> tuple[dict, list[dict]] | None:
    """WAL-safe decode of one store.db: copies db(+wal/+shm) to a temp dir first.

    Never raises — returns None on any I/O or decode failure. ``header["cwd"]`` is
    overridden from the sibling ``meta.json`` (acp-sessions route) when present.
    """
    if not db_path.exists():
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="cursor_store_") as tmp:
            copy = Path(tmp) / "store.db"
            shutil.copy2(db_path, copy)
            for suffix in ("-wal", "-shm"):
                side = db_path.with_name(db_path.name + suffix)
                if side.exists():
                    shutil.copy2(side, copy.with_name(copy.name + suffix))
            result = _cursor_read_copied(copy)
    except (OSError, sqlite3.Error) as exc:
        _warn_unreadable_db("cursor_store", db_path, exc)
        return None
    if result is None:
        return None
    header, messages = result

    # Root-blob field 26 (updatedAt) goes stale mid-session — Cursor bumps it on
    # meta events, not per message (seen live: field frozen ~3h behind a WAL that
    # kept appending messages). The db/-wal mtimes track the last real write, so
    # session end = newest of the three; flows into the NDJSON header and the
    # Session.mtime recency guard.
    disk_ms = 0
    for f in (db_path, db_path.with_name(db_path.name + "-wal")):
        with contextlib.suppress(OSError):
            disk_ms = max(disk_ms, f.stat().st_mtime_ns // 1_000_000)
    header["updatedAt"] = max(header.get("updatedAt") or 0, disk_ms) or None

    # acp-sessions keeps cwd in a sibling meta.json (no trailing newline); it wins over
    # the field-9 workspace URI when present.
    meta_json = db_path.parent / "meta.json"
    if meta_json.exists():
        try:
            sidecar = json.loads(meta_json.read_bytes())
            if isinstance(sidecar, dict) and isinstance(sidecar.get("cwd"), str):
                header["cwd"] = sidecar["cwd"]
        except (OSError, ValueError):
            logger.debug("cursor_store: bad meta.json next to %s", db_path)
    return header, messages


def _find_cursor_store_dbs(home: Path) -> list[Path]:
    """All ``store.db`` files under a Cursor home's ``chats/`` + ``acp-sessions/``."""
    return sorted([*home.glob("chats/*/*/store.db"), *home.glob("acp-sessions/*/store.db")])


def _cursor_last_message_model(messages: list[dict]) -> str | None:
    """Last ``providerOptions.cursor.modelName`` in conversation order (message or part).

    Stamped on the header when the store records no model of its own; the session's
    model is the last one it used.
    """
    last: str | None = None
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        po = msg.get("providerOptions")
        if isinstance(po, dict):
            cur = po.get("cursor")
            if isinstance(cur, dict) and isinstance(cur.get("modelName"), str) and cur["modelName"]:
                last = cur["modelName"]
        content = msg.get("content")
        if isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                ppo = part.get("providerOptions")
                if isinstance(ppo, dict):
                    cur = ppo.get("cursor")
                    if (
                        isinstance(cur, dict)
                        and isinstance(cur.get("modelName"), str)
                        and cur["modelName"]
                    ):
                        last = cur["modelName"]
    return last


def find_cursor_store_candidates(
    home: HomeSpec, *, cache_root: Path | None = None
) -> Iterator[Session]:
    """Yield a Session per Cursor CLI/agent store.db, synthesizing an NDJSON transcript.

    ``home.path`` is the Cursor home (holds ``chats/`` and/or ``acp-sessions/``). Each
    session is materialized to ``<cache_root>/<home_label>/<session-uuid>.jsonl`` — a
    ``cursor_store_session`` header line, then one line per message verbatim — and that
    file becomes the Session's ``abs_path``, mirroring ``find_opencode_candidates``.
    Sessions with zero messages are skipped (nothing useful to replay).
    """
    root = (cache_root or cursor_store_cache_root()) / home.label
    for db_path in _find_cursor_store_dbs(home.path):
        result = _cursor_read_store_db(db_path)
        if result is None:
            continue
        header, messages = result
        if not messages:
            continue
        session_id = header.get("agentId") or db_path.parent.name
        if not header.get("model"):
            msg_model = _cursor_last_message_model(messages)
            if msg_model:
                header = {**header, "model": msg_model}
        # Path-traversal-safe cache naming, same guard as opencode's project_id/session id.
        rel = Path(f"{_safe_component(session_id, 'session')}.jsonl")
        abs_path = root / rel
        record = {"type": "cursor_store_session", **header}
        lines = [json.dumps(record, separators=(",", ":"))]
        lines.extend(json.dumps(m, separators=(",", ":")) for m in messages)
        data = ("\n".join(lines) + "\n").encode()
        tmp_path: Path | None = None
        try:
            abs_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            # Only write when the bytes actually differ. Other readers use
            # each file's MTIME as the session's timestamp, so an unconditional
            # rewrite would make every materialized Cursor session look newer
            # than it is and re-process the entire cache on every run.
            # Prior mtime captured before any write, for the undated case
            # below — same contract as the composer and OpenCode materializers.
            try:
                prior_mtime = abs_path.stat().st_mtime if abs_path.is_file() else None
            except OSError:
                prior_mtime = None
            if not (abs_path.is_file() and abs_path.read_bytes() == data):
                # Atomic, like its siblings: with the unchanged-content skip
                # above, a .jsonl truncated by a crash mid-write would never be
                # rewritten. Unique temp names keep concurrent writers apart.
                tmp_path = _new_tmp_file(abs_path)
                _write_bytes_private(tmp_path, data)
                os.replace(tmp_path, abs_path)
            # Stamp with the STORE's own activity time, not "now" — and do it
            # whether or not we just wrote.
            #
            # Readers take st_mtime as the session's timestamp and apply a
            # `--hours` look-back against it. A
            # file left at the filesystem clock makes a months-old Cursor session
            # look like it happened this minute: it slips through the look-back
            # and drags the high-water mark forward, which then hides everything
            # genuinely older.
            #
            # Applied OUTSIDE the fresh-write branch on purpose: a cache file
            # whose bytes are unchanged but whose mtime is wrong is corrected
            # too, since the unchanged-content guard would otherwise never
            # revisit it. `os.utime` on an already-correct file is a no-op for
            # mtime, so this stays idempotent.
            stamp_ms = header.get("updatedAt") or header.get("createdAt") or 0
            # Through the verifying helper, like the other two materializers:
            # a bare `os.utime` that silently no-ops would leave the write time
            # in place. Both fields here are raw record ints, where 0 means
            # unset, so the composer path's epoch-zero distinction does not
            # apply to this materializer.
            if not stamp_ms:
                # Undatable: keep the timestamp the file already carried rather
                # than letting a rewrite advance it to "now".
                if prior_mtime is not None and not _pin_cache_mtime(abs_path, prior_mtime * 1000):
                    logger.debug(
                        "cursor_store: could not restore the previous cache "
                        "mtime for %s; this undated session will be re-read "
                        "on the next run until it can",
                        abs_path,
                    )
            elif not _pin_cache_mtime(abs_path, stamp_ms):
                logger.debug(
                    "cursor_store: could not pin cache mtime for %s; this "
                    "session will be re-read on the next run until it can",
                    abs_path,
                )
        except OSError as exc:
            logger.debug("cursor_store materialize failed %s: %s", abs_path, exc)
            if tmp_path is not None:
                with contextlib.suppress(OSError):
                    tmp_path.unlink()
            continue
        try:
            st = abs_path.stat()
        except OSError:
            continue

        cwd = header.get("cwd")
        mtime_ms = header.get("updatedAt") or header.get("createdAt") or 0
        try:
            mtime = datetime.fromtimestamp(mtime_ms / 1000, tz=UTC)
        except (OverflowError, OSError, ValueError):
            # updatedAt comes from a hand-rolled protobuf walk of a possibly
            # hot/corrupt db — an insane value must not abort ALL discovery.
            mtime = datetime.fromtimestamp(st.st_mtime, tz=UTC)
        yield Session(
            agent=AgentKind.CURSOR,
            home_label=home.label,
            abs_path=abs_path,
            rel_path=rel,
            size_bytes=st.st_size,
            mtime=mtime,
            cwd=Path(cwd) if cwd else None,
            secret_findings=[],
        )
