"""Tool-call normalization and tool spans for the Cursor store parser."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime

from agentplay._core.ingestion.coding_agent._sources._jsonl_utils import (
    SOURCE_KIND_SQLITE,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers._common import (
    make_tool_span,
    normalize_file_path_arg,
)
from agentplay._core.ingestion.coding_agent.produced import (
    creation_command_attributes,
    creation_output_attributes,
)
from agentplay._core.ingestion.coding_agent.spans import SpanData
from agentplay._core.ingestion.coding_agent.tool_taxonomy import aliases_for

# Raw -> canonical tool names live in the shared table (tool_taxonomy.py).
_TOOL_ALIASES: dict[str, str] = aliases_for("cursor")


def _event_hash(event: dict | None) -> str | None:
    """Content-anchored identity for one raw NDJSON event.

    Cursor's cache file is REGENERATED on every materialization (the whole
    NDJSON is rewritten), so byte offsets are not stable between reads —
    unlike claude-code's append-only JSONL. A canonical-JSON hash of the
    event dict is the stable identity instead: the same message content
    hashes the same regardless of where the rewrite placed it. 16 hex chars
    of sha1 — collision space is per-session (tens to hundreds of events).
    """
    if not isinstance(event, dict):
        return None
    # The parser's own `_ent_*` stamps (the bubble id the synthesizer adds
    # as the row cursor) are not content - stripping them keeps every hash
    # identical to what the same message hashed to before the stamp existed.
    body = {k: v for k, v in event.items() if not (isinstance(k, str) and k.startswith("_ent_"))}
    try:
        canonical = json.dumps(body, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return None
    return hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:16]


def _build_tool_span(
    trace_id: str,
    turn_id: str,
    call: dict | None,
    result: dict | None,
    start: datetime,
    end: datetime,
    row_cursor: str | None = None,
) -> SpanData:
    """One tool-call/tool-result pair -> a tool span.

    Tool names are aliased to the canonical Claude/Codex vocabulary via
    `_TOOL_ALIASES`. Args are normalized with `_normalize_file_path_arg` so the
    builder's `json.loads` of `input.value` sees a `file_path` key in the
    retained prefix.
    """
    raw_name = (call or {}).get("toolName")
    raw_name = raw_name if isinstance(raw_name, str) and raw_name else "unknown"
    tool_name = _TOOL_ALIASES.get(raw_name, raw_name)
    args = (call or {}).get("args", {})
    if isinstance(args, dict):
        args = _normalize_file_path_arg(args)
    input_value = args if isinstance(args, str) else json.dumps(args)

    output_value = ""
    is_error = False
    if result is not None:
        raw_result = result.get("result", "")
        output_value = raw_result if isinstance(raw_result, str) else json.dumps(raw_result)
        is_error = _tool_result_is_error(result)

    call_id = (call or {}).get("toolCallId") or f"{turn_id}:{start.isoformat()}"
    source_attrs: dict = {}
    native_call_id = (call or {}).get("toolCallId")
    if native_call_id:
        # Cursor's own toolCallId — content-anchored, survives the
        # cache rewrite (carried explicitly, same reasoning as claude-code's
        # source.tool_use_id).
        source_attrs["source.tool_call_id"] = str(native_call_id)
    content_hash = _event_hash(call) or _event_hash(result)
    if content_hash is not None:
        source_attrs["source.content_hash"] = content_hash
        source_attrs["source.kind"] = SOURCE_KIND_SQLITE
    if row_cursor:
        source_attrs["source.row_cursor"] = row_cursor
    # Native tool-call IDs repeat across IDE bubbles. The bubble identifies
    # the occurrence while the vendor ID above remains useful for correlation.
    occurrence_id = f"{call_id}:{row_cursor}" if row_cursor else call_id
    command_attrs = creation_command_attributes(input_value, tool_name)
    return make_tool_span(
        trace_id=trace_id,
        turn_id=turn_id,
        call_id=occurrence_id,
        tool_name=tool_name,
        input_value=input_value,
        output_value=output_value,
        start_time=start,
        end_time=end,
        status_code="UNSET" if result is None else ("ERROR" if is_error else "OK"),
        extra_attributes={
            **command_attrs,
            **creation_output_attributes(
                output_value,
                command_attrs.get("pr.create.provider"),
                command_attrs.get("pr.create.repository"),
            ),
            **source_attrs,
        },
    )


def _normalize_file_path_arg(args: dict) -> dict:
    """Alias Cursor's `path`/`paths`/`targetFile`/`relativeWorkspacePath` keys.

    `file_path` is PREPENDED so it survives `input.value`'s truncation on a
    large `edit_file_v2` diff, and the key order preserves precedence over the
    `*_v2` keys used by IDE composer tools.
    """
    return normalize_file_path_arg(
        args,
        keys=("path", "paths", "targetFile", "relativeWorkspacePath"),
        prepend=True,
    )


def _tool_result_is_error(result: dict) -> bool:
    """Best-effort error detection on a tool-result part."""
    status = result.get("status") or result.get("state")
    if isinstance(status, str) and ("error" in status.lower() or "fail" in status.lower()):
        return True
    return result.get("success") is False or bool(result.get("error") or result.get("isError"))
