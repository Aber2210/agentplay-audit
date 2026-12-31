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
    `filePath`, `AbsolutePath`, ...). The map builder's `input.value` reader
    looks for `file_path` among other keys, so each parser declares its own key
    order here. A key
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


def make_compaction_span(
    *,
    trace_id: str,
    parent_id: str,
    start_time: Any,
    seq: int,
    trigger: str | None = None,
    pre_tokens: int | None = None,
    post_tokens: int | None = None,
) -> Any:
    """Build a root-level compaction marker span (never a turn's child).

    Carries only the ``compaction`` marker plus optional token counts/trigger;
    prompt/summary text never enters span attributes. ``build_map_from_spans``
    turns these spans into ``kind="compaction"`` map events.
    """
    from agentplay._core.ingestion.coding_agent.spans import SpanData

    attributes: dict[str, Any] = {"compaction": True}
    if trigger in ("auto", "manual"):
        attributes["compaction.trigger"] = trigger
    if isinstance(pre_tokens, int) and not isinstance(pre_tokens, bool) and pre_tokens >= 0:
        attributes["preTokens"] = pre_tokens
    if isinstance(post_tokens, int) and not isinstance(post_tokens, bool) and post_tokens >= 0:
        attributes["postTokens"] = post_tokens
    return SpanData(
        span_id=f"{trace_id}:compaction:{seq}",
        trace_id=trace_id,
        parent_id=parent_id,
        name="Compaction",
        span_kind="CHAIN",
        status_code="OK",
        start_time=start_time,
        end_time=start_time,
        attributes=attributes,
    )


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
    args_for_path: object = None,
    span_kind: str = "CHAIN",
    extra_attributes: dict[str, Any] | None = None,
) -> Any:
    """Build a tool `SpanData` from already-extracted parser fields.

    Single home for the skeleton every parser shares: truncate input/output,
    stamp the pre-truncation `file_path` when `args_for_path` is given, then
    wrap into a tool span. Per-agent quirks (name vocabulary, result shape,
    ids) stay in the calling parser.
    """
    from agentplay._core.ingestion.coding_agent.spans import SpanData

    attributes: dict[str, Any] = {
        "tool.name": tool_name,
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
        args_for_path=args,
    )


def parts_text(content: object) -> str:
    """Join the text of string parts and `{"type": "text"|absent, "text": str}` blocks."""
    if isinstance(content, str):
        return content
    out: list[str] = []
    for part in content if isinstance(content, list) else []:
        if isinstance(part, str):
            out.append(part)
        elif isinstance(part, dict) and isinstance(part.get("text"), str) and (
            part.get("type") in (None, "text")
        ):
            out.append(part["text"])
    return "\n".join(out)


def tool_span_with_source(
    trace_id: str,
    turn_id: str,
    call: dict | None,
    result: dict | None,
    start,
    end,
    *,
    aliases: dict[str, str],
    src_record: dict | None,
    source_kind: str = "jsonl",
):
    """`build_tool_span` plus a consistent `source_attrs` anchor on every tool span."""
    from agentplay._core.ingestion.coding_agent._sources._jsonl_utils import source_attrs

    span = build_tool_span(trace_id, turn_id, call, result, start, end, aliases=aliases)
    span.attributes.update(source_attrs(src_record, kind=source_kind))
    return span


class PendingToolCalls:
    """Pending tool-call table shared by the qoder and zed parsers.

    Stores each call's owning turn span id, start time and source record/part so
    matched results, id-less results and end-of-turn dangling calls all anchor
    consistently and carry valid source attributes.
    """

    def __init__(self) -> None:
        self._calls: dict[str, tuple[dict, str, Any, dict]] = {}

    def put(self, call_id: str, call: dict, turn_id: str, ts: Any, event: dict) -> None:
        if call_id:
            self._calls[call_id] = (call, turn_id, ts, event)

    def pop(
        self, call_id: object, default_turn_id: str, default_ts: Any
    ) -> tuple[dict | None, str, Any, dict | None]:
        key = call_id if isinstance(call_id, str) else ""
        return self._calls.pop(key, (None, default_turn_id, default_ts, None))

    def drain(self) -> list[tuple[dict, str, Any, dict]]:
        items = list(self._calls.values())
        self._calls.clear()
        return items

    def flush_dangling(
        self, trace_id: str, *, aliases: dict[str, str], source_kind: str = "jsonl"
    ) -> list[Any]:
        return [
            tool_span_with_source(
                trace_id, turn_id, call, None, call_ts, call_ts,
                aliases=aliases, src_record=call_event, source_kind=source_kind,
            )
            for call, turn_id, call_ts, call_event in self.drain()
        ]


__all__ = [
    "TRUNCATE",
    "PendingToolCalls",
    "arg_digest",
    "build_tool_span",
    "file_path_attribute",
    "finite_int",
    "make_tool_span",
    "normalize_file_path_arg",
    "parts_text",
    "tool_span_with_source",
]
