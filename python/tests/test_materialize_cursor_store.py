"""Cursor CLI/agent ``store.db`` materializer: decoding, cache reuse and failure paths."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import stat
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentplay import materialize
from agentplay.materialize import AgentKind, HomeSpec, _common, _cursor_store


@pytest.fixture(autouse=True)
def _fresh_warnings(monkeypatch):
    monkeypatch.setattr(_common, "_warned", set())


# ------------------------------------------------------------------ helpers


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _f_varint(field: int, value: int) -> bytes:
    return _varint(field << 3) + _varint(value)


def _f_bytes(field: int, payload: bytes) -> bytes:
    return _varint((field << 3) | 2) + _varint(len(payload)) + payload


def _root_blob(
    children: list[bytes],
    *,
    context: tuple[int, int] | None = None,
    workspace_uri: str | None = None,
    surface: str | None = None,
    updated_at: int | None = None,
    timezone: str | None = None,
) -> bytes:
    parts: list[bytes] = [_f_bytes(1, cid) for cid in children]
    if context is not None:
        used, window = context
        parts.append(_f_bytes(5, _f_varint(1, used) + _f_varint(2, window)))
    if workspace_uri is not None:
        parts.append(_f_bytes(9, workspace_uri.encode()))
    if surface is not None:
        parts.append(_f_bytes(22, surface.encode()))
    if updated_at is not None:
        parts.append(_f_varint(26, updated_at))
    if timezone is not None:
        parts.append(_f_bytes(27, timezone.encode()))
    return b"".join(parts)


def _make_store_db(
    path: Path,
    *,
    meta: dict | None = None,
    raw_meta: str | bytes | None = None,
    children: list[dict | bytes] = (),
    root: bytes | None = None,
    root_fields: dict | None = None,
    insert_meta: bool = True,
    extra_blobs: dict[str, bytes] | None = None,
) -> tuple[Path, list[dict]]:
    """Create a ``meta`` + ``blobs`` store.db; returns (path, decoded message dicts)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value)")
    con.execute("CREATE TABLE blobs (id TEXT PRIMARY KEY, data BLOB)")

    messages: list[dict] = []
    child_digests: list[bytes] = []
    for child in children:
        if isinstance(child, bytes):
            raw = child
        else:
            raw = json.dumps(child).encode()
            messages.append(child)
        digest = hashlib.sha256(raw).digest()
        child_digests.append(digest)
        con.execute("INSERT INTO blobs VALUES (?, ?)", (digest.hex(), raw))

    root_bytes = root if root is not None else _root_blob(child_digests, **(root_fields or {}))
    root_id = hashlib.sha256(root_bytes).hexdigest()
    con.execute("INSERT INTO blobs VALUES (?, ?)", (root_id, root_bytes))
    for blob_id, data in (extra_blobs or {}).items():
        con.execute("INSERT OR REPLACE INTO blobs VALUES (?, ?)", (blob_id, data))

    if insert_meta:
        if raw_meta is not None:
            value: str | bytes = raw_meta
        else:
            doc = dict(meta or {})
            doc.setdefault("latestRootBlobId", root_id)
            value = json.dumps(doc).encode().hex()
        con.execute("INSERT INTO meta VALUES ('0', ?)", (value,))
    con.commit()
    con.close()
    return path, messages


def _read_lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


# ------------------------------------------------------- low-level helpers


def test_read_varint_and_parse_protobuf_wire_types():
    assert _cursor_store._cursor_read_varint(_varint(300), 0) == (300, 2)
    payload = (
        _f_varint(1, 150)
        + _varint((2 << 3) | 1)
        + b"\x01\x02\x03\x04\x05\x06\x07\x08"
        + _f_bytes(3, b"abc")
        + _varint((4 << 3) | 5)
        + b"\x01\x02\x03\x04"
    )
    assert _cursor_store._cursor_parse_protobuf(payload) == [
        (1, 0, 150),
        (2, 1, b"\x01\x02\x03\x04\x05\x06\x07\x08"),
        (3, 2, b"abc"),
        (4, 5, b"\x01\x02\x03\x04"),
    ]


