"""Parse a ZCode (z.ai coding CLI) model-io rollout into the universal SpanData shape.

ZCode writes one JSONL file per session/subagent under
`~/.zcode/cli/rollout/`, read IN PLACE (no materialization):

    model-io-sess_<session-id>.jsonl
    model-io-sess_subagent_<agent-id>.jsonl

Each line is ONE LLM REQUEST/RESPONSE pair (`type: "model_io"`):

    {"type": "model_io", "sessionId": "...", "turnId": "...",
     "querySource": "main_turn", "startedAt": ISO, "completedAt": ISO,
     "durationMs": int, "attempt": int, "requestId": "...",
     "model": {"modelId": "...", "providerId": "..."},
     "request": {"body": {"model", "system", "tools"}, "messages": [...],
                 "messageOffset": int, "messageCount": int,
                 "messagesKind": "full" | "tail"},
     "response": {"finishReason", "text", "reasoningText",
                  "toolCalls": [{"id", "name", "input"}],
                  "usage": {"inputTokens", "outputTokens", "totalTokens",
                            "cacheReadTokens", "cacheWriteTokens"}}}

Two details are load-bearing and are why this parser does not use the
Anthropic block shape:

1. **Messages live on `request.messages`, not `request.body.messages`.**
   `body` carries only the model parameters (`model`, `system`, `tools`,
   `max_tokens`, …). Verified against every rollout on a real install.
2. **Messages are OpenAI-shaped**, not block-shaped: `content` is a string (or
   a list of `{"type": "text" | "reasoning", "text": ...}` blocks), assistant
   messages carry `toolCalls: [{"id", "name", "input"}]`, and tool results are
   `role: "tool"` messages with `toolCallId` / `toolName` / `isError`. There are
   no `tool_use` / `tool_result` blocks anywhere in a real file.

`request.messages` is a **window**, not the whole conversation: `messageOffset`
advances while `messagesKind` is `"tail"`, so the same message replays in many
requests. Turns are therefore keyed by the record's own `turnId` (falling back
to `requestId`), never by "user text I have not seen yet": a tail window can
push the prompting user message out of view entirely.

Retries share one `requestId`; the response of the highest `attempt` is the one
that carries the assistant text, usage and tool calls.
"""

from __future__ import annotations

import json
import logging
import math
from datetime import UTC, datetime

from agentplay._core.code_authorship import extract_edit_evidence
from agentplay._core.ingestion.coding_agent._sources._jsonl_utils import (
    parse_jsonl_records,
    safe_parse_dt,
    source_attrs,
)
from agentplay._core.ingestion.coding_agent.spans import SpanData, TraceData
from agentplay._core.ingestion.coding_agent.tool_taxonomy import aliases_for

logger = logging.getLogger(__name__)

_TRUNCATE = 2000
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

_TOOL_ALIASES: dict[str, str] = aliases_for("zcode")


