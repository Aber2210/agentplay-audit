"""Regression tests for materialize WAL reads, atomic temp writes, composer IDs/streaming and warning cap."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from agentplay import materialize
from agentplay.materialize import AgentKind, HomeSpec, _common, _cursor_composer, _trae


@pytest.fixture(autouse=True)
def _fresh_warned(monkeypatch):
    monkeypatch.setattr(_common, "_warned", set())


def _opencode_tables(con: sqlite3.Connection) -> None:
    con.execute(
        "CREATE TABLE session (id TEXT PRIMARY KEY, project_id TEXT, directory TEXT, time_updated INTEGER)"
    )
    con.execute("CREATE TABLE message (id TEXT, session_id TEXT, time_created INTEGER, data TEXT)")
    con.execute(
        "CREATE TABLE part (id TEXT, message_id TEXT, time_created INTEGER, data TEXT)"
    )


def test_opencode_reads_uncheckpointed_wal_while_writer_open(tmp_path) -> None:
    home = tmp_path / "opencode"
    home.mkdir()
    db = home / "opencode.db"
    con = sqlite3.connect(str(db))
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA wal_autocheckpoint=0")
        _opencode_tables(con)
        con.commit()
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")

        main_before = (db.stat().st_size, db.stat().st_mtime_ns)
        con.execute("INSERT INTO session VALUES ('s-wal', 'p1', '/w', 1700000000000)")
        con.execute(
            "INSERT INTO message VALUES ('m1', 's-wal', 1700000000001, ?)",
            (json.dumps({"role": "user"}),),
        )
        con.execute(
            "INSERT INTO part VALUES ('pt1', 'm1', 1700000000002, ?)",
            (json.dumps({"type": "text", "text": "hello-from-wal-only"}),),
        )
        con.commit()

        # Every new row lives ONLY in -wal: main db bytes and mtime are unchanged.
        assert (db.stat().st_size, db.stat().st_mtime_ns) == main_before
        wal = home / "opencode.db-wal"
        assert wal.is_file() and wal.stat().st_size > 0

        spec = HomeSpec(AgentKind.OPENCODE, home)
        sessions = list(materialize.find_opencode_candidates(spec, cache_root=tmp_path / "c"))
        assert [s.rel_path.name for s in sessions] == ["s-wal.jsonl"]
        body = sessions[0].abs_path.read_text(encoding="utf-8")
        assert "hello-from-wal-only" in body and "s-wal" in body
    finally:
        con.close()


def _trae_blob(content: str, updated_ms: int) -> str:
    return json.dumps({
        "list": [{
            "sessionId": "trae-s1",
            "createdAt": 1_700_000_000_000,
            "updatedAt": updated_ms,
            "messages": [{"role": "user", "content": content, "timestamp": 1_700_000_050_000}],
        }]
    })


def test_trae_stamp_invalidates_on_wal_only_update(tmp_path, monkeypatch) -> None:
    home = tmp_path / "trae"
    ws = home / "User" / "workspaceStorage" / "ws1"
    ws.mkdir(parents=True)
    db = ws / "state.vscdb"

    init = sqlite3.connect(str(db))
    try:
        init.execute("PRAGMA journal_mode=WAL")
        init.execute("CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value TEXT)")
        init.execute(
            "INSERT INTO ItemTable VALUES (?, ?)",
            ("memento/icube-ai-agent-storage", _trae_blob("v1-initial", 1_700_000_100_000)),
        )
        init.commit()
        init.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        init.close()

    w = sqlite3.connect(str(db))
    try:
        w.execute("PRAGMA journal_mode=WAL")
        w.execute("PRAGMA wal_autocheckpoint=0")
        spec = materialize.HomeSpec(kind=materialize.AgentKind.TRAE, path=home)
        cache = tmp_path / "cache"

        first = list(materialize.find_trae_candidates(spec, cache_root=cache))
        assert len(first) == 1
        assert "v1-initial" in first[0].abs_path.read_text(encoding="utf-8")
        main_before = (db.stat().st_size, db.stat().st_mtime_ns)
        cached_mtime_ns = first[0].abs_path.stat().st_mtime_ns

        w.execute(
            "UPDATE ItemTable SET value = ? WHERE key = ?",
            (_trae_blob("v2-wal-update-longer", 1_700_000_200_000), "memento/icube-ai-agent-storage"),
        )
        w.commit()
        assert (db.stat().st_size, db.stat().st_mtime_ns) == main_before

        # Pin WAL mtime strictly newer than the cache file so freshness compares cleanly.
        wal_path = ws / "state.vscdb-wal"
        wal_st = wal_path.stat()
        assert wal_st.st_size > 0
        os.utime(wal_path, ns=(wal_st.st_atime_ns, cached_mtime_ns + 10_000_000))

        second = list(materialize.find_trae_candidates(spec, cache_root=cache))
        assert len(second) == 1
        text2 = second[0].abs_path.read_text(encoding="utf-8")
        assert "v2-wal-update-longer" in text2 and "v1-initial" not in text2

        # Unchanged afterwards: warm stamp is valid again (no re-decode, no leftover tmp).
        def _no_decode(_path):
            raise AssertionError("unchanged WAL/db should hit warm stamp")

        monkeypatch.setattr(_trae, "_trae_read_blob", _no_decode)
        third = list(materialize.find_trae_candidates(spec, cache_root=cache))
        assert len(third) == 1 and third[0].abs_path == second[0].abs_path
        assert list(second[0].abs_path.parent.glob("*.tmp")) == []
    finally:
        w.close()


def test_common_atomic_writers_use_unique_temp_and_survive_failure(tmp_path, monkeypatch) -> None:
    target = tmp_path / "cache" / "s.jsonl"
    _common._write_private(target, b"baseline")
    assert target.read_bytes() == b"baseline"

    # Simulate a torn write that truncates/writes partial bytes then raises OSError:
    # it lands in a private temp file and the previous target survives intact.
    real_write = _common._write_bytes_private

    def torn(path, data):
        real_write(path, data[:4])
        raise OSError("disk full")

    monkeypatch.setattr(_common, "_write_bytes_private", torn)
    _common._write_private(target, b"new-content")
    stamp = tmp_path / "cache" / ".stamp"
    monkeypatch.setattr(_common, "_write_bytes_private", real_write)
    _common._write_stamp(stamp, "stamp-v1", ["a.jsonl"])
    monkeypatch.setattr(_common, "_write_bytes_private", torn)
    _common._write_stamp(stamp, "stamp-v2", ["b.jsonl"])
    monkeypatch.setattr(_common, "_write_bytes_private", real_write)

    assert target.read_bytes() == b"baseline"
    assert _common._read_stamp(stamp, "stamp-v1") == {"a.jsonl"}
    assert _common._read_stamp(stamp, "stamp-v2") is None
    assert sorted(p.name for p in target.parent.iterdir()) == [".stamp", "s.jsonl"]


def test_concurrent_writers_to_same_target_never_corrupt_or_leave_tmp(tmp_path) -> None:
    target = tmp_path / "c" / "shared.jsonl"
    payloads = [f'{{"writer": {i}, "pad": "{("x" * 400)}"}}\n'.encode() * 50 for i in range(24)]
    valid = set(payloads)

    def worker(idx: int) -> None:
        for k in range(3):
            _common._write_private(target, payloads[(idx + k) % len(payloads)])

    with ThreadPoolExecutor(max_workers=12) as pool:
        list(pool.map(worker, range(24)))

    assert target.read_bytes() in valid
    assert list(target.parent.iterdir()) == [target]


def _direct_tool_call_id(bubble: dict) -> str:
    msgs = _cursor_composer._cursor_bubble_to_messages(bubble)
    part = next(p for m in msgs if m["role"] == "assistant" for p in m["content"] if p["type"] == "tool-call")
    return part["toolCallId"]


def test_cursor_bubble_tool_call_ids_never_collide_on_call_x(tmp_path) -> None:
    b1 = {"type": 2, "text": "a", "toolFormerData": {"name": "run", "params": {"x": 1}, "result": "r1"}}
    b2 = {"type": 2, "text": "b", "toolFormerData": {"name": "run", "params": {"x": 2}, "result": "r2"}}
    id1 = _direct_tool_call_id(b1)
    id2 = _direct_tool_call_id(b2)
    assert id1 != id2 and id1 != "call-x" and id2 != "call-x"
    assert _direct_tool_call_id(b1) == id1

    # SQL key tail fallback via composer reader when bubble JSON has no bubbleId.
    db = tmp_path / "state.vscdb"
    con = sqlite3.connect(str(db))
    try:
        con.execute("CREATE TABLE cursorDiskKV (key TEXT PRIMARY KEY, value BLOB)")
        con.execute("INSERT INTO cursorDiskKV VALUES ('composerData:c1', ?)", (json.dumps({"createdAt": 1}).encode(),))
        # Identical toolFormerData in two distinct SQL keys (no bubbleId, no toolCallId):
        # without SQL key tail both get the content-digest seed (identical!), so give
        # them identical bodies and verify tail seeds differ per key.
        con.execute("INSERT INTO cursorDiskKV VALUES ('bubbleId:c1:tail-A', ?)", (json.dumps(b1).encode(),))
        con.execute("INSERT INTO cursorDiskKV VALUES ('bubbleId:c1:tail-B', ?)", (json.dumps(b1).encode(),))
        con.commit()
    finally:
        con.close()

    out = list(materialize.find_cursor_composer_candidates(state_db=db, cache_root=tmp_path / "cc"))
    assert len(out) == 1
    lines = [json.loads(ln) for ln in out[0].abs_path.read_text(encoding="utf-8").splitlines()]
    call_ids = [
        part["toolCallId"]
        for msg in lines
        if msg.get("role") == "assistant"
        for part in (msg["content"] if isinstance(msg.get("content"), list) else [])
        if part.get("type") == "tool-call"
    ]
    # Two identical id-less bubbles in distinct SQL keys still get distinct toolCallIds
    # (bubbleId in each is absent -> key_tail `tail-A` / `tail-B`).
    assert sorted(call_ids) == ["call-tail-A", "call-tail-B"]


def test_composer_streaming_closes_connections_on_partial_consume_and_fallback(tmp_path, monkeypatch) -> None:
    db = tmp_path / "state.vscdb"
    con = sqlite3.connect(str(db))
    try:
        con.execute("CREATE TABLE cursorDiskKV (key TEXT PRIMARY KEY, value BLOB)")
        for cid in ("c1", "c2", "c3"):
            con.execute(
                "INSERT INTO cursorDiskKV VALUES (?, ?)",
                (f"composerData:{cid}", json.dumps({"createdAt": 1, "name": cid}).encode()),
            )
            con.execute(
                "INSERT INTO cursorDiskKV VALUES (?, ?)",
                (
                    f"bubbleId:{cid}:b1",
                    json.dumps({"type": 1, "bubbleId": "b1", "text": f"hi {cid}"}).encode(),
                ),
            )
        con.commit()
    finally:
        con.close()

    state = {"open": 0, "opened": 0}
    real_connect = sqlite3.connect

    class Tracked:
        def __init__(self, real, fail_begin=False):
            self._real = real
            self._fail_begin = fail_begin
            self._closed = False

        def execute(self, sql, *args, **kw):
            if self._fail_begin and isinstance(sql, str) and sql.startswith("BEGIN"):
                raise sqlite3.OperationalError("cannot begin on live")
            return self._real.execute(sql, *args, **kw)

        def __getattr__(self, name):
            return getattr(self._real, name)

        def close(self):
            if not self._closed:
                self._closed = True
                state["open"] -= 1
            return self._real.close()

    def tracking_connect(*args, **kw):
        real = real_connect(*args, **kw)
        state["open"] += 1
        state["opened"] += 1
        # First call fails on BEGIN DEFERRED (after successful connect) -> tests partial close.
        return Tracked(real, fail_begin=(state["opened"] == 1))

    monkeypatch.setattr(sqlite3, "connect", tracking_connect)
    gen = _cursor_composer._cursor_read_composers(db)
    assert iter(gen) is gen
    first = next(gen)
    assert first[0]["agentId"] == "c1"
    assert state["open"] > 0  # lazy stream still holds snapshot open while iterating
    gen.close()
    assert state["open"] == 0  # partial consume + close releases connection

    # Full run through the fallback route also closes every opened connection.
    all_items = list(_cursor_composer._cursor_read_composers(db))
    assert [h["agentId"] for h, _m in all_items] == ["c1", "c2", "c3"]
    assert state["open"] == 0


def test_warn_once_is_capped_and_thread_safe(monkeypatch, caplog) -> None:
    monkeypatch.setattr(_common, "_WARNED_CAP", 32)
    caplog.set_level(logging.WARNING, logger="agentplay.materialize")
    for i in range(200):
        _common._warn_once(f"key-{i}", "warn %s", i)
    assert len(_common._warned) <= 32

    _common._reset_warnings_for_tests()
    caplog.clear()
    barrier = threading.Barrier(16)

    def shout() -> None:
        barrier.wait(timeout=5)
        _common._warn_once("same-key", "shared warning")

    threads = [threading.Thread(target=shout) for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
    assert [r.getMessage() for r in caplog.records if "shared warning" in r.getMessage()] == ["shared warning"]


def test_new_tmp_file_close_failure_unlinks_and_reraises(tmp_path, monkeypatch) -> None:
    real_mkstemp = _common.tempfile.mkstemp
    real_close = _common.os.close

    def flaky_close(fd: int) -> None:
        real_close(fd)
        raise OSError(5, "simulated close failure")

    monkeypatch.setattr(_common.os, "close", flaky_close)
    with pytest.raises(OSError, match="simulated close failure"):
        _common._new_tmp_file(tmp_path / "target.json")
    assert list(tmp_path.glob("target.json*")) == []
    monkeypatch.setattr(_common.os, "close", real_close)

    ok_tmp = _common._new_tmp_file(tmp_path / "target.json")
    assert ok_tmp.is_file()
    ok_tmp.unlink()
    assert real_mkstemp is not None
