"""Regression tests for the identifier/enum redaction boundary and VCS option parsing."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import jsonschema
import pytest

from agentplay._core.ingestion.coding_agent.spans import SpanData
from agentplay.builder import build_claude_code_map, build_map_from_spans

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "schema" / "agentplay-v1.schema.json"


def _claude_map(tmp_path: Path, records: list[dict], name: str = "sess.jsonl") -> dict:
    p = tmp_path / name
    p.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    return build_claude_code_map(p, cli_version="0.2.2")


def _validate(doc: dict) -> None:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.validate(doc, schema)


def test_metadata_canaries_never_enter_map_and_pass_schema(tmp_path: Path) -> None:
    uid = "123e4567-e89b-42d3-a456-426614174000"
    canary_trigger = "prompt prose secret trigger with spaces 9876543210"
    canary_uuid = "token1234567890abcdefNONSPACESECRETVALUE1234567890ABCDEF"
    canary_stop = "stopsecret9876543210ABCDEFGH"
    recs = [
        {
            "type": "user",
            "timestamp": "2026-09-24T14:00:00Z",
            "uuid": uid,
            "message": {"role": "user", "content": "deploy"},
        },
        {
            "type": "system",
            "subtype": "compact_boundary",
            "timestamp": "2026-09-24T14:00:01Z",
            "compactMetadata": {"trigger": canary_trigger, "preTokens": 100},
        },
        {
            "type": "assistant",
            "timestamp": "2026-09-24T14:00:02Z",
            "message": {
                "id": "m1",
                "model": "claude-sonnet-5",
                "stop_reason": canary_stop,
                "usage": {"input_tokens": 10, "output_tokens": 5},
                "content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}],
            },
        },
        {
            "type": "attachment",
            "timestamp": "2026-09-24T14:00:03Z",
            "uuid": canary_uuid,
            "attachment": {"type": "hook_blocking_error", "hookName": "PostToolUse:Bash"},
        },
        {
            "type": "user",
            "timestamp": "2026-09-24T14:00:04Z",
            "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]},
        },
    ]
    doc = _claude_map(tmp_path, recs)
    raw = json.dumps(doc, ensure_ascii=False)
    assert canary_trigger not in raw
    assert canary_uuid not in raw
    assert canary_stop not in raw
    _validate(doc)

    # Legitimate values still survive
    recs[1]["compactMetadata"]["trigger"] = "auto"
    recs[2]["message"]["stop_reason"] = "end_turn"
    recs[3]["uuid"] = uid
    good = _claude_map(tmp_path, recs, "clean.jsonl")
    assert [e.get("trigger") for e in good["events"] if e["kind"] == "compaction"] == ["auto"]
    assert [e.get("stop") for e in good["events"] if e["kind"] == "llm"] == ["end_turn"]
    assert [e.get("srcUuid") for e in good["events"] if e["kind"] == "error"] == [uid]
    _validate(good)


def test_builder_add_central_guard_cleans_default_model_and_meta_stop() -> None:
    t = datetime(2026, 1, 1, tzinfo=UTC)
    prose = "secret prompt words 12345 with spaces"
    root = SpanData(
        span_id="r", trace_id="tr", parent_id=None, name="Session", span_kind="INTERNAL",
        status_code="OK", start_time=t, end_time=t,
        attributes={"llm.model_name": prose},
    )
    turn = SpanData(
        span_id="t", trace_id="tr", parent_id="r", name="Turn 1", span_kind="INTERNAL",
        status_code="OK", start_time=t, end_time=t, attributes={},
    )
    call = SpanData(
        span_id="c", trace_id="tr", parent_id="t", name="Read", span_kind="INTERNAL",
        status_code="OK", start_time=t, end_time=t,
        attributes={"tool.name": "Read", "file.path": "a.py"},
    )
    doc = build_map_from_spans([root, turn, call], session_id="s", agent_tool="cursor")
    assert prose not in json.dumps(doc, ensure_ascii=False)
    assert doc["session"]["models"] == []
    _validate(doc)

    # Cursor "default" still allowed by _safe_label
    root.attributes["llm.model_name"] = "default"
    doc2 = build_map_from_spans([root, turn], session_id="s2", agent_tool="cursor")
    assert doc2["session"]["models"] == ["default"]


@pytest.mark.parametrize(
    ("cmd", "action", "number"),
    [
        ("gh -R acme/api pr merge 42", "pr_merge", 42),
        ("gh --repo=acme/api pr view 123", "pr_view", 123),
        ("gh -Racme/api pr close 7", "pr_close", 7),
        ("gh pr view 99 --json title", "pr_view", 99),
    ],
)
def test_gh_value_options_do_not_shift_subcommand_or_leak_args(tmp_path: Path, cmd: str, action: str, number: int) -> None:
    recs = [
        {"type": "user", "timestamp": "2026-09-10T01:00:00Z", "message": {"role": "user", "content": "pr"}},
        {
            "type": "assistant", "timestamp": "2026-09-10T01:00:01Z",
            "message": {
                "id": "m1", "model": "claude-sonnet-5", "stop_reason": "tool_use",
                "usage": {"input_tokens": 3, "output_tokens": 2},
                "content": [{"type": "tool_use", "id": "c1", "name": "Bash", "input": {"command": cmd}}],
            },
        },
        {
            "type": "user", "timestamp": "2026-09-10T01:00:02Z",
            "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "ok"}]},
        },
    ]
    doc = _claude_map(tmp_path, recs)
    bash = next(e for e in doc["events"] if e.get("tool") == "Bash")
    assert bash["vcs"]["action"] == action
    assert bash["vcs"].get("number") == number


def test_vcs_action_never_emits_raw_argument_string(tmp_path: Path) -> None:
    secret_arg = "TokenArgSecret9876543210"
    recs = [
        {"type": "user", "timestamp": "2026-09-10T01:00:00Z", "message": {"role": "user", "content": "x"}},
        {
            "type": "assistant", "timestamp": "2026-09-10T01:00:01Z",
            "message": {
                "id": "m1", "model": "claude-sonnet-5",
                "usage": {"input_tokens": 3, "output_tokens": 2},
                "content": [
                    {"type": "tool_use", "id": "c1", "name": "Bash", "input": {"command": f"gh {secret_arg}"}},
                    {"type": "tool_use", "id": "c2", "name": "Bash", "input": {"command": "gh -R acme/secret-repo pr merge 42"}},
                ],
            },
        },
        {
            "type": "user", "timestamp": "2026-09-10T01:00:02Z",
            "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "bad"}]},
        },
        {
            "type": "user", "timestamp": "2026-09-10T01:00:03Z",
            "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c2", "content": "Merged pull request #42"}]},
        },
    ]
    doc = _claude_map(tmp_path, recs)
    raw = json.dumps(doc, ensure_ascii=False)
    assert secret_arg not in raw
    merges = [e for e in doc["events"] if e["kind"] == "pr_merge"]
    assert len(merges) == 1
    # Merging a PR emits pr_merge, not the pr_created outcome (format.md: outcome 1 is PR creation).
    assert doc["session"]["outcome"] in ("completed", "verified")
    _validate(doc)
