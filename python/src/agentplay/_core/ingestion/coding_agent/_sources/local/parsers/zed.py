"""Parse a Zed (editor) agent conversation into the universal SpanData shape.

Zed's Agent Panel persists one JSON DOCUMENT per conversation, read IN PLACE
(no materialization):

    macOS    ~/Library/Application Support/Zed/conversations/*.json
    Linux    ~/.local/share/zed/conversations/*.json
    Windows  %LocalAppData%\\Zed\\conversations\\*.json

Newer builds write Agent Panel threads to a sibling `threads/` directory with
the same document shape, so the indexer walks both. Verified top-level shape:

    {"id": ..., "summary": "...", "title": "...", "model": "...",
     "updated_at": ISO, "created_at": ISO,
     "messages": [{"role": "user"|"assistant"|"system"|"tool",
                   "content": <str | [part, ...]>}, ...]}

Parts are tolerant: `{"type": "text", "text"}` is conversation text,
`{"type": "thinking"}` is reasoning, and tool-shaped parts (`tool_use` /
`tool_invocation` with `id`/`name`/`input`, `tool_result`) become tool spans.
Unknown parts are dropped, not fatal.

A conversation file is NOT JSONL — the whole document is pretty-printed — so
`detect_agent` cannot sniff it; the indexer confirms the shape directly (same
division of labour as Copilot-in-VS-Code `.json`). This parser therefore also
accepts the JSONL fallback defensively.

# Timestamps

Legacy contexts recorded no per-message timestamps; threads may. When no
per-message stamps exist the conversation is spread evenly between the
document's `created_at` and `updated_at` (or degenerated to a single instant
when neither exists).
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta

from agentplay._core.code_authorship import extract_edit_evidence
from agentplay._core.ingestion.coding_agent._sources._jsonl_utils import (
    SOURCE_KIND_JSON_DOC,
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

_TOOL_ALIASES: dict[str, str] = aliases_for("zed")

_TOOL_CALL_TYPES = frozenset({"tool_use", "tool_invocation", "tool_call", "tool"})
_TOOL_RESULT_TYPES = frozenset({"tool_result", "tool_response"})


def parse_zed(
    data: bytes,
    trace_id: str,
    user_id: str | None = None,
    project_name: str | None = None,
) -> tuple[TraceData, list[SpanData]]:
    """Parse a Zed conversation JSON document into a span tree.

    Args:
        data: raw bytes of the conversation file (one JSON document; a JSONL
            fallback is accepted defensively).
        trace_id: the source-prefixed session id (`local:zed:<file stem>`).
        user_id: identifier stashed on the root span's `user.id`.
        project_name: project name resolved by `LocalSource`; Zed conversation
            files record no workspace, so this usually stays None.

    Returns:
        `(trace, all_spans)`; empty when the document has no messages.
    """
    doc, messages = _load_document(data)
    if not messages:
        return _empty(trace_id)

    doc_start = _doc_time(doc, ("created_at", "created", "started_at"))
    doc_end = _doc_time(doc, ("updated_at", "updated", "modified_at"))
    model_name = doc.get("model") if isinstance(doc.get("model"), str) else ""
    summary = doc.get("summary") if isinstance(doc.get("summary"), str) else ""

    # Per-message timestamps when present; otherwise spread evenly.
    explicit = [
        _msg_time(m) for m in messages
    ]
    have_times = any(t is not None for t in explicit)
    if have_times and doc_start is None:
        doc_start = next(t for t in explicit if t is not None)
    if have_times and doc_end is None:
        doc_end = next((t for t in reversed(explicit) if t is not None), doc_start)
    # No timestamp anywhere: the epoch sentinel, never the wall clock, so a
    # rebuild of the same file produces the same document.
    session_start = doc_start or _EPOCH
    session_end = doc_end or session_start
    if session_end < session_start:
        session_end = session_start
    span_count = max(len(messages) - 1, 1)
    step = (session_end - session_start) / span_count if span_count else timedelta(0)

    root_id = f"{trace_id}:root"
    all_spans: list[SpanData] = []
    pending_calls: dict[str, tuple[dict, str, datetime, dict]] = {}

    turn_num = 0
    turn: SpanData | None = None
    turn_output_parts: list[str] = []

    def _ts(index: int) -> datetime:
        if explicit[index] is not None:
            return explicit[index]
        return session_start + step * index

    def _close_turn() -> None:
        nonlocal turn, turn_output_parts
        if turn is not None:
            turn.attributes["output.value"] = "\n".join(turn_output_parts)[:_TRUNCATE]
        for call, tool_turn_id, call_ts, _part in pending_calls.values():
            dangling = _build_tool_span(trace_id, tool_turn_id, call, None, call_ts, call_ts)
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
                # Zed conversation documents record no token counts.
                "llm.token_count.prompt": 0,
                "llm.token_count.completion": 0,
                "llm.model_name": model_name,
            },
        )
        turn.attributes.update(source_attrs(src, kind=SOURCE_KIND_JSON_DOC))
        all_spans.append(turn)
        return turn

    for index, message in enumerate(messages):
        ts = _ts(index)
        role = str(message.get("role") or "")
        if role == "user":
            _open_turn(ts, _parts_text(message.get("content")), message)
            continue
        if role == "system":
            continue
        if role == "tool":
            # A standalone tool-output message: close any matching call.
            part = message.get("content")
            call_id = None
            if isinstance(part, dict):
                call_id = part.get("tool_call_id") or part.get("id")
            elif isinstance(part, list):
                for block in part:
                    if isinstance(block, dict) and block.get("type") in _TOOL_RESULT_TYPES:
                        call_id = block.get("tool_call_id") or block.get("tool_use_id") or block.get("id")
            call, tool_turn_id, call_ts, call_part = pending_calls.pop(
                call_id if isinstance(call_id, str) else "",
                (None, turn.span_id if turn else root_id, ts, None),
            )
            if turn is not None:
                turn.end_time = ts
            output_part = part
            if isinstance(part, dict):
                output_part = part.get("output") if "output" in part else (
                    part.get("content") if "content" in part else part
                )
                is_error = part.get("is_error") is True
            else:
                is_error = False
            result = {"status": "completed", "output": _parts_text(output_part), "is_error": is_error}
            span = _build_tool_span(trace_id, tool_turn_id, call, result, call_ts, ts)
            all_spans.append(span)
            continue

        # assistant (or unknown role with content): output + inline tool parts.
        if turn is None:
            _open_turn(ts, "", message)
        turn.end_time = ts
        text = _parts_text(message.get("content"))
        if text:
            turn_output_parts.append(text)
        for part in _parts_list(message.get("content")):
            if not isinstance(part, dict):
                continue
            ptype = str(part.get("type") or "")
            if ptype in _TOOL_CALL_TYPES or (
                "toolName" in part or "tool_name" in part or "name" in part and "input" in part
            ):
                call = {
                    "id": part.get("id") or part.get("tool_call_id") or part.get("toolUseId"),
                    "name": part.get("name") or part.get("toolName") or part.get("tool_name"),
                    "input": part.get("input") if part.get("input") is not None else part.get("arguments"),
                }
                call_id = call["id"] if isinstance(call["id"], str) and call["id"] else ""
                if call_id:
                    pending_calls[call_id] = (call, turn.span_id, ts, part)
                else:
                    span = _build_tool_span(trace_id, turn.span_id, call, None, ts, ts)
                    all_spans.append(span)
            elif ptype in _TOOL_RESULT_TYPES:
                call_id = part.get("tool_call_id") or part.get("tool_use_id") or part.get("id")
                call, tool_turn_id, call_ts, call_part = pending_calls.pop(
                    call_id if isinstance(call_id, str) else "",
                    (None, turn.span_id, ts, None),
                )
                result = {
                    "status": "completed",
                    "output": _parts_text(part.get("content") if "content" in part else part),
                    "is_error": part.get("is_error") is True,
                }
                span = _build_tool_span(trace_id, tool_turn_id, call, result, call_ts, ts)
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
            "llm.model_name": model_name,
            "session.id": trace_id,
            "project.name": project_name or "",
            "harness.agent_session_id": str(doc.get("id") or trace_id.rsplit(":", 1)[-1]),
            "harness.session_signals": json.dumps(session_signals),
            "session.zed.summary": summary,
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


def _load_document(data: bytes) -> tuple[dict, list[dict]]:
    """`(doc, messages)` from a JSON document (or JSONL fallback)."""
    try:
        doc = json.loads(data.decode("utf-8", errors="replace"))
    except (ValueError, UnicodeDecodeError):
        doc = None
    if isinstance(doc, dict) and isinstance(doc.get("messages"), list):
        return doc, [m for m in doc["messages"] if isinstance(m, dict)]
    # JSONL fallback: one message per line.
    messages: list[dict] = []
    for line in data.decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("role"):
            messages.append(obj)
        elif isinstance(obj, dict) and isinstance(obj.get("messages"), list):
            doc = obj
            messages.extend(m for m in obj["messages"] if isinstance(m, dict))
    return (doc if isinstance(doc, dict) else {}), messages


def _parts_list(content: object) -> list:
    """Content as a list of parts (str → single text part)."""
    if isinstance(content, list):
        return content
    if isinstance(content, str) and content:
        return [{"type": "text", "text": content}]
    return []


def _parts_text(content: object) -> str:
    """Join the text of text-typed parts."""
    if isinstance(content, str):
        return content
    parts = []
    for part in _parts_list(content):
        if isinstance(part, str):
            parts.append(part)
        elif isinstance(part, dict) and isinstance(part.get("text"), str) and (
            part.get("type") in (None, "text")
        ):
            parts.append(part["text"])
    return "\n".join(parts)


def _msg_time(message: dict) -> datetime | None:
    for key in ("timestamp", "created_at", "created", "sent_at"):
        dt = safe_parse_dt(message.get(key))
        if dt is not None:
            return dt
    return None


def _doc_time(doc: dict, keys: tuple[str, ...]) -> datetime | None:
    for key in keys:
        dt = safe_parse_dt(doc.get(key))
        if dt is not None:
            return dt
    return None


def _empty(trace_id: str) -> tuple[TraceData, list[SpanData]]:
    epoch = safe_parse_dt("1970-01-01T00:00:00Z")
    assert epoch is not None
    return TraceData(trace_id=trace_id, start_time=epoch, end_time=epoch), []


__all__ = ["parse_zed"]