def test_parse_protobuf_stops_cleanly_on_malformed_input():
    # Unknown wire type (group start): stop, keep what parsed before it.
    assert _cursor_store._cursor_parse_protobuf(_f_varint(1, 7) + _varint((3 << 3) | 3)) == [
        (1, 0, 7)
    ]
    # Truncated varint at end of buffer.
    assert _cursor_store._cursor_parse_protobuf(b"\x80") == []
    # Length-delimited field whose length runs past the buffer.
    truncated = _varint((1 << 3) | 2) + _varint(10) + b"ab"
    assert _cursor_store._cursor_parse_protobuf(truncated) == []


def test_decode_meta_accepts_hex_text_or_bytes():
    doc = {"agentId": "a1", "name": "n"}
    hexed = json.dumps(doc).encode().hex()
    assert _cursor_store._cursor_decode_meta(hexed) == doc
    assert _cursor_store._cursor_decode_meta(f"  {hexed}  ".encode()) == doc
    assert _cursor_store._cursor_decode_meta("not-hex") is None
    assert _cursor_store._cursor_decode_meta(json.dumps([1, 2]).encode().hex()) is None
    assert _cursor_store._cursor_decode_meta(123) is None


def test_utf8_and_uri_to_path():
    assert _cursor_store._cursor_utf8(b"ok") == "ok"
    assert _cursor_store._cursor_utf8(b"\xff") is None
    assert _cursor_store._cursor_uri_to_path("file:///Users/a%20b/proj") == "/Users/a b/proj"
    assert _cursor_store._cursor_uri_to_path("https://example.com/x") is None
    assert _cursor_store._cursor_uri_to_path("file:") is None


def test_last_message_model_prefers_the_last_message_or_part():
    messages = [
        "not-a-dict",
        {"providerOptions": {"cursor": {"modelName": "m1"}}},
        {"providerOptions": {"cursor": {"modelName": ""}}, "content": "plain text"},
        {"providerOptions": {"cursor": "bad"}},
        {
            "content": [
                None,
                {"providerOptions": {"cursor": {"modelName": "m2"}}},
                {"providerOptions": {"cursor": "bad"}},
            ]
        },
        {"content": "not-a-list"},
    ]
    assert _cursor_store._cursor_last_message_model(messages) == "m2"
    assert _cursor_store._cursor_last_message_model([]) is None
    assert _cursor_store._cursor_last_message_model([{"providerOptions": None}]) is None


# ------------------------------------------------------------ end to end


def test_store_db_materializes_header_messages_and_model(tmp_path):
    msg_user = {
        "role": "user",
        "content": "fix it",
        "providerOptions": {"cursor": {"modelName": "model-early"}},
    }
    msg_asst = {
        "role": "assistant",
        "content": [
            {"type": "text", "text": "done", "providerOptions": {"cursor": {"modelName": "model-last"}}}
        ],
    }
    db = tmp_path / "cursor_home" / "chats" / "ws-hash" / "agent-dir" / "store.db"
    db, sent = _make_store_db(
        db,
        meta={"agentId": "agent-1", "name": "Fix bug", "createdAt": 1_700_000_000_000},
        children=[msg_user, msg_asst],
        root_fields={
            "context": (1200, 200000),
            "workspace_uri": "file:///w/repo",
            "surface": "cli",
            "updated_at": 1_700_000_100_000,
            "timezone": "UTC",
        },
    )
    home = tmp_path / "cursor_home"
    spec = HomeSpec(AgentKind.CURSOR, home)
    cache = tmp_path / "cache"

    sessions = list(materialize.find_cursor_store_candidates(spec, cache_root=cache))

    assert len(sessions) == 1
    session = sessions[0]
    assert session.agent is AgentKind.CURSOR
    assert session.home_label == spec.label
    assert session.rel_path == Path("agent-1.jsonl")
    assert session.abs_path == cache / spec.label / "agent-1.jsonl"
    assert session.cwd == Path("/w/repo")
    assert session.size_bytes == session.abs_path.stat().st_size

    lines = _read_lines(session.abs_path)
    header = lines[0]
    assert header["type"] == "cursor_store_session"
    assert header["agentId"] == "agent-1"
    assert header["name"] == "Fix bug"
    assert header["createdAt"] == 1_700_000_000_000
    assert header["contextUsed"] == 1200
    assert header["contextWindow"] == 200000
    assert header["cwd"] == "/w/repo"
    assert header["surface"] == "cli"
    assert header["timezone"] == "UTC"
    assert header["model"] == "model-last"
    disk_ms = db.stat().st_mtime_ns // 1_000_000
    assert header["updatedAt"] == max(1_700_000_100_000, disk_ms)
    assert lines[1:] == sent
    assert session.mtime == datetime.fromtimestamp(header["updatedAt"] / 1000, tz=UTC)
    # The cache file's mtime is pinned to the session's own timestamp.
    assert abs(session.abs_path.stat().st_mtime - header["updatedAt"] / 1000) <= 1
    if os.name != "nt":
        assert stat.S_IMODE(session.abs_path.stat().st_mode) == 0o600


