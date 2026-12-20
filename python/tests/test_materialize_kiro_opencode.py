"""Kiro and OpenCode materializers: synthesis, cache freshness and failure paths."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentplay import materialize
from agentplay.materialize import AgentKind, HomeSpec, _opencode


@pytest.fixture(autouse=True)
def _fresh_warnings(monkeypatch):
    monkeypatch.setattr(materialize, "_warned", set())


# ------------------------------------------------------------------ Kiro


def _write_kiro_session(
    home: Path,
    *,
    ws_hash: str = "ws-hash",
    sid: str = "sess-1",
    meta: object | str | None = None,
    raw_messages: bytes | None = None,
    events: list[dict] | None = None,
    subs: dict[str, object] | None = None,
) -> Path:
    session_dir = home / "sessions" / ws_hash / sid
    session_dir.mkdir(parents=True, exist_ok=True)
    if meta is not ...:
        if meta is None:
            meta = {"id": sid, "workspacePaths": [str(home / "repo")]}
        text = meta if isinstance(meta, str) else json.dumps(meta)
        (session_dir / "session.json").write_text(text, encoding="utf-8")
    if raw_messages is not None:
        (session_dir / "messages.jsonl").write_bytes(raw_messages)
    elif events is not None:
        (session_dir / "messages.jsonl").write_text(
            "\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8"
        )
    if subs:
        sub_dir = session_dir / "sub-executions"
        sub_dir.mkdir()
        for name, payload in subs.items():
            if isinstance(payload, str):
                (sub_dir / name).write_text(payload, encoding="utf-8")
            else:
                (sub_dir / name).write_text(
                    "\n".join(json.dumps(x) for x in payload) + "\n", encoding="utf-8"
                )
    return session_dir


def _turn_end(at: str) -> dict:
    return {"type": "user", "timestamp": at, "payload": {"type": "turn_end"}}


def test_kiro_synthesizes_sorted_transcript_and_merges_sub_executions(tmp_path):
    home = tmp_path / "kiro-home"
    repo = tmp_path / "repo"
    raw = "\n".join(
        [
            json.dumps({"timestamp": "2026-09-01T10:00:03Z", "payload": {"type": "assistant"}}),
            "",
            "not json",
            json.dumps([1, 2, 3]),
            json.dumps({"timestamp": "2026-09-01T10:00:01Z", "payload": {"type": "user"}}),
            json.dumps({"timestamp": "2026-09-01T10:00:02Z", "payload": {"type": "tool"}}),
            json.dumps(_turn_end("2026-09-01T10:00:04Z")),
            "",
        ]
    ).encode()
    _write_kiro_session(
        home,
        meta={
            "id": "sess-1",
            "type": "should-be-overwritten",
            "workspacePaths": [str(repo), str(tmp_path / "other")],
        },
        raw_messages=raw,
        subs={
            "a.jsonl": [
                {"timestamp": "2026-09-01T10:00:05Z", "payload": {"type": "sub"}},
            ],
            "ignored.txt": [{"timestamp": "2026-09-01T10:00:00Z"}],
        },
    )
    spec = HomeSpec(AgentKind.KIRO, home)
    cache = tmp_path / "cache"
    (session,) = list(materialize.find_kiro_candidates(spec, cache_root=cache))

    assert session.agent is AgentKind.KIRO
    assert session.home_label == spec.label
    assert session.rel_path == Path("ws-hash/sess-1.jsonl")
    assert session.abs_path == cache / "ws-hash" / "sess-1.jsonl"
    lines = [json.loads(line) for line in session.abs_path.read_text(encoding="utf-8").splitlines()]
    header, *events = lines
    assert header["type"] == "kiro_session"
    assert header["id"] == "sess-1"
    assert header["workspacePaths"][0] == str(repo)
    assert [e["payload"]["type"] for e in events] == ["user", "tool", "assistant", "turn_end", "sub"]
    assert session.size_bytes == session.abs_path.stat().st_size
    messages = home / "sessions" / "ws-hash" / "sess-1" / "messages.jsonl"
    assert session.mtime == datetime.fromtimestamp(messages.stat().st_mtime, tz=UTC)
    assert session.cwd == repo


def test_kiro_cache_is_reused_until_a_sub_execution_changes(tmp_path, monkeypatch):
    home = tmp_path / "kiro-home"
    session_dir = _write_kiro_session(
        home,
        events=[{"timestamp": "2026-09-01T10:00:00Z", "payload": {"type": "user"}}, _turn_end("2026-09-01T10:00:01Z")],
        subs={"a.jsonl": [{"timestamp": "2026-09-01T10:00:02Z", "payload": {"type": "sub-1"}}]},
    )
    spec = HomeSpec(AgentKind.KIRO, home)
    cache = tmp_path / "cache"
    (first,) = list(materialize.find_kiro_candidates(spec, cache_root=cache))
    cached = first.abs_path

    def boom(*_args, **_kwargs):
        raise AssertionError("fresh cache must not re-synthesize")

    original = materialize._kiro_synthesize
    monkeypatch.setattr(materialize, "_kiro_synthesize", boom)
    (again,) = list(materialize.find_kiro_candidates(spec, cache_root=cache))
    assert again.abs_path == cached

    # A newer sub-execution file invalidates the cache even when messages.jsonl
    # itself is untouched, and the new event is merged in.
    sub_file = session_dir / "sub-executions" / "a.jsonl"
    sub_file.write_text(
        sub_file.read_text(encoding="utf-8")
        + json.dumps({"timestamp": "2026-09-01T10:00:03Z", "payload": {"type": "sub-2"}})
        + "\n",
        encoding="utf-8",
    )
    future = max(time.time(), cached.stat().st_mtime) + 5
    os.utime(sub_file, (future, future))
    monkeypatch.setattr(materialize, "_kiro_synthesize", original)
    (rebuilt,) = list(materialize.find_kiro_candidates(spec, cache_root=cache))
    payloads = [line["payload"]["type"] for line in map(json.loads, rebuilt.abs_path.read_text(encoding="utf-8").splitlines()[1:])]
    assert payloads == ["user", "turn_end", "sub-1", "sub-2"]


def test_kiro_helpers_edge_cases(tmp_path):
    repo = tmp_path / "repo"
    assert materialize._kiro_cwd({"workspacePaths": [str(repo)]}) == repo
    assert materialize._kiro_cwd({"workspacePaths": []}) is None
    assert materialize._kiro_cwd({"workspacePaths": "not a list"}) is None
    assert materialize._kiro_cwd({"workspacePaths": [None]}) is None
    assert materialize._kiro_cwd({"workspacePaths": ["   "]}) is None
    assert materialize._kiro_cwd({}) is None

    session_dir = tmp_path / "session"
    session_dir.mkdir()
    assert materialize._kiro_source_mtime(100.0, session_dir) == 100.0
    sub_dir = session_dir / "sub-executions"
    sub_dir.mkdir()
    (sub_dir / "ignore.txt").write_text("x", encoding="utf-8")
    assert materialize._kiro_source_mtime(100.0, session_dir) == 100.0
    sub = sub_dir / "newer.jsonl"
    sub.write_text("{}\n", encoding="utf-8")
    os.utime(sub, (250.0, 250.0))
    assert materialize._kiro_source_mtime(100.0, session_dir) == 250.0

    missing = tmp_path / "missing.jsonl"
    assert materialize._kiro_read_events(missing) == []
    broken = tmp_path / "broken.jsonl"
    broken.write_bytes(b"\xff\xfe\n" + json.dumps({"ok": True}).encode() + b"\n")
    assert materialize._kiro_read_events(broken) == [{"ok": True}]


def test_kiro_skips_unusable_sessions_and_unsafe_ids(tmp_path, caplog):
    home = tmp_path / "kiro-home"
    # No sessions dir at all: quiet empty result with a debug note.
    caplog.set_level(logging.DEBUG, logger="agentplay.materialize")
    assert list(materialize.find_kiro_candidates(HomeSpec(AgentKind.KIRO, home), cache_root=tmp_path / "c")) == []
    assert "no sessions dir" in caplog.text

    # Missing messages.jsonl.
    _write_kiro_session(home, ws_hash="ws", sid="missing-messages", meta={"id": "missing-messages"})
    # Missing session.json.
    _write_kiro_session(home, ws_hash="ws", sid="missing-meta", meta=..., events=[_turn_end("t")])
    # Malformed session.json and a non-object one.
    _write_kiro_session(home, ws_hash="ws", sid="bad-json", meta="{", events=[_turn_end("t")])
    _write_kiro_session(home, ws_hash="ws", sid="list-meta", meta="[]", events=[_turn_end("t")])
    # No turn_end event: nothing worth replaying, no cache written.
    _write_kiro_session(home, ws_hash="ws", sid="no-turns", events=[{"payload": {"type": "user"}}])
    # Turn_end that is not a dict payload is ignored too.
    _write_kiro_session(home, ws_hash="ws", sid="odd-turns", events=[{"payload": "turn_end"}])
    # Valid session whose metadata id tries to escape the cache root; the
    # directory name still identifies it when id is missing.
    _write_kiro_session(
        home,
        ws_hash="ws",
        sid="valid",
        meta={"id": "../escape", "workspacePaths": []},
        events=[_turn_end("2026-09-01T10:00:00Z")],
    )
    _write_kiro_session(
        home,
        ws_hash="ws",
        sid="dir-named",
        meta={"workspacePaths": []},
        events=[_turn_end("2026-09-01T10:00:00Z")],
    )

    spec = HomeSpec(AgentKind.KIRO, home)
    cache = tmp_path / "cache"
    sessions = list(materialize.find_kiro_candidates(spec, cache_root=cache))
    rels = sorted(s.rel_path.as_posix() for s in sessions)
    assert rels == ["ws/_escape.jsonl", "ws/dir-named.jsonl"]
    for s in sessions:
        assert s.abs_path.is_relative_to(cache)
        assert s.cwd is None
    assert not (cache / "ws" / "no-turns.jsonl").exists()


def test_kiro_write_failure_skips_only_that_session(tmp_path, monkeypatch, caplog):
    home = tmp_path / "kiro-home"
    _write_kiro_session(home, sid="s1", events=[_turn_end("2026-09-01T10:00:00Z")])
    caplog.set_level(logging.DEBUG, logger="agentplay.materialize")

    def fail(_path, _data):
        raise OSError("disk full")

    monkeypatch.setattr(materialize, "_write_bytes_private", fail)
    sessions = list(materialize.find_kiro_candidates(HomeSpec(AgentKind.KIRO, home), cache_root=tmp_path / "cache"))
    assert sessions == []
    assert "kiro materialize failed" in caplog.text


# ------------------------------------------------------------------ OpenCode


def _make_opencode_db(
    path: Path,
    sessions: list[tuple],
    messages: list[tuple] = (),
    parts: list[tuple] = (),
    *,
    tables: bool = True,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    try:
        con.execute(
            "CREATE TABLE session (id TEXT PRIMARY KEY, project_id TEXT, directory TEXT, time_updated INTEGER)"
        )
        con.executemany("INSERT INTO session VALUES (?,?,?,?)", sessions)
        if tables:
            con.execute("CREATE TABLE message (id TEXT, session_id TEXT, time_created INTEGER, data TEXT)")
            con.execute("CREATE TABLE part (id TEXT, message_id TEXT, time_created INTEGER, data TEXT)")
            con.executemany("INSERT INTO message VALUES (?,?,?,?)", messages)
            con.executemany("INSERT INTO part VALUES (?,?,?,?)", parts)
        con.commit()
    finally:
        con.close()


def test_opencode_json_and_db_selection(tmp_path):
    assert materialize._opencode_json('{"a": 1}') == {"a": 1}
    assert materialize._opencode_json("[1, 2]") == {"value": [1, 2]}
    assert materialize._opencode_json("null") == {"value": None}
    assert materialize._opencode_json(None) == {}
    assert materialize._opencode_json("{") == {}

    empty = tmp_path / "empty"
    empty.mkdir()
    assert materialize._opencode_db(empty) is None

    named = tmp_path / "named"
    named.mkdir()
    alpha = named / "opencode-alpha.db"
    beta = named / "opencode-beta.db"
    alpha.write_bytes(b"")
    beta.write_bytes(b"")
    assert materialize._opencode_db(named) == alpha
    plain = named / "opencode.db"
    plain.write_bytes(b"")
    assert materialize._opencode_db(named) == plain


def test_opencode_synthesizes_sessions_and_sanitizes_paths(tmp_path):
    home = tmp_path / "opencode-home"
    updated = 1_700_000_000_000
    _make_opencode_db(
        home / "opencode.db",
        sessions=[
            ("s1", "proj", "/work/proj", updated),
            ("s2", "../proj2", None, updated + 1000),
            ("empty", "proj", "/work/proj", updated),
        ],
        messages=[
            ("m2", "s1", 2, json.dumps({"role": "assistant", "content": "done"})),
            ("m1", "s1", 1, json.dumps({"role": "user", "content": "hi"})),
            ("m3", "s2", 1, "null"),
        ],
        parts=[
            ("p2", "m1", 2, "not json"),
            ("p1", "m1", 1, json.dumps({"type": "text", "text": "Hello"})),
            ("p3", "m2", 1, json.dumps({"type": "tool", "name": "read"})),
        ],
    )
    spec = HomeSpec(AgentKind.OPENCODE, home)
    cache = tmp_path / "cache"
    sessions = {s.rel_path.as_posix(): s for s in materialize.find_opencode_candidates(spec, cache_root=cache)}
    assert sorted(sessions) == ["_proj2/s2.jsonl", "proj/s1.jsonl"]

    s1 = sessions["proj/s1.jsonl"]
    assert s1.agent is AgentKind.OPENCODE
    assert s1.home_label == spec.label
    assert s1.abs_path == cache / spec.label / s1.rel_path
    assert s1.cwd == Path("/work/proj")
    assert s1.mtime == datetime.fromtimestamp(updated / 1000, tz=UTC)
    assert s1.size_bytes == s1.abs_path.stat().st_size
    rows = [json.loads(line) for line in s1.abs_path.read_text(encoding="utf-8").splitlines()]
    assert [r["id"] for r in rows] == ["m1", "m2"]
    assert rows[0]["sessionID"] == "s1"
    assert rows[0]["message"] == {"role": "user", "content": "hi"}
    assert rows[0]["parts"] == [{"type": "text", "text": "Hello"}, {}]
    assert rows[1]["parts"] == [{"type": "tool", "name": "read"}]

    s2 = sessions["_proj2/s2.jsonl"]
    assert s2.cwd is None
    s2_rows = [json.loads(line) for line in s2.abs_path.read_text(encoding="utf-8").splitlines()]
    assert s2_rows == [{"id": "m3", "sessionID": "s2", "message": {"value": None}, "parts": []}]

    digest = (s1.abs_path.with_name(s1.abs_path.name + ".digest")).read_text(encoding="ascii").split()
    data = s1.abs_path.read_bytes()
    assert digest == [hashlib.blake2b(data, digest_size=16).hexdigest(), str(s1.abs_path.stat().st_mtime_ns), str(len(data))]


def test_opencode_verifies_cache_with_digest_and_rewrites_changed_bytes(tmp_path, monkeypatch):
    home = tmp_path / "opencode-home"
    updated = 1_700_000_000_000
    _make_opencode_db(
        home / "opencode.db",
        sessions=[("s1", "proj", "/work", updated)],
        messages=[("m1", "s1", 1, json.dumps({"role": "user", "content": "one"}))],
    )
    spec = HomeSpec(AgentKind.OPENCODE, home)
    cache = tmp_path / "cache"
    (first,) = list(materialize.find_opencode_candidates(spec, cache_root=cache))
    cached = first.abs_path
    assert abs(cached.stat().st_mtime - updated / 1000) <= 1

    # Unchanged bytes with a matching digest: no write at all on the second run.
    original_write = materialize._write_bytes_private

    def explode(*_args, **_kwargs):
        raise AssertionError("verified cache must not be rewritten")

    monkeypatch.setattr(materialize, "_write_bytes_private", explode)
    (again,) = list(materialize.find_opencode_candidates(spec, cache_root=cache))
    assert again.abs_path == cached
    monkeypatch.setattr(materialize, "_write_bytes_private", original_write)

    # A corrupted cache file (same size, new mtime) fails verification and is restored.
    cached.write_bytes(b"x" * cached.stat().st_size)
    (restored,) = list(materialize.find_opencode_candidates(spec, cache_root=cache))
    assert b'"one"' in restored.abs_path.read_bytes()

    # Missing/garbled digest falls back to the byte comparison, then rewrites the sidecar.
    digest_path = cached.with_name(cached.name + ".digest")
    digest_path.write_bytes(b"\xff\xfe")
    (reconciled,) = list(materialize.find_opencode_candidates(spec, cache_root=cache))
    assert reconciled.abs_path == cached
    assert len(digest_path.read_text(encoding="ascii").split()) == 3

    # A real content change rewrites the transcript and its digest.
    con = sqlite3.connect(home / "opencode.db")
    con.execute("UPDATE message SET data = ? WHERE id = 'm1'", (json.dumps({"role": "user", "content": "two"}),))
    con.commit()
    con.close()
    (updated_session,) = list(materialize.find_opencode_candidates(spec, cache_root=cache))
    assert b'"two"' in updated_session.abs_path.read_bytes()
    assert updated_session.size_bytes == updated_session.abs_path.stat().st_size


def test_opencode_restores_previous_mtime_for_undated_sessions(tmp_path, monkeypatch, caplog):
    home = tmp_path / "opencode-home"
    _make_opencode_db(
        home / "opencode.db",
        sessions=[("s1", "proj", "/work", 0)],
        messages=[("m1", "s1", 1, json.dumps({"role": "user", "content": "one"}))],
    )
    spec = HomeSpec(AgentKind.OPENCODE, home)
    cache = tmp_path / "cache"
    (first,) = list(materialize.find_opencode_candidates(spec, cache_root=cache))
    prior = first.abs_path.stat().st_mtime

    con = sqlite3.connect(home / "opencode.db")
    con.execute("UPDATE message SET data = ? WHERE id = 'm1'", (json.dumps({"role": "user", "content": "two"}),))
    con.commit()
    con.close()
    (second,) = list(materialize.find_opencode_candidates(spec, cache_root=cache))
    assert b'"two"' in second.abs_path.read_bytes()
    assert abs(second.abs_path.stat().st_mtime - prior) <= 0.1

    # Pinning failure keeps the session but reports a debug note instead of hiding it.
    monkeypatch.setattr(_opencode, "_pin_cache_mtime", lambda _p, _ms: False)
    with caplog.at_level(logging.DEBUG, logger="agentplay.materialize"):
        (downgraded,) = list(materialize.find_opencode_candidates(spec, cache_root=cache))
    assert downgraded.abs_path == second.abs_path
    assert "could not restore the previous cache mtime" in caplog.text


def test_opencode_reports_pin_failure_for_dated_sessions(tmp_path, caplog):
    home = tmp_path / "opencode-home"
    # A year far beyond the pin ceiling: the real pin helper refuses it, logs a
    # debug note and the session falls back to the cache file's timestamp.
    huge = 10**16
    _make_opencode_db(
        home / "opencode.db",
        sessions=[("s1", "proj", "/work", huge)],
        messages=[("m1", "s1", 1, json.dumps({"role": "user"}))],
    )
    with caplog.at_level(logging.DEBUG, logger="agentplay.materialize"):
        (session,) = list(
            materialize.find_opencode_candidates(HomeSpec(AgentKind.OPENCODE, home), cache_root=tmp_path / "c")
        )
    assert session.rel_path.name == "s1.jsonl"
    assert session.mtime > datetime(2024, 1, 1, tzinfo=UTC)
    assert "could not pin cache mtime" in caplog.text


def test_opencode_skips_empty_missing_db_and_per_session_errors(tmp_path, caplog):
    caplog.set_level(logging.DEBUG, logger="agentplay.materialize")
    no_db = tmp_path / "no-db"
    no_db.mkdir()
    assert list(materialize.find_opencode_candidates(HomeSpec(AgentKind.OPENCODE, no_db), cache_root=tmp_path / "c")) == []
    assert "no opencode db" in caplog.text

    # A database whose session rows exist but whose message/part tables do not
    # must not abort the whole scan.
    broken = tmp_path / "broken-db"
    _make_opencode_db(broken / "opencode.db", sessions=[("s1", "proj", "/work", 1_700_000_000_000)], tables=False)
    assert list(materialize.find_opencode_candidates(HomeSpec(AgentKind.OPENCODE, broken), cache_root=tmp_path / "c2")) == []
    assert "opencode synthesize failed" in caplog.text

    # A session with no messages synthesizes to b'' and is skipped.
    empty = tmp_path / "empty-db"
    _make_opencode_db(empty / "opencode.db", sessions=[("s1", "proj", "/work", 1_700_000_000_000)])
    assert list(materialize.find_opencode_candidates(HomeSpec(AgentKind.OPENCODE, empty), cache_root=tmp_path / "c3")) == []

    # A corrupt time_updated falls back to the cache file's mtime.
    weird = tmp_path / "weird-time"
    _make_opencode_db(
        weird / "opencode.db",
        sessions=[("s1", "proj", "/work", "not-a-number")],
        messages=[("m1", "s1", 1, json.dumps({"role": "user"}))],
    )
    (session,) = list(materialize.find_opencode_candidates(HomeSpec(AgentKind.OPENCODE, weird), cache_root=tmp_path / "c4"))
    assert session.mtime > datetime(2024, 1, 1, tzinfo=UTC)


def test_opencode_write_failure_skips_the_session(tmp_path, monkeypatch, caplog):
    home = tmp_path / "opencode-home"
    _make_opencode_db(
        home / "opencode.db",
        sessions=[("s1", "proj", "/work", 1_700_000_000_000)],
        messages=[("m1", "s1", 1, json.dumps({"role": "user"}))],
    )
    caplog.set_level(logging.DEBUG, logger="agentplay.materialize")

    def fail(_path, _data):
        raise OSError("read-only cache")

    monkeypatch.setattr(materialize, "_write_bytes_private", fail)
    sessions = list(materialize.find_opencode_candidates(HomeSpec(AgentKind.OPENCODE, home), cache_root=tmp_path / "c"))
    assert sessions == []
    assert "opencode materialize failed" in caplog.text
    assert not list((tmp_path / "c").rglob("*.jsonl"))
