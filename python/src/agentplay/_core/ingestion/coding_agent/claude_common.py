"""Shared Claude Code transcript primitives for both Claude readers.

Claude Code JSONL is parsed in two places: the shared span parser
(``parsers/claude_code.py``) and the replay map reader
(``builder._read_claude_transcript``). They serve different outputs, but the
line decoding and usage-field cleaning must agree; this module is the single
home for those primitives so cleaning and billing-shaped fields cannot drift
between the two.
"""

from __future__ import annotations

import json
from typing import Any

CLAUDE_USAGE_COUNT_KEYS = (
    "input_tokens",
    "output_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
)
_CLAUDE_USAGE_NESTED_KEYS = ("cache_creation", "server_tool_use")


def decode_claude_line(line: str) -> dict[str, Any] | None:
    """Decode one JSONL line into a dict, or None for invalid/non-object input.

    Guards ValueError (including JSONDecodeError), TypeError and RecursionError
    so one hostile line can never take a session's parse down.
    """
    try:
        obj = json.loads(line)
    except (ValueError, TypeError, RecursionError):
        return None
    return obj if isinstance(obj, dict) else None


def sanitize_claude_usage(usage: dict) -> None:
    """Drop wrong-typed Claude usage counters in place (span-parser contract).

    Token counts must be exact ints (bools and floats are dropped); nested
    ``cache_creation`` / ``server_tool_use`` maps are cleaned the same way.
    """
    for key in CLAUDE_USAGE_COUNT_KEYS:
        if key in usage and type(usage[key]) is not int:
            del usage[key]
    for key in _CLAUDE_USAGE_NESTED_KEYS:
        nested = usage.get(key)
        if isinstance(nested, dict):
            for count in [k for k, v in nested.items() if type(v) is not int]:
                del nested[count]
        elif key in usage:
            del usage[key]


def numeric_usage(usage: object) -> dict[str, int | float]:
    """Numeric top-level usage counters for the map reader (bools rejected)."""
    if not isinstance(usage, dict):
        return {}
    return {
        k: v
        for k, v in usage.items()
        if isinstance(v, (int, float)) and not isinstance(v, bool)
    }