def test_store_db_session_id_falls_back_to_the_directory_name(tmp_path):
    db = tmp_path / "cursor_home" / "acp-sessions" / "sess-9" / "store.db"
    _make_store_db(
        db,
        meta={"createdAt": 1_700_000_000_000},
        children=[{"role": "user", "content": "hi"}],
        root_fields={"updated_at": 1_700_000_050_000},
    )
    spec = HomeSpec(AgentKind.CURSOR, tmp_path / "cursor_home")

    sessions = list(materialize.find_cursor_store_candidates(spec, cache_root=tmp_path / "c"))

    assert len(sessions) == 1
    assert sessions[0].rel_path == Path("sess-9.jsonl")
    header = _read_lines(sessions[0].abs_path)[0]
    assert header["agentId"] is None


def test_acp_meta_json_cwd_wins_and_bad_meta_json_is_ignored(tmp_path):
    db = tmp_path / "cursor_home" / "acp-sessions" / "sess-1" / "store.db"
    _make_store_db(
        db,
        meta={"agentId": "a1", "createdAt": 1_700_000_000_000},
        children=[{"role": "user", "content": "hi"}],
        root_fields={"workspace_uri": "file:///from/uri", "updated_at": 1_700_000_050_000},
    )
    (db.parent / "meta.json").write_text(json.dumps({"cwd": "/from/meta-json"}), encoding="utf-8")
    spec = HomeSpec(AgentKind.CURSOR, tmp_path / "cursor_home")

    sessions = list(materialize.find_cursor_store_candidates(spec, cache_root=tmp_path / "c"))
    assert [s.cwd for s in sessions] == [Path("/from/meta-json")]

    # Malformed JSON, non-dict payloads and non-string cwd fall back to the URI.
    for bad in ("{not-json", "[]", json.dumps({"cwd": 5})):
        (db.parent / "meta.json").write_text(bad, encoding="utf-8")
        sessions = list(materialize.find_cursor_store_candidates(spec, cache_root=tmp_path / "c2"))
        assert [s.cwd for s in sessions] == [Path("/from/uri")]


def test_unsafe_agent_id_cannot_escape_the_cache_root(tmp_path):
    db = tmp_path / "cursor_home" / "chats" / "ws" / "agent-1" / "store.db"
    _make_store_db(
        db,
        meta={"agentId": "../../evil/../x", "createdAt": 1_700_000_000_000},
        children=[{"role": "user", "content": "hi"}],
        root_fields={"updated_at": 1_700_000_050_000},
    )
    spec = HomeSpec(AgentKind.CURSOR, tmp_path / "cursor_home")
    cache = tmp_path / "cache"

    (session,) = materialize.find_cursor_store_candidates(spec, cache_root=cache)

    assert len(session.rel_path.parts) == 1
    assert session.abs_path.parent == cache / spec.label
    assert session.abs_path.is_relative_to(cache / spec.label)


