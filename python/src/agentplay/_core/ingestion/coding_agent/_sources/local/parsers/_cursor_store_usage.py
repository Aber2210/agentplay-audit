"""Model, billed-usage and turn-attribution helpers for the Cursor store parser."""

from __future__ import annotations

import json
from bisect import bisect_right
from datetime import datetime

from agentplay._core.ingestion.coding_agent._sources.local.parsers._common import finite_int
from agentplay._core.ingestion.coding_agent.spans import SpanData


def _model_from_message(msg: dict) -> str | None:
    """First ``providerOptions.cursor.modelName`` on a message or its parts."""
    candidates = [msg.get("providerOptions")]
    content = msg.get("content")
    if isinstance(content, list):
        candidates.extend(p.get("providerOptions") for p in content if isinstance(p, dict))
    for po in candidates:
        if isinstance(po, dict):
            cursor = po.get("cursor")
            if isinstance(cursor, dict) and isinstance(cursor.get("modelName"), str):
                return cursor["modelName"]
    return None


def _last_model(messages: list[dict]) -> str | None:
    """Last model name used in the session, or None if unknown."""
    for msg in reversed(messages):
        model = _model_from_message(msg)
        if model:
            return model
    return None


# header key -> root-span attribute key, for the token fields (cost_cents is
# handled separately below since it converts units and lands under a
# different name).
_USAGE_TOKEN_FIELDS = (
    ("prompt_tokens", "session.token_count.prompt"),
    ("completion_tokens", "session.token_count.completion"),
    ("cache_read_tokens", "session.token_count.cache_read"),
    ("cache_write_tokens", "session.token_count.cache_write"),
)


def _session_billed_usage_attrs(header: dict) -> dict:
    """Session-wide billed-token/cost root-span attrs, when the header has them.

    The header may carry ``prompt_tokens``/``completion_tokens``/
    ``cache_read_tokens``/``cache_write_tokens``/``cost_cents`` - they're
    ABSENT, not zero, when no billed usage is known. Every value is validated numeric
    before use so a malformed/missing header can't crash the parse or
    smuggle in a false "session billed zero" reading. ``cost_cents``
    is checked independently of the token fields - it may lag behind
    (present tokens, absent cost) on older files.

    Returns:
        A dict to merge into the root span's ``attributes`` — empty when the
        header carries none of these fields. Keys are only present for
        fields that were actually found, so
        session aggregation can tell "no
        data" (key absent) from "session billed zero" (key present, 0).
    """
    attrs: dict = {}
    for header_key, attr_key in _USAGE_TOKEN_FIELDS:
        value = header.get(header_key)
        # Accept int OR float here (never bool, never NaN/inf, same guard the
        # cost_cents check below already uses) - the usage source can hand back
        # a float, and rejecting it drops the session's whole billed total.
        if (
            isinstance(value, int | float)
            and not isinstance(value, bool)
            and 0 <= value < float("inf")
        ):
            attrs[attr_key] = value
    cost_cents = header.get("cost_cents")
    if (
        isinstance(cost_cents, int | float)
        and not isinstance(cost_cents, bool)
        and 0 <= cost_cents < float("inf")
    ):
        attrs["session.cost_usd"] = cost_cents / 100.0
    return attrs


def _session_context_path_attrs(header: dict) -> dict:
    """Root-span attr carrying the composer's structured file paths, when present.

    Cursor's IDE composer records reference real files — ``newlyCreatedFiles``,
    ``context.selections``, the ``originalFileStates`` keys, and the git worktree
    / tracked-repo roots — but none of that is a tool call, so none of it reaches
    the tool spans that repo attribution normally reads. Materialization collects
    those paths into the header's ``contextFiles``
    (``agentplay.materialize._cursor_composer._cursor_composer_context_paths``); this
    forwards them so they can be leaf-matched against known repos.

    Absent, not empty, when nothing was found - an older materialization omits
    the field entirely, and a reader must be able to tell "this build never collected
    paths" from "this session referenced no files".

    Encoded as a JSON string for the same reason ``harness.session_signals`` is:
    span attributes travel as scalars, and every reader of that attribute already
    accepts either a JSON string or a decoded value.

    Args:
        header: The ``cursor_store_session`` header dict (line 1 of the NDJSON).

    Returns:
        ``{"harness.context_files": "<json array>"}``, or ``{}`` when the header
        carries no usable paths.
    """
    raw = header.get("contextFiles")
    if not isinstance(raw, list):
        return {}
    paths = [p for p in raw if isinstance(p, str) and p]
    if not paths:
        return {}
    return {"harness.context_files": json.dumps(paths, separators=(",", ":"))}


