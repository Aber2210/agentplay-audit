"""JSONL sanitising and usage-ledger helpers for the Codex parser."""

from __future__ import annotations

from agentplay._core.ingestion.coding_agent._sources._jsonl_utils import (
    drop_untyped,
    parse_dt,
    parse_jsonl_records,
    source_attrs,
)
from agentplay._core.ingestion.coding_agent.spans import model_id_or_none

# Payload fields read as strings; any other type reads as absent.
_PAYLOAD_STR_FIELDS = (
    "type",
    "role",
    "model",
    "turn_id",
    "cwd",
    "call_id",
    "name",
    "id",
    "message",
)


def _parse_jsonl(data: bytes) -> list[dict]:
    """Lighter JSONL parser — Codex doesn't have noise types to skip.

    every line carries the shared source anchors (offset + hash). A retyped
    payload field reads as absent (see :func:`drop_untyped`) instead of raising
    later and losing the whole session.
    """
    records = parse_jsonl_records(data)
    for record in records:
        drop_untyped(record, ("payload",), dict)
        payload = record.get("payload")
        if payload is None:
            continue
        drop_untyped(payload, _PAYLOAD_STR_FIELDS, str)
        drop_untyped(payload, ("info",), dict)
        drop_untyped(payload, ("content",), list)
        info = payload.get("info")
        if isinstance(info, dict):
            drop_untyped(info, ("last_token_usage", "total_token_usage"), dict)
        if "content" in payload:
            payload["content"] = [b for b in payload["content"] if isinstance(b, dict)]
            for block in payload["content"]:
                drop_untyped(block, ("type", "text"), str)
    return records


def _total_only_usage(usage: dict) -> bool:
    """Recognize legacy exports whose component counters are absent/zero.

    The reported total is evidence of usage, never evidence of an input/output
    split. Nonzero conflicting components and native request ledgers still fail
    validation; this exception only preserves activity from total-only exports.
    """
    total = usage.get("total_tokens")
    return (
        type(total) is int
        and total > 0
        and all(
            key not in usage or (type(usage[key]) is int and usage[key] == 0)
            for key in (
                "input_tokens",
                "output_tokens",
                "cached_input_tokens",
                "cache_write_input_tokens",
                "reasoning_output_tokens",
            )
        )
    )


def _token_components(usage: dict) -> tuple[int, int, int]:
    """The three billed components, validated for internal consistency.

    Codex output already includes reasoning; cached input is an input subset.

    Split out of :func:`_token_usage` because the two kinds of failure below it
    mean opposite things for the running cumulative baseline. A figure that
    fails HERE is malformed: the snapshot contradicts itself and nothing in it
    can be trusted, the baseline included. A figure that passes here but is
    refused for an unpriceable extra component is well formed and its total is
    still good, so the baseline must move with it. Keeping both in one function
    is what made every cache-write record hold the baseline back.
    """
    values = []
    for key in ("input_tokens", "cached_input_tokens", "output_tokens"):
        value = usage.get(key, 0 if key == "cached_input_tokens" else None)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"Invalid Codex usage component: {key}")
        values.append(value)
    if values[1] > values[0]:
        raise ValueError("Codex cached input exceeds total input")
    if "total_tokens" in usage:
        total = usage["total_tokens"]
        if type(total) is not int or total != values[0] + values[2]:
            raise ValueError("Codex token total must equal input plus output")
    return tuple(values)


def _reasoning_tokens(usage: dict, output_tokens: int) -> int:
    """Display-only reasoning-token count from a single usage snapshot.

    Never affects billing: `_token_components` already docstrings that Codex
    `output_tokens` includes reasoning, so this is purely a breakdown for
    display, not a fourth billed component. Absent or malformed values fall
    back to 0 rather than raising — this field is optional metadata, unlike
    the billed components `_token_components` enforces. Clamped to
    `output_tokens` (the caller's already-validated billed component) so a
    malformed vendor payload can't report reasoning larger than the
    completion it is supposed to be a subset of.
    """
    value = usage.get("reasoning_output_tokens", 0)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return min(value, output_tokens)