def test_store_db_with_no_messages_or_bad_meta_is_skipped(tmp_path):
    base = tmp_path / "cursor_home" / "chats" / "ws"
    spec = HomeSpec(AgentKind.CURSOR, tmp_path / "cursor_home")
    cache = tmp_path / "c"

    # Meta-only session: latestRootBlobId points at a missing blob.
    db1 = base / "a" / "store.db"
    _make_store_db(db1, meta={"agentId": "a1", "createdAt": 1_700_000_000_000}, children=[], insert_meta=False)
    con = sqlite3.connect(str(db1))
    con.execute(
        "INSERT INTO meta VALUES ('0', ?)",
        (json.dumps({"agentId": "a1", "latestRootBlobId": "missing"}).encode().hex(),),
    )
    con.commit()
    con.close()

    # Root exists but has no child ids.
    db2 = base / "b" / "store.db"
    _make_store_db(
        db2,
        meta={"agentId": "a2", "createdAt": 1_700_000_000_000},
        children=[],
        root_fields={"surface": "cli"},
    )

    assert list(materialize.find_cursor_store_candidates(spec, cache_root=cache)) == []


@pytest.mark.parametrize(
    "raw_meta",
    [
        "zz-not-hex",  # undecodable hex
        json.dumps([1, 2]).encode().hex(),  # JSON array, not an object
        None,  # no meta row at all
    ],
)
def test_unusable_meta_skips_the_database(tmp_path, raw_meta):
    db = tmp_path / "cursor_home" / "chats" / "ws" / "s" / "store.db"
    db, _ = _make_store_db(
        db,
        raw_meta=raw_meta,
        children=[{"role": "user", "content": "hi"}],
        insert_meta=raw_meta is not None,
    )
    assert _cursor_store._cursor_read_store_db(db) is None


def test_corrupt_child_blobs_are_skipped_without_losing_the_rest(tmp_path):
    good = {"role": "user", "content": "good"}
    good_raw = json.dumps(good).encode()
    digest = hashlib.sha256(good_raw).digest()
    bad_json = b"{not json"
    bad_json_digest = hashlib.sha256(bad_json).digest()
    no_role_digest = hashlib.sha256(b'{"content":"x"}').digest()
    missing_digest = hashlib.sha256(b"missing").digest()
    root = _root_blob([missing_digest, bad_json_digest, no_role_digest, digest])
    db = tmp_path / "cursor_home" / "chats" / "ws" / "s" / "store.db"
    _make_store_db(
        db,
        meta={"agentId": "a1", "createdAt": 1_700_000_000_000},
        root=root,
        extra_blobs={
            bad_json_digest.hex(): bad_json,
            no_role_digest.hex(): b'{"content":"x"}',
            digest.hex(): good_raw,
        },
    )

    result = _cursor_store._cursor_read_store_db(db)
    assert result is not None
    header, messages = result
    assert header["agentId"] == "a1"
    assert messages == [good]


def test_corrupt_root_protobuf_keeps_the_children_parsed_before_it(tmp_path):
    good = {"role": "assistant", "content": []}
    good_raw = json.dumps(good).encode()
    digest = hashlib.sha256(good_raw).digest()
    root = _f_bytes(1, digest) + _varint((3 << 3) | 3)  # valid child then group wire type
    db = tmp_path / "cursor_home" / "chats" / "ws" / "s" / "store.db"
    _make_store_db(
        db,
        meta={"agentId": "a1", "createdAt": 1_700_000_000_000},
        root=root,
        extra_blobs={digest.hex(): good_raw},
    )

    header, messages = _cursor_store._cursor_read_store_db(db)
    assert header["agentId"] == "a1"
    assert messages == [good]


