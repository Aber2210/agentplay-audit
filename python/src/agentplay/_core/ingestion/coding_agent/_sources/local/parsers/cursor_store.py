"""Parse a synthesized Cursor CLI/agent NDJSON transcript into the universal SpanData shape.

Cursor's CLI/agent surfaces persist each session as its own ``store.db`` SQLite
file (no per-session JSONL like Claude Code/Codex). Materialization decodes it
into an NDJSON transcript per session - a header line, then one
line per message verbatim (see ``agentplay.materialize.
find_cursor_store_candidates``):

    {"type": "cursor_store_session", "agentId": ..., "name": ..., "createdAt":
     <ms>, "updatedAt": <ms>, "surface": "cli", "timezone": ..., "cwd": ...,
     "contextUsed": ..., "contextWindow": ...}
    {"role": "user"|"assistant"|"tool", "content": <str|parts>, "id": ...,
     "providerOptions": ...}
    ...

``content`` is a plain string or a list of parts (``text`` /
``redacted-reasoning``/``reasoning`` / ``tool-call`` / ``tool-result`` /
``image``). The model lives at ``providerOptions.cursor.modelName`` (message-
or part-level). Unlike every other local format, Cursor carries no native
per-turn billed token usage, so turn attrs default to 0 (see ``_open_turn``).
When the header carries billed usage for the session, it
also carries a SESSION-WIDE billed total (``prompt_tokens``/
``completion_tokens``/``cache_read_tokens``/``cache_write_tokens``/
``cost_cents``) — this parser stamps those onto the root span (see
``_session_billed_usage_attrs``), where session aggregation reads them.

Per-event billed usage (newer materializations): right after the header,
one line is appended per CHARGED usage event of the matched
conversation, sorted ascending by timestamp:

    {"type": "cursor_usage_event", "ts": <epoch millis int>,
     "input_tokens": int, "output_tokens": int, "cache_read_tokens": int,
     "cache_write_tokens": int, "cost_cents": float, "model": str}

This parser maps those events onto turns and stamps the per-turn sums as
``llm.token_count.prompt`` (input + both cache buckets, matching the
header's prompt convention), ``.completion``, ``.cache_read``,
``.cache_write``, ``.input_fresh`` (codex formula: prompt − cache_read) and
``llm.cost.billed_cents`` (exact billed cents for the turn, preferred over
any pricing-catalog estimate).

Event→turn mapping strategy (in preference order):
  1. TIMESTAMP CONTAINMENT — used when every turn-opening message carries a
     parseable ``createdAt`` (ISO-8601 string; forwarded from IDE
     composer bubbles — exactly the transcripts where the usage join lands)
     and those times are non-decreasing. An event belongs to the last turn
     whose opening time <= the event's ``ts`` (events bill when a generation
     finishes, i.e. after the user message that started the turn); events
     stamped before the first turn clamp to turn 1.
  2. ORDER-PROPORTIONAL fallback — when message timestamps are absent
     (store.db CLI/ACP transcripts, older materializations). Event ``j`` of ``n``
     (0-based, ts-ascending) goes to turn ``min(k-1, j*k // n)`` of ``k``:
     exact 1:1 when ``n == k``, everything to the single turn when
     ``k == 1``, an even order-based spread otherwise. FAILURE MODE: when
     one turn fired multiple billed calls and a neighbour fired none, this
     smears usage across adjacent turns — per-turn numbers are then an
     approximation, though session totals stay exact (the header sums are
     authoritative and land on the root span regardless).

Turn/tool span times use a message's real ``createdAt`` when available, so
request attribution uses the same clock as the parser's usage mapping.
Undated messages retain the synthetic spread across the header window; their
turn attribution remains approximate.

Returns the same span shape/contract as ``opencode.py``/``codex.py``.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import UTC, datetime

from agentplay._core.ingestion.coding_agent._paths import basename as path_basename
from agentplay._core.ingestion.coding_agent._sources._jsonl_utils import (
    SOURCE_KIND_SQLITE,
    SOURCE_ROW_CURSOR_KEY,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers._common import TRUNCATE
from agentplay._core.ingestion.coding_agent._sources.local.parsers._cursor_store_tools import (
    _TOOL_ALIASES,  # noqa: F401
    _build_tool_span,
    _event_hash,
    _normalize_file_path_arg,  # noqa: F401
    _skill_body_from_result,  # noqa: F401
    _skill_name_from_skill_md_path,  # noqa: F401
    _skill_read_from_tool,  # noqa: F401
    _tool_result_is_error,  # noqa: F401
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers._cursor_store_usage import (
    _USAGE_TOKEN_FIELDS,  # noqa: F401
    _as_count,  # noqa: F401
    _assign_events_to_turns,  # noqa: F401
    _last_model,
    _model_from_message,
    _session_billed_usage_attrs,
    _session_context_path_attrs,
    _stamp_turn_billed_usage,
)
from agentplay._core.ingestion.coding_agent.produced import creation_command_attributes
from agentplay._core.ingestion.coding_agent.spans import SpanData, TraceData

logger = logging.getLogger(__name__)

def _row_cursor(event: dict | None) -> str | None:
    """The record's addressable key — the composer bubble id.

    The synthesizer has always written the bubble id as the message's
    ``id`` (user and assistant messages), so existing files already carry
    it and it is already inside the content hash. The ``_ent_row_cursor``
    stamp is the generic fallback for a producer that keeps the key out of
    the record body. None when neither is present.
    """
    if not isinstance(event, dict):
        return None
    for key in ("id", SOURCE_ROW_CURSOR_KEY):
        cursor = event.get(key)
        if isinstance(cursor, str) and cursor:
            return cursor
    return None


def parse_cursor_store(
    data: bytes,
    trace_id: str,
    user_id: str | None = None,
    project_name: str | None = None,
) -> tuple[TraceData, list[SpanData]]:
    """Parse a synthesized Cursor CLI/agent NDJSON transcript into a span tree.

    Args:
        data: raw NDJSON bytes — header line + one message line each.
        trace_id: the source-prefixed session id (e.g. `local:cursor:<uuid>`).
        user_id: identifier to stash on the root span's `user.id`.
        project_name: project name resolved by `LocalSource` (from the
            header's `cwd`); used as-is when the caller already knows it.

    Returns:
        `(trace, all_spans)` with the trace's `spans` matching the list.
        Empty when the header is missing/malformed or there are zero
        messages — `LocalSource` already skips indexing such a file (see
        `_index_cursor_store_file`), so this is a defensive fallback for
        direct callers, not a path normal indexing hits.
    """
    transcript_bytes = len(data)
    header, usage_events, messages = _parse_ndjson(data, trace_id)
    if header is None or not messages:
        now = datetime.now(UTC)
        return TraceData(trace_id=trace_id, start_time=now, end_time=now), []

    cwd = header.get("cwd") if isinstance(header.get("cwd"), str) else ""
    if not project_name and cwd:
        project_name = path_basename(cwd) or None

    session_start = _ms_to_dt(header.get("createdAt"))
    session_end = _ms_to_dt(header.get("updatedAt"))
    if session_start is None and session_end is None:
        session_start = session_end = datetime.now(UTC)
    elif session_start is None:
        session_start = session_end
    elif session_end is None or session_end < session_start:
        session_end = session_start

    n_messages = len(messages)

    def _clock(i: int) -> datetime:
        real = _iso_to_dt(messages[i].get("createdAt"))
        if real is not None:
            return real
        if n_messages <= 1:
            return session_start
        return session_start + (session_end - session_start) * (i / (n_messages - 1))

    root_id = f"{trace_id}:root"
    all_spans: list[SpanData] = []
    # toolCallId -> (tool-call part, owning turn's span_id, call timestamp,
    # the requesting message's row cursor or None).
    pending_calls: dict[str, tuple[dict, str, datetime, str | None]] = {}
    # skill invocations detected via `_skill_read_from_tool`, keyed by
    # canonical name — same contract shape claude_code.py's capture produces.
    skill_counts: Counter[str] = Counter()
    skill_bodies: dict[str, str] = {}

    turn_num = 0
    turn: SpanData | None = None
    turn_output_parts: list[str] = []
    turn_model = ""
    # Parallel per-turn records for usage-event mapping: the turn spans in
    # order, and the REAL wall-clock time of each turn's opening message
    # (None when that message carried no createdAt) — see module docstring.
    turns: list[SpanData] = []
    turn_open_real_ts: list[datetime | None] = []
    seen_unknown_roles: set[str] = set()

    def _close_turn() -> None:
        nonlocal turn, turn_output_parts, turn_model
        if turn is not None:
            turn.attributes["output.value"] = "\n".join(turn_output_parts)[:TRUNCATE]
            if turn_model:
                turn.attributes["llm.model_name"] = turn_model
        turn = None
        turn_output_parts = []
        turn_model = ""

    def _open_turn(
        ts: datetime,
        input_value: str = "",
        real_ts: datetime | None = None,
        source_hash: str | None = None,
        row_cursor: str | None = None,
    ) -> None:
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
                **creation_command_attributes(input_value),
                "output.value": "",
                # Cursor records cwd once on the header, not per message, so
                # every turn gets the same value — mirrors Codex's uniform
                # per-turn cwd (see codex.py), so the whole session resolves
                # to one repo.
                "cwd": cwd,
                # Token attrs default to 0 (no NATIVE per-turn usage in this
                # format). Newer materializations carry cursor_usage_event
                # lines; when present, the
                # mapped turns get these overwritten by
                # _stamp_turn_billed_usage after the message loop. (A
                # session-WIDE total may also land on the root span — see
                # _session_billed_usage_attrs.)
                "llm.token_count.prompt": 0,
                "llm.token_count.completion": 0,
                "llm.token_count.total_billed_prompt": 0,
                "llm.token_count.input_fresh": 0,
                "llm.token_count.cache_read": 0,
                "llm.token_count.cache_write": 0,
                "llm.model_name": "",
            },
        )
        if source_hash is not None:
            # content-anchored turn identity (offsets are unstable
            # here — see _event_hash's docstring).
            turn.attributes["source.content_hash"] = source_hash
        # the store file is rewritten on each materialization, so the anchor kind is
        # the content hash, never an offset; `source.kind` says so explicitly.
        turn.attributes["source.kind"] = SOURCE_KIND_SQLITE
        if row_cursor:
            # the bubble id — the seekable key in a rewritten store.
            turn.attributes["source.row_cursor"] = row_cursor
        all_spans.append(turn)
        turns.append(turn)
        turn_open_real_ts.append(real_ts)

    for i, msg in enumerate(messages):
        role = msg.get("role")
        if role == "system":
            continue
        ts = _clock(i)

        if role == "user":
            _close_turn()
            _open_turn(
                ts,
                _text_from_content(msg.get("content")),
                _iso_to_dt(msg.get("createdAt")),
                source_hash=_event_hash(msg),
                row_cursor=_row_cursor(msg),
            )
            continue

        if turn is None:
            # Assistant/tool activity before any user message (e.g. an
            # agent-initiated step) still needs a turn to live under.
            _open_turn(
                ts,
                real_ts=_iso_to_dt(msg.get("createdAt")),
                source_hash=_event_hash(msg),
                row_cursor=_row_cursor(msg),
            )
        turn.end_time = max(turn.end_time, ts)

        if role == "assistant":
            parts = msg.get("content") if isinstance(msg.get("content"), list) else []
            text_bits = [
                p["text"]
                for p in parts
                if isinstance(p, dict) and p.get("type") == "text" and isinstance(p.get("text"), str)
            ]
            if text_bits:
                turn_output_parts.append("\n".join(text_bits))
            model = _model_from_message(msg)
            if model:
                turn_model = model
            for part in parts:
                if isinstance(part, dict) and part.get("type") == "tool-call":
                    call_id = part.get("toolCallId")
                    if call_id and isinstance(call_id, str):
                        previous = pending_calls.get(call_id)
                        if previous is not None:
                            old_call, old_turn, old_ts, old_cursor = previous
                            # Cursor reuses call IDs in distinct bubbles. Keep
                            # the unfinished attempt before the newer call takes
                            # ownership of any subsequent result.
                            all_spans.append(
                                _build_tool_span(
                                    trace_id,
                                    old_turn,
                                    old_call,
                                    None,
                                    old_ts,
                                    old_ts,
                                    skill_counts,
                                    skill_bodies,
                                    row_cursor=old_cursor,
                                )
                            )
                        pending_calls[call_id] = (part, turn.span_id, ts, _row_cursor(msg))
        elif role == "tool":
            parts = msg.get("content") if isinstance(msg.get("content"), list) else []
            for part in parts:
                if not (isinstance(part, dict) and part.get("type") == "tool-result"):
                    continue
                call_id = part.get("toolCallId")
                call_part, tool_turn_id, call_ts, call_cursor = pending_calls.pop(
                    call_id if isinstance(call_id, str) else None, (None, turn.span_id, ts, None)
                )
                all_spans.append(
                    _build_tool_span(
                        trace_id,
                        tool_turn_id,
                        call_part,
                        part,
                        call_ts,
                        ts,
                        skill_counts,
                        skill_bodies,
                        # The request's message anchors the call; the result's
                        # message is the fallback for an orphaned result.
                        row_cursor=call_cursor or _row_cursor(msg),
                    )
                )
        else:
            # A role outside user/assistant/tool/system drops the whole
            # message's content with nothing else to show for it.
            # `role` is whatever the vendor put there, so the dedup key is
            # built from its type name and repr rather than the value: repr is
            # defined for every object (a list or dict is unhashable and using
            # the value itself as a set key would raise TypeError and abort the
            # whole transcript, the exact failure this warning exists to
            # prevent), and the type name keeps values Python calls equal but a
            # reader would not -- integer 0 and boolean false -- each named once.
            role_key = (type(role).__name__, repr(role))
            if role_key not in seen_unknown_roles:
                seen_unknown_roles.add(role_key)
                logger.debug(
                    "session %s: cursor_store message has unrecognised role %r; "
                    "message content dropped",
                    trace_id,
                    role,
                )

    _close_turn()

    if usage_events and turns:
        _stamp_turn_billed_usage(turns, turn_open_real_ts, usage_events)

    # Tool calls that never saw a matching result (session ended mid-call) —
    # still worth a span; the absence of a result does not establish success.
    for call_part, tool_turn_id, call_ts, call_cursor in pending_calls.values():
        all_spans.append(
            _build_tool_span(
                trace_id,
                tool_turn_id,
                call_part,
                None,
                call_ts,
                call_ts,
                skill_counts,
                skill_bodies,
                row_cursor=call_cursor,
            )
        )

    # Session model = LAST model used, matching opencode/codex/claude_code —
    # consumers read root llm.model_name for provider/cost attribution, and
    # the last model is what siblings report after a mid-session switch.
    # Fallback: the file HEADER also records the picker's model (e.g.
    # "cursor-grok-4.6-high-fast"), and some sessions carry NO message-level
    # providerOptions at all - those
    # sessions would otherwise come out model-less and unpriced despite the
    # header naming the model. "default" (Cursor Auto) passes through as-is: it is
    # honest, and pricing already treats it as unpriceable either way.
    session_model = _last_model(messages) or str(header.get("model") or "")

    # same session_signals contract claude_code.py populates, so
    # skill_distribution reads Cursor sessions the same way it reads
    # Claude Code ones. No "interrupts" key: build_sidecar_signals treats any
    # non-empty dict as a real signal (`if sig.get(key)`), so a hardcoded zero
    # would make every signal-less Cursor session look like it has interrupt
    # data, creating a sidecar for nothing. This format can't detect interrupts at all - omitting the key,
    # not zeroing it, is what "no signal source" actually means.
    signals = {
        "slash_commands": [],
        "skills_used": [{"path": p, "count": c} for p, c in skill_counts.most_common()],
        "skill_definitions": [
            {"name": p, "body": skill_bodies[p]}
            for p, _ in skill_counts.most_common()
            if skill_bodies.get(p)
        ],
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
            "llm.model_name": session_model,
            "session.id": trace_id,
            "project.name": project_name or "",
            # Cursor's native session id — the header's `agentId`. The
            # header carries no agent/CLI version, so that attr is absent.
            "harness.agent_session_id": str(header.get("agentId") or ""),
            "harness.session_signals": json.dumps(signals),
            **_session_billed_usage_attrs(header),
            **_session_context_path_attrs(header),
            # length of the synthesized NDJSON as parsed. Weaker
            # than claude-code's (the file is rewritten per materialization)
            # but still an honest observed-size claim.
            "source.transcript_bytes": transcript_bytes,
        },
    )
    all_spans.insert(0, root_span)
    if messages and not any(_iso_to_dt(m.get("createdAt")) is not None for m in messages):
        # Every turn clock above came from `_clock`'s even spread between the
        # header's createdAt/updatedAt — synthetic ordering, not observed
        # activity time. Same flag cursor_agent_transcript raises for its
        # clock-less source, so consumers omit the fabricated dates. A composer with SOME real
        # createdAt stays observed: those anchor the spread.
        for span in all_spans:
            span.attributes["session.timestamps_observed"] = False

    trace = TraceData(
        trace_id=trace_id,
        start_time=session_start,
        end_time=session_end,
        spans=all_spans,
    )
    return trace, all_spans


def _text_from_content(content: object) -> str:
    """Join every ``text``-type part; ``content`` may also be a plain string."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            p["text"]
            for p in content
            if isinstance(p, dict) and p.get("type") == "text" and isinstance(p.get("text"), str)
        )
    return ""