def _reject_unpriceable_components(usage: dict) -> None:
    """Refuse a well-formed snapshot this parser cannot price.

    The current OpenAI source reports zero writes. A nonzero value from a
    different provider lacks the TTL needed to price the write.
    Codex can run models from several providers, so a nonzero write stays a
    refusal, not an assumption.
    """
    if usage.get("cache_write_input_tokens"):
        raise ValueError("Codex cache-write pricing requires provider/TTL evidence")


def _token_usage(usage: dict) -> tuple[int, int, int]:
    """Billed components, refusing anything this parser cannot price."""
    values = _token_components(usage)
    _reject_unpriceable_components(usage)
    return values


def _native_usage_events(lines: list[dict]) -> dict[str, dict] | None:
    """Return provider-owned usage records after validating their ledger."""
    if not any(line.get("type") == "token_usage_record" for line in lines):
        return None
    owner = next(
        (line.get("payload", {}).get("id") for line in lines if line.get("type") == "session_meta"),
        None,
    )
    if not isinstance(owner, str) or not owner:
        raise ValueError("Codex native usage lacks its session owner")
    models_by_turn: dict[str, set[str]] = {}
    for line in lines:
        if line.get("type") == "turn_context":
            context = line.get("payload", {})
            model = model_id_or_none(context.get("model"))
            if context.get("turn_id") and model:
                models_by_turn.setdefault(context["turn_id"], set()).add(model)

    events: dict[str, dict] = {}
    seen_native: dict[str, tuple[dict, str]] = {}
    native_total = (0, 0, 0)
    for line in lines:
        kind = line.get("type")
        payload = line.get("payload", {})
        if kind == "token_usage_record":
            for key in ("thread_id", "turn_id", "response_id"):
                if not isinstance(payload.get(key), str) or not payload[key]:
                    raise ValueError(f"Codex native usage lacks {key}")
            if payload["thread_id"] != owner:
                raise ValueError("Codex inherited native usage requires owner reconciliation")
            usage_record = payload.get("usage")
            cumulative_record = payload.get("thread_token_usage")
            if not isinstance(usage_record, dict) or not isinstance(cumulative_record, dict):
                raise ValueError("Codex native usage lacks billed components")
            usage = _token_usage(usage_record)
            cumulative = _token_usage(cumulative_record)
            timestamp = line.get("timestamp")
            if not isinstance(timestamp, str) or not timestamp:
                raise ValueError("Codex native usage lacks a timestamp")
            parse_dt(timestamp)
            response_id = payload["response_id"]
            identity = (payload, timestamp)
            if response_id in seen_native:
                if seen_native[response_id] != identity:
                    raise ValueError("Codex native response has conflicting usage")
                continue
            if cumulative != tuple(a + b for a, b in zip(native_total, usage, strict=True)):
                raise ValueError("Codex native cumulative usage has a gap or legacy prefix")
            seen_native[response_id] = identity
            native_total = cumulative
            models = models_by_turn.get(payload["turn_id"], set())
            model = next(iter(models)) if len(models) == 1 else ""
            anchor = source_attrs(line)
            events[anchor["source.content_hash"]] = {
                "timestamp": timestamp,
                "request_id": None,
                "message_id": f"codex-response:{response_id}",
                "turn_id": payload["turn_id"],
                "model": model,
                "input_tokens": usage[0] - usage[1],
                "cache_read_tokens": usage[1],
                "cache_write_5m_tokens": 0,
                "cache_write_1h_tokens": 0,
                "output_tokens": usage[2],
                "reasoning_tokens": _reasoning_tokens(usage_record, usage[2]),
                "usage_basis": "token_usage_record",
                **anchor,
            }
    return events