def test_missing_database_and_os_errors_are_handled(tmp_path, monkeypatch, caplog):
    spec = HomeSpec(AgentKind.CURSOR, tmp_path / "cursor_home")
    assert _cursor_store._cursor_read_store_db(tmp_path / "nope.db") is None

    db = tmp_path / "cursor_home" / "chats" / "ws" / "s" / "store.db"
    _make_store_db(
        db,
        meta={"agentId": "a1", "createdAt": 1_700_000_000_000},
        children=[{"role": "user", "content": "hi"}],
        root_fields={"updated_at": 1_700_000_050_000},
    )

    def boom(src, dst):
        raise OSError("copy failed")

    monkeypatch.setattr("agentplay.materialize._cursor_store.shutil.copy2", boom)
    caplog.set_level(logging.DEBUG, logger="agentplay.materialize")
    assert list(materialize.find_cursor_store_candidates(spec, cache_root=tmp_path / "c")) == []
    assert any("cursor_store" in r.getMessage() for r in caplog.records)


def test_unchanged_cache_is_not_rewritten_and_new_bytes_are_written(tmp_path, monkeypatch):
    db = tmp_path / "cursor_home" / "chats" / "ws" / "s" / "store.db"
    _make_store_db(
        db,
        meta={"agentId": "a1", "name": "First", "createdAt": 1_700_000_000_000},
        children=[{"role": "user", "content": "hi"}],
        root_fields={"updated_at": 1_700_000_050_000},
    )
    spec = HomeSpec(AgentKind.CURSOR, tmp_path / "cursor_home")
    cache = tmp_path / "c"
    writes: list[Path] = []
    real_write = _cursor_store._write_bytes_private

    def counting(path, data):
        writes.append(path)
        real_write(path, data)

    monkeypatch.setattr(_cursor_store, "_write_bytes_private", counting)

    first = list(materialize.find_cursor_store_candidates(spec, cache_root=cache))
    assert len(first) == 1
    assert len(writes) == 1
    cached = first[0].abs_path

    second = list(materialize.find_cursor_store_candidates(spec, cache_root=cache))
    assert [s.abs_path for s in second] == [cached]
    assert len(writes) == 1, "identical cache bytes must not be rewritten"

    # Change the session name inside the db: bytes differ, so the cache rewrites.
    con = sqlite3.connect(str(db))
    row = con.execute("SELECT value FROM meta WHERE key='0'").fetchone()[0]
    meta = json.loads(bytes.fromhex(row))
    meta["name"] = "Second"
    con.execute("UPDATE meta SET value=? WHERE key='0'", (json.dumps(meta).encode().hex(),))
    con.commit()
    con.close()

    third = list(materialize.find_cursor_store_candidates(spec, cache_root=cache))
    assert len(third) == 1
    assert len(writes) == 2
    assert _read_lines(third[0].abs_path)[0]["name"] == "Second"


def test_mtime_pin_failure_still_yields_the_session(tmp_path, monkeypatch, caplog):
    db = tmp_path / "cursor_home" / "chats" / "ws" / "s" / "store.db"
    _make_store_db(
        db,
        meta={"agentId": "a1", "createdAt": 1_700_000_000_000},
        children=[{"role": "user", "content": "hi"}],
        root_fields={"updated_at": 1_700_000_050_000},
    )
    spec = HomeSpec(AgentKind.CURSOR, tmp_path / "cursor_home")
    monkeypatch.setattr("agentplay.materialize._cursor_store._pin_cache_mtime", lambda _p, _ms: False)
    caplog.set_level(logging.DEBUG, logger="agentplay.materialize")

    sessions = list(materialize.find_cursor_store_candidates(spec, cache_root=tmp_path / "c"))

    assert len(sessions) == 1
    assert any("could not pin cache mtime" in r.getMessage() for r in caplog.records)


