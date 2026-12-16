"""Tests for the six new agent parsers + detection + Trae materialization.

Fixtures are synthetic but shape-faithful: each fixture mirrors the real
on-disk format the parser documents (Antigravity step records, Zed
conversation documents, WorkBuddy Responses-style records, ZCode model-io
rollouts, Trae memento blobs, Qoder message records).
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from agentplay import materialize
from agentplay._core.ingestion.coding_agent._sources.local.parsers import (
    AgentType,
    detect_agent,
    parse_antigravity,
    parse_qoder,
    parse_trae,
    parse_workbuddy,
    parse_zcode,
    parse_zed,
)
from agentplay._core.ingestion.coding_agent._sources.local.source import LocalSource


def _turns(spans):
    return [s for s in spans if s.name.startswith("Turn ")]


def _tool_spans(spans):
    root = next(s for s in spans if s.parent_id is None)
    return [s for s in spans if s.parent_id is not None and s.parent_id != root.span_id and not s.name.startswith("Turn ")]


# --------------------------------------------------------------- detection


def test_detect_agent_new_types():
    assert detect_agent(b'{"type":"model_io","sessionId":"s","turnId":"t"}\n') is AgentType.ZCODE
    assert detect_agent(b'{"type":"trae_session","id":"s"}\n') is AgentType.TRAE
    assert (
        detect_agent(b'{"step_index":0,"source":"USER_EXPLICIT","type":"USER_INPUT"}\n')
        is AgentType.ANTIGRAVITY
    )
    assert (
        detect_agent(b'{"type":"message","role":"user","content":[{"type":"input_text","text":"hi"}],"timestamp":1}\n')
        is AgentType.WORKBUDDY
    )
    # `ai-title` must NOT be a WorkBuddy marker: Claude Code writes that type too.
    assert detect_agent(b'{"type":"ai-title","aiTitle":"T","sessionId":"s"}\n') is None
    assert (
        detect_agent(b'{"type":"message","message":{"role":"user","content":"hi"}}\n') is AgentType.QODER
    )
    assert detect_agent(b'{"role":"user","parts":[{"type":"text","text":"hi"}]}\n') is AgentType.QODER
    # opencode shape (message dict + parts) must stay OPENCODE, not QODER.
    assert (
        detect_agent(b'{"message":{"role":"user"},"parts":[{"type":"text","text":"hi"}]}\n')
        is AgentType.OPENCODE
    )
    # Claude Code shape still wins its own detection.
    assert (
        detect_agent(b'{"type":"user","sessionId":"s","message":{"content":"hi"}}\n')
        is AgentType.CLAUDE_CODE
    )


# ------------------------------------------------------------- antigravity


def test_parse_antigravity():
    data = b"\n".join(
        json.dumps(rec).encode()
        for rec in [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-07-17T09:00:00Z",
                "input": "<user_request>Check the build</user_request>",
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "RUNNING",
                "created_at": "2026-07-17T09:01:00Z",
                "content": "I will run the tests.",
                "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": '"npm test"'}},
                ],
            },
            {
                "step_index": 2,
                "source": "MODEL",
                "type": "RUN_COMMAND",
                "status": "DONE",
                "created_at": "2026-07-17T09:02:00Z",
                "content": "The command exited with code 0.",
            },
        ]
    )
    trace, spans = parse_antigravity(data, "local:antigravity:abc", project_name="proj")
    root = next(s for s in spans if s.parent_id is None)
    turns = _turns(spans)
    tools = _tool_spans(spans)
    assert len(turns) == 1
    assert turns[0].attributes["input.value"] == "Check the build"
    assert "I will run the tests." in turns[0].attributes["output.value"]
    assert len(tools) == 1
    assert tools[0].name == "Bash"
    assert tools[0].status_code == "OK"
    assert tools[0].attributes["input.value"].find("npm test") != -1
    assert root.attributes["project.name"] == "proj"
    assert root.attributes["session.antigravity.step_count"] == 3
    assert trace.start_time < trace.end_time


# ---------------------------------------------------------------- workbuddy


def test_parse_workbuddy():
    records = [
        {
            "id": "m1",
            "timestamp": 1788712847609,
            "type": "message",
            "role": "user",
            "content": [{"type": "input_text", "text": "修改地图"}],
            "cwd": "d:\\proj\\demo",
        },
        {
            "id": "f1",
            "timestamp": 1788712905779,
            "type": "function_call",
            "name": "Read",
            "callId": "c1",
            "arguments": "{\"file_path\": \"a.py\"}",
            "providerData": {"model": "GLM-5.3"},
        },
        {
            "id": "r1",
            "timestamp": 1788712910445,
            "type": "function_call_result",
            "name": "Read",
            "callId": "c1",
            "status": "completed",
            "output": {"type": "text", "text": "file body"},
        },
        {
            "id": "m2",
            "timestamp": 1788712912000,
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "完成了"}],
        },
        {"timestamp": 1788712913482, "type": "ai-title", "aiTitle": "标题", "sessionId": "s1"},
    ]
    data = b"\n".join(json.dumps(r, ensure_ascii=False).encode("utf-8") for r in records)
    trace, spans = parse_workbuddy(data, "local:workbuddy:s1")
    root = next(s for s in spans if s.parent_id is None)
    turns = _turns(spans)
    tools = _tool_spans(spans)
    assert len(turns) == 1
    assert turns[0].attributes["input.value"] == "修改地图"
    assert turns[0].attributes["cwd"] == "d:\\proj\\demo"
    assert turns[0].attributes["llm.model_name"] == "GLM-5.3"
    assert "完成了" in turns[0].attributes["output.value"]
    assert len(tools) == 1
    assert tools[0].name == "Read"
    assert tools[0].status_code == "OK"
    assert tools[0].attributes["output.value"] == "file body"
    assert root.attributes["session.workbuddy.ai_title"] == "标题"
    assert root.attributes["llm.model_name"] == "GLM-5.3"
    assert trace.start_time.year == 2026


# -------------------------------------------------------------------- zcode


def _zcode_rec(
    *,
    turn: str,
    request: str,
    messages: list[dict],
    started: str,
    text: str = "",
    calls: list[dict] | None = None,
    usage: tuple[int, int, int, int] = (0, 0, 0, 0),
    attempt: int = 1,
) -> dict:
    """One `model_io` record in the layout real rollouts use.

    Messages sit on `request.messages` (not `request.body.messages`), `content`
    is a plain string, assistant tool calls live in `toolCalls[]`, and tool
    results are `role: "tool"` messages.
    """
    return {
        "type": "model_io",
        "sessionId": "sess_x",
        "turnId": turn,
        "requestId": request,
        "attempt": attempt,
        "startedAt": started,
        "completedAt": started,
        "model": {"modelId": "GLM-5.3-Flash", "providerId": "account:zai"},
        "request": {
            "body": {"model": "glm-5.3-flash", "system": "s", "tools": []},
            "messages": messages,
            "messageOffset": 0,
            "messageCount": len(messages),
            "messagesKind": "tail",
        },
        "response": {
            "finishReason": "stop",
            "text": text,
            "toolCalls": calls or [],
            "usage": {
                "inputTokens": usage[0],
                "outputTokens": usage[1],
                "cacheReadTokens": usage[2],
                "cacheWriteTokens": usage[3],
            },
        },
    }


def test_parse_zcode():
    records = [
        _zcode_rec(
            turn="t1",
            request="r1",
            started="2026-10-20T07:19:40Z",
            messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "list files"}],
            calls=[{"id": "call_1", "name": "Bash", "input": {"command": "ls"}}],
            usage=(33140, 162, 0, 0),
        ),
        _zcode_rec(
            turn="t1",
            request="r2",
            started="2026-10-20T07:20:17Z",
            messages=[
                {"role": "system", "content": "sys"},
                {"role": "user", "content": "list files"},
                {"role": "assistant", "content": "", "toolCalls": [{"id": "call_1", "name": "Bash"}]},
                {"role": "tool", "toolCallId": "call_1", "toolName": "Bash", "content": "README.md\ndocs"},
            ],
            text="Here are the files.",
            usage=(20, 8, 0, 0),
        ),
    ]
    data = b"\n".join(json.dumps(r).encode() for r in records)
    trace, spans = parse_zcode(data, "local:zcode:sess_x")
    root = next(s for s in spans if s.parent_id is None)
    turns = _turns(spans)
    tools = _tool_spans(spans)
    assert len(turns) == 1, "a replayed prompt must not open a second turn"
    assert turns[0].attributes["input.value"] == "list files"
    assert turns[0].attributes["llm.model_name"] == "GLM-5.3-Flash"
    assert turns[0].attributes["llm.token_count.prompt"] == 33140 + 20
    assert turns[0].attributes["llm.token_count.completion"] == 162 + 8
    assert "Here are the files." in turns[0].attributes["output.value"]
    assert len(tools) == 1
    assert tools[0].name == "Bash"
    assert tools[0].status_code == "OK"
    assert tools[0].attributes["output.value"] == "README.md\ndocs"
    assert root.attributes["llm.model_name"] == "GLM-5.3-Flash"


def test_parse_zcode_multi_turn_attribution():
    """Each turn keeps its own text and tokens, even though turns share a window.

    Regression for the bug where the response pass ran after the request pass,
    leaving one open turn and piling every answer onto the last one.
    """
    records = [
        _zcode_rec(
            turn="t1",
            request="r1",
            started="2026-10-20T07:19:40Z",
            messages=[{"role": "user", "content": "first"}],
            text="answer one",
            usage=(100, 10, 0, 0),
        ),
        _zcode_rec(
            turn="t1",
            request="r2",
            started="2026-10-20T07:19:50Z",
            messages=[{"role": "user", "content": "first"}, {"role": "assistant", "content": "answer one"}],
            text="answer two",
            usage=(50, 5, 0, 0),
        ),
        _zcode_rec(
            turn="t2",
            request="r3",
            started="2026-10-20T07:20:40Z",
            messages=[
                {"role": "assistant", "content": "answer two"},
                {"role": "user", "content": "second"},
            ],
            text="answer three",
            usage=(7, 3, 0, 0),
        ),
    ]
    data = b"\n".join(json.dumps(r).encode() for r in records)
    _, spans = parse_zcode(data, "local:zcode:sess_x")
    turns = _turns(spans)
    assert len(turns) == 2
    assert turns[0].attributes["input.value"] == "first"
    assert turns[0].attributes["llm.token_count.prompt"] == 150
    assert "answer one" in turns[0].attributes["output.value"]
    assert "answer three" not in turns[0].attributes["output.value"]
    assert turns[1].attributes["input.value"] == "second"
    assert turns[1].attributes["llm.token_count.prompt"] == 7
    assert turns[1].attributes["output.value"] == "answer three"


def test_parse_zcode_tail_window_without_prompt_keeps_turn_count():
    """A tail window can drop the prompting user message; `turnId` still splits turns."""
    records = [
        _zcode_rec(
            turn="t1",
            request="r1",
            started="2026-10-20T07:19:40Z",
            messages=[{"role": "user", "content": "first"}],
            text="one",
        ),
        _zcode_rec(
            turn="t2",
            request="r2",
            started="2026-10-20T07:20:40Z",
            messages=[{"role": "assistant", "content": "one"}, {"role": "tool", "toolCallId": "x", "content": "y"}],
            text="two",
        ),
    ]
    data = b"\n".join(json.dumps(r).encode() for r in records)
    _, spans = parse_zcode(data, "local:zcode:sess_x")
    turns = _turns(spans)
    assert len(turns) == 2
    assert turns[1].attributes["input.value"] == ""
    assert turns[1].attributes["output.value"] == "two"


def test_parse_zcode_retry_dedup():
    """Two attempts of one requestId: only the winning response counts."""
    messages = [{"role": "user", "content": "hi"}]
    rec1 = _zcode_rec(
        turn="t", request="r1", messages=messages, started="2026-10-20T07:19:40Z",
        text="bad", usage=(1, 1, 0, 0), attempt=1,
    )
    rec2 = _zcode_rec(
        turn="t", request="r1", messages=messages, started="2026-10-20T07:19:40Z",
        text="good", usage=(5, 2, 0, 0), attempt=2,
    )
    data = b"\n".join(json.dumps(r).encode() for r in (rec1, rec2))
    _, spans = parse_zcode(data, "local:zcode:s")
    turns = _turns(spans)
    assert len(turns) == 1
    assert turns[0].attributes["llm.token_count.prompt"] == 5
    assert "good" in turns[0].attributes["output.value"]
    assert "bad" not in turns[0].attributes["output.value"]


# ---------------------------------------------------------------------- zed


def test_parse_zed():
    doc = {
        "id": "conv-1",
        "summary": "Fix the parser",
        "model": "claude-sonnet",
        "created_at": "2026-07-17T09:00:00Z",
        "updated_at": "2026-07-17T09:10:00Z",
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "Fix it"}]},
            {"role": "assistant", "content": [{"type": "text", "text": "Done"}]},
        ],
    }
    data = json.dumps(doc).encode()
    _, spans = parse_zed(data, "local:zed:conv-1")
    root = next(s for s in spans if s.parent_id is None)
    turns = _turns(spans)
    assert len(turns) == 1
    assert turns[0].attributes["input.value"] == "Fix it"
    assert "Done" in turns[0].attributes["output.value"]
    assert root.attributes["session.zed.summary"] == "Fix the parser"
    assert root.attributes["llm.model_name"] == "claude-sonnet"


def test_parse_zed_tool_parts():
    doc = {
        "id": "conv-2",
        "messages": [
            {"role": "user", "content": "read it"},
            {
                "role": "assistant",
                "content": [
                    {"type": "tool_use", "id": "t9", "name": "read_file", "input": {"path": "x.py"}},
                ],
            },
            {"role": "tool", "content": {"tool_call_id": "t9", "type": "tool_result", "output": "body"}},
            {"role": "assistant", "content": "read x.py"},
        ],
    }
    _, spans = parse_zed(json.dumps(doc).encode(), "local:zed:conv-2")
    turns = _turns(spans)
    tools = _tool_spans(spans)
    assert len(turns) == 1
    assert len(tools) == 1
    assert tools[0].name == "Read"
    assert tools[0].status_code == "OK"
    assert tools[0].attributes["output.value"] == "body"


# --------------------------------------------------------------------- trae


def test_parse_trae_synthesized():
    header = {
        "type": "trae_session",
        "id": "session-001",
        "createdAt": "2026-08-01T10:00:00+00:00",
        "updatedAt": "2026-08-01T10:05:00+00:00",
        "workspacePath": "d:/work/app",
    }
    events = [
        {"timestamp": "2026-08-01T10:00:00+00:00", "payload": {"type": "user", "content": "搭一个 React 项目"}},
        {"timestamp": "2026-08-01T10:01:00+00:00", "payload": {"type": "tool_call", "toolName": "create_file", "args": {"thought": "创建 package.json"}, "status": "done"}},
        {"timestamp": "2026-08-01T10:02:00+00:00", "payload": {"type": "assistant", "content": "项目已创建"}},
    ]
    data = b"\n".join([json.dumps(header).encode()] + [json.dumps(e).encode() for e in events])
    _, spans = parse_trae(data, "local:trae:session-001")
    root = next(s for s in spans if s.parent_id is None)
    turns = _turns(spans)
    tools = _tool_spans(spans)
    assert len(turns) == 1
    assert turns[0].attributes["input.value"] == "搭一个 React 项目"
    assert turns[0].attributes["cwd"] == "d:/work/app"
    assert len(tools) == 1
    assert tools[0].name == "Write"  # create_file aliased
    assert tools[0].status_code == "OK"
    assert root.attributes["project.name"] == "app"


def test_find_trae_candidates_and_parse(tmp_path: Path):
    home = tmp_path / "Trae"
    ws_dir = home / "User" / "workspaceStorage" / "ws1"
    ws_dir.mkdir(parents=True)
    blob = {
        "list": [
            {
                "sessionId": "session-001",
                "createdAt": 1754038800000,
                "updatedAt": 1754039100000,
                "messages": [
                    {"role": "user", "content": "hello", "turnIndex": 0},
                    {
                        "role": "assistant",
                        "content": "",
                        "agentTaskContent": {
                            "proposal": "I will build it.",
                            "guideline": {
                                "planItems": [
                                    {"toolName": "create_file", "thought": "make main.py"},
                                    {"toolName": "finish", "thought": "done"},
                                ]
                            },
                        },
                    },
                ],
            }
        ],
        "currentSessionId": "session-001",
    }
    db = ws_dir / "state.vscdb"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value TEXT)")
    con.execute("INSERT INTO ItemTable VALUES (?, ?)", ("memento/icube-ai-agent-storage", json.dumps(blob)))
    con.commit()
    con.close()
    (ws_dir / "workspace.json").write_text(json.dumps({"folder": "file:///d%3A/work/app"}))

    cache = tmp_path / "cache"
    sessions = list(
        materialize.find_trae_candidates(
            materialize.HomeSpec(kind=materialize.AgentKind.TRAE, path=home), cache_root=cache
        )
    )
    assert len(sessions) == 1
    assert sessions[0].cwd == Path("d:/work/app")
    data = sessions[0].abs_path.read_bytes()
    assert detect_agent(data) is AgentType.TRAE
    _, spans = parse_trae(data, "local:trae:session-001")
    turns = _turns(spans)
    tools = _tool_spans(spans)
    assert len(turns) == 1
    assert turns[0].attributes["input.value"] == "hello"
    assert turns[0].attributes["cwd"] == "d:/work/app"
    # `finish` is Trae's plan terminator, not the `Task` subagent tool: mapping
    # it to Task invented a subagent the session never spawned.
    assert [t.name for t in tools] == ["Write", "finish"]
    assert not any(t.name == "Task" for t in tools)
    # Every plan item of one message shares a timestamp; ids must still differ.
    assert len({t.span_id for t in tools}) == len(tools)


# -------------------------------------------------------------------- qoder


def test_parse_qoder():
    records = [
        {"type": "message", "message": {"role": "user", "content": [{"type": "text", "text": "fix bug"}]},
         "timestamp": "2026-07-23T10:00:00Z"},
        {"type": "message", "message": {"role": "assistant", "content": [{"type": "text", "text": "on it"}]},
         "timestamp": "2026-07-23T10:00:10Z"},
        {"role": "assistant", "parts": [{"type": "tool_use", "id": "t1", "name": "read_file", "args": {"path": "a.py"}}],
         "timestamp": "2026-07-23T10:00:20Z"},
        {"role": "assistant", "parts": [{"type": "tool_result", "tool_call_id": "t1", "output": "body"}],
         "timestamp": "2026-07-23T10:00:30Z"},
    ]
    data = b"\n".join(json.dumps(r).encode() for r in records)
    _, spans = parse_qoder(data, "local:qoder:task-1")
    turns = _turns(spans)
    tools = _tool_spans(spans)
    assert len(turns) == 1
    assert turns[0].attributes["input.value"] == "fix bug"
    assert len(tools) == 1
    assert tools[0].name == "Read"
    assert tools[0].status_code == "OK"
    assert tools[0].attributes["output.value"] == "body"


# ------------------------------------------------- LocalSource end-to-end


def test_local_source_indexes_new_agents(tmp_path: Path):
    # WorkBuddy home
    wb_home = tmp_path / "wb"
    wb_proj = wb_home / "projects" / "d-proj"
    wb_proj.mkdir(parents=True)
    wb_records = [
        {"id": "m1", "timestamp": 1788712847609, "type": "message", "role": "user",
         "content": [{"type": "input_text", "text": "hi"}], "cwd": "d:\\proj"},
        {"id": "m2", "timestamp": 1788712900000, "type": "message", "role": "assistant",
         "content": [{"type": "output_text", "text": "hello"}]},
    ]
    wb_file = wb_proj / "aaaa-bbbb.jsonl"
    wb_file.write_bytes(b"\n".join(json.dumps(r).encode() for r in wb_records))

    # Antigravity home
    ag_home = tmp_path / "gemini-antigravity"
    ag_dir = ag_home / "brain" / "conv-uuid" / ".system_generated" / "logs"
    ag_dir.mkdir(parents=True)
    ag_steps = [
        {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE",
         "created_at": "2026-07-17T09:00:00Z", "input": "do it"},
        {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
         "created_at": "2026-07-17T09:01:00Z", "content": "doing"},
    ]
    (ag_dir / "transcript.jsonl").write_bytes(b"\n".join(json.dumps(r).encode() for r in ag_steps))

    # ZCode home
    zc_home = tmp_path / "zcode"
    zc_rollout = zc_home / "cli" / "rollout"
    zc_rollout.mkdir(parents=True)
    zc_rec = {
        "type": "model_io", "sessionId": "sess_z", "turnId": "t", "requestId": "r", "attempt": 1,
        "startedAt": "2026-10-20T07:19:40Z", "completedAt": "2026-10-20T07:19:49Z",
        "model": {"modelId": "GLM"},
        "request": {"body": {"messages": [{"role": "user", "content": [{"type": "text", "text": "run"}]}]}},
        "response": {"text": "ran", "usage": {"inputTokens": 3, "outputTokens": 1}},
    }
    (zc_rollout / "model-io-sess_z.jsonl").write_bytes(json.dumps(zc_rec).encode())
    # slim duplicate must be skipped
    (zc_rollout / "slim").mkdir()
    (zc_rollout / "slim" / "model-io-sess_z.jsonl.slim.jsonl").write_bytes(json.dumps(zc_rec).encode())

    # Zed home
    zed_home = tmp_path / "zed"
    (zed_home / "conversations").mkdir(parents=True)
    (zed_home / "conversations" / "conv-a.json").write_bytes(
        json.dumps({"id": "conv-a", "messages": [{"role": "user", "content": "zed q"},
                                                  {"role": "assistant", "content": "zed a"}]}).encode()
    )

    # Qoder CLI home (with sidecar)
    qd_home = tmp_path / "qoder"
    qd_proj = qd_home / "projects" / "p1"
    qd_proj.mkdir(parents=True)
    qd_records = [
        {"type": "message", "message": {"role": "user", "content": [{"type": "text", "text": "q"}]}},
        {"type": "message", "message": {"role": "assistant", "content": [{"type": "text", "text": "a"}]}},
    ]
    (qd_proj / "sess-q.jsonl").write_bytes(b"\n".join(json.dumps(r).encode() for r in qd_records))
    (qd_proj / "sess-q-session.json").write_bytes(
        json.dumps({"id": "sess-q", "title": "Q session", "working_dir": "d:/work/q"}).encode()
    )

    source = LocalSource(
        claude_code_homes=[],
        codex_homes=[],
        workbuddy_homes=[wb_home],
        antigravity_homes=[ag_home],
        zcode_homes=[zc_home],
        zed_homes=[zed_home],
        qoder_homes=[qd_home],
    )
    index = source._build_index()  # noqa: SLF001
    ids = set(index)
    assert "local:workbuddy:aaaa-bbbb" in ids
    assert "local:antigravity:conv-uuid" in ids
    assert "local:zcode:sess_z" in ids
    assert "local:zed:conv-a" in ids
    assert "local:qoder:sess-q" in ids

    assert source.get_agent_type("local:workbuddy:aaaa-bbbb") == AgentType.WORKBUDDY
    wb_spans = source.get_spans_by_session("local:workbuddy:aaaa-bbbb")
    assert any(s.name.startswith("Turn ") for s in wb_spans)
    assert source.get_cwd("local:workbuddy:aaaa-bbbb") == "d:\\proj"

    ag_spans = source.get_spans_by_session("local:antigravity:conv-uuid")
    assert any(s.name.startswith("Turn ") for s in ag_spans)

    zc_spans = source.get_spans_by_session("local:zcode:sess_z")
    assert any(s.name.startswith("Turn ") for s in zc_spans)

    zed_spans = source.get_spans_by_session("local:zed:conv-a")
    assert any(s.name.startswith("Turn ") for s in zed_spans)

    qd_spans = source.get_spans_by_session("local:qoder:sess-q")
    assert any(s.name.startswith("Turn ") for s in qd_spans)
    assert source.get_cwd("local:qoder:sess-q") == "d:/work/q"

    stats = source.discovery_stats()
    assert stats["zcode"]["skipped"].get("slim_duplicate") == 1


def test_local_source_trae_from_cache(tmp_path: Path):
    cache = tmp_path / "trae-cache"
    ws_cache = cache / "trae-home" / "ws1"
    ws_cache.mkdir(parents=True)
    header = {"type": "trae_session", "id": "s1", "createdAt": "2026-08-01T10:00:00+00:00",
              "updatedAt": "2026-08-01T10:05:00+00:00", "workspacePath": "d:/work/app"}
    events = [
        {"timestamp": "2026-08-01T10:00:00+00:00", "payload": {"type": "user", "content": "go"}},
        {"timestamp": "2026-08-01T10:01:00+00:00", "payload": {"type": "assistant", "content": "ok"}},
    ]
    (ws_cache / "s1.jsonl").write_bytes(
        b"\n".join([json.dumps(header).encode()] + [json.dumps(e).encode() for e in events])
    )
    source = LocalSource(claude_code_homes=[], codex_homes=[], trae_homes=[cache])
    index = source._build_index()  # noqa: SLF001
    assert "local:trae:s1" in index
    spans = source.get_spans_by_session("local:trae:s1")
    assert any(s.name.startswith("Turn ") for s in spans)
    assert source.get_cwd("local:trae:s1") == "d:/work/app"


@pytest.mark.parametrize(
    "agent", ["antigravity", "zed", "workbuddy", "zcode", "trae", "qoder"]
)
def test_aliases_registered(agent: str):
    from agentplay._core.ingestion.coding_agent.tool_taxonomy import TOOL_ALIASES

    assert isinstance(TOOL_ALIASES.get(agent), dict)
