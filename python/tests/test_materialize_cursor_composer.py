"""Cursor IDE ``state.vscdb`` composer materializer: decoding, cache reuse, failure paths."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentplay import materialize
from agentplay.materialize import _common, _cursor_composer


@pytest.fixture(autouse=True)
def _fresh_warnings(monkeypatch):
    monkeypatch.setattr(_common, "_warned", set())


# ------------------------------------------------------------------ helpers


def _make_state_db(path: Path, rows: list[tuple[str, object]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE cursorDiskKV (key TEXT PRIMARY KEY, value BLOB)")
    for key, value in rows:
        if isinstance(value, (bytes, str)):
            stored = value
        else:
            stored = json.dumps(value)
        con.execute("INSERT OR REPLACE INTO cursorDiskKV VALUES (?, ?)", (key, stored))
    con.commit()
    con.close()
    return path


def _read_lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _composer_db(tmp_path: Path, rows: list[tuple[str, object]], name: str = "state.vscdb") -> Path:
    return _make_state_db(tmp_path / name, rows)


def _composer_row(
    composer_id: str,
    *,
    bubbles: list[dict] | None = None,
    extra_bubbles: list[tuple[str, object]] | None = None,
    **composer_fields,
) -> list[tuple[str, object]]:
    rows: list[tuple[str, object]] = [(f"composerData:{composer_id}", composer_fields)]
    for i, bubble in enumerate(bubbles if bubbles is not None else []):
        bkey = bubble.get("bubbleId") or f"b{i}"
        rows.append((f"bubbleId:{composer_id}:{bkey}", bubble))
    rows.extend(extra_bubbles or [])
    return rows


# -------------------------------------------------------------- end to end


def test_composer_materializes_header_messages_and_context_paths(tmp_path):
    composer_fields = {
        "name": "Refactor",
        "createdAt": 1_700_000_000_000,
        "modelConfig": {"modelName": "claude-4"},
        "contextTokensUsed": 1200,
        "contextTokenLimit": 200000,
        "workspaceIdentifier": {"uri": {"fsPath": "/w/repo"}},
        "trackedGitRepos": [{"repoPath": "/w/repo"}, {"repoPath": ""}, "bad"],
        "gitWorktree": {"worktreePath": "/w/repo-wt", "mainWorktreePath": "/w/repo"},
        "newlyCreatedFiles": [{"uri": {"fsPath": "/w/repo/new.py"}}],
        "context": {"selections": [{"uri": "file:///w/repo/sel.py"}]},
        "originalFileStates": {"file:///w/repo/edited.py": {}},
    }
    bubbles = [
        # Stored out of chronological order on purpose.
        {
            "type": 2,
            "bubbleId": "b2",
            "text": "working",
            "createdAt": "2023-11-14T22:14:20.500Z",
            "toolFormerData": {
                "name": "read_file",
                "params": {"path": "a.py"},
                "result": "file body",
                "status": "completed",
                "toolCallId": "call-1",
            },
        },
        {
            "type": 1,
            "bubbleId": "b1",
            "text": "hello",
            "createdAt": "2023-11-14T22:13:20.000Z",
        },
    ]
    db = _composer_db(
        tmp_path,
        _composer_row("composer-1", bubbles=bubbles, **composer_fields),
    )
    cache = tmp_path / "cache"

    sessions = list(materialize.find_cursor_composer_candidates(state_db=db, cache_root=cache))

    assert len(sessions) == 1
    session = sessions[0]
    assert session.rel_path == Path("composer-1.jsonl")
    assert session.abs_path == cache / "cursor-ide" / "composer-1.jsonl"
    assert session.cwd == Path("/w/repo")
    assert session.size_bytes == session.abs_path.stat().st_size

    lines = _read_lines(session.abs_path)
    header = lines[0]
    assert header == {
        "type": "cursor_store_session",
        "agentId": "composer-1",
        "name": "Refactor",
        "createdAt": 1_700_000_000_000,
        "updatedAt": 1_700_000_060_500,
        "surface": "ide",
        "timezone": None,
        "cwd": "/w/repo",
        "contextFiles": [
            "/w/repo",
            "/w/repo-wt",
            "/w/repo/new.py",
            "/w/repo/sel.py",
            "/w/repo/edited.py",
        ],
        "contextUsed": 1200,
        "contextWindow": 200000,
        "model": "claude-4",
    }
    assert lines[1:] == [
        {
            "role": "user",
            "content": "hello",
            "id": "b1",
            "createdAt": "2023-11-14T22:13:20.000Z",
        },
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "working"},
                {
                    "type": "tool-call",
                    "toolCallId": "call-1",
                    "toolName": "read_file",
                    "args": {"path": "a.py"},
                },
            ],
            "id": "b2",
            "createdAt": "2023-11-14T22:14:20.500Z",
        },
        {
            "role": "tool",
            "content": [
                {
                    "type": "tool-result",
                    "toolCallId": "call-1",
                    "result": "file body",
                    "isError": False,
                }
            ],
            "createdAt": "2023-11-14T22:14:20.500Z",
        },
    ]
    assert session.mtime == datetime.fromtimestamp(1_700_000_060_500 / 1000, tz=UTC)
    assert abs(session.abs_path.stat().st_mtime - 1_700_000_060_500 / 1000) <= 1


def test_composer_model_falls_back_to_the_last_bubble_model(tmp_path):
    rows = _composer_row(
        "c-model",
        bubbles=[
            {
                "type": 1,
                "bubbleId": "b1",
                "text": "hi",
                "createdAt": "2023-11-14T22:13:20Z",
                "modelInfo": {"modelName": "gpt-early"},
            },
            {
                "type": 2,
                "bubbleId": "b2",
                "text": "done",
                "createdAt": "2023-11-14T22:14:20Z",
                "modelInfo": {"modelName": "gpt-last"},
            },
        ],
        createdAt=1_700_000_000_000,
    )
    db = _composer_db(tmp_path, rows)

    (session,) = materialize.find_cursor_composer_candidates(state_db=db, cache_root=tmp_path / "c")

    header = _read_lines(session.abs_path)[0]
    assert header["model"] == "gpt-last"
    by_role = {m["role"]: m for m in _read_lines(session.abs_path)[1:]}
    assert by_role["user"]["providerOptions"] == {"cursor": {"modelName": "gpt-early"}}
    assert by_role["assistant"]["providerOptions"] == {"cursor": {"modelName": "gpt-last"}}


def test_composer_reads_bytes_values_and_skips_malformed_rows(tmp_path):
    good_bubble = {"type": 1, "bubbleId": "ok", "text": "from bytes"}
    rows = [
        ("composerData:", {"name": "empty id"}),
        ("composerData:empty-state-draft", {"name": "draft"}),
        ("composerData:badjson", "{not json"),
        ("composerData:notdict", "[1, 2]"),
        ("composerData:badutf8", b"\xff\xfe"),
        ("composerData:nobubbles", {"name": "no bubbles"}),
        (
            "composerData:badbubbles",
            {"name": "bad bubbles", "createdAt": 1_700_000_000_000},
        ),
        ("bubbleId:badbubbles:a", b"\xff"),
        ("bubbleId:badbubbles:b", "{oops"),
        ("bubbleId:badbubbles:c", "[1]"),
        ("bubbleId:badbubbles:d", {"type": 2, "bubbleId": "d"}),
        ("otherData:ignored", {"whatever": True}),
        # A valid composer whose values arrive as bytes rather than text.
        ("composerData:good", json.dumps({"name": "Good", "createdAt": 1_700_000_000_000}).encode()),
        (
            "bubbleId:good:ok",
            json.dumps({**good_bubble, "createdAt": "2023-11-14T22:13:20Z"}).encode(),
        ),
        # A bubble under a different composer must not leak into "good".
        ("bubbleId:other:leak", {"type": 1, "bubbleId": "leak", "text": "nope"}),
    ]
    db = _composer_db(tmp_path, rows)

    sessions = list(materialize.find_cursor_composer_candidates(state_db=db, cache_root=tmp_path / "c"))

    assert [s.rel_path.name for s in sessions] == ["good.jsonl"]
    lines = _read_lines(sessions[0].abs_path)
    assert lines[0]["name"] == "Good"
    assert [m["content"] for m in lines[1:]] == ["from bytes"]


def test_composer_unchanged_cache_is_not_rewritten(tmp_path, monkeypatch):
    rows = _composer_row(
        "warm",
        bubbles=[
            {
                "type": 1,
                "bubbleId": "b1",
                "text": "hi",
                "createdAt": "2023-11-14T22:13:20Z",
            }
        ],
        createdAt=1_700_000_000_000,
        name="First",
    )
    db = _composer_db(tmp_path, rows)
    cache = tmp_path / "c"
    writes: list[Path] = []
    real_write = _cursor_composer._write_bytes_private

    def counting(path, data):
        writes.append(path)
        real_write(path, data)

    monkeypatch.setattr(_cursor_composer, "_write_bytes_private", counting)

    first = list(materialize.find_cursor_composer_candidates(state_db=db, cache_root=cache))
    assert len(first) == 1
    assert len(writes) == 1
    cached = first[0].abs_path
    old_mtime = cached.stat().st_mtime

    second = list(materialize.find_cursor_composer_candidates(state_db=db, cache_root=cache))
    assert [s.abs_path for s in second] == [cached]
    assert len(writes) == 1
    assert cached.stat().st_mtime == old_mtime

    # Change the composer record: bytes differ, so it rewrites and repins mtime.
    con = sqlite3.connect(str(db))
    con.execute(
        "UPDATE cursorDiskKV SET value=? WHERE key='composerData:warm'",
        (json.dumps({"name": "Second", "createdAt": 1_700_000_000_000}),),
    )
    con.commit()
    con.close()

    third = list(materialize.find_cursor_composer_candidates(state_db=db, cache_root=cache))
    assert len(third) == 1
    assert len(writes) == 2
    assert _read_lines(third[0].abs_path)[0]["name"] == "Second"


# ----------------------------------------------------- missing / broken dbs


def test_missing_empty_and_tableless_databases_yield_nothing(tmp_path, caplog):
    caplog.set_level(logging.DEBUG, logger="agentplay.materialize")
    assert list(_cursor_composer._cursor_read_composers(tmp_path / "missing.vscdb")) == []
    assert list(
        materialize.find_cursor_composer_candidates(
            state_db=tmp_path / "missing.vscdb", cache_root=tmp_path / "c"
        )
    ) == []

    empty = _composer_db(tmp_path, [])
    assert list(materialize.find_cursor_composer_candidates(state_db=empty, cache_root=tmp_path / "c")) == []

    no_table = tmp_path / "no_table.vscdb"
    con = sqlite3.connect(str(no_table))
    con.execute("CREATE TABLE something_else (k TEXT)")
    con.commit()
    con.close()
    assert list(
        materialize.find_cursor_composer_candidates(state_db=no_table, cache_root=tmp_path / "c")
    ) == []
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_corrupt_composer_database_is_skipped_without_raising(tmp_path, caplog):
    bad = tmp_path / "bad.vscdb"
    bad.write_bytes(b"not a sqlite database" * 20)
    caplog.set_level(logging.DEBUG, logger="agentplay.materialize")

    assert list(materialize.find_cursor_composer_candidates(state_db=bad, cache_root=tmp_path / "c")) == []
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_unreadable_composer_database_warns_once(tmp_path, monkeypatch, caplog):
    db = _composer_db(
        tmp_path,
        _composer_row(
            "c1",
            bubbles=[{"type": 1, "bubbleId": "b1", "text": "hi", "createdAt": "2023-11-14T22:13:20Z"}],
        ),
    )
    caplog.set_level(logging.DEBUG, logger="agentplay.materialize")

    def always_fail(*_args, **_kwargs):
        raise sqlite3.OperationalError("cannot open")

    monkeypatch.setattr(sqlite3, "connect", always_fail)
    for _ in range(2):
        assert list(_cursor_composer._cursor_read_composers(db)) == []

    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert "cursor_composer" in warnings[0]


def test_composer_falls_back_to_copying_when_readonly_open_fails(tmp_path, monkeypatch):
    db = _composer_db(
        tmp_path,
        _composer_row(
            "copy-route",
            bubbles=[{"type": 1, "bubbleId": "b1", "text": "hi", "createdAt": "2023-11-14T22:13:20Z"}],
            createdAt=1_700_000_000_000,
        ),
    )
    real_connect = sqlite3.connect
    calls: list[str] = []

    def flaky_connect(*args, **kwargs):
        calls.append("connect")
        if len(calls) == 1:
            raise sqlite3.OperationalError("readonly URI unsupported")
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", flaky_connect)

    sessions = list(materialize.find_cursor_composer_candidates(state_db=db, cache_root=tmp_path / "c"))

    assert len(calls) == 2
    assert len(sessions) == 1
    assert _read_lines(sessions[0].abs_path)[0]["agentId"] == "copy-route"


# ------------------------------------------------------------ timestamps


def test_undated_composer_keeps_prior_cache_mtime_across_rewrites(tmp_path, caplog):
    rows = _composer_row(
        "undated",
        bubbles=[{"type": 1, "bubbleId": "b1", "text": "hi"}],
        name="First",
    )
    db = _composer_db(tmp_path, rows)
    cache = tmp_path / "c"
    caplog.set_level(logging.DEBUG, logger="agentplay.materialize")

    first = list(materialize.find_cursor_composer_candidates(state_db=db, cache_root=cache))
    assert len(first) == 1
    cached = first[0].abs_path
    old_mtime = cached.stat().st_mtime
    assert first[0].mtime == datetime.fromtimestamp(cached.stat().st_mtime, tz=UTC)
    assert any("carries no datable message or record timestamp" in r.getMessage() for r in caplog.records)

    con = sqlite3.connect(str(db))
    con.execute(
        "UPDATE cursorDiskKV SET value=? WHERE key='composerData:undated'",
        (json.dumps({"name": "Second"}),),
    )
    con.commit()
    con.close()

    second = list(materialize.find_cursor_composer_candidates(state_db=db, cache_root=cache))
    assert len(second) == 1
    assert _read_lines(cached)[0]["name"] == "Second"
    assert abs(cached.stat().st_mtime - old_mtime) <= 1.0
    assert second[0].mtime == datetime.fromtimestamp(cached.stat().st_mtime, tz=UTC)


def test_epoch_zero_bubble_stays_a_real_timestamp(tmp_path, caplog):
    rows = _composer_row(
        "epoch",
        bubbles=[{"type": 1, "bubbleId": "b1", "text": "hi", "createdAt": "1970-01-01T00:00:00Z"}],
        createdAt=1_700_000_000_000,
    )
    db = _composer_db(tmp_path, rows)
    caplog.set_level(logging.DEBUG, logger="agentplay.materialize")

    (session,) = materialize.find_cursor_composer_candidates(state_db=db, cache_root=tmp_path / "c2")

    header = _read_lines(session.abs_path)[0]
    assert header["updatedAt"] == 0
    assert session.mtime == datetime.fromtimestamp(0, tz=UTC)
    assert not any("carries no datable" in r.getMessage() for r in caplog.records)


def test_failed_mtime_pin_logs_and_still_yields(tmp_path, monkeypatch, caplog):
    db = _composer_db(
        tmp_path,
        _composer_row(
            "pinned",
            bubbles=[{"type": 1, "bubbleId": "b1", "text": "hi", "createdAt": "2023-11-14T22:13:20Z"}],
            createdAt=1_700_000_000_000,
        ),
    )
    caplog.set_level(logging.DEBUG, logger="agentplay.materialize")
    monkeypatch.setattr("agentplay.materialize._cursor_composer._pin_cache_mtime", lambda _p, _ms: False)

    sessions = list(materialize.find_cursor_composer_candidates(state_db=db, cache_root=tmp_path / "c"))

    assert len(sessions) == 1
    assert any("could not pin cache mtime" in r.getMessage() for r in caplog.records)


def test_failed_undated_restore_logs_and_still_yields(tmp_path, monkeypatch, caplog):
    rows = _composer_row(
        "undated-fail",
        bubbles=[{"type": 1, "bubbleId": "b1", "text": "hi"}],
        name="First",
    )
    db = _composer_db(tmp_path, rows)
    cache = tmp_path / "c"
    caplog.set_level(logging.DEBUG, logger="agentplay.materialize")
    monkeypatch.setattr("agentplay.materialize._cursor_composer._pin_cache_mtime", lambda _p, _ms: False)

    assert len(list(materialize.find_cursor_composer_candidates(state_db=db, cache_root=cache))) == 1
    con = sqlite3.connect(str(db))
    con.execute(
        "UPDATE cursorDiskKV SET value=? WHERE key='composerData:undated-fail'",
        (json.dumps({"name": "Second"}),),
    )
    con.commit()
    con.close()
    assert len(list(materialize.find_cursor_composer_candidates(state_db=db, cache_root=cache))) == 1
    assert any("could not restore the previous cache mtime" in r.getMessage() for r in caplog.records)


# ------------------------------------------------------ pure helper units


def test_last_activity_ms_prefers_newest_bubble_then_record_fields():
    bubbles = [
        {"createdAt": "2023-11-14T22:13:20Z"},
        {"createdAt": "2023-11-14T22:14:20.500+00:00"},
        {"createdAt": "2023-11-14T22:15:00"},  # naive means UTC here
        {"createdAt": "not-a-date"},
        {"createdAt": 123},
        {"createdAt": ""},
        {},
    ]
    assert _cursor_composer._cursor_composer_last_activity_ms({}, bubbles) == 1_700_000_100_000

    assert (
        _cursor_composer._cursor_composer_last_activity_ms(
            {
                "lastUpdatedAt": 111,
                "conversationCheckpointLastUpdatedAt": 222,
                "createdAt": 333,
            },
            [],
        )
        == 111
    )
    assert (
        _cursor_composer._cursor_composer_last_activity_ms(
            {"conversationCheckpointLastUpdatedAt": 222, "createdAt": 333}, []
        )
        == 222
    )
    assert _cursor_composer._cursor_composer_last_activity_ms({"createdAt": 333}, []) == 333
    assert (
        _cursor_composer._cursor_composer_last_activity_ms(
            {"lastUpdatedAt": 0, "conversationCheckpointLastUpdatedAt": -5, "createdAt": "333"}, []
        )
        is None
    )
    assert _cursor_composer._cursor_composer_last_activity_ms({}, []) is None
    # A genuine epoch-zero bubble wins over any record timestamp.
    assert (
        _cursor_composer._cursor_composer_last_activity_ms(
            {"createdAt": 123}, [{"createdAt": "1970-01-01T00:00:00Z"}]
        )
        == 0
    )


def test_bubble_to_messages_user_variants():
    assert _cursor_composer._cursor_bubble_to_messages({"type": 1, "text": "hi"}) == [
        {"role": "user", "content": "hi"}
    ]
    assert _cursor_composer._cursor_bubble_to_messages(
        {
            "type": 1,
            "text": "hi",
            "bubbleId": "b1",
            "createdAt": "2023-01-01T00:00:00Z",
            "modelInfo": {"modelName": "m"},
        }
    ) == [
        {
            "role": "user",
            "content": "hi",
            "id": "b1",
            "createdAt": "2023-01-01T00:00:00Z",
            "providerOptions": {"cursor": {"modelName": "m"}},
        }
    ]
    assert _cursor_composer._cursor_bubble_to_messages({"type": 1, "text": 123}) == [
        {"role": "user", "content": ""}
    ]
    # Unknown type with no text/tool has no signal.
    assert _cursor_composer._cursor_bubble_to_messages({"type": 9}) == []


def test_bubble_to_messages_assistant_text_and_tool_variants():
    assert _cursor_composer._cursor_bubble_to_messages({"type": 2, "text": "answer"}) == [
        {"role": "assistant", "content": [{"type": "text", "text": "answer"}]}
    ]
    with_tool = _cursor_composer._cursor_bubble_to_messages(
        {
            "type": 2,
            "bubbleId": "b2",
            "toolFormerData": {
                "name": "read",
                "params": {"a": 1},
                "result": "out",
                "status": "completed",
                "toolCallId": "c1",
            },
        }
    )
    assert with_tool == [
        {
            "role": "assistant",
            "content": [
                {
                    "type": "tool-call",
                    "toolCallId": "c1",
                    "toolName": "read",
                    "args": {"a": 1},
                }
            ],
            "id": "b2",
        },
        {
            "role": "tool",
            "content": [
                {"type": "tool-result", "toolCallId": "c1", "result": "out", "isError": False}
            ],
        },
    ]

    # toolName fallback, generated call id, rawArgs JSON string + dict result + FAILED status.
    failed = _cursor_composer._cursor_bubble_to_messages(
        {
            "type": 2,
            "bubbleId": "b3",
            "toolFormerData": {
                "toolName": "write",
                "rawArgs": '{"x": 1}',
                "result": {"ok": True},
                "status": "FAILED",
            },
        }
    )
    assert failed[0]["content"][0]["args"] == {"x": 1}
    assert failed[0]["content"][0]["toolCallId"] == "call-b3"
    assert failed[1]["content"][0] == {
        "type": "tool-result",
        "toolCallId": "call-b3",
        "result": '{"ok": true}',
        "isError": True,
    }

    # Invalid JSON rawArgs -> {"raw": ...}; JSON array -> {"raw": ...}; no result -> no tool msg.
    raw = _cursor_composer._cursor_bubble_to_messages(
        {
            "type": 2,
            "bubbleId": "b4",
            "text": "partial",
            "toolFormerData": {
                "name": "run",
                "rawArgs": "not json",
                "status": "completed",
                "error": True,
            },
        }
    )
    assert len(raw) == 1
    assert raw[0]["content"][0] == {"type": "text", "text": "partial"}
    assert raw[0]["content"][1]["args"] == {"raw": "not json"}
    listed = _cursor_composer._cursor_bubble_to_messages(
        {
            "type": 2,
            "toolFormerData": {
                "name": "run",
                "params": None,
                "rawArgs": "[1, 2]",
                "result": None,
                "isError": True,
            },
        }
    )
    listed_call = listed[0]["content"][0]
    assert listed_call["type"] == "tool-call" and listed_call["toolName"] == "run"
    assert listed_call["args"] == {"raw": "[1, 2]"}
    # Never the old constant `call-x` (which collided across id-less bubbles).
    assert listed_call["toolCallId"].startswith("call-") and listed_call["toolCallId"] != "call-x"
    # Non-dict toolFormerData is ignored; name-less tfd contributes no call.
    assert _cursor_composer._cursor_bubble_to_messages(
        {"type": 2, "text": "only text", "toolFormerData": "nope"}
    ) == [{"role": "assistant", "content": [{"type": "text", "text": "only text"}]}]
    assert _cursor_composer._cursor_bubble_to_messages(
        {"type": 2, "toolFormerData": {"params": {"a": 1}}}
    ) == []
    # tfd with error flag but no name is still ignored as a tool call.
    assert _cursor_composer._cursor_bubble_to_messages(
        {"type": 2, "bubbleId": "b5", "toolFormerData": {"name": "", "error": True}}
    ) == []


def test_composer_context_paths_shapes_and_cap():
    composer = {
        "trackedGitRepos": [{"repoPath": "/w/repo"}],
        "gitWorktree": {"worktreePath": "/w/wt", "mainWorktreePath": "/w/main"},
        "newlyCreatedFiles": [
            {"uri": {"fsPath": "/w/new.py"}},
            {"uri": {"path": "/w/path.py"}},
            {"uri": {"external": "file:///w/ext.py"}},
            {"uri": "file:///w/str%20x.py"},
        ],
        "context": {
            "selections": [
                {"uri": {"fsPath": "/w/sel.py"}},
                {"uri": 42},
                {"uri": {"fsPath": ""}},
            ]
        },
        "originalFileStates": {"file:///w/edited.py": {}, "": {}},
        "workspaceIdentifier": {"uri": {"fsPath": "/w/repo"}},
    }
    assert _cursor_composer._cursor_composer_context_paths(composer) == [
        "/w/repo",
        "/w/wt",
        "/w/main",
        "/w/new.py",
        "/w/path.py",
        "/w/ext.py",
        "/w/str x.py",
        "/w/sel.py",
        "/w/edited.py",
    ]

    # Scalar values where lists/objects are expected must be ignored, not raise.
    malformed = {
        "trackedGitRepos": "oops",
        "gitWorktree": "bad",
        "newlyCreatedFiles": 42,
        "context": {"selections": "bad"},
        "originalFileStates": ["not", "dict"],
        "workspaceIdentifier": {"uri": 42},
    }
    assert _cursor_composer._cursor_composer_context_paths(malformed) == []

    cap = _cursor_composer._CURSOR_CONTEXT_PATH_CAP
    many = {"newlyCreatedFiles": [{"uri": f"file:///w/f{i}.py"} for i in range(cap + 10)]}
    paths = _cursor_composer._cursor_composer_context_paths(many)
    assert len(paths) == cap
    assert paths[0] == "/w/f0.py" and paths[-1] == f"/w/f{cap - 1}.py"


def test_composer_cwd_variants():
    f = _cursor_composer._cursor_composer_cwd
    assert f({}) is None
    assert f({"workspaceIdentifier": "bad"}) is None
    assert f({"workspaceIdentifier": {"uri": {"fsPath": "/w/a"}}}) == "/w/a"
    assert f({"workspaceIdentifier": {"uri": {"path": "/w/b"}}}) == "/w/b"
    assert f({"workspaceIdentifier": {"uri": {"external": "file:///w/c"}}}) == "/w/c"
    assert f({"workspaceIdentifier": {"uri": "file:///w/d"}}) == "/w/d"
    assert f({"workspaceIdentifier": {"uri": "https://example.com/x"}}) is None
    assert f({"workspaceIdentifier": {"uri": {"fsPath": "", "path": ""}}}) is None
    assert f({"workspaceIdentifier": {"uri": 42}}) is None


def test_default_state_db_path_per_platform(tmp_path, monkeypatch):
    f = materialize.default_state_db_path
    tail = ("Cursor", "User", "globalStorage", "state.vscdb")

    monkeypatch.setattr(sys, "platform", "darwin")
    darwin = f()
    assert darwin.parts[-len(tail) :] == tail
    assert "Application Support" in darwin.parts

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    assert f() == tmp_path / "appdata" / Path(*tail)
    monkeypatch.delenv("APPDATA", raising=False)
    assert f().parts[-len(tail) :] == tail
    assert "Roaming" in f().parts

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    assert f() == tmp_path / "cfg" / Path(*tail)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert f().parts[-len(tail) :] == tail
    assert ".config" in f().parts

    assert _cursor_composer._default_cursor_state_db() == f()


def test_composer_cache_file_permissions_and_home_label(tmp_path):
    db = _composer_db(
        tmp_path,
        _composer_row(
            "perm-1",
            bubbles=[{"type": 1, "bubbleId": "b1", "text": "hi", "createdAt": "2023-11-14T22:13:20Z"}],
            createdAt=1_700_000_000_000,
        ),
    )
    (session,) = materialize.find_cursor_composer_candidates(state_db=db, cache_root=tmp_path / "c")

    assert session.home_label == "cursor-ide"
    assert session.agent is materialize.AgentKind.CURSOR
    if os.name != "nt":
        assert (session.abs_path.stat().st_mode & 0o777) == 0o600


def test_composer_mixed_created_at_types_sort_without_crashing(tmp_path):
    db = _composer_db(
        tmp_path,
        _composer_row(
            "mixed-times",
            bubbles=[
                {"type": 1, "bubbleId": "b2", "text": "second", "createdAt": "2023-11-14T22:14:20Z"},
                {"type": 1, "bubbleId": "b1", "text": "first", "createdAt": 1_700_000_000_000},
            ],
            createdAt=1_700_000_000_000,
        ),
    )
    (session,) = materialize.find_cursor_composer_candidates(state_db=db, cache_root=tmp_path / "c")
    raw = session.abs_path.read_text(encoding="utf-8")
    assert raw.index("first") < raw.index("second")