def _parse_ndjson(
    data: bytes, trace_id: str = "<unknown>"
) -> tuple[dict | None, list[dict], list[dict]]:
    """Split the transcript into `(header, usage_events, messages)`.

    Line 1 must be the `cursor_store_session` header; every subsequent
    valid `{role: ...}` dict is a message, and every
    `{"type": "cursor_usage_event", "ts": <epoch ms int>, ...}` dict is a
    per-event billed-usage line (newer materializations - see module docstring).
    An event line without a positive-int `ts` is dropped: it can't be
    ordered or mapped, and the header's summed totals still carry its
    tokens. Malformed/absent header -> `(None, [], [])`.
    """
    lines: list[dict] = []
    for raw in data.split(b"\n"):
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if isinstance(obj, dict):
            lines.append(obj)

    if not lines or lines[0].get("type") != "cursor_store_session":
        return None, [], []

    header, rest = lines[0], lines[1:]
    messages = [m for m in rest if "role" in m]
    usage_events: list[dict] = []
    seen_bad_ts_types: set[str] = set()
    for e in rest:
        if e.get("type") != "cursor_usage_event" or "role" in e:
            continue
        ts = e.get("ts")
        if isinstance(ts, int) and not isinstance(ts, bool) and ts > 0:
            usage_events.append(e)
            continue
        # A `ts` that stops being a positive int (e.g. an ISO string) drops
        # this event's per-event billed tokens and cost_cents with nothing
        # to show for it. Dedup by the value's type, not per event.
        ts_type = type(ts).__name__
        if ts_type not in seen_bad_ts_types:
            seen_bad_ts_types.add(ts_type)
            logger.debug(
                "session %s: cursor_usage_event has non-positive-int ts (type=%s); "
                "event's billed tokens/cost dropped",
                trace_id,
                ts_type,
            )
    # Contract says ts-ascending already; don't trust it — mapping relies on order.
    usage_events.sort(key=lambda e: e["ts"])
    return header, usage_events, messages


def _ms_to_dt(ms: object) -> datetime | None:
    """Epoch-ms -> aware UTC datetime, or None if missing/not an int."""
    if not isinstance(ms, int) or isinstance(ms, bool):
        return None
    try:
        return datetime.fromtimestamp(ms / 1000, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _iso_to_dt(value: object) -> datetime | None:
    """ISO-8601 string (e.g. ``"2025-10-02T06:43:45.379Z"``) -> aware UTC
    datetime, or None when missing/unparsable.

    IDE composer bubbles are the only Cursor messages that carry a
    timestamp, and they carry it in this shape; a naive result (no offset)
    is assumed UTC, matching how Cursor writes them.
    """
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


__all__ = ["parse_cursor_store"]
