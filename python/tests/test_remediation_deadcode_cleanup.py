"""Live parser/map behavior guards retained across dead-producer cleanup (T11).

These assert the production `SpanData.status_code` / `input.value` contracts and
`build_map_from_spans` map events directly, rather than the removed internal
`code.edit_evidence` / `harness.session_signals` / sidecar blobs.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from agentplay import builder
from agentplay._core.ingestion.coding_agent._sources.local.parsers._cursor_store_tools import (
    _normalize_file_path_arg as cursor_normalize_arg,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers.claude_code import (
    parse_claude_code,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers.codex import parse_codex
from agentplay._core.ingestion.coding_agent._sources.local.parsers.kiro import _build_tool_span

_DEAD_ROOT_ATTRS = (
    "code.edit_evidence",
    "code.subagent_edit_calls",
    "harness.session_signals",
    "llm.cost_summary",
    "git.branch",
    "git.branches",
)


class _RepoResolver:
    def resolve(self, path: str):
        if isinstance(path, str) and path.startswith("/repo"):
            return ("/repo", "repo", "example/repo")
        return None


def test_kiro_requires_boolean_success_and_supports_fswrite_alias():
    now = datetime(2026, 1, 1, tzinfo=UTC)
    call = {"toolName": "fsWrite", "args": {"path": "/repo/app.py", "text": "new\n"}, "toolCallId": "call-a"}
    cases = [
        (None, "UNSET"),
        ({}, "UNSET"),
        ({"success": None}, "UNSET"),
        ({"success": False}, "ERROR"),
        ({"success": "true"}, "UNSET"),
        ({"success": 1}, "UNSET"),
    ]
    for result, expected_status in cases:
        span = _build_tool_span("session-a", "turn-a", call, result, now, now)
        assert span.name == "Write"
        assert span.status_code == expected_status
        assert "code.edit_evidence" not in span.attributes
    ok = _build_tool_span("session-a", "turn-a", call, {"success": True}, now, now)
    assert ok.status_code == "OK"


def test_cursor_file_path_arg_normalization_for_builder_json():
    args = cursor_normalize_arg({"relativeWorkspacePath": "/w/repo/main.py"})
    assert args["file_path"] == "/w/repo/main.py"
    assert json.loads(json.dumps(args))["file_path"] == "/w/repo/main.py"

    # Large edit bodies must not push `file_path` past the 2000-char input cap.
    big = cursor_normalize_arg({"relativeWorkspacePath": "/w/repo/main.py", "streamingContent": "x" * 5000})
    assert '"file_path": "/w/repo/main.py"' in json.dumps(big)[:2000]


def test_codex_apply_patch_map_files_intact_without_dead_line_stamp():
    patch = (
        "*** Begin Patch\n*** Update File: src/a.py\n@@\n-old\n+new\n"
        "*** Add File: src/new_file.py\n+print('ok')\n*** End Patch"
    )
    rows = [
        {"type": "session_meta", "timestamp": "2026-03-01T10:00:00Z", "payload": {"id": "cx", "cwd": "/repo"}},
        {"type": "response_item", "timestamp": "2026-03-01T10:00:01Z", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "apply"}]}},
        {"type": "response_item", "timestamp": "2026-03-01T10:00:02Z", "payload": {"type": "custom_tool_call", "call_id": "p1", "name": "apply_patch", "input": patch}},
        {"type": "response_item", "timestamp": "2026-03-01T10:00:03Z", "payload": {"type": "custom_tool_call_output", "call_id": "p1", "output": [{"type": "input_text", "text": "Done"}]}},
    ]
    raw = ("\n".join(json.dumps(r) for r in rows)).encode()
    _, spans = parse_codex(raw, "local:codex:p")
    tool = next(s for s in spans if '"patch":' in str(s.attributes.get("input.value")))
    inp = json.loads(tool.attributes["input.value"])
    assert inp["patch"] == patch
    assert "file_path" in inp
    assert "lines_added" not in inp and "lines_removed" not in inp
    assert "code.edit_evidence" not in tool.attributes

    doc = builder.build_map_from_spans(spans, session_id="local:codex:p", agent_tool="codex", resolver=_RepoResolver())
    assert doc["totals"]["filesTouched"] == 2, doc["files"]
    assert doc["totals"]["filesCreated"] == 1, doc["totals"]
    files = {f["path"]: f for f in doc["files"]}
    assert set(files) == {"src/a.py", "src/new_file.py"}, files
    assert files["src/a.py"]["op"] == "modify"
    assert files["src/new_file.py"]["op"] == "create"


def test_edit_success_and_failure_map_events_without_edit_evidence():
    rows = [
        {"type": "user", "timestamp": "2026-03-01T10:00:00Z", "message": {"role": "user", "content": "edit two files"}},
        {
            "type": "assistant",
            "timestamp": "2026-03-01T10:00:01Z",
            "message": {
                "role": "assistant",
                "model": "claude-sonnet-4-5",
                "content": [
                    {"type": "tool_use", "id": "tu_ok", "name": "Edit", "input": {"file_path": "/repo/ok.py", "old_string": "a", "new_string": "b"}},
                    {"type": "tool_use", "id": "tu_bad", "name": "Edit", "input": {"file_path": "/repo/bad.py", "old_string": "x", "new_string": "y"}},
                ],
            },
        },
        {"type": "user", "timestamp": "2026-03-01T10:00:02Z", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "tu_ok", "content": "ok"}]}},
        {"type": "user", "timestamp": "2026-03-01T10:00:03Z", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "tu_bad", "content": "boom", "is_error": True}]}},
    ]
    raw = ("\n".join(json.dumps(r) for r in rows)).encode()
    _, spans = parse_claude_code(raw, "local:claude-code:ed")
    for s in spans:
        for k in _DEAD_ROOT_ATTRS:
            assert k not in s.attributes

    doc = builder.build_map_from_spans(
        spans,
        session_id="local:claude-code:ed",
        agent_tool="claude-code",
        resolver=_RepoResolver(),
    )
    edits = [e for e in doc["events"] if e["kind"] == "edit"]
    assert len(edits) == 2, doc["events"]
    assert sorted(e["err"] for e in edits) == [False, True]