def _as_count(value: object) -> int:
    """Coerce a usage-event token field to a non-negative int (0 on junk/NaN/inf)."""
    return finite_int(value)


def _assign_events_to_turns(
    events: list[dict],
    turn_open_real_ts: list[datetime | None],
) -> list[int]:
    """Per-event turn index (0-based) for ts-ascending ``events``.

    Timestamp containment when every turn-opening time is known and
    non-decreasing; order-proportional spread otherwise — strategy and
    failure mode documented in the module docstring.

    Args:
        events: usage-event dicts, each with a positive-int ``ts``
            (epoch ms), already sorted ascending.
        turn_open_real_ts: real opening time per turn, aligned with the
            parse's turn order; any ``None`` disables containment.

    Returns:
        A list the length of ``events``; each value in
        ``[0, len(turn_open_real_ts))``.
    """
    k = len(turn_open_real_ts)
    if all(t is not None for t in turn_open_real_ts):
        starts_ms = [int(t.timestamp() * 1000) for t in turn_open_real_ts if t is not None]
        if starts_ms == sorted(starts_ms):
            indexes: list[int] = []
            for event in events:
                idx = bisect_right(starts_ms, event["ts"]) - 1
                indexes.append(max(0, idx))
            return indexes
    n = len(events)
    return [min(k - 1, j * k // n) for j in range(n)]


def _stamp_turn_billed_usage(
    turns: list[SpanData],
    turn_open_real_ts: list[datetime | None],
    events: list[dict],
) -> None:
    """Map usage events onto turns and stamp per-turn billed token/cost attrs.

    Mutates the mapped Turn spans in place: ``llm.token_count.prompt``
    (input + cache_read + cache_write, the same prompt convention the
    session header uses), ``.completion``, ``.cache_read``,
    ``.cache_write``, ``.input_fresh`` (codex formula: prompt − cache_read)
    and ``llm.cost.billed_cents`` (float; billed cents). These are debug-only
    attributes: the map builder does not read ``llm.cost.billed_cents``.
    Turns that received no event keep their zeroed attrs and get NO
    ``llm.cost.billed_cents`` key, so "no billing data" stays
    distinguishable from "billed zero cents".
    """
    per_turn: dict[int, dict[str, float]] = {}
    for event, idx in zip(events, _assign_events_to_turns(events, turn_open_real_ts), strict=True):
        bucket = per_turn.setdefault(
            idx,
            {
                "input": 0,
                "output": 0,
                "cache_read": 0,
                "cache_write": 0,
                "cents": 0.0,
                "has_cents": True,
            },
        )
        bucket["input"] += _as_count(event.get("input_tokens"))
        bucket["output"] += _as_count(event.get("output_tokens"))
        bucket["cache_read"] += _as_count(event.get("cache_read_tokens"))
        bucket["cache_write"] += _as_count(event.get("cache_write_tokens"))
        cents = event.get("charged_cents")
        if cents is None:
            cents = event.get("cost_cents")
        if (
            isinstance(cents, int | float)
            and not isinstance(cents, bool)
            and 0 <= cents < float("inf")
        ):
            bucket["cents"] += float(cents)
        else:
            bucket["has_cents"] = False

    for idx, bucket in per_turn.items():
        turn = turns[idx]
        prompt = int(bucket["input"] + bucket["cache_read"] + bucket["cache_write"])
        turn.attributes["llm.token_count.prompt"] = prompt
        turn.attributes["llm.token_count.completion"] = int(bucket["output"])
        turn.attributes["llm.token_count.cache_read"] = int(bucket["cache_read"])
        turn.attributes["llm.token_count.cache_write"] = int(bucket["cache_write"])
        turn.attributes["llm.token_count.input_fresh"] = max(0, prompt - int(bucket["cache_read"]))
        # total_billed_prompt mirrors prompt: Cursor usage events report the
        # actual billed prompt (not context-window max), so it is the same
        # value. Without this, waste computation falls back to prompt_tokens
        # (which is also correct for Cursor, but the explicit key keeps the
        # `or` fallback working).
        turn.attributes["llm.token_count.total_billed_prompt"] = prompt
        # Contract: absent key = "no billing data" (pricing falls back to
        # the catalog); 0.0 = "genuinely billed zero". Stamping 0.0 for events
        # that carried no cost_cents would kill the catalog fallback.
        if bucket["has_cents"]:
            turn.attributes["llm.cost.billed_cents"] = bucket["cents"]
