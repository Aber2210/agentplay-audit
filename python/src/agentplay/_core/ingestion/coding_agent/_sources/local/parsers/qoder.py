"""Parse a Qoder (Alibaba) session transcript into the universal SpanData shape.

Qoder writes one JSONL transcript per session, read IN PLACE (no
materialization). Two layouts exist on disk, both parsed identically:

    CLI:  ~/.qoder/projects/<project>/<session-id>.jsonl
          (+ a sibling `<session-id>-session.json` metadata file)
    IDE:  %AppData%/Qoder/SharedClientCache/cli/projects/*.jsonl   (flat;
          `task-*.session.execution.jsonl` + `-session.json` sidecars)

Record shapes are message records with roles and parts. Observed/community
shapes this parser accepts (all tolerant, unknown parts dropped):

    {"message": {"role": "user", "content": [...] | "..."}}   (nested message)
    {"role": "user", "parts": [{"type": "text", "text": ...}, ...]}
    {"type": "message", "message": {"role": ..., "content": ...}}

Part types handled: `text` parts join the message text; tool-shaped parts
(`tool-invocation` / `tool_use` / `tool_call` with `toolCallId`/`id`,
`toolName`/`name`, `args`/`input`) become tool spans closed by a matching
`tool-result` / `tool_result` part.

The `-session.json` sidecar (`{"id", "title", "working_dir", ...}`) is read by
the INDEXER for cwd/project attribution; the transcript itself carries no cwd.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta

from agentplay._core.code_authorship import extract_edit_evidence
from agentplay._core.ingestion.coding_agent._sources._jsonl_utils import (
    parse_jsonl_records,
    safe_parse_dt,
    source_attrs,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers._common import (
    arg_digest,
    file_path_attribute,
)
from agentplay._core.ingestion.coding_agent.spans import SpanData, TraceData
from agentplay._core.ingestion.coding_agent.tool_taxonomy import aliases_for

logger = logging.getLogger(__name__)

# Sentinel for "this record carries no time": deterministic across rebuilds.
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

_TRUNCATE = 2000

_TOOL_ALIASES: dict[str, str] = aliases_for("qoder")

_TOOL_CALL_TYPES = frozenset({"tool-invocation", "tool_invocation", "tool_use", "tool_call"})
_TOOL_RESULT_TYPES = frozenset({"tool-result", "tool_result", "tool_response"})


def parse_qoder(
    data: bytes,
    trace_id: str,
    user_id: str | None = None,
    project_name: str | None = None,
) -> tuple[TraceData, list[SpanData]]:
    """Parse a Qoder JSONL transcript into a span tree.

    Args:
        data: raw NDJSON bytes of the session transcript.
        trace_id: the source-prefixed session id (`local:qoder:<session-id>`).
        user_id: identifier stashed on the root span's `user.id`.
        project_name: project name resolved by `LocalSource` from the
            `-session.json` sidecar's `working_dir`.

    Returns:
        `(trace, all_spans)`; empty when no message records parse.
    """
    records = parse_jsonl_records(data)
    messages = [r for r in records if _role_of(r) is not None]
    if not messages:
        return _empty(trace_id)

    # Timestamps: per-record `timestamp`/`createdAt` ISO; else the epoch
    # sentinel, never the wall clock — a parse whose output depends on when it
    # ran cannot be rebuilt deterministically (`content_hash` would move on
    # every run and the session would look "changed" forever).
    times = [_rec_time(r) for r in messages]
    have_times = any(t is not None for t in times)
    session_start = next((t for t in times if t is not None), None) or _EPOCH
    session_end = next((t for t in reversed(times) if t is not None), None) or session_start
    if session_end < session_start:
        session_end = session_start
    step = (
        (session_end - session_start) / max(len(messages) - 1, 1) if have_times else timedelta(0)
    )

    root_id = f"{trace_id}:root"
    all_spans: list[SpanData] = []
    pending_calls: dict[str, tuple[dict, str, datetime, dict]] = {}

    turn_num = 0
    turn: SpanData | None = None
    turn_output_parts: list[str] = []

    def _ts(index: int) -> datetime:
        return times[index] or session_start + step * index

    def _close_turn() -> None:
        nonlocal turn, turn_output_parts
        if turn is not None:
            turn.attributes["output.value"] = "\n".join(turn_output_parts)[:_TRUNCATE]
        for call, tool_turn_id, call_ts, call_event in pending_calls.values():
            dangling = _build_tool_span(trace_id, tool_turn_id, call, None, call_ts, call_ts)
            dangling.attributes.update(source_attrs(call_event))
            all_spans.append(dangling)
        pending_calls.clear()
        turn = None
        turn_output_parts = []

    def _open_turn(ts: datetime, input_value: str, src: dict) -> SpanData:
        nonlocal turn_num, turn
        _close_turn()
        turn_num += 1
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
                "cwd": "",
                # Qoder CLI transcripts are credit-billed: no token counts.
                "llm.token_count.prompt": 0,
                "llm.token_count.completion": 0,
                "llm.model_name": "",
            },
        )
        turn.attributes.update(source_attrs(src))
        all_spans.append(turn)
        return turn

    for index, rec in enumerate(messages):
        ts = _ts(index)
        role = _role_of(rec)
        parts = _parts_of(rec)

        if role == "user":
            _open_turn(ts, _parts_text(parts), rec)
            continue

        if turn is None:
            _open_turn(ts, "", rec)
        turn.end_time = ts

        text = _parts_text(parts)
        if text:
            turn_output_parts.append(text)

        for part in parts:
            if not isinstance(part, dict):
                continue
            ptype = str(part.get("type") or "")
            if ptype in _TOOL_CALL_TYPES or ("toolName" in part or ("name" in part and "input" in part and "type" not in part)):
                call = {
                    "id": part.get("toolCallId") or part.get("tool_call_id") or part.get("id"),
                    "name": part.get("toolName") or part.get("tool_name") or part.get("name"),
                    "input": part.get("args") if part.get("args") is not None else part.get("input"),
                }
                call_id = call["id"] if isinstance(call["id"], str) and call["id"] else ""
                if call_id:
                    pending_calls[call_id] = (call, turn.span_id, ts, rec)
                else:
                    span = _build_tool_span(trace_id, turn.span_id, call, None, ts, ts)
                    span.attributes.update(source_attrs(rec))
                    all_spans.append(span)
            elif ptype in _TOOL_RESULT_TYPES:
                call_id = part.get("toolCallId") or part.get("tool_call_id") or part.get("tool_use_id") or part.get("id")
                call, tool_turn_id, call_ts, call_event = pending_calls.pop(
                    call_id if isinstance(call_id, str) else "",
                    (None, turn.span_id, ts, None),
                )
                is_error = part.get("is_error") is True or part.get("state") == "error"
                result = {
                    "status": "completed",
                    "output": _parts_text(part.get("output") if "output" in part else part),
                    "is_error": is_error,
                }
                span = _build_tool_span(trace_id, tool_turn_id, call, result, call_ts, ts)
                span.attributes.update(source_attrs(call_event or rec))
                all_spans.append(span)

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
            "llm.model_name": "",
            "session.id": trace_id,
            "project.name": project_name or "",
            "harness.agent_session_id": trace_id.rsplit(":", 1)[-1],
            "harness.session_signals": json.dumps(session_signals),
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
    raw_name = (call or {}).get("name")
    raw_name = raw_name if isinstance(raw_name, str) and raw_name else "unknown"
    tool_name = _TOOL_ALIASES.get(raw_name, raw_name)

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
            "input.value": input_value[:_TRUNCATE],
            "output.value": output_value[:_TRUNCATE],
            **file_path_attribute(args),
        },
    )


def _role_of(rec: dict) -> str | None:
    """The record's role, nested or top-level; None for non-message records."""
    message = rec.get("message")
    if isinstance(message, dict) and isinstance(message.get("role"), str):
        return message["role"]
    role = rec.get("role")
    return role if isinstance(role, str) else None


