"""Parse an Antigravity (Google) step transcript into the universal SpanData shape.

Antigravity (Google's agentic IDE + `agy` CLI) writes one JSONL file per
conversation, read IN PLACE (no materialization):

    ~/.gemini/antigravity/brain/<uuid>/.system_generated/logs/transcript.jsonl
    ~/.gemini/antigravity-cli/brain/<uuid>/.system_generated/logs/transcript.jsonl
    ~/.gemini/antigravity-ide/brain/<uuid>/.system_generated/logs/transcript.jsonl

Each line is one STEP, not one message (verified against Antigravity 1.1.14):

    {"step_index": int, "source": "USER_EXPLICIT"|"MODEL"|"SYSTEM",
     "type": "USER_INPUT"|"PLANNER_RESPONSE"|"RUN_COMMAND"|"VIEW_FILE"|
             "LIST_DIRECTORY"|"GREP_SEARCH"|"SEARCH_WEB"|"CODE_ACTION"|
             "GENERIC"|..., "status": "DONE"|"RUNNING",
     "created_at": RFC3339, "content": str, "tool_calls": [{"name", "args"}],
     "thinking": str, "truncated_fields": [...]}

`step_index` is the ordering key and is present on every record — the cheapest
way to tell an Antigravity transcript from any other JSONL on disk.

# Turn boundaries

A `USER_INPUT` step (source `USER_EXPLICIT` / `USER`) opens a turn;
`PLANNER_RESPONSE` is the model's reply (content / `tool_calls[]`). The other
MODEL step types (`RUN_COMMAND`, `VIEW_FILE`, `LIST_DIRECTORY`, `GREP_SEARCH`,
`SEARCH_WEB`, `CODE_ACTION`, `GENERIC`) are tool EXECUTION results. A planner
`tool_calls[]` entry and its later execution step carry NO shared id, so calls
are matched positionally per tool family: each execution step pops the oldest
pending call of the same family; an execution with no pending call becomes its
own span (a replayed planner row can't fabricate a call).

# Truncation

Antigravity clips long tool output in `transcript.jsonl` and names the clipped
fields in `truncated_fields`. The untruncated copy lives in a sibling
`transcript_full.jsonl`; the indexer prefers that file when both exist, so this
parser normally never sees a clipped record.

# Tokens / model / cwd

The transcript carries no token counts, no model name and no working directory
(the model name is recoverable only from a `USER_SETTINGS_CHANGE` step, not
reliably). Token attrs stay 0, `llm.model_name` stays "" and the session's
cwd/project come from the indexer (`conversation_metadata.json` is not read).
"""

from __future__ import annotations

import json
import logging

