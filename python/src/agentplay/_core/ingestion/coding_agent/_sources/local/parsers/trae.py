"""Parse a synthesized Trae (ByteDance IDE) NDJSON transcript into SpanData.

Trae keeps its agent conversations in an encrypted (`SQLCipher`) SQLite store
or in per-workspace `state.vscdb` blobs — never as plain JSONL — so
:mod:`agentplay.materialize` decodes the readable source (the
`memento/icube-ai-agent-storage` key of each
`User/workspaceStorage/<hash>/state.vscdb`) into one NDJSON transcript per
session under ``~/.agentplay/cache/trae/``:

    {"type": "trae_session", "id": ..., "title": ..., "createdAt": <ISO>,
     "updatedAt": <ISO>, "workspacePath": "..." | null}
    {"timestamp": <ISO>, "payload": {"type": "user", "content": ...}}
    {"timestamp": <ISO>, "payload": {"type": "assistant", "content": ...}}
    {"timestamp": <ISO>, "payload": {"type": "tool_call", "toolName": ...,
     "args": {...}, "status": "done"}}

The payload shape mirrors Kiro's, with one simplification: Trae's memento blob
records plan items WITHOUT their results (the guideline's `planItems` carry a
`toolName` + `thought` and nothing else), so a tool_call closes immediately —
`status: "done"` marks it OK — and no tool_result events exist.

Trae's own timestamps are millisecond epochs on the blob; the materializer
converts them to ISO 8601, so span times are the true wall clock.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime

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

_TRUNCATE = 2000

# Sentinel for "this record carries no time": deterministic across rebuilds.
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

_TOOL_ALIASES: dict[str, str] = aliases_for("trae")


def parse_trae(
    data: bytes,
    trace_id: str,
    user_id: str | None = None,
    project_name: str | None = None,
) -> tuple[TraceData, list[SpanData]]:
    """Parse a synthesized Trae NDJSON transcript into a span tree.

    Args:
        data: raw NDJSON bytes — `trae_session` header line, then event lines.
        trace_id: the source-prefixed session id (`local:trae:<session-id>`).
        user_id: identifier stashed on the root span's `user.id`.
        project_name: project name resolved by `LocalSource` (from the
            header's `workspacePath`); derived from that path here when not
            given.

    Returns:
        `(trace, all_spans)`; empty when the header is missing/malformed or
        there are no events.
    """
    lines = parse_jsonl_records(data)
    if not lines or lines[0].get("type") != "trae_session":
        return _empty(trace_id)

    header = lines[0]
    events = [line for line in lines[1:] if isinstance(line.get("payload"), dict)]
    if not events:
        return _empty(trace_id)
    # The materializer writes timestamp-sorted; don't trust it — turn assembly
    # depends on order. Parse before sorting: comparing ISO strings puts a
    # missing timestamp ("") first and orders mixed offsets by digit, not time.
    events.sort(key=lambda e: safe_parse_dt(e.get("timestamp")) or _EPOCH)

    cwd = _header_cwd(header)
    if not project_name and cwd:
        project_name = cwd.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1] or None

    session_start = safe_parse_dt(header.get("createdAt")) or _first_event_time(events) or _EPOCH
    session_end = safe_parse_dt(header.get("updatedAt")) or _last_event_time(events)
    if session_end < session_start:
        session_end = _last_event_time(events) or session_start
    if session_end < session_start:
        session_end = session_start

    root_id = f"{trace_id}:root"
    all_spans: list[SpanData] = []

    turn_num = 0
    turn: SpanData | None = None
    turn_output_parts: list[str] = []

    def _close_turn() -> None:
        nonlocal turn, turn_output_parts
        if turn is not None:
            turn.attributes["output.value"] = "\n".join(turn_output_parts)[:_TRUNCATE]
        turn = None
        turn_output_parts = []

    def _open_turn(ts, input_value: str, src: dict) -> SpanData:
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
                "cwd": cwd,
                # Trae's memento blob records no token counts.
                "llm.token_count.prompt": 0,
                "llm.token_count.completion": 0,
                "llm.model_name": "",
            },
        )
        turn.attributes.update(source_attrs(src))
        all_spans.append(turn)
        return turn

    for seq, event in enumerate(events):
        payload = event["payload"]
        ptype = payload.get("type")
        ts = safe_parse_dt(event.get("timestamp")) or session_start

        if ptype == "user":
            _open_turn(ts, payload.get("content") if isinstance(payload.get("content"), str) else "", event)
            continue

        if ptype == "assistant":
            if turn is None:
                _open_turn(ts, "", event)
            turn.end_time = ts
            content = payload.get("content")
            if isinstance(content, str) and content:
                turn_output_parts.append(content)
            continue

        if ptype == "tool_call":
            if turn is None:
                _open_turn(ts, "", event)
            turn.end_time = ts
            all_spans.append(_build_tool_span(trace_id, turn.span_id, payload, ts, event, seq))
            continue

        # Unknown payload type: dropped (the materializer only writes the
        # three types above, so reaching this means a synthesizer change).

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
            "harness.agent_session_id": str(header.get("id") or ""),
            "harness.session_signals": json.dumps(session_signals),
            "session.trae.title": str(header.get("title") or ""),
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


def _build_tool_span(trace_id, turn_id, payload, start, event, seq: int = 0):
    raw_name = payload.get("toolName")
    raw_name = raw_name if isinstance(raw_name, str) and raw_name else "unknown"
    tool_name = _TOOL_ALIASES.get(raw_name, raw_name)

    args = payload.get("args")
    if not isinstance(args, dict):
        args = {}
    input_value = json.dumps(args)

    done = payload.get("status") in (None, "done", "completed", "success")
    return SpanData(
        # Every plan item of one message shares a timestamp and there is no call
        # id, so the event index is what keeps the ids distinct — including for
        # two identical calls in the same second, which a digest cannot split.
        span_id=f"{trace_id}:tool:{raw_name}:{start.isoformat()}:{seq}:{arg_digest(input_value)}",
        trace_id=trace_id,
        parent_id=turn_id,
        name=tool_name,
        span_kind="CHAIN",
        status_code="OK" if done else "UNSET",
        start_time=start,
        end_time=start,
        attributes={
            "tool.name": tool_name,
            "code.edit_evidence": extract_edit_evidence(tool_name, input_value, successful=done),
            "input.value": input_value[:_TRUNCATE],
            "output.value": "",
            **file_path_attribute(args),
        },
    )


def _header_cwd(header: dict) -> str:
    path = header.get("workspacePath")
    return path.rstrip("/") if isinstance(path, str) and path else ""


def _first_event_time(events: list[dict]):
    for event in events:
        dt = safe_parse_dt(event.get("timestamp"))
        if dt is not None:
            return dt
    return None


def _last_event_time(events: list[dict]):
    for event in reversed(events):
        dt = safe_parse_dt(event.get("timestamp"))
        if dt is not None:
            return dt
    return None


def _empty(trace_id: str) -> tuple[TraceData, list[SpanData]]:
    epoch = safe_parse_dt("1970-01-01T00:00:00Z")
    assert epoch is not None
    return TraceData(trace_id=trace_id, start_time=epoch, end_time=epoch), []


__all__ = ["parse_trae"]
