"""Small shared helpers for the per-agent parsers.

Only the pieces that were byte-identical (or would drift) across every parser
live here: the argument digest used to keep tool span ids unique, and the
pre-truncation `file_path` stamp the builder falls back to when `input.value`
was cut mid-JSON.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

# Cap on a single span attribute string (input/value/output); every parser
# truncates at the same width so stored maps stay bounded.
TRUNCATE = 2000


def arg_digest(value: str, length: int = 8) -> str:
    """Short, deterministic digest of a tool call's argument blob.

    Used in a span id where the transcript gives no call id: two calls to the
    same tool in the same second then stay distinct, without a counter that
    would renumber spans on every rebuild and change `content_hash`.
    """
    return hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()[:length]


def finite_int(value: object) -> int:
    """Coerce a numeric token/count field to a non-negative int (0 on bool/NaN/inf/junk).

    ``json.loads`` accepts non-standard ``NaN``/``Infinity`` tokens by default; a bare
    ``int(value)`` after only an ``isinstance`` check raises ``ValueError``/``OverflowError``
    and loses the whole session's parse. Strings are deliberately NOT parsed here
    (callers that want string parsing use ``as_count``).
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    if isinstance(value, float) and not math.isfinite(value):
        return 0
    try:
        return max(int(value), 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def file_path_attribute(args: object) -> dict[str, str]:
    """`{"file_path": ...}` when the call carries a path, else `{}`.

    Stamped onto the span *before* `input.value` is truncated so the builder can
    resolve the touched file even when the truncated JSON no longer parses.
    """
    if not isinstance(args, dict):
        return {}
    for key in ("file_path", "notebook_path", "path"):
        value = args.get(key)
        if isinstance(value, str) and value:
            return {"file_path": value}
    return {}


def _first_path(value: object) -> str | None:
    if isinstance(value, str):
        return value or None
    if isinstance(value, list) and value and isinstance(value[0], str) and value[0]:
        return value[0]
    return None


def normalize_file_path_arg(
    args: dict,
    *,
    keys: tuple[str, ...],
    prepend: bool = False,
    fallback: str | None = None,
) -> dict:
    """Alias one agent's file-path arg key(s) to `file_path` (shared helper).

    Every parser keys the touched file differently (`path`, `paths`,
    `filePath`, `AbsolutePath`, ...). The shared `file_paths.py` extractor only
    matches `file_path`, so each parser declares its own key order here. A key
    may hold a string or a list whose first string entry is used. Purely
    additive: only fills `file_path` when absent, never mutates or removes the
    original key. `prepend=True` puts the alias FIRST so it survives the
    2,000-char `input.value` truncation.
    """
    if not isinstance(args, dict) or "file_path" in args:
        return args
    for key in keys:
        value = _first_path(args.get(key))
        if value:
            return {"file_path": value, **args} if prepend else {**args, "file_path": value}
    if fallback:
        return {"file_path": fallback, **args} if prepend else {**args, "file_path": fallback}
    return args


def make_tool_span(
    *,
    trace_id: str,
    turn_id: str,
    call_id: str,
    tool_name: str,
    input_value: str,
    output_value: str,
    start_time: Any,
    end_time: Any,
    status_code: str,
    edit_successful: bool,
    edit_tool_name: str | None = None,
    args_for_path: object = None,
    span_kind: str = "CHAIN",
    extra_attributes: dict[str, Any] | None = None,
) -> Any:
    """Build a tool `SpanData` from already-extracted parser fields.

    Single home for the skeleton every parser shares: truncate input/output,
    stamp edit evidence and (when requested) the pre-truncation `file_path`,
    then wrap into a tool span. Per-agent quirks (name vocabulary, result
    shape, ids) stay in the calling parser.
    """
    from agentplay._core.code_authorship import extract_edit_evidence
    from agentplay._core.ingestion.coding_agent.spans import SpanData

    attributes: dict[str, Any] = {
        "tool.name": tool_name,
        "code.edit_evidence": extract_edit_evidence(
            edit_tool_name or tool_name, input_value, successful=edit_successful
        ),
        "input.value": input_value[:TRUNCATE],
    }
    if extra_attributes:
        attributes.update(extra_attributes)
    attributes["output.value"] = output_value[:TRUNCATE]
    if args_for_path is not None:
        attributes.update(file_path_attribute(args_for_path))
    return SpanData(
        span_id=f"{trace_id}:tool:{call_id}",
        trace_id=trace_id,
        parent_id=turn_id,
        name=tool_name,
        span_kind=span_kind,
        status_code=status_code,
        start_time=start_time,
        end_time=end_time,
        attributes=attributes,
    )


def build_tool_span(
    trace_id: str,
    turn_id: str,
    call: dict | None,
    result: dict | None,
    start,
    end,
    *,
    aliases: dict[str, str],
):
    """One tool call (+ optional result) -> a SpanData, for the JSONL-style parsers.

    Shared by the qoder and zed parsers, which are structurally identical here:
    alias the tool name, normalize args to a JSON string, fall back to a digest
    for the span id when the transcript carries no call id, and stamp file_path
    before truncating input.value.
    """
    raw_name = (call or {}).get("name")
    raw_name = raw_name if isinstance(raw_name, str) and raw_name else "unknown"
    tool_name = aliases.get(raw_name, raw_name)

    args = (call or {}).get("input", {})
    if not isinstance(args, dict):
        args = {"input": args}
    input_value = args if isinstance(args, str) else json.dumps(args)

    output_value = (result or {}).get("output", "")
    if not isinstance(output_value, str):
        output_value = json.dumps(output_value)
    is_error = bool((result or {}).get("is_error"))

    call_id = (call or {}).get("id") or f"{turn_id}:{start.isoformat()}:{arg_digest(input_value)}"
    return make_tool_span(
        trace_id=trace_id,
        turn_id=turn_id,
        call_id=call_id,
        tool_name=tool_name,
        input_value=input_value,
        output_value=output_value,
        start_time=start,
        end_time=end,
        status_code="ERROR" if is_error else "OK" if result is not None else "UNSET",
        edit_successful=result is not None and not is_error,
        args_for_path=args,
    )


__all__ = [
    "TRUNCATE",
    "arg_digest",
    "build_tool_span",
    "finite_int",
    "file_path_attribute",
    "make_tool_span",
    "normalize_file_path_arg",
]
