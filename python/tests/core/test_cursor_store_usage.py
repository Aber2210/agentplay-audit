"""Cursor store parser: billed usage, model fallback and turn attribution helpers."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from agentplay._core.ingestion.coding_agent._sources.local.parsers import cursor_store
from agentplay._core.ingestion.coding_agent._sources.local.parsers._cursor_store_usage import (
    _as_count,
    _assign_events_to_turns,
    _model_from_message,
    _session_billed_usage_attrs,
    _session_context_path_attrs,
    _stamp_turn_billed_usage,
)
from agentplay._core.ingestion.coding_agent.spans import SpanData


class _Turn:
    """Minimal duck-typed turn span (only `attributes` is mutated)."""

    def __init__(self) -> None:
        self.attributes: dict = {}


def test_model_from_message_and_last_model():
    assert _model_from_message({"providerOptions": {"cursor": {"modelName": "m1"}}}) == "m1"
    assert (
        _model_from_message(
            {
                "content": [
                    "not-a-dict",
                    {"type": "text", "providerOptions": {"cursor": {"modelName": "m2"}}},
                ]
            }
        )
        == "m2"
    )
    assert _model_from_message({"providerOptions": {"cursor": {"modelName": 5}}}) is None
    assert _model_from_message({"providerOptions": {"cursor": "bad"}}) is None
    assert _model_from_message({"providerOptions": None}) is None
    assert _model_from_message({}) is None

    messages = [
        {"providerOptions": {"cursor": {"modelName": "early"}}},
        {"content": "no model"},
        {"content": [{"providerOptions": {"cursor": {"modelName": "late"}}}]},
        {"providerOptions": {"cursor": {"modelName": ""}}},
    ]
    assert cursor_store._last_model(messages) == "late"
    assert cursor_store._last_model([]) is None
    assert cursor_store._last_model([{"content": "no model"}]) is None


def test_session_billed_usage_attrs_validates_every_numeric_field():
    attrs = _session_billed_usage_attrs(
        {
            "prompt_tokens": 100,
            "completion_tokens": 20.5,
            "cache_read_tokens": 10,
            "cache_write_tokens": 5,
            "cost_cents": 150,
        }
    )
    assert attrs == {
        "session.token_count.prompt": 100,
        "session.token_count.completion": 20.5,
        "session.token_count.cache_read": 10,
        "session.token_count.cache_write": 5,
        "session.cost_usd": 1.5,
    }

    # Zero is a real value ("billed zero"), absent is "no data".
    assert _session_billed_usage_attrs({"prompt_tokens": 0, "cost_cents": 0}) == {
        "session.token_count.prompt": 0,
        "session.cost_usd": 0.0,
    }
    # cost_cents may lag behind the token fields independently.
    assert _session_billed_usage_attrs({"prompt_tokens": 7}) == {
        "session.token_count.prompt": 7
    }
    # Malformed values are dropped, never coerced or propagated.
    assert (
        _session_billed_usage_attrs(
            {
                "prompt_tokens": True,
                "completion_tokens": -1,
                "cache_read_tokens": float("nan"),
                "cache_write_tokens": "10",
                "cost_cents": float("inf"),
            }
        )
        == {}
    )
    assert _session_billed_usage_attrs({}) == {}


def test_session_context_path_attrs_encodes_only_usable_paths():
    assert _session_context_path_attrs({"contextFiles": ["/w/a.py", "", 5, "/w/b.py"]}) == {
        "harness.context_files": '["/w/a.py","/w/b.py"]'
    }
    assert _session_context_path_attrs({"contextFiles": []}) == {}
    assert _session_context_path_attrs({"contextFiles": ["", None]}) == {}
    assert _session_context_path_attrs({"contextFiles": "not-a-list"}) == {}
    assert _session_context_path_attrs({}) == {}


def test_as_count_coerces_to_non_negative_int():
    assert _as_count(True) == 0
    assert _as_count(False) == 0
    assert _as_count(12) == 12
    assert _as_count(3.9) == 3
    assert _as_count(-4) == 0
    assert _as_count("12") == 0
    assert _as_count(None) == 0


def test_assign_events_to_turns_uses_timestamp_containment_when_available():
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    t1 = t0 + timedelta(seconds=20)
    ms = lambda dt: int(dt.timestamp() * 1000)  # noqa: E731
    events = [
        {"ts": ms(t0) - 5_000},  # before the first turn clamps to turn 0
        {"ts": ms(t0)},
        {"ts": ms(t0) + 10_000},
        {"ts": ms(t1)},
        {"ts": ms(t1) + 5_000},
    ]
    assert _assign_events_to_turns(events, [t0, t1]) == [0, 0, 0, 1, 1]


def test_assign_events_to_turns_falls_back_to_order_proportional():
    events = [{"ts": i + 1} for i in range(6)]
    # Any missing turn time disables containment.
    assert _assign_events_to_turns(events, [None, None, None]) == [0, 0, 1, 1, 2, 2]
    assert _assign_events_to_turns([{"ts": 1}], [None]) == [0]
    assert _assign_events_to_turns([{"ts": 1}, {"ts": 2}], [None, None, None]) == [0, 1]
    # Non-monotonic turn times also fall back to the order spread.
    later = datetime(2026, 1, 2, tzinfo=UTC)
    earlier = datetime(2026, 1, 1, tzinfo=UTC)
    assert _assign_events_to_turns(events[:4], [later, earlier]) == [0, 0, 1, 1]


def test_stamp_turn_billed_usage_aggregates_per_turn_and_keeps_absent_cents():
    turns = [_Turn(), _Turn(), _Turn()]
    events = [
        {
            "ts": 1,
            "input_tokens": 10,
            "output_tokens": 5,
            "cache_read_tokens": 2,
            "cache_write_tokens": 1,
            "cost_cents": 3.5,
        },
        {
            "ts": 2,
            "input_tokens": 4,
            "output_tokens": "bad",
            "cache_read_tokens": -1,
            "charged_cents": 2,
            "cost_cents": 99,
        },
        {
            "ts": 3,
            "input_tokens": True,
            "output_tokens": 1,
            # no cost fields at all -> no billed_cents key for this bucket
        },
    ]
    _stamp_turn_billed_usage(turns, [None, None, None], events)  # type: ignore[arg-type]

    # Order spread over 3 turns / 3 events: one event per turn.
    assert turns[0].attributes == {
        "llm.token_count.prompt": 13,
        "llm.token_count.completion": 5,
        "llm.token_count.cache_read": 2,
        "llm.token_count.cache_write": 1,
        "llm.token_count.input_fresh": 11,
        "llm.token_count.total_billed_prompt": 13,
        "llm.cost.billed_cents": 3.5,
    }
    assert turns[1].attributes == {
        "llm.token_count.prompt": 4,
        "llm.token_count.completion": 0,
        "llm.token_count.cache_read": 0,
        "llm.token_count.cache_write": 0,
        "llm.token_count.input_fresh": 4,
        "llm.token_count.total_billed_prompt": 4,
        # charged_cents wins over cost_cents when both are present.
        "llm.cost.billed_cents": 2.0,
    }
    assert turns[2].attributes == {
        "llm.token_count.prompt": 0,
        "llm.token_count.completion": 1,
        "llm.token_count.cache_read": 0,
        "llm.token_count.cache_write": 0,
        "llm.token_count.input_fresh": 0,
        "llm.token_count.total_billed_prompt": 0,
    }
    assert "llm.cost.billed_cents" not in turns[2].attributes


def test_stamp_turn_billed_usage_sums_multiple_events_in_one_turn():
    turns = [_Turn(), _Turn()]
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    t1 = t0 + timedelta(seconds=30)
    ms = lambda dt: int(dt.timestamp() * 1000)  # noqa: E731
    events = [
        {"ts": ms(t0), "input_tokens": 3, "cost_cents": 1.0},
        {"ts": ms(t0) + 5_000, "input_tokens": 4, "cache_read_tokens": 6, "cost_cents": 2.5},
        {"ts": ms(t1) + 1_000, "output_tokens": 2, "charged_cents": 0},
    ]
    _stamp_turn_billed_usage(turns, [t0, t1], events)  # type: ignore[arg-type]
    assert turns[0].attributes["llm.token_count.prompt"] == 13
    assert turns[0].attributes["llm.token_count.input_fresh"] == 7
    assert turns[0].attributes["llm.cost.billed_cents"] == 3.5
    assert turns[1].attributes["llm.token_count.completion"] == 2
    assert turns[1].attributes["llm.cost.billed_cents"] == 0.0


def _iso(base: datetime, seconds: int) -> str:
    return (base + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_parse_cursor_store_maps_usage_events_and_header_attrs():
    base = datetime(2026, 1, 1, tzinfo=UTC)
    ts = lambda seconds: int((base + timedelta(seconds=seconds)).timestamp() * 1000)  # noqa: E731
    header = {
        "type": "cursor_store_session",
        "agentId": "cursor-usage",
        "createdAt": ts(0),
        "cwd": "/w/repo",
        "prompt_tokens": 20,
        "completion_tokens": 6,
        "cache_read_tokens": 3,
        "cache_write_tokens": 1,
        "cost_cents": 425,
        "contextFiles": ["/w/repo/a.py"],
    }
    records = [
        header,
        {"role": "user", "content": "first", "createdAt": _iso(base, 0)},
        {
            "role": "assistant",
            "content": [{"type": "text", "text": "answer"}],
            "createdAt": _iso(base, 2),
        },
        {"role": "user", "content": "second", "createdAt": _iso(base, 20)},
        {
            "role": "assistant",
            "content": [{"type": "text", "text": "answer 2"}],
            "createdAt": _iso(base, 22),
        },
        # Event before the first turn clamps to turn 1.
        {
            "type": "cursor_usage_event",
            "ts": ts(-5),
            "input_tokens": 1,
            "cost_cents": 0.5,
        },
        # First turn's event.
        {
            "type": "cursor_usage_event",
            "ts": ts(1),
            "input_tokens": 10,
            "output_tokens": 4,
            "cache_read_tokens": 2,
            "cache_write_tokens": 1,
            "cost_cents": 1.25,
        },
        # Second turn's event; charged_cents wins over cost_cents.
        {
            "type": "cursor_usage_event",
            "ts": ts(21),
            "input_tokens": 5,
            "output_tokens": 2,
            "cache_read_tokens": 1,
            "charged_cents": 2.5,
            "cost_cents": 9.9,
        },
        # A malformed ts is dropped (logged once) without losing the rest.
        {
            "type": "cursor_usage_event",
            "ts": "2026-01-01T00:00:01Z",
            "input_tokens": 999,
        },
    ]
    data = ("\n".join(json.dumps(r) for r in records) + "\n").encode()

    _trace, spans = cursor_store.parse_cursor_store(data, "local:cursor:cursor-usage")

    root = next(s for s in spans if s.parent_id is None)
    assert root.attributes["session.token_count.prompt"] == 20
    assert root.attributes["session.token_count.completion"] == 6
    assert root.attributes["session.token_count.cache_read"] == 3
    assert root.attributes["session.token_count.cache_write"] == 1
    assert root.attributes["session.cost_usd"] == 4.25
    assert root.attributes["harness.context_files"] == '["/w/repo/a.py"]'

    turns = [s for s in spans if s.name.startswith("Turn ")]
    assert len(turns) == 2
    assert turns[0].attributes["llm.token_count.prompt"] == 14
    assert turns[0].attributes["llm.token_count.completion"] == 4
    assert turns[0].attributes["llm.token_count.cache_read"] == 2
    assert turns[0].attributes["llm.token_count.cache_write"] == 1
    assert turns[0].attributes["llm.token_count.input_fresh"] == 12
    assert turns[0].attributes["llm.cost.billed_cents"] == 1.75
    assert turns[1].attributes["llm.token_count.prompt"] == 6
    assert turns[1].attributes["llm.token_count.completion"] == 2
    assert turns[1].attributes["llm.token_count.input_fresh"] == 5
    assert turns[1].attributes["llm.cost.billed_cents"] == 2.5
    assert isinstance(root, SpanData)