def _parts_of(rec: dict) -> list:
    """The record's parts/content, nested or top-level."""
    message = rec.get("message")
    for container in (message if isinstance(message, dict) else None, rec):
        if container is None:
            continue
        for key in ("parts", "content"):
            value = container.get(key)
            if isinstance(value, list):
                return value
            if isinstance(value, str) and value:
                return [{"type": "text", "text": value}]
    return []


def _parts_text(parts: object) -> str:
    if isinstance(parts, str):
        return parts
    out = []
    for part in parts if isinstance(parts, list) else []:
        if isinstance(part, str):
            out.append(part)
        elif isinstance(part, dict) and isinstance(part.get("text"), str) and (
            part.get("type") in (None, "text")
        ):
            out.append(part["text"])
    return "\n".join(out)


def _rec_time(rec: dict) -> datetime | None:
    """A record's timestamp: ISO string, or epoch seconds/milliseconds.

    Qoder writes ISO strings, but the IDE's sidecar copies sometimes carry raw
    epoch numbers; dropping those silently shifted every message to the epoch.
    """
    for key in ("timestamp", "createdAt", "created_at", "time"):
        value = rec.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, int | float):
            seconds = value / 1000 if abs(value) > 1e11 else value
            try:
                return datetime.fromtimestamp(seconds, tz=UTC)
            except (OverflowError, OSError, ValueError):
                continue
        dt = safe_parse_dt(value)
        if dt is not None:
            return dt
    return None


def _empty(trace_id: str) -> tuple[TraceData, list[SpanData]]:
    return TraceData(trace_id=trace_id, start_time=_EPOCH, end_time=_EPOCH), []


__all__ = ["parse_qoder"]