def test_out_of_range_timestamp_falls_back_to_the_cache_file_mtime(tmp_path):
    db = tmp_path / "cursor_home" / "chats" / "ws" / "s" / "store.db"
    _make_store_db(
        db,
        meta={"agentId": "a1", "createdAt": 1_700_000_000_000},
        children=[{"role": "user", "content": "hi"}],
        root_fields={"updated_at": 10**18},
    )
    spec = HomeSpec(AgentKind.CURSOR, tmp_path / "cursor_home")

    (session,) = materialize.find_cursor_store_candidates(spec, cache_root=tmp_path / "c")

    cache_ms = session.abs_path.stat().st_mtime_ns // 1_000_000
    assert abs(session.mtime.timestamp() * 1000 - cache_ms) <= 1000
    assert session.mtime.year >= 2020


def test_undated_store_header_preserves_the_cache_mtime_on_rewrite(tmp_path, monkeypatch):
    """A header with no timestamps keeps the cache file's previous mtime across rewrites."""
    from agentplay.materialize import _cursor_store as cursor_store_mod

    db = tmp_path / "cursor_home" / "chats" / "ws" / "s" / "store.db"
    db.parent.mkdir(parents=True)
    db.write_bytes(b"placeholder")
    spec = HomeSpec(AgentKind.CURSOR, tmp_path / "cursor_home")
    cache = tmp_path / "c"
    state = {"name": "First"}

    def fake_read(_path):
        return (
            {"agentId": "a1", "name": state["name"], "createdAt": None, "updatedAt": None},
            [{"role": "user", "content": "hi"}],
        )

    monkeypatch.setattr(cursor_store_mod, "_cursor_read_store_db", fake_read)

    first = list(materialize.find_cursor_store_candidates(spec, cache_root=cache))
    assert len(first) == 1
    old_mtime = first[0].abs_path.stat().st_mtime

    state["name"] = "Second"
    second = list(materialize.find_cursor_store_candidates(spec, cache_root=cache))
    assert len(second) == 1
    assert _read_lines(second[0].abs_path)[0]["name"] == "Second"
    new_mtime = second[0].abs_path.stat().st_mtime
    assert abs(new_mtime - old_mtime) <= 1.0


def test_undated_store_header_with_failed_restore_still_yields(tmp_path, monkeypatch, caplog):
    from agentplay.materialize import _cursor_store as cursor_store_mod

    db = tmp_path / "cursor_home" / "chats" / "ws" / "s" / "store.db"
    db.parent.mkdir(parents=True)
    db.write_bytes(b"placeholder")
    spec = HomeSpec(AgentKind.CURSOR, tmp_path / "cursor_home")
    cache = tmp_path / "c"
    state = {"name": "First"}

    def fake_read(_path):
        return (
            {"agentId": "a1", "name": state["name"], "createdAt": None, "updatedAt": None},
            [{"role": "user", "content": "hi"}],
        )

    monkeypatch.setattr(cursor_store_mod, "_cursor_read_store_db", fake_read)
    monkeypatch.setattr("agentplay.materialize._cursor_store._pin_cache_mtime", lambda _p, _ms: False)
    caplog.set_level(logging.DEBUG, logger="agentplay.materialize")

    assert len(list(materialize.find_cursor_store_candidates(spec, cache_root=cache))) == 1
    state["name"] = "Second"
    assert len(list(materialize.find_cursor_store_candidates(spec, cache_root=cache))) == 1
    assert any("could not restore the previous cache mtime" in r.getMessage() for r in caplog.records)


def test_corrupt_sqlite_database_is_reported_once(tmp_path, caplog):
    home = tmp_path / "cursor_home"
    db = home / "acp-sessions" / "s1" / "store.db"
    db.parent.mkdir(parents=True)
    db.write_bytes(b"not a sqlite database" * 20)
    spec = HomeSpec(AgentKind.CURSOR, home)
    caplog.set_level(logging.DEBUG, logger="agentplay.materialize")

    for _ in range(2):
        assert list(materialize.find_cursor_store_candidates(spec, cache_root=tmp_path / "c")) == []

    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert "cursor_store" in warnings[0] and "store.db" in warnings[0]