from agentplay._core.ingestion.coding_agent._sources._jsonl_utils import (
    parse_jsonl_records,
    safe_parse_dt,
    source_attrs,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers._common import (
    TRUNCATE,
    arg_digest,
    make_tool_span,
    normalize_file_path_arg,
)
from agentplay._core.ingestion.coding_agent.spans import SpanData, TraceData
from agentplay._core.ingestion.coding_agent.tool_taxonomy import aliases_for

logger = logging.getLogger(__name__)


_TOOL_ALIASES: dict[str, str] = aliases_for("antigravity")

# Planner tool_calls families and the execution step `type` that reports each
# one's result. A call waits for the next execution step of the same family.
_CALL_FAMILY: dict[str, str] = {
    "run_command": "RUN_COMMAND",
    "view_file": "VIEW_FILE",
    "list_directory": "LIST_DIRECTORY",
    "grep_search": "GREP_SEARCH",
    "search_web": "SEARCH_WEB",
    "code_action": "CODE_ACTION",
    "write_to_file": "CODE_ACTION",
    "replace_file_content": "CODE_ACTION",
}

# Reply-style planner calls that are the assistant's own message, not a tool.
_REPLY_NAMES = frozenset({"reply", "respond", "send_message", "answer"})

# User-input envelope tags Antigravity wraps around the real prompt.
_USER_TAG = "user_request"


def parse_antigravity(
    data: bytes,
    trace_id: str,
    user_id: str | None = None,
    project_name: str | None = None,
) -> tuple[TraceData, list[SpanData]]:
    """Parse an Antigravity step transcript into a span tree.

    Args:
        data: raw NDJSON bytes of `transcript.jsonl` (or `transcript_full.jsonl`).
        trace_id: the source-prefixed session id (`local:antigravity:<uuid>`).
        user_id: identifier stashed on the root span's `user.id`.
        project_name: project name resolved by `LocalSource`; the transcript
            itself records no workspace, so this stays None when the indexer
            could not resolve one.

    Returns:
        `(trace, all_spans)`; empty when no step records parse.
    """
    records = parse_jsonl_records(data)
    steps = [r for r in records if isinstance(r.get("step_index"), int)]
    if not steps:
        now = safe_parse_dt("1970-01-01T00:00:00Z")
        assert now is not None
        return TraceData(trace_id=trace_id, start_time=now, end_time=now), []

    steps.sort(key=lambda r: r["step_index"])

    session_start = _first_time(steps)
    session_end = _last_time(steps) or session_start

    root_id = f"{trace_id}:root"
    all_spans: list[SpanData] = []
    # family -> FIFO of (call dict, owning turn span_id, call time, call record)
    pending: dict[str, list[tuple[dict, str, object, dict]]] = {}

    turn_num = 0
    turn: SpanData | None = None
    turn_output_parts: list[str] = []

    def _open_turn(ts, input_value: str, src: dict) -> SpanData:
        nonlocal turn_num, turn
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
                "input.value": input_value[:TRUNCATE],
                "output.value": "",
                "cwd": "",
                "llm.token_count.prompt": 0,
                "llm.token_count.completion": 0,
                "llm.model_name": "",
            },
        )
        turn.attributes.update(source_attrs(src))
        all_spans.append(turn)
        return turn

    tool_seq = 0

    def _close_turn() -> None:
        nonlocal turn, turn_output_parts, tool_seq
        if turn is not None:
            turn.attributes["output.value"] = "\n".join(turn_output_parts)[:TRUNCATE]
        # Flush unmatched calls as dangling spans (execution step never arrived).
        for queue in pending.values():
            for call, tool_turn_id, call_ts, call_event in queue:
                tool_seq += 1
                span = _build_tool_span(
                    trace_id, tool_turn_id, call, "", call_ts, call_ts, tool_seq
                )
                span.attributes.update(source_attrs(call_event))
                all_spans.append(span)
        pending.clear()
        turn = None
        turn_output_parts = []

    for step in steps:
        source = str(step.get("source") or "")
        stype = str(step.get("type") or "")
        ts = safe_parse_dt(step.get("created_at")) or session_start
        status_done = step.get("status") in (None, "DONE")

        if source in ("USER_EXPLICIT", "USER") or stype == "USER_INPUT":
            _close_turn()
            _open_turn(ts, _extract_text(step, _USER_TAG), step)
            continue

        if source != "MODEL":
            # SYSTEM / bookkeeping steps (CONVERSATION_HISTORY, CHECKPOINT,
            # SYSTEM_MESSAGE, USER_SETTINGS_CHANGE, ...).
            continue

        if stype == "PLANNER_RESPONSE" or not stype:
            if turn is None:
                _open_turn(ts, "", step)
            turn.end_time = ts
            text = _planner_text(step)
            if text:
                turn_output_parts.append(text)
            for call in _planner_tool_calls(step):
                family = _CALL_FAMILY.get(str(call.get("name") or "").lower(), "")
                if not family:
                    continue
                pending.setdefault(family, []).append((call, turn.span_id, ts, step))
            continue

        # An execution step: pop the oldest pending call of this family, or
        # stand alone when the planner row was replayed/absent.
        family = stype if stype in _CALL_FAMILY.values() else "GENERIC"
        queue = pending.get(family) or pending.get("GENERIC") or []
        if queue:
            # Matched a pending planner call: decide the anchor from WHETHER we
            # matched, never from `not queue` AFTER pop (a 1-item queue is empty
            # after pop and used to mis-anchor onto the execution record).
            call, tool_turn_id, call_ts, call_event = queue.pop(0)
            anchor_rec = call_event or step
        else:
            call, tool_turn_id, call_ts, call_event = {}, turn.span_id if turn else root_id, ts, None
            anchor_rec = step
        if turn is not None:
            turn.end_time = ts
        tool_seq += 1
        span = _build_tool_span(trace_id, tool_turn_id, call, step, call_ts, ts, tool_seq)
        if not status_done:
            span.status_code = "UNSET"
        # Anchor on the execution record when standalone, the call record otherwise.
        span.attributes.update(source_attrs(anchor_rec))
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
            "session.antigravity.step_count": len(steps),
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


