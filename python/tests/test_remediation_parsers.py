"""Regression tests for parser numeric/field guards and timestamp/model/id determinism (T06)."""

from __future__ import annotations

import json
import math
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentplay._core.ingestion.coding_agent._sources.local._head_scan import _branch_metadata  # noqa: SLF001
from agentplay._core.ingestion.coding_agent._sources.local.parsers import (
    AgentType,
    parse_antigravity,
    parse_claude_code,
    parse_copilot,
    parse_cursor_store,
    parse_kiro,
    parse_opencode,
    parse_trae,
    parse_zcode,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers import (
    copilot as copilot_mod,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers._common import finite_int  # noqa: SLF001
from agentplay._core.ingestion.coding_agent._sources.local.parsers._cursor_store_usage import (  # noqa: SLF001
    _as_count,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers.copilot_vscode import (
    parse_copilot_vscode,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers.workbuddy import (  # noqa: SLF001
    _as_int as wb_as_int,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers.zcode import (  # noqa: SLF001
    _as_int as zcode_as_int,
)
from agentplay.builder import build_map_from_spans, content_hash

SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _nd(*objs: dict) -> bytes:
    return b"".join(json.dumps(o).encode("utf-8") + b"\n" for o in objs)


def _assert_finite_numbers(spans) -> None:
    for span in spans:
        for key, val in span.attributes.items():
            if isinstance(val, bool):
                continue
            if isinstance(val, float):
                assert math.isfinite(val), f"non-finite float attr {key}={val}"


@pytest.mark.parametrize("fn", [finite_int, _as_count, wb_as_int, zcode_as_int, copilot_mod._as_int])  # noqa: SLF001
def test_finite_int_helpers_reject_nonfinite_bool_and_strings(fn) -> None:
    for bad in (float("nan"), float("inf"), float("-inf"), True, False, "12", -4, None, [], {}):
        assert fn(bad) == 0
    assert fn(3.9) == 3
    assert fn(12) == 12


def test_cursor_store_usage_with_nan_and_inf_does_not_crash() -> None:
    lines = [
        b'{"type": "cursor_store_session", "agentId": "c1", "createdAt": 1700000000000, "updatedAt": 1700000060000}',
        b'{"role": "user", "content": "hi", "createdAt": "2023-11-14T22:13:20Z"}',
        b'{"role": "assistant", "content": "ok", "createdAt": "2023-11-14T22:13:22Z"}',
        b'{"type": "cursor_usage_event", "ts": 1700000001000, "input_tokens": NaN, "output_tokens": Infinity}',
        b'{"type": "cursor_usage_event", "ts": 1700000002000, "input_tokens": -Infinity, "output_tokens": 5}',
    ]
    _trace, spans = parse_cursor_store(b"\n".join(lines), "local:cursor:c1")
    assert spans
    _assert_finite_numbers(spans)


@pytest.mark.parametrize("bad_tok", [b"NaN", b"Infinity", b"-Infinity"])
def test_copilot_output_and_premium_tokens_reject_nonfinite(bad_tok: bytes) -> None:
    lines = [
        b'{"type": "user.message", "id": "u1", "timestamp": "2026-01-01T00:00:00Z", "data": {"content": "hi"}}',
        b'{"type": "assistant.message", "id": "a1", "timestamp": "2026-01-01T00:00:01Z", "data": {"content": "ok", "outputTokens": '
        + bad_tok
        + b'}}',
        b'{"type": "session.usage_checkpoint", "id": "c1", "timestamp": "2026-01-01T00:00:02Z", "data": {"totalPremiumRequests": '
        + bad_tok
        + b'}}',
    ]
    _trace, spans = parse_copilot(b"\n".join(lines), "local:copilot:s1")
    assert spans
    _assert_finite_numbers(spans)


def _claude_user_assistant(**extra_on_assistant) -> bytes:
    return _nd(
        {
            "type": "user", "uuid": "u1", "timestamp": "2026-01-01T00:00:00Z",
            "message": {"role": "user", "content": "hi"},
        },
        {
            "type": "assistant", "uuid": "a1", "timestamp": "2026-01-01T00:00:01Z",
            "message": {
                "id": "m1", "role": "assistant", "model": "claude-x",
                "content": [{"type": "text", "text": "ok"}],
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
            **extra_on_assistant,
        },
    )


@pytest.mark.parametrize("meta", ["high", 123, ["high"], True])
def test_claude_thinking_metadata_non_dict_is_cleaned(meta) -> None:
    _trace, spans = parse_claude_code(_claude_user_assistant(thinkingMetadata=meta), "local:claude-code:s1")
    root = next(s for s in spans if s.parent_id is None)
    assert root.attributes["harness.effort_level"] == ""


def test_claude_thinking_metadata_valid_dict_and_non_string_level() -> None:
    _trace, spans = parse_claude_code(
        _claude_user_assistant(thinkingMetadata={"level": "high", "disabled": True}), "local:claude-code:s1"
    )
    root = next(s for s in spans if s.parent_id is None)
    assert root.attributes["harness.effort_level"] == "high"
    assert root.attributes["harness.adaptive_thinking_disabled"] is True

    _trace2, spans2 = parse_claude_code(
        _claude_user_assistant(thinkingMetadata={"level": ["bad"]}), "local:claude-code:s1"
    )
    root2 = next(s for s in spans2 if s.parent_id is None)
    assert root2.attributes["harness.effort_level"] == ""


def test_claude_agent_id_non_string_and_bad_timestamps_do_not_crash() -> None:
    lines = [
        {"type": "user", "uuid": "u1", "timestamp": "not-a-real-date", "message": {"role": "user", "content": "hi"}},
        {
            "type": "assistant", "uuid": "a1", "timestamp": 12345, "isSidechain": True, "agentId": {"bad": 1},
            "message": {"id": "m0", "role": "assistant", "model": "m", "content": [{"type": "text", "text": "sub"}]},
        },
        {
            "type": "assistant", "uuid": "a2", "timestamp": ["bad"], "isSidechain": True, "agentId": ["unhashable"],
            "message": {"id": "m0b", "role": "assistant", "model": "m", "content": [{"type": "text", "text": "sub"}]},
        },
        {
            "type": "assistant", "uuid": "a3", "timestamp": "2026-01-01T00:00:03Z", "isSidechain": True, "agentId": "agent-real",
            "message": {"id": "m1", "role": "assistant", "model": "m", "content": [{"type": "text", "text": "sub2"}]},
        },
        {
            "type": "assistant", "uuid": "a4", "timestamp": "2026-01-01T00:00:04Z",
            "message": {"id": "m2", "role": "assistant", "model": "m", "content": [{"type": "text", "text": "ok"}]},
        },
    ]
    _trace, spans = parse_claude_code(_nd(*lines), "local:claude-code:s2")
    root = next(s for s in spans if s.parent_id is None)
    assert root.attributes["harness.subagent_count"] == 1
    _assert_finite_numbers(spans)


class _NoSplitBytes(bytes):
    def splitlines(self, *args, **kwargs):
        raise AssertionError("data.splitlines() must not be called (use BytesIO line iteration)")


def test_branch_metadata_guards_unhashable_type_and_streams_lines() -> None:
    raw = _nd(
        {"type": [], "branch": "poison", "data": {"context": {"branch": "poison"}}},
        {"type": {"k": 1}, "branch": "poison2"},
        {"type": "session.start", "data": {"context": {"branch": "main"}}},
        {"type": "session.resume", "isSidechain": True, "data": {"context": {"branch": "side"}}},
        {"type": "session.resume", "data": {"context": {"branch": "feature/x"}}},
    )
    latest, branches = _branch_metadata(_NoSplitBytes(raw), AgentType.COPILOT)
    assert latest == "feature/x"
    assert branches == ["main", "feature/x"]


@pytest.mark.parametrize("bad_updated", [None, "not-a-date"])
def test_trae_missing_or_invalid_end_time_falls_back(tmp_path, bad_updated) -> None:
    session = {
        "sessionId": "s1",
        "createdAt": 1_700_000_000_000,
        "messages": [{"role": "user", "content": "hello"}],
    }
    if bad_updated is not None:
        session["updatedAt"] = bad_updated
    blob_data = _trae_synthesize(session, "/work/proj")
    assert blob_data is not None
    _trace, spans = parse_trae(blob_data, "local:trae:s1")
    assert spans
    starts = [s.start_time for s in spans]
    assert min(starts) == datetime.fromtimestamp(1_700_000_000, tz=UTC)
    doc = build_map_from_spans(spans, session_id="local:trae:s1", agent_tool="trae")
    assert doc["session"]["id"] == "local:trae:s1"


def _trae_synthesize(session: dict, workspace: str | None) -> bytes | None:
    from agentplay.materialize import _trae

    return _trae._trae_synthesize(session, workspace)  # noqa: SLF001


_UNDATED_INPUTS = {
    "opencode": (
        parse_opencode,
        "opencode",
        _nd(
            {"id": "m1", "sessionID": "s", "message": {"role": "user"}, "parts": [{"type": "text", "text": "hi"}]},
            {"id": "m2", "sessionID": "s", "message": {"role": "assistant", "modelID": "m"}, "parts": [{"type": "text", "text": "yo"}]},
        ),
    ),
    "kiro": (
        parse_kiro,
        "kiro",
        _nd(
            {"type": "kiro_session", "id": "k1"},
            {"payload": {"type": "user", "content": "hi"}},
            {"payload": {"type": "turn_end"}},
        ),
    ),
    "claude": (
        parse_claude_code,
        "claude-code",
        _nd(
            {"type": "user", "uuid": "u1", "message": {"role": "user", "content": "hi"}},
            {
                "type": "assistant", "uuid": "a1",
                "message": {"id": "m1", "role": "assistant", "model": "m", "content": [{"type": "text", "text": "ok"}]},
            },
        ),
    ),
    "copilot": (
        parse_copilot,
        "copilot",
        _nd(
            {"type": "user.message", "id": "u1", "data": {"content": "hi"}},
            {"type": "assistant.message", "id": "a1", "data": {"content": "ok", "outputTokens": 3, "model": "m"}},
        ),
    ),
    "copilot_vscode": (
        parse_copilot_vscode,
        "copilot-vscode",
        json.dumps({"sessionId": "cv1", "requests": [{"requestId": "r1", "response": [{"value": "ok"}]}]}).encode(),
    ),
}


@pytest.mark.parametrize("key", sorted(_UNDATED_INPUTS))
def test_undated_sessions_use_epoch_and_stable_content_hash(key, monkeypatch) -> None:
    fn, agent_tool, data = _UNDATED_INPUTS[key]
    hashes = []
    for fake_year in (2030, 2031):
        class _FakeDT(datetime):
            @classmethod
            def now(cls, tz=None, _year=fake_year):
                return datetime(_year, 6, 1, tzinfo=tz or UTC)

        monkeypatch.setattr("agentplay.builder.datetime", _FakeDT, raising=False)
        _trace, spans = fn(data, f"local:{agent_tool}:undated")
        assert spans
        root = next(s for s in spans if s.parent_id is None)
        assert root.start_time == EPOCH
        doc = build_map_from_spans(spans, session_id=f"local:{agent_tool}:undated", agent_tool=agent_tool)
        hashes.append(content_hash(doc))
    assert hashes[0] == hashes[1]


def test_codex_and_cursor_store_undated_root_epoch() -> None:
    from agentplay._core.ingestion.coding_agent._sources.local.parsers import parse_codex

    _t1, sp1 = parse_codex(
        _nd({"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hi"}]}}),
        "local:codex:u",
    )
    _t2, sp2 = parse_cursor_store(_nd({"type": "cursor_store_session", "agentId": "s"}, {"role": "user", "content": "hi"}), "local:cursor:u")
    for spans in (sp1, sp2):
        assert next(s for s in spans if s.parent_id is None).start_time == EPOCH


def test_copilot_vscode_tool_span_ids_deterministic_across_processes() -> None:
    state = {
        "sessionId": "cv1",
        "creationDate": 1_700_000_000_000,
        "requests": [{
            "requestId": "r1",
            "timestamp": 1_700_000_001_000,
            "response": [{"value": "ok"}],
            "result": {"metadata": {"toolCallRounds": [
                {"toolCalls": [
                    {"name": "run", "arguments": '{"a": 1}'},
                    {"name": "run", "arguments": '{"a": 1}'},
                    {"id": "dup", "name": "read", "arguments": '{"p": "x"}'},
                    {"id": "dup", "name": "read", "arguments": '{"p": "x"}'},
                ]}
            ]}},
        }],
    }
    payload = json.dumps(state)
    code = (
        "import sys, json\n"
        f"sys.path.insert(0, {SRC_DIR!r})\n"
        "from agentplay._core.ingestion.coding_agent._sources.local.parsers.copilot_vscode import parse_copilot_vscode\n"
        f"_t, spans = parse_copilot_vscode({payload!r}.encode('utf-8'), 'local:copilot-vscode:cv1')\n"
        "print(json.dumps(sorted(s.span_id for s in spans if s.name != 'Session' and s.parent_id and ':turn:' not in s.span_id)))\n"
    )
    outs = []
    for _ in range(2):
        p = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, encoding="utf-8", check=True)
        outs.append(json.loads(p.stdout))
    assert outs[0] == outs[1]
    assert len(outs[0]) == 4 and len(set(outs[0])) == 4, f"expected 4 unique tool span ids, got {outs[0]}"


def test_zcode_turn_models_and_root_last_model() -> None:
    def rec(turn: str, req: str, model: str, sec: int) -> dict:
        ts = f"2026-10-20T07:00:{sec:02d}Z"
        return {
            "type": "model_io", "sessionId": "s", "turnId": turn, "requestId": req,
            "attempt": 1, "startedAt": ts, "completedAt": ts, "durationMs": 100,
            "model": {"modelId": model},
            "request": {"messages": [{"role": "user", "content": f"q {turn}"}], "body": {}},
            "response": {"text": f"a {turn}", "finishReason": "stop", "toolCalls": [], "usage": {}},
        }

    data = _nd(rec("t1", "r1", "glm-4.5", 0), rec("t2", "r2", "glm-4.7", 5))
    _trace, spans = parse_zcode(data, "local:zcode:s")
    turns = sorted((s for s in spans if s.name.startswith("Turn ")), key=lambda s: s.start_time)
    root = next(s for s in spans if s.parent_id is None)
    assert [t.attributes["llm.model_name"] for t in turns] == ["glm-4.5", "glm-4.7"]
    assert root.attributes["llm.model_name"] == "glm-4.7"


def test_antigravity_tool_span_anchors_call_record_when_matched() -> None:
    records = [
        {
            "step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE",
            "created_at": "2026-07-17T09:00:00Z", "input": "<user_request>Check</user_request>",
        },
        {
            "step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "RUNNING",
            "created_at": "2026-07-17T09:01:00Z", "content": "run",
            "tool_calls": [{"name": "run_command", "args": {"CommandLine": '"npm test"'}}],
        },
        {
            "step_index": 2, "source": "MODEL", "type": "RUN_COMMAND", "status": "DONE",
            "created_at": "2026-07-17T09:02:00Z", "content": "ok",
        },
    ]
    raw_lines = [json.dumps(r).encode() for r in records]
    offsets = []
    cur = 0
    for ln in raw_lines:
        offsets.append(cur)
        cur += len(ln) + 1
    data = b"\n".join(raw_lines)
    _t, spans = parse_antigravity(data, "local:antigravity:s")
    tools = [s for s in spans if s.attributes.get("tool.name") or ":tool:" in s.span_id]
    assert len(tools) == 1
    assert tools[0].attributes.get("source.byte_offset") == offsets[1]

    # Standalone execution with no preceding planner tool_call anchors on execution line.
    orphan = b"\n".join([raw_lines[0], raw_lines[2]])
    _t2, spans2 = parse_antigravity(orphan, "local:antigravity:orphan")
    tools2 = [s for s in spans2 if ":tool:" in s.span_id]
    assert len(tools2) == 1
    orphan_exec_offset = len(raw_lines[0]) + 1
    assert tools2[0].attributes.get("source.byte_offset") == orphan_exec_offset


def test_workbuddy_and_zcode_as_int_aliases_safe() -> None:
    assert wb_as_int(float("inf")) == 0 and zcode_as_int(float("nan")) == 0
