"""Shared Claude Code record helpers used by both Claude readers."""

from __future__ import annotations

from agentplay._core.ingestion.coding_agent.claude_common import (
    decode_claude_line,
    numeric_usage,
    sanitize_claude_usage,
)


def test_decode_claude_line_rejects_non_object_and_bad_json() -> None:
    assert decode_claude_line('{"type": "user"}') == {"type": "user"}
    assert decode_claude_line("[1, 2]") is None
    assert decode_claude_line("null") is None
    assert decode_claude_line("{broken") is None


def test_numeric_usage_keeps_numbers_and_rejects_bools() -> None:
    assert numeric_usage({"input_tokens": 3, "output_tokens": 1.5, "bad": "x", "flag": True}) == {
        "input_tokens": 3,
        "output_tokens": 1.5,
    }
    assert numeric_usage("not a dict") == {}


def test_sanitize_claude_usage_drops_wrong_typed_counts_in_place() -> None:
    usage = {
        "input_tokens": 10,
        "output_tokens": "11",
        "cache_read_input_tokens": True,
        "cache_creation": {"ephemeral_5m_input_tokens": 7, "bad": "x"},
        "server_tool_use": {"web_search_requests": "1"},
        "speed": "fast",
    }
    sanitize_claude_usage(usage)
    assert usage == {
        "input_tokens": 10,
        "cache_creation": {"ephemeral_5m_input_tokens": 7},
        "server_tool_use": {},
        "speed": "fast",
    }