def parse_zcode(
    data: bytes,
    trace_id: str,
    user_id: str | None = None,
    project_name: str | None = None,
) -> tuple[TraceData, list[SpanData]]:
    """Parse a ZCode model-io rollout into a span tree.

    Args:
        data: raw NDJSON bytes of a `model-io-sess_*.jsonl` rollout.
        trace_id: the source-prefixed session id (`local:zcode:<id>`).
        user_id: identifier stashed on the root span's `user.id`.
        project_name: project name resolved by `LocalSource` when it can;
            model-io records carry no cwd, so this usually stays None.

    Returns:
        `(trace, all_spans)`; empty when no `model_io` records parse.
    """
    records = [r for r in parse_jsonl_records(data) if r.get("type") == "model_io"]
    if not records:
        return _empty(trace_id)
    records.sort(key=_sort_key)

    session_start = _first_time(records)
    session_end = _last_time(records) or session_start

    root_id = f"{trace_id}:root"
    all_spans: list[SpanData] = []

    # Winning attempt per request: a retry repeats the request, so only the
    # highest `attempt` contributes text, tokens and tool calls.
    best: dict[object, tuple[int, dict]] = {}
    for idx, rec in enumerate(records):
        key = _request_key(rec, idx)
        attempt = _attempt(rec)
        prev = best.get(key)
        if prev is None or attempt >= prev[0]:
            best[key] = (attempt, rec)
    winners = {id(rec) for _attempt_no, rec in best.values()}

    # turn key -> span / mutable state. Insertion order is chronological
    # because `records` is sorted.
    turn_spans: dict[str, SpanData] = {}
    turn_state: dict[str, dict] = {}
    pending_calls: dict[str, tuple[dict, str, datetime, dict]] = {}
    closed_calls: set[str] = set()
    tool_seq = 0
    model_name = ""

    def _new_turn(turn_key: str, ts: datetime, input_value: str, src: dict) -> SpanData:
        nonlocal turn_spans
        span = SpanData(
            span_id=f"{trace_id}:turn:{len(turn_spans) + 1}",
            trace_id=trace_id,
            parent_id=root_id,
            name=f"Turn {len(turn_spans) + 1}",
            span_kind="CHAIN",
            status_code="OK",
            start_time=ts,
            end_time=ts,
            attributes={
                "input.value": input_value[:_TRUNCATE],
                "output.value": "",
                "cwd": "",
                "llm.token_count.prompt": 0,
                "llm.token_count.completion": 0,
                "llm.token_count.total_billed_prompt": 0,
                "llm.token_count.input_fresh": 0,
                "llm.token_count.cache_read": 0,
                "llm.token_count.cache_write": 0,
                "llm.model_name": "",
            },
        )
        span.attributes.update(source_attrs(src))
        turn_spans[turn_key] = span
        turn_state[turn_key] = {
            "output": [],
            "prompt": 0,
            "billed": 0,
            "completion": 0,
            "cache_read": 0,
            "cache_write": 0,
            "requests": [],
        }
        all_spans.append(span)
        return span

    for idx, rec in enumerate(records):
        ts = safe_parse_dt(rec.get("startedAt")) or session_start
        end_ts = safe_parse_dt(rec.get("completedAt")) or ts
        turn_key = _turn_key(rec, idx)
        turn = turn_spans.get(turn_key)
        if turn is None:
            turn = _new_turn(turn_key, ts, _prompt_from_window(rec), rec)
        turn.end_time = max(turn.end_time, end_ts)

        # --- tool results first: they answer calls registered earlier -------
        for message in _messages(rec):
            if str(message.get("role")) != "tool":
                continue
            call_id = message.get("toolCallId")
            if not isinstance(call_id, str) or not call_id or call_id in closed_calls:
                continue
            call, tool_turn_id, call_ts, call_event = pending_calls.pop(
                call_id, (None, turn.span_id, ts, None)
            )
            if call is None:
                continue
            closed_calls.add(call_id)
            span = _build_tool_span(
                trace_id,
                tool_turn_id,
                call,
                {"status": "completed", "is_error": bool(message.get("isError")),
                 "output": _tool_result_text(message.get("content"))},
                call_ts,
                ts,
            )
            span.attributes.update(source_attrs(call_event or rec))
            all_spans.append(span)

        if id(rec) not in winners:
            continue

        # --- response side: text, usage, tool calls -------------------------
        response = rec.get("response") if isinstance(rec.get("response"), dict) else {}
        model = rec.get("model")
        model_id = model.get("modelId") if isinstance(model, dict) else None
        if not isinstance(model_id, str) or not model_id:
            model_id = response.get("modelId") if isinstance(response.get("modelId"), str) else ""
        if model_id and not model_name:
            model_name = model_id
            turn.attributes["llm.model_name"] = model_id

        state = turn_state[turn_key]
        text = response.get("text")
        if isinstance(text, str) and text:
            state["output"].append(text)

        usage = response.get("usage") if isinstance(response.get("usage"), dict) else {}
        # ZCode's `inputTokens` is OpenAI-style: the WHOLE prompt, cache reads
        # included (`totalTokens == inputTokens + outputTokens` on every real
        # record, and `cacheReadTokens <= inputTokens`). Treating it as fresh
        # input the way Anthropic reports it doubled both the context size and
        # the priced input.
        prompt_total = _as_int(usage.get("inputTokens"))
        cache_read = _as_int(usage.get("cacheReadTokens"))
        cache_write = _as_int(usage.get("cacheWriteTokens"))
        fresh = max(prompt_total - cache_read - cache_write, 0)
        output_tokens = _as_int(usage.get("outputTokens"))
        state["prompt"] += fresh
        state["billed"] += prompt_total
        state["completion"] += output_tokens
        state["cache_read"] += cache_read
        state["cache_write"] += cache_write
        # One event per request, not per turn: `totals.requests` and the
        # timeline are documented per request, and a turn here can hold dozens.
        state["requests"].append(
            {
                "ts": ts.timestamp(),
                "model": model_id,
                "latency": _as_int(rec.get("durationMs")),
                "usage": {
                    "input_tokens": fresh,
                    "cache_creation_input_tokens": cache_write,
                    "cache_read_input_tokens": cache_read,
                    "output_tokens": output_tokens,
                },
            }
        )

        for call in response.get("toolCalls") or []:
            if not isinstance(call, dict):
                continue
            call_id = call.get("id")
            if not isinstance(call_id, str) or not call_id:
                tool_seq += 1
                call_id = f"{turn_key}:{tool_seq}"
            if call_id in closed_calls or call_id in pending_calls:
                continue
            pending_calls[call_id] = (
                {"id": call_id, "name": call.get("name"), "input": call.get("input")},
                turn.span_id,
                ts,
                rec,
            )

    # Flush: turn outputs/tokens, then any call that never got a result.
    for turn_key, turn in turn_spans.items():
        state = turn_state[turn_key]
        turn.attributes["output.value"] = "\n".join(state["output"])[:_TRUNCATE]
        turn.attributes["llm.token_count.prompt"] = state["prompt"]
        turn.attributes["llm.token_count.completion"] = state["completion"]
        turn.attributes["llm.token_count.total_billed_prompt"] = state["billed"]
        turn.attributes["llm.token_count.input_fresh"] = state["prompt"]
        turn.attributes["llm.token_count.cache_read"] = state["cache_read"]
        turn.attributes["llm.token_count.cache_write"] = state["cache_write"]
        turn.attributes["llm.requests"] = state["requests"]
    for call, tool_turn_id, call_ts, call_event in pending_calls.values():
        dangling = _build_tool_span(trace_id, tool_turn_id, call, None, call_ts, call_ts)
        dangling.attributes.update(source_attrs(call_event))
        all_spans.append(dangling)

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
    """One `toolCalls` entry (+ its `role: "tool"` result) -> a tool span."""
    raw_name = (call or {}).get("name")
    raw_name = raw_name if isinstance(raw_name, str) and raw_name else "unknown"
    tool_name = _TOOL_ALIASES.get(raw_name, raw_name)

    args = (call or {}).get("input", {})
    if not isinstance(args, dict):
        args = {"input": args}
    args = _normalize_file_path_arg(args)
    input_value = args if isinstance(args, str) else json.dumps(args)

    output_value = (result or {}).get("output", "")
    if not isinstance(output_value, str):
        output_value = json.dumps(output_value)
    is_error = bool((result or {}).get("is_error"))

    attributes = {
        "tool.name": tool_name,
        "code.edit_evidence": extract_edit_evidence(
            tool_name, input_value, successful=result is not None and not is_error
        ),
        "input.value": input_value[:_TRUNCATE],
        "output.value": output_value[:_TRUNCATE],
    }
    # Stamped before truncation so the builder can still resolve the file when
    # `input.value` was cut mid-JSON (see `build_map_from_spans`).
    file_path = args.get("file_path") if isinstance(args, dict) else None
    if isinstance(file_path, str) and file_path:
        attributes["file_path"] = file_path

    call_id = (call or {}).get("id") or f"{turn_id}:{start.isoformat()}"
    return SpanData(
        span_id=f"{trace_id}:tool:{call_id}",
        trace_id=trace_id,
        parent_id=turn_id,
        name=tool_name,
        span_kind="CHAIN",
        status_code="ERROR" if is_error else "OK" if result is not None else "UNSET",
        start_time=start,
        end_time=end,
        attributes=attributes,
    )


