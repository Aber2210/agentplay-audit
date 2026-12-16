"""Parse a WorkBuddy session transcript into the universal SpanData shape.

WorkBuddy writes one OpenAI-Responses-style JSONL transcript per session, read
IN PLACE (no materialization):

    ~/.workbuddy/projects/<path-slug>/<session-uuid>.jsonl
    ~/.workbuddy-ai/projects/<path-slug>/<session-uuid>.jsonl   (newer builds)

Record shapes (verified against real local transcripts):

    {"id", "timestamp": <epoch-ms int>, "type": "message", "role":
     "user"|"assistant", "content": [{"type": "input_text"|"output_text",
     "text": ...}], "providerData": {"model": ..., "requestModelId": ...},
     "cwd": "..."}
    {"type": "reasoning", "timestamp", "providerData": {...}}          (skipped)
    {"type": "function_call", "timestamp", "name", "callId", "arguments": "<json>"}
    {"type": "function_call_result", "timestamp", "name", "callId",
     "status": "completed"|"error", "output": {"type": "text", "text": ...}}
    {"type": "ai-title", "aiTitle", "sessionId", "cwd"}
    {"type": "file-history-snapshot", ...}                              (skipped)

Unlike every ISO-8601 agent, WorkBuddy stamps epoch-MILLIS on `timestamp`, so
this parser walks the lines itself instead of `parse_jsonl_records` (whose
`_drop_bad_timestamp` would strip the int field).

# Turn boundaries

A `message` record with `role: "user"` opens a turn; `function_call` /
`function_call_result` / `reasoning` / assistant messages belong to the open
turn. Records carry no session id (the file stem IS the session id); the
`ai-title` record carries one plus the model-generated title.
"""

from __future__ import annotations

import json
import logging
import math
from datetime import UTC, datetime

