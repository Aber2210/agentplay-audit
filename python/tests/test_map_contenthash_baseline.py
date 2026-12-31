"""Golden map ``content_hash`` regression guard across parser/internal cleanup.

Deleting unread span producers (edit evidence, session_signals, cost_summary,
branch history, dead line-count stamps, skill signal counters) must not change
the ``agentplay/v1`` map documents the builders produce. These cases cover the
real committed fixtures plus synthetic transcripts that actively exercise every
removed dead producer path.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agentplay import builder
from agentplay._core.ingestion.coding_agent._sources.local.parsers.antigravity import parse_antigravity
from agentplay._core.ingestion.coding_agent._sources.local.parsers.claude_code import parse_claude_code
from agentplay._core.ingestion.coding_agent._sources.local.parsers.codex import parse_codex
from agentplay._core.ingestion.coding_agent._sources.local.parsers.copilot import parse_copilot
from agentplay._core.ingestion.coding_agent._sources.local.parsers.cursor_agent_transcript import (
    parse_cursor_agent_transcript,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers.cursor_store import parse_cursor_store
from agentplay._core.ingestion.coding_agent._sources.local.parsers.kiro import parse_kiro
from agentplay._core.ingestion.coding_agent._sources.local.parsers.opencode import parse_opencode
from agentplay._core.ingestion.coding_agent._sources.local.parsers.qoder import parse_qoder
from agentplay._core.ingestion.coding_agent._sources.local.parsers.trae import parse_trae
from agentplay._core.ingestion.coding_agent._sources.local.parsers.workbuddy import parse_workbuddy
from agentplay._core.ingestion.coding_agent._sources.local.parsers.zcode import parse_zcode
from agentplay._core.ingestion.coding_agent._sources.local.parsers.zed import parse_zed

FIXTURES = Path(__file__).parent / "fixtures"

# Updated for T20 bridge alignment: non-text textChars/outcome/errClass parity (see docs/architecture-and-beta-review.md).
# MAP_BUILD_REVISION=4 (T24: non-truncated prompt.chars across span parsers, span compaction bridge,
# exact shell-command retry fingerprint, scp/URL remote userinfo cleanup): bridge semantics changed for
# real-world long prompts/compactions/remotes, but all 14 committed baseline fixtures have prompts <=2000
# chars and no non-Claude compaction/scp-user remote, so EXPECTED_HASHES below are unchanged (verified
# against HEAD via field-by-field diff in .remediation-work/w1a/golden_diff.py).
EXPECTED_HASHES: dict[str, str] = {'fixture:antigravity': '255ab505fbd08bcb580ad1345cf9547a98cbbcb8361db4887bd93cae9364b4e4',
 'fixture:qoder': '4474ac9aefa7101a249a9d56f352b6a70bedee738ea55c30b4a3170ee1214289',
 'fixture:trae': '105eabab9fd73562ddefc63cce13cb2bc022ae1b1610fe79c13908078abe02b4',
 'fixture:workbuddy': '5e1fe002ff7faa3c9c533fa5dc0cfd3529ec28712ffcb4610853fa1175942022',
 'fixture:zcode': 'c7b737cca418f302ef99c5ac89c0d9cfbdc5b63f43d31951cda8204f9763bed1',
 'fixture:zed': '0acc491f94c88be7c3c6957627edfbc5c58d413b8d78fe743952e6033721de61',
 'synthetic:claude_direct': '1c39ba111fe908869b7d3d2b6576bbb689ce15afefea249d192895e28bd27a92',
 'synthetic:claude_spans': 'ef3fa6f89c6f7609266a08f086dad619e9956b4ceed1c7a16bcf22d2568a3886',
 'synthetic:codex': 'd78e171f1892090e4000ac324022de5a6239b00dd01fd008a13bd61a2ca53ae8',
 'synthetic:copilot': '30ed2c045930ee4e7a21ad84e594bff6684e1d1a5335379556927fb5cafb7c58',
 'synthetic:cursor_agent_transcript': 'b78550647ee406108f9b7802da66d868fa00d920f618f672e7a6b1f4037e72c0',
 'synthetic:cursor_store': '03b55b8b878abb47a8a3961efc8e961f4df9d47d7dc8fd130161094bb08abdc0',
 'synthetic:kiro': '851134f3099c5b564b59b659163af6e687b27ae6dcb512077685d5c9be3a960a',
 'synthetic:opencode': '21de5e31267cbd37ca8073263fbe5c2ce7a361641c4749731f4a09bfae6c4435'}


_TS = [f"2026-03-01T10:00:{i:02d}Z" for i in range(60)]


def _jl(*objs: Any) -> bytes:
    return ("\n".join(json.dumps(o) for o in objs)).encode("utf-8")


def _claude_rows() -> list[dict[str, Any]]:
    ts0, ts1, ts2, ts3, ts4, ts5 = _TS[:6]
    return [
        {
            "type": "user",
            "uuid": "11111111-1111-4111-8111-111111111111",
            "sessionId": "claude-base-1",
            "cwd": "/repo",
            "version": "2.1.0",
            "timestamp": ts0,
            "message": {"role": "user", "content": "Fix src/a.py and run tests"},
        },
        {
            "type": "assistant",
            "timestamp": ts1,
            "sessionId": "claude-base-1",
            "cwd": "/repo",
            "message": {
                "id": "msg_1",
                "model": "claude-sonnet-4-5",
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_edit1",
                        "name": "Edit",
                        "input": {"file_path": "/repo/src/a.py", "old_string": "old_value", "new_string": "new_value"},
                    }
                ],
                "usage": {"input_tokens": 120, "output_tokens": 30, "cache_read_input_tokens": 40},
            },
        },
        {
            "type": "user",
            "timestamp": ts2,
            "sessionId": "claude-base-1",
            "cwd": "/repo",
            "message": {
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": "toolu_edit1", "content": "The file has been updated successfully."}],
            },
        },
        {
            "type": "assistant",
            "isSidechain": True,
            "agentId": "agent_helper1",
            "timestamp": ts3,
            "sessionId": "claude-base-1",
            "cwd": "/repo",
            "message": {
                "id": "msg_side",
                "model": "claude-haiku-4-5",
                "role": "assistant",
                "content": [
                    {"type": "tool_use", "id": "toolu_skill_side", "name": "Skill", "input": {"skill": "security-review"}},
                    {"type": "tool_use", "id": "toolu_sub_edit", "name": "Edit", "input": {"file_path": "/repo/src/b.py", "old_string": "b1", "new_string": "b2"}},
                ],
                "usage": {"input_tokens": 50, "output_tokens": 10},
            },
        },
        {
            "type": "user",
            "isSidechain": True,
            "agentId": "agent_helper1",
            "timestamp": ts4,
            "sessionId": "claude-base-1",
            "cwd": "/repo",
            "message": {
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": "toolu_sub_edit", "content": "Updated b.py"}],
            },
        },
        {
            "type": "user",
            "timestamp": ts5,
            "sessionId": "claude-base-1",
            "cwd": "/repo",
            "message": {"role": "user", "content": "<command-name>/review</command-name>"},
        },
    ]


def _codex_rows() -> list[dict[str, Any]]:
    patch = (
        "*** Begin Patch\n*** Update File: src/a.py\n@@\n-old_line\n+new_line\n"
        "*** Add File: src/new_file.py\n+print('ok')\n*** End Patch"
    )
    big_patch = "*** Begin Patch\n*** Update File: src/big.py\n@@\n" + "\n".join(f"-line_{i}" for i in range(90)) + "\n*** End Patch"
    return [
        {"type": "session_meta", "timestamp": _TS[0], "payload": {"id": "cx-1", "cwd": "/repo", "git": {"branch": "feat/base"}}},
        {"type": "response_item", "timestamp": _TS[1], "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Apply the patch"}]}},
        {"type": "response_item", "timestamp": _TS[3], "payload": {"type": "custom_tool_call", "call_id": "call_custom_patch", "name": "apply_patch", "input": patch}},
        {"type": "response_item", "timestamp": _TS[4], "payload": {"type": "custom_tool_call_output", "call_id": "call_custom_patch", "output": [{"type": "input_text", "text": "Done"}]}},
        {"type": "response_item", "timestamp": _TS[5], "payload": {"type": "custom_tool_call", "call_id": "call_big_patch", "name": "apply_patch", "input": big_patch}},
        {"type": "response_item", "timestamp": _TS[6], "payload": {"type": "custom_tool_call_output", "call_id": "call_big_patch", "output": [{"type": "input_text", "text": "Done"}]}},
        {"type": "response_item", "timestamp": _TS[7], "payload": {"type": "function_call", "call_id": "call_sh", "name": "exec_command", "arguments": json.dumps({"cmd": "git status --short"})}},
        {"type": "response_item", "timestamp": _TS[8], "payload": {"type": "function_call_output", "call_id": "call_sh", "output": json.dumps({"output": "", "exit_code": 0})}},
        {"type": "event_msg", "timestamp": _TS[9], "payload": {"type": "token_count", "info": {"last_token_usage": {"input_tokens": 100, "output_tokens": 25, "total_tokens": 125}, "total_token_usage": {"input_tokens": 100, "output_tokens": 25, "total_tokens": 125}}}},
    ]


def _copilot_rows() -> list[dict[str, Any]]:
    return [
        {"type": "session.start", "timestamp": _TS[0], "id": "e0", "data": {"sessionId": "cop-base", "producer": "copilot-agent", "startTime": _TS[0], "context": {"cwd": "/repo"}}},
        {"type": "user.message", "timestamp": _TS[1], "id": "e1", "data": {"content": "edit and abort"}},
        {"type": "assistant.turn_start", "timestamp": _TS[2], "id": "e2", "data": {"turnId": "0"}},
        {"type": "assistant.message", "timestamp": _TS[3], "id": "e3", "data": {"messageId": "m1", "model": "gpt-5", "content": "editing", "outputTokens": 7, "toolRequests": [{"toolCallId": "tc1", "name": "edit", "arguments": json.dumps({"path": "/repo/src/a.py"})}]}},
        {"type": "tool.execution_start", "timestamp": _TS[4], "id": "e4", "data": {"toolCallId": "tc1", "toolName": "edit", "arguments": {"path": "/repo/src/a.py"}}},
        {"type": "abort", "timestamp": _TS[5], "id": "e5", "data": {"reason": "user_cancelled"}},
        {"type": "tool.execution_complete", "timestamp": _TS[6], "id": "e6", "data": {"toolCallId": "tc1", "success": True, "result": {"content": "ok"}}},
        {"type": "assistant.turn_end", "timestamp": _TS[7], "id": "e7", "data": {"turnId": "0"}},
        {"type": "session.shutdown", "timestamp": _TS[8], "id": "e8", "data": {"modelMetrics": {"gpt-5": {"usage": {"inputTokens": 100, "outputTokens": 20, "cacheReadTokens": 5}}}}},
    ]


def _cursor_store_rows() -> list[dict[str, Any]]:
    skill_path = "/home/user/.cursor/skills-cursor/deploy/SKILL.md"
    body = "---\nname: deploy\n---\nBody"
    return [
        {"type": "cursor_store_session", "agentId": "cur-base", "name": "n", "createdAt": 1_780_000_000_000, "updatedAt": 1_780_000_060_000, "cwd": "/repo", "model": "cursor-model"},
        {"role": "user", "content": [{"type": "text", "text": "<user_query>deploy and edit</user_query>"}]},
        {"role": "assistant", "content": [
            {"type": "tool-call", "toolCallId": "r1", "toolName": "read_file_v2", "args": {"path": skill_path}},
            {"type": "tool-call", "toolCallId": "e1", "toolName": "edit_file_v2", "args": {"relativeWorkspacePath": "/repo/src/a.py", "old_string": "a", "new_string": "b"}},
        ]},
        {"role": "tool", "content": [
            {"type": "tool-result", "toolCallId": "r1", "result": json.dumps({"contents": body})},
            {"type": "tool-result", "toolCallId": "e1", "result": "updated"},
        ]},
        {"role": "assistant", "content": [{"type": "text", "text": "done"}]},
    ]


def _kiro_rows() -> list[dict[str, Any]]:
    return [
        {"type": "kiro_session", "id": "k-base", "title": "t", "workspacePaths": ["/repo"], "createdAt": _TS[0], "lastModifiedAt": _TS[9]},
        {"id": "e1", "timestamp": _TS[1], "payload": {"type": "user", "content": "run a tool then cancel"}},
        {"id": "e2", "timestamp": _TS[2], "payload": {"type": "tool_call", "toolCallId": "kc1", "toolName": "fs_write", "args": {"path": "/repo/src/a.py", "content": "hello"}}},
        {"id": "e3", "timestamp": _TS[3], "payload": {"type": "tool_result", "toolCallId": "kc1", "content": "ok", "success": True}},
        {"id": "e4", "timestamp": _TS[4], "payload": {"type": "turn_end", "stopReason": "cancelled"}},
        {"id": "e5", "timestamp": _TS[5], "payload": {"type": "usage_summary", "promptTurnSummaries": [{"usage": 2.0}]}},
    ]


def _opencode_rows() -> list[dict[str, Any]]:
    created = 1_780_000_000_000
    return [
        {"id": "msg_1", "sessionID": "ses_base", "message": {"role": "user", "time": {"created": created}, "path": {"cwd": "/repo"}}, "parts": [{"type": "text", "text": "edit file"}]},
        {"id": "msg_2", "sessionID": "ses_base", "message": {"role": "assistant", "modelID": "m", "path": {"cwd": "/repo"}, "time": {"created": created + 1000}, "tokens": {"input": 10, "output": 5, "reasoning": 0, "cache": {"read": 1, "write": 2}}}, "parts": [{"type": "tool", "tool": "edit", "callID": "oc1", "state": {"status": "completed", "input": {"filePath": "/repo/a.py"}, "output": "ok", "time": {"start": created + 1000, "end": created + 1500}}}]},
    ]


def _cat_rows() -> list[dict[str, Any]]:
    return [
        {"role": "user", "message": {"content": [{"type": "text", "text": "<user_query>load skill and edit</user_query>"}]}},
        {"role": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "ReadFile", "input": {"path": "/home/user/.cursor/skills-cursor/loop/SKILL.md"}, "id": "t1"},
            {"type": "tool_use", "name": "StrReplace", "input": {"path": "/repo/a.py", "old_string": "x", "new_string": "y"}, "id": "t2"},
        ]}},
    ]


class _FakeResolver:
    def resolve(self, path: str):
        if isinstance(path, str) and path.startswith("/repo"):
            return ("/repo", "repo", "example/repo")
        return None


def _span_doc(parser, raw: bytes, sid: str, agent_tool: str) -> dict[str, Any]:
    _, spans = parser(raw, sid)
    assert spans, f"parser for {agent_tool} returned no spans"
    return builder.build_map_from_spans(
        spans,
        session_id=sid,
        agent_tool=agent_tool,
        resolver=_FakeResolver(),
        started_at_hint=1_780_000_000.0,
    )


def _build_samples(work: Path) -> dict[str, dict[str, Any]]:
    docs: dict[str, dict[str, Any]] = {}
    for agent, rel, parser, tool in [
        ("antigravity", "antigravity/transcript.jsonl", parse_antigravity, "antigravity"),
        ("workbuddy", "workbuddy/session.jsonl", parse_workbuddy, "workbuddy"),
        ("zcode", "zcode/model_io.jsonl", parse_zcode, "zcode"),
        ("trae", "trae/session.jsonl", parse_trae, "trae"),
        ("qoder", "qoder/session.jsonl", parse_qoder, "qoder"),
        ("zed", "zed/conversation.json", parse_zed, "zed"),
    ]:
        docs[f"fixture:{agent}"] = _span_doc(parser, (FIXTURES / rel).read_bytes(), f"local:{agent}:base", tool)

    cc_raw = _jl(*_claude_rows())
    cc_path = work / "claude" / "session.jsonl"
    cc_path.parent.mkdir(parents=True, exist_ok=True)
    cc_path.write_bytes(cc_raw)
    docs["synthetic:claude_direct"] = builder.build_claude_code_map(cc_path, resolver=_FakeResolver())
    docs["synthetic:claude_spans"] = _span_doc(parse_claude_code, cc_raw, "local:claude-code:base", "claude-code")

    codex_raw = _jl(*_codex_rows())
    # Remove placeholder row with empty arguments to avoid an extra tool event noise? Keep deterministic.
    docs["synthetic:codex"] = _span_doc(parse_codex, codex_raw, "local:codex:base", "codex")
    docs["synthetic:copilot"] = _span_doc(parse_copilot, _jl(*_copilot_rows()), "local:copilot:base", "copilot")
    docs["synthetic:cursor_store"] = _span_doc(parse_cursor_store, _jl(*_cursor_store_rows()), "local:cursor:base", "cursor")
    docs["synthetic:cursor_agent_transcript"] = _span_doc(parse_cursor_agent_transcript, _jl(*_cat_rows()), "local:cursor:cat-base", "cursor")
    docs["synthetic:kiro"] = _span_doc(parse_kiro, _jl(*_kiro_rows()), "local:kiro:base", "kiro")
    docs["synthetic:opencode"] = _span_doc(parse_opencode, _jl(*_opencode_rows()), "local:opencode:base", "opencode")
    return docs


def test_map_content_hash_baseline(tmp_path: Path) -> None:
    actual = {name: builder.content_hash(doc) for name, doc in _build_samples(tmp_path).items()}
    assert actual == EXPECTED_HASHES


def test_map_baselines_are_non_trivial_and_deterministic(tmp_path: Path) -> None:
    d1 = _build_samples(tmp_path / "run1")
    d2 = _build_samples(tmp_path / "run2")
    assert set(d1) == set(EXPECTED_HASHES)
    for name, doc in d1.items():
        assert len(doc["events"]) >= 2, (name, len(doc["events"]))
        assert builder.content_hash(doc) == builder.content_hash(d2[name]), name