def _messages(rec: dict) -> list[dict]:
    """The request's message window. `body.messages` is a legacy-layout fallback."""
    request = rec.get("request") if isinstance(rec.get("request"), dict) else {}
    for holder in (request, request.get("body")):
        if not isinstance(holder, dict):
            continue
        messages = holder.get("messages")
        if isinstance(messages, list):
            return [m for m in messages if isinstance(m, dict)]
    return []


def _prompt_from_window(rec: dict) -> str:
    """The prompt that opened this turn: the LAST user message in the window.

    The window is a tail of the conversation, so its newest user message is the
    one this turn is answering. Earlier user messages are history.
    """
    for message in reversed(_messages(rec)):
        if str(message.get("role")) != "user":
            continue
        text = _message_text(message.get("content"))
        if text:
            return text
    return ""


def _message_text(content: object) -> str:
    """`content` string, or text blocks inside a list."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and isinstance(block.get("text"), str):
            parts.append(block["text"])
    return "\n".join(parts)


def _normalize_file_path_arg(args: dict) -> dict:
    """Alias ZCode's path-ish arg keys to `file_path` (same as kiro)."""
    if "file_path" in args:
        return args
    for key in ("path", "notebook_path"):
        value = args.get(key)
        if isinstance(value, str) and value:
            return {**args, "file_path": value}
    return args