from agentplay._core.code_authorship import extract_edit_evidence
from agentplay._core.ingestion.coding_agent._sources._jsonl_utils import (
    SOURCE_HASH_KEY,
    SOURCE_OFFSET_KEY,
    record_hash,
    source_attrs,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers._common import (
    arg_digest,
    file_path_attribute,
)
from agentplay._core.ingestion.coding_agent.spans import SpanData, TraceData
from agentplay._core.ingestion.coding_agent.tool_taxonomy import aliases_for

logger = logging.getLogger(__name__)

_TRUNCATE = 2000

# Sentinel for "no record carries a time": deterministic across rebuilds.
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

_TOOL_ALIASES: dict[str, str] = aliases_for("workbuddy")


def parse_workbuddy(
    data: bytes,
    trace_id: str,
    user_id: str | None = None,
    project_name: str | None = None,
) -> tuple[TraceData, list[SpanData]]:
    """Parse a WorkBuddy JSONL transcript into a span tree.

    Args:
        data: raw NDJSON bytes of the session transcript.
        trace_id: the source-prefixed session id (`local:workbuddy:<uuid>`).
        user_id: identifier stashed on the root span's `user.id`.
        project_name: project name resolved by `LocalSource` from the records'
            `cwd`; derived here from the transcript when not given.

    Returns:
        `(trace, all_spans)`; empty when no message records parse.
    """
    records = _parse_lines(data)
    # Conversation records only, in file order (append-only transcript).
    events = [
        r
        for r in records
        if r.get("type") in ("message", "function_call", "function_call_result")
    ]

    cwd = ""
    model_name = ""
    ai_title = ""
    for r in records:
        if isinstance(r.get("cwd"), str) and r["cwd"] and not cwd:
            cwd = r["cwd"]
        provider = r.get("providerData") if isinstance(r.get("providerData"), dict) else {}
        for key in ("model", "requestModelName", "requestModelId"):
            if isinstance(provider.get(key), str) and provider[key] and not model_name:
                model_name = provider[key]
        if isinstance(r.get("aiTitle"), str) and r["aiTitle"] and not ai_title:
            ai_title = r["aiTitle"]

    if not project_name and cwd:
        project_name = cwd.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1] or None

    times = [r["_dt"] for r in records if r.get("_dt") is not None]
    session_start = times[0] if times else _EPOCH
    session_end = times[-1] if times else session_start
    if session_end < session_start:
        session_end = session_start

    root_id = f"{trace_id}:root"
    all_spans: list[SpanData] = []
    pending_calls: dict[str, tuple[dict, str, datetime, dict]] = {}

    turn_num = 0
    turn: SpanData | None = None
    turn_output_parts: list[str] = []
    turn_prompt_tokens = 0
    turn_completion_tokens = 0
    turn_cache_read_tokens = 0

    def _close_turn() -> None:
        nonlocal turn, turn_output_parts
        if turn is not None:
            turn.attributes["output.value"] = "\n".join(turn_output_parts)[:_TRUNCATE]
            turn.attributes["llm.token_count.prompt"] = turn_prompt_tokens
            turn.attributes["llm.token_count.completion"] = turn_completion_tokens
            turn.attributes["llm.token_count.cache_read"] = turn_cache_read_tokens
        for call, tool_turn_id, call_ts, call_event in pending_calls.values():
            dangling = _build_tool_span(trace_id, tool_turn_id, call, None, call_ts, call_ts)
            dangling.attributes.update(source_attrs(call_event))
            all_spans.append(dangling)
        pending_calls.clear()
        turn = None
        turn_output_parts = []

    def _open_turn(ts: datetime, input_value: str, src: dict) -> SpanData:
        nonlocal turn_num, turn, turn_prompt_tokens, turn_completion_tokens, turn_cache_read_tokens
        _close_turn()
        turn_num += 1
        turn_prompt_tokens = 0
        turn_completion_tokens = 0
        turn_cache_read_tokens = 0
        turn = SpanData(
            span_id=f"{trace_id}:turn:{turn_num}",
            trace_id=trace_id,
            parent_id=root_id,
            name=f"Turn {turn_num}",
            span_kind="CHAIN",
            status_code="OK",
            start_time=ts,
            end_time=ts,
            attributes={
                "input.value": input_value[:_TRUNCATE],
                "output.value": "",
                "cwd": cwd,
                "llm.token_count.prompt": 0,
                "llm.token_count.completion": 0,
                "llm.token_count.total_billed_prompt": 0,
                "llm.token_count.input_fresh": 0,
                "llm.token_count.cache_read": 0,
                "llm.token_count.cache_write": 0,
                "llm.model_name": model_name,
            },
        )
        turn.attributes.update(source_attrs(src))
        all_spans.append(turn)
        return turn

    for rec in events:
        rtype = rec.get("type")
        ts = rec.get("_dt") or session_start

        if rtype == "message":
            role = rec.get("role")
            if role == "user":
                _open_turn(ts, _content_text(rec.get("content")), rec)
                continue
            if role == "assistant":
                if turn is None:
                    _open_turn(ts, "", rec)
                turn.end_time = ts
                text = _content_text(rec.get("content"))
                if text:
                    turn_output_parts.append(text)
                # Real WorkBuddy records carry no `usage` block (usage lives in a
                # separate `credit-usage` record that holds credits, not tokens),
                # so these stay 0 and the map reports `not recorded` — see the
                # README's supported-agents table. Read anyway: a future version
                # that does record tokens needs no parser change.
                usage = rec.get("usage") if isinstance(rec.get("usage"), dict) else {}
                turn_prompt_tokens += _as_int(usage.get("inputTokens") or usage.get("input_tokens"))
                turn_completion_tokens += _as_int(
                    usage.get("outputTokens") or usage.get("output_tokens")
                )
                turn_cache_read_tokens += _as_int(
                    usage.get("cacheReadTokens") or usage.get("cache_read_input_tokens")
                )
            continue

        if rtype == "function_call":
            if turn is None:
                _open_turn(ts, "", rec)
            turn.end_time = ts
            call_id = rec.get("callId")
            if isinstance(call_id, str) and call_id:
                pending_calls[call_id] = (rec, turn.span_id, ts, rec)
            continue

        # function_call_result
        call_id = rec.get("callId")
        call, tool_turn_id, call_ts, call_event = pending_calls.pop(
            call_id if isinstance(call_id, str) else "",
            (None, turn.span_id if turn else root_id, ts, None),
        )
        if turn is not None:
            turn.end_time = ts
        tool_span = _build_tool_span(trace_id, tool_turn_id, call, rec, call_ts, ts)
        tool_span.attributes.update(source_attrs(call_event or rec))
        all_spans.append(tool_span)

    _close_turn()

    session_signals = {
        "slash_commands": [],
        "skills_used": [],
        "interrupts": {"total": 0, "during_tool_use": 0},
    }
    root_span = SpanData(
        span_id=root_id,
        trace_id=trace_id,
        parent_id=None,
        name="Session",
        span_kind="CHAIN",
        status_code="OK",
        start_time=session_start,
        end_time=session_end,
        attributes={
            "user.id": user_id or "",
            "llm.model_name": model_name,
            "session.id": trace_id,
            "project.name": project_name or "",
            "harness.agent_session_id": trace_id.rsplit(":", 1)[-1],
            "harness.session_signals": json.dumps(session_signals),
            "session.workbuddy.ai_title": ai_title,
        },
    )
    all_spans.insert(0, root_span)

    trace = TraceData(
        trace_id=trace_id,
        start_time=session_start,
        end_time=session_end,
        spans=all_spans,
    )
    return trace, all_spans


