"""Small shared helpers for the per-agent parsers.

Only the pieces that were byte-identical (or would drift) across every parser
live here: the argument digest used to keep tool span ids unique, and the
pre-truncation `file_path` stamp the builder falls back to when `input.value`
was cut mid-JSON.
"""

from __future__ import annotations

import hashlib
import json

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
    from agentplay._core.code_authorship import extract_edit_evidence
    from agentplay._core.ingestion.coding_agent.spans import SpanData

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
    return SpanData(
        span_id=f"{trace_id}:tool:{call_id}",
        trace_id=trace_id,
        parent_id=turn_id,
        name=tool_name,
        span_kind="CHAIN",
        status_code="ERROR" if is_error else "OK" if result is not None else "UNSET",
        start_time=start,
        end_time=end,
        attributes={
            "tool.name": tool_name,
            "code.edit_evidence": extract_edit_evidence(
                tool_name, input_value, successful=result is not None and not is_error
            ),
            "input.value": input_value[:TRUNCATE],
            "output.value": output_value[:TRUNCATE],
            **file_path_attribute(args),
        },
    )


__all__ = ["TRUNCATE", "arg_digest", "build_tool_span", "file_path_attribute"]