def _tool_result_text(content: object) -> str:
    """Tool result content (str | block list) -> plain text."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return _message_text(content)
    if content is None:
        return ""
    return json.dumps(content)


def _request_key(rec: dict, idx: int) -> object:
    request_id = rec.get("requestId")
    if isinstance(request_id, str) and request_id:
        return request_id
    return ("no-request-id", idx)


def _turn_key(rec: dict, idx: int) -> str:
    turn_id = rec.get("turnId")
    if isinstance(turn_id, str) and turn_id:
        return turn_id
    request_id = rec.get("requestId")
    if isinstance(request_id, str) and request_id:
        return request_id
    return f"rec-{idx}"


def _attempt(rec: dict) -> int:
    value = rec.get("attempt")
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0
    if isinstance(value, float) and not math.isfinite(value):
        return 0
    return int(value)


def _sort_key(rec: dict) -> tuple:
    started = safe_parse_dt(rec.get("startedAt")) or _EPOCH
    request_id = rec.get("requestId")
    request_id = request_id if isinstance(request_id, str) else ""
    return (started, request_id, _attempt(rec))


def _first_time(records: list[dict]) -> datetime:
    for rec in records:
        dt = safe_parse_dt(rec.get("startedAt"))
        if dt is not None:
            return dt
    return _EPOCH


def _last_time(records: list[dict]) -> datetime | None:
    for rec in reversed(records):
        dt = safe_parse_dt(rec.get("completedAt")) or safe_parse_dt(rec.get("startedAt"))
        if dt is not None:
            return dt
    return None


def _empty(trace_id: str) -> tuple[TraceData, list[SpanData]]:
    return TraceData(trace_id=trace_id, start_time=_EPOCH, end_time=_EPOCH), []


def _as_int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int | float):
        if isinstance(value, float) and not math.isfinite(value):
            return 0
        return max(int(value), 0)
    return 0


__all__ = ["parse_zcode"]