def _build_tool_span(trace_id, turn_id, call, result, start, end) -> SpanData:
    """One function_call / function_call_result pair -> a tool span."""
    raw_name = (call or {}).get("name")
    raw_name = raw_name if isinstance(raw_name, str) and raw_name else "unknown"
    tool_name = _TOOL_ALIASES.get(raw_name, raw_name)

    args = (call or {}).get("arguments", {})
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            pass
    if isinstance(args, dict):
        args = _normalize_file_path_arg(args)
    input_value = args if isinstance(args, str) else json.dumps(args)

    output_value = ""
    is_error = False
    if result is not None:
        status = result.get("status")
        is_error = isinstance(status, str) and status not in ("completed", "success", "ok")
        out = result.get("output")
        if isinstance(out, dict):
            out = out.get("text", "")
        output_value = out if isinstance(out, str) else json.dumps(out)

    call_id = (call or {}).get("callId") or f"{turn_id}:{start.isoformat()}:{arg_digest(input_value)}"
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
            "input.value": input_value[:_TRUNCATE],
            "output.value": output_value[:_TRUNCATE],
            **file_path_attribute(args),
        },
    )


def _normalize_file_path_arg(args: dict) -> dict:
    """Alias WorkBuddy's path-ish arg keys to `file_path` (same as kiro)."""
    if "file_path" in args:
        return args
    for key in ("path", "notebook_path", "absolute_path"):
        value = args.get(key)
        if isinstance(value, str) and value:
            return {**args, "file_path": value}
    paths = args.get("paths")
    if isinstance(paths, list) and paths and isinstance(paths[0], str) and paths[0]:
        return {**args, "file_path": paths[0]}
    return args


def _content_text(content: object) -> str:
    """Join the text of content blocks (`input_text` / `output_text` / `text`)."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = []
    for block in content:
        if isinstance(block, dict) and isinstance(block.get("text"), str):
            if block.get("type") in (None, "input_text", "output_text", "text"):
                parts.append(block["text"])
        elif isinstance(block, str):
            parts.append(block)
    return "\n".join(parts)


def _parse_lines(data: bytes) -> list[dict]:
    """Every dict line, stamped with source anchors and a parsed `_dt`.

    Walked manually because WorkBuddy's `timestamp` is epoch-MILLIS —
    `parse_jsonl_records` would delete it as a non-ISO timestamp.
    """
    if isinstance(data, bytes):
        data = data.decode("utf-8", errors="replace").encode("utf-8")
    out: list[dict] = []
    offset = 0
    for raw_line in data.split(b"\n"):
        line_start = offset
        offset += len(raw_line) + 1
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            obj = json.loads(raw_line)
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
            continue
        if not isinstance(obj, dict):
            continue
        obj[SOURCE_HASH_KEY] = record_hash(obj)
        obj[SOURCE_OFFSET_KEY] = line_start
        obj["_dt"] = _ms_to_dt(obj.get("timestamp"))
        out.append(obj)
    return out


def _ms_to_dt(value: object) -> datetime | None:
    """Epoch-millis int/float (or ISO string fallback) -> aware UTC datetime."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        if not math.isfinite(value):
            return None
        try:
            return datetime.fromtimestamp(value / 1000, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str) and value:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
        except ValueError:
            return None
    return None


def _as_int(value: object) -> int:
    """Non-negative int coercion (0 on junk / bool), matching `as_count`."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, int | float):
        if isinstance(value, float) and not math.isfinite(value):
            return 0
        return max(int(value), 0)
    return 0


__all__ = ["parse_workbuddy"]