def _build_tool_span(trace_id, turn_id, call, step, start, end, seq: int = 0) -> SpanData:
    """One planner call (+ its execution step, when seen) -> a tool span."""
    raw_name = str(call.get("name") or "") or str((step or {}).get("type") or "unknown")
    raw_name = raw_name.lower() or "unknown"
    tool_name = _TOOL_ALIASES.get(raw_name, raw_name)

    args = call.get("args") if isinstance(call.get("args"), dict) else {}
    args = _decode_args(args)
    args = _normalize_file_path_arg(args)
    input_value = args if isinstance(args, str) else json.dumps(args)

    output_value = _extract_text(step or {}, None) if isinstance(step, dict) else ""
    is_error = _step_exit_code(step or {}) not in (None, 0)

    return make_tool_span(
        trace_id=trace_id,
        turn_id=turn_id,
        # Planner steps carry no per-call id, and one step may hold several
        # calls to the same tool at the same second, so the argument digest is
        # what keeps the id unique (and still deterministic across rebuilds).
        call_id=f"{raw_name}:{start.isoformat()}:{seq}:{arg_digest(input_value)}",
        tool_name=tool_name,
        input_value=input_value,
        output_value=output_value,
        start_time=start,
        end_time=end,
        # A call with no execution step never ran: UNSET, not OK.
        status_code="ERROR" if is_error else "OK" if step else "UNSET",
        edit_successful=not is_error and bool(step),
        args_for_path=args,
    )


def _extract_text(record: dict, wrap_tag: str | None) -> str:
    """Pull the step's text out of `input` / `content` / `text`, in that order.

    When `wrap_tag` is given (e.g. "user_request"), content wrapped in
    `<user_request>...</user_request>` is unwrapped first: the surrounding
    envelope is harness metadata, not the prompt.
    """
    text = record.get("input")
    if not isinstance(text, str) or not text:
        text = record.get("content")
    if not isinstance(text, str) or not text:
        text = record.get("text")
    if not isinstance(text, str):
        return ""
    if wrap_tag:
        start = text.find(f"<{wrap_tag}>")
        end = text.rfind(f"</{wrap_tag}>")
        if start != -1 and end > start:
            inner = text[start + len(wrap_tag) + 2 : end]
            if inner.strip():
                return inner
    return text


def _planner_text(step: dict) -> str:
    """The planner row's reply text: direct content, else a reply-tool call."""
    text = _extract_text(step, None)
    if text:
        return text
    for call in _planner_tool_calls(step):
        if str(call.get("name") or "").lower() in _REPLY_NAMES:
            args = _decode_args(call.get("args") if isinstance(call.get("args"), dict) else {})
            for key in ("content", "message", "text"):
                if isinstance(args.get(key), str) and args[key]:
                    return args[key]
    return ""


def _planner_tool_calls(step: dict) -> list[dict]:
    calls = step.get("tool_calls")
    if not isinstance(calls, list):
        return []
    return [c for c in calls if isinstance(c, dict)]


def _decode_args(args: dict) -> dict:
    """Antigravity serializes each arg value as a JSON string — decode once."""
    out = {}
    for key, value in args.items():
        if isinstance(value, str) and value[:1] in ('{', '"', '['):
            try:
                out[key] = json.loads(value)
            except ValueError:
                out[key] = value
        else:
            out[key] = value
    return out


_ANTIGRAVITY_PATH_KEYS = ("AbsolutePath", "TargetFile", "Path", "absolutePath", "targetFile")


def _normalize_file_path_arg(args: dict) -> dict:
    """Alias Antigravity's file arg keys to `file_path` (same as kiro/cursor)."""
    if "file_path" in args:
        return args
    normalized = normalize_file_path_arg(args, keys=_ANTIGRAVITY_PATH_KEYS)
    if "file_path" in normalized:
        return normalized
    command = args.get("CommandLine") or args.get("commandLine")
    if isinstance(command, str) and command:
        return {**args, "command": command}
    return args


def _step_exit_code(step: dict) -> int | None:
    """`N` from an execution step header saying "The command exited with code N."."""
    content = step.get("content")
    if isinstance(content, str):
        marker = "exited with code "
        idx = content.find(marker)
        if idx != -1:
            digits = content[idx + len(marker) : idx + len(marker) + 8]
            num = ""
            for ch in digits:
                if ch.isdigit():
                    num += ch
                else:
                    break
            if num:
                return int(num)
    return None


def _first_time(steps: list[dict]):
    for step in steps:
        dt = safe_parse_dt(step.get("created_at"))
        if dt is not None:
            return dt
    return safe_parse_dt("1970-01-01T00:00:00Z")


def _last_time(steps: list[dict]):
    for step in reversed(steps):
        dt = safe_parse_dt(step.get("created_at"))
        if dt is not None:
            return dt
    return None


__all__ = ["parse_antigravity"]
