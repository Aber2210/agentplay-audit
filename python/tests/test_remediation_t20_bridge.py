"""T20 bridge regressions: span-to-map error classes, exit codes, no_result, turn errors, and outcome parity."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from agentplay import builder
from agentplay._core.ingestion.coding_agent._sources.local.parsers.claude_code import parse_claude_code
from agentplay._core.ingestion.coding_agent._sources.local.parsers.codex import parse_codex
from agentplay._core.ingestion.coding_agent._sources.local.parsers.copilot_vscode import parse_copilot_vscode
from agentplay._core.ingestion.coding_agent.spans import SpanData


def test_codex_failed_command_and_edit_with_final_reply(tmp_path) -> None:
    rows = [
        {"type": "session_meta", "timestamp": "2026-09-01T00:00:00Z", "payload": {"id": "br", "cwd": "/repo", "originator": "codex_cli_rs"}},
        {"type": "response_item", "timestamp": "2026-09-01T00:00:01Z", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "fix tests"}]}},
        {"type": "response_item", "timestamp": "2026-09-01T00:00:02Z", "payload": {"type": "function_call", "call_id": "b1", "name": "shell", "arguments": json.dumps({"command": ["bash", "-lc", "pytest"]})}},
        {"type": "response_item", "timestamp": "2026-09-01T00:00:03Z", "payload": {"type": "function_call_output", "call_id": "b1", "output": "Process exited with code 1\n1 failed"}},
        {"type": "response_item", "timestamp": "2026-09-01T00:00:04Z", "payload": {"type": "function_call", "call_id": "e1", "name": "apply_patch", "arguments": "*** Begin Patch\n*** Update File: src/a.py\n@@\n-a\n+b\n*** End Patch"}},
        {"type": "response_item", "timestamp": "2026-09-01T00:00:05Z", "payload": {"type": "function_call_output", "call_id": "e1", "output": "Success"}},
        {"type": "event_msg", "timestamp": "2026-09-01T00:00:06Z", "payload": {"type": "agent_message", "message": "Fixed the failing test in a.py."}},
    ]
    raw = ("\n".join(json.dumps(r) for r in rows) + "\n").encode()
    _, spans = parse_codex(raw, "local:codex:br")
    doc = builder.build_map_from_spans(spans, session_id="local:codex:br", agent_tool="codex", started_at_hint=1_788_220_800.0)
    failed = [e for e in doc["events"] if e.get("err")]
    assert failed, "expected failed command event in map"
    assert failed[0].get("errClass") == "exit_code", f"expected exit_code class, got {failed[0]}"
    assert failed[0].get("exitCode") == 1
    assert doc["totals"]["errorsByClass"].get("exit_code") == 1
    llms_with_text = [e for e in doc["events"] if e.get("kind") == "llm" and (e.get("textChars") or 0) > 0]
    assert llms_with_text, f"expected trailing llm with textChars, got {doc['events']}"
    edit_seqs = [e["seq"] for e in doc["events"] if e.get("kind") == "edit"]
    assert edit_seqs
    assert doc["session"]["outcome"] == "completed"
    main_agent = next(a for a in doc["agents"] if a.get("id") == "main")
    assert main_agent["outcome"] == "completed"


def test_codex_unset_tool_call_maps_to_no_result() -> None:
    t0 = datetime(2026, 9, 1, tzinfo=UTC)
    root = SpanData("r", "t", None, "Session", "AGENT", "OK", t0, t0, {})
    turn = SpanData("turn1", "t", "r", "Turn 1", "CHAIN", "OK", t0, t0, {"input.value": "hi"})
    ok_tool = SpanData("ok1", "t", "turn1", "Read", "TOOL", "OK", t0, t0, {"tool.name": "Read", "input.value": '{"file_path":"a.py"}', "output.value": "body"})
    dangling = SpanData("d1", "t", "turn1", "Bash", "TOOL", "UNSET", t0, t0, {"tool.name": "Bash", "input.value": '{"command":"sleep 5"}'})
    doc = builder.build_map_from_spans([root, turn, ok_tool, dangling], session_id="s", agent_tool="codex")
    bash_ev = next(e for e in doc["events"] if e.get("tool") == "Bash")
    read_ev = next(e for e in doc["events"] if e.get("tool") == "Read")
    assert bash_ev.get("err") is True and bash_ev.get("errClass") == "no_result", f"dangling UNSET call wrong: {bash_ev}"
    assert read_ev.get("err") is False and "errClass" not in read_ev


def test_copilot_vscode_quota_error_produces_error_event() -> None:
    state = {
        "sessionId": "s-quota",
        "creationDate": 1_780_000_000_000,
        "requests": [
            {
                "requestId": "r1",
                "timestamp": 1_780_000_001_000,
                "elapsedMs": 500,
                "isComplete": True,
                "modelId": "gpt-5",
                "result": {
                    "usage": {"promptTokens": 120, "completionTokens": 0},
                    "metadata": {},
                    "errorDetails": {"code": "quotaExceeded", "message": "You have exceeded your quota"},
                },
            }
        ],
    }
    _, spans = parse_copilot_vscode(json.dumps(state).encode(), trace_id="local:copilot-vscode:s-quota")
    doc = builder.build_map_from_spans(spans, session_id="s-quota", agent_tool="copilot-vscode")
    err_evs = [e for e in doc["events"] if e.get("kind") == "error"]
    assert err_evs, f"expected standalone error event for quota failure, got {doc['events']}"
    assert err_evs[0].get("err") is True
    assert err_evs[0].get("errClass") in ("usage_limit", "spend_limit", "rate_limit", "api_error")
    assert doc["totals"]["errors"] >= 1


def test_claude_direct_and_parser_bridge_semantic_parity(tmp_path) -> None:
    uid = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    rows = [
        {"type": "user", "uuid": uid, "sessionId": "cc1", "timestamp": "2026-09-01T00:00:00Z", "message": {"role": "user", "content": "please run tests"}},
        {
            "type": "assistant", "uuid": "bbbbbbbb-bbbb-4ccc-8ddd-eeeeeeeeeeee", "sessionId": "cc1", "timestamp": "2026-09-01T00:00:01Z",
            "message": {
                "id": "m1", "model": "claude-sonnet-4-5", "role": "assistant", "stop_reason": "tool_use",
                "content": [
                    {"type": "text", "text": "Running tests now."},
                    {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "pytest -q"}},
                ],
                "usage": {"input_tokens": 20, "output_tokens": 10},
            },
        },
        {
            "type": "user", "uuid": "cccccccc-bbbb-4ccc-8ddd-eeeeeeeeeeee", "sessionId": "cc1", "timestamp": "2026-09-01T00:00:02Z",
            "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "is_error": True, "content": "Exit code 1\nboom"}]},
        },
        {
            "type": "assistant", "uuid": "dddddddd-bbbb-4ccc-8ddd-eeeeeeeeeeee", "sessionId": "cc1", "timestamp": "2026-09-01T00:00:03Z",
            "message": {
                "id": "m2", "model": "claude-sonnet-4-5", "role": "assistant", "stop_reason": "end_turn",
                "content": [{"type": "text", "text": "The test command failed because of one failing assertion."}],
                "usage": {"input_tokens": 30, "output_tokens": 15},
            },
        },
    ]
    raw = ("\n".join(json.dumps(r) for r in rows) + "\n").encode()
    p = tmp_path / "cc1.jsonl"
    p.write_bytes(raw)
    direct = builder.build_claude_code_map(p)
    _, spans = parse_claude_code(raw, "local:claude-code:cc1")
    via_spans = builder.build_map_from_spans(spans, session_id="local:claude-code:cc1", agent_tool="claude-code")

    direct_errs = [e.get("errClass") for e in direct["events"] if e.get("err") and e.get("tool")]
    span_errs = [e.get("errClass") for e in via_spans["events"] if e.get("err") and e.get("tool")]
    assert direct_errs == ["exit_code"] and span_errs == direct_errs
    assert via_spans["totals"]["errors"] == direct["totals"]["errors"]
    assert via_spans["session"]["outcome"] == direct["session"]["outcome"]
