"""Coverage guards for previously-untested live paths (T2A-22 / T12-d).

1. Codex native `token_usage_record` ledger: normal ledger, duplicate replay
   dedup vs conflicting replay refusal, non-contiguous cumulative refusal and
   fallback to legacy `token_count`, and boundary validation errors.
2. Claude Code `MAX_EVENTS` truncation pending-result classification:
   `errClass == "truncated"` with `err == False` (result exists after the cut)
   vs `errClass == "no_result"` with `err == True` (no result anywhere), and
   neither `totals.errors` nor `session.outcome` polluted by `truncated`.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentplay import builder
from agentplay._core.ingestion.coding_agent._sources.local.parsers import _codex_usage
from agentplay._core.ingestion.coding_agent._sources.local.parsers.codex import parse_codex

TS = [f"2026-03-01T12:00:{i:02d}Z" for i in range(60)]


def _u(inp: int, cached: int, out: int) -> dict:
    return {
        "input_tokens": inp,
        "cached_input_tokens": cached,
        "output_tokens": out,
        "total_tokens": inp + out,
    }


def _native(idx: int, turn_id: str, resp_id: str, u: dict, cum: dict, *, thread_id: str = "sess-nat") -> dict:
    return {
        "type": "token_usage_record",
        "timestamp": TS[idx],
        "payload": {
            "thread_id": thread_id,
            "turn_id": turn_id,
            "response_id": resp_id,
            "usage": u,
            "thread_token_usage": cum,
        },
    }


def _base_codex_rows() -> list[dict]:
    return [
        {"type": "session_meta", "timestamp": TS[0], "payload": {"id": "sess-nat", "cwd": "/repo"}},
        {"type": "turn_context", "timestamp": TS[1], "payload": {"turn_id": "nt1", "model": "gpt-5.1"}},
        {
            "type": "response_item",
            "timestamp": TS[2],
            "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "do work"}]},
        },
        _native(3, "nt1", "r1", _u(100, 40, 20), _u(100, 40, 20)),
        _native(4, "nt1", "r2", _u(60, 10, 30), _u(160, 50, 50)),
        {
            "type": "event_msg",
            "timestamp": TS[5],
            "payload": {
                "type": "token_count",
                "info": {"last_token_usage": _u(999, 0, 999), "total_token_usage": _u(999, 0, 999)},
            },
        },
    ]


def _jl(rows: list[dict]) -> bytes:
    return ("\n".join(json.dumps(r) for r in rows)).encode("utf-8")


def _turns(spans):
    return [s for s in spans if s.name.startswith("Turn ")]


def test_codex_native_ledger_normal_ignores_legacy_token_count():
    raw_lines = _codex_usage._parse_jsonl(_jl(_base_codex_rows()))
    native = _codex_usage._native_usage_events(raw_lines)
    assert native is not None and len(native) == 2
    assert all(ev["usage_basis"] == "token_usage_record" for ev in native.values())

    _, spans = parse_codex(_jl(_base_codex_rows()), "local:codex:nat")
    root = next(s for s in spans if s.parent_id is None)
    assert "llm.usage_complete" not in root.attributes  # not degraded to unknown_components
    turns = _turns(spans)
    assert len(turns) == 1
    attrs = turns[0].attributes
    # Native sums: prompt 100+60=160, cache_read 40+10=50, completion 20+30=50; legacy 999 ignored.
    assert attrs["llm.token_count.prompt"] == 160
    assert attrs["llm.token_count.cache_read"] == 50
    assert attrs["llm.token_count.completion"] == 50
    assert attrs["llm.token_count.input_fresh"] == 110
    assert attrs["llm.model_name"] == "gpt-5.1"
    assert [e["message_id"] for e in attrs["llm.cost_events"]] == ["codex-response:r1", "codex-response:r2"]


def test_codex_native_ledger_identical_replay_dedupes_and_conflict_rejects():
    rows = _base_codex_rows()
    # Identical replay of r2 (same payload + timestamp): skipped without double count.
    replay = json.loads(json.dumps(rows[4]))
    rows_ok = rows[:5] + [replay] + rows[5:]
    _, spans_ok = parse_codex(_jl(rows_ok), "local:codex:dup")
    t_ok = _turns(spans_ok)[0]
    assert t_ok.attributes["llm.token_count.prompt"] == 160
    assert len(t_ok.attributes["llm.cost_events"]) == 2

    # Conflicting payload under same response_id (different cumulative/usage, different line -> different hash):
    conflicting = json.loads(json.dumps(rows[4]))
    conflicting["payload"]["usage"] = _u(70, 10, 30)
    conflicting["payload"]["thread_token_usage"] = _u(170, 50, 50)
    lines = _codex_usage._parse_jsonl(_jl(rows[:5] + [conflicting]))
    with pytest.raises(ValueError, match="conflicting usage"):
        _codex_usage._native_usage_events(lines)

    # Through parse_codex: conflicting ledger degrades cleanly to legacy token_count without aborting.
    _, spans_conf = parse_codex(_jl(rows[:5] + [conflicting]), "local:codex:conf")
    assert _turns(spans_conf), "turns still parse when native ledger rejected"


def test_codex_native_ledger_cumulative_gap_rejected_falls_back_to_legacy_token_count():
    bad = _base_codex_rows()
    bad[4] = _native(4, "nt1", "r2", _u(60, 10, 30), _u(170, 50, 50))  # gap vs expected 160
    _, spans = parse_codex(_jl(bad), "local:codex:gap")

    root = next(s for s in spans if s.parent_id is None)
    assert root.attributes["llm.usage_complete"] is False
    assert root.attributes["llm.usage_state"] == "unknown_components"
    turns = _turns(spans)
    assert len(turns) == 1
    attrs = turns[0].attributes
    # Degraded session uses legacy token_count (999) instead of broken native numbers.
    assert attrs["llm.token_count.prompt"] == 999
    assert attrs["llm.token_count.completion"] == 999
    assert attrs["llm.cost_events"][0]["usage_basis"] == "last_token_usage"


@pytest.mark.parametrize(
    "mutate, match",
    [
        (lambda lines: lines[0].update(payload={"cwd": "/repo"}), "lacks its session owner"),
        (lambda lines: lines[3]["payload"].update(thread_id="other-thread"), "inherited native usage"),
        (lambda lines: lines[3]["payload"].update(response_id=""), "lacks response_id"),
        (lambda lines: lines[3]["payload"].update(usage=None), "lacks billed components"),
        (lambda lines: lines[3].update(timestamp=""), "lacks a timestamp"),
        (
            lambda lines: lines[3]["payload"].update(
                usage={"input_tokens": 10, "cached_input_tokens": 20, "output_tokens": 5}
            ),
            "cached input exceeds total input",
        ),
        (
            lambda lines: lines[3]["payload"].update(
                usage={"input_tokens": 10, "cached_input_tokens": 0, "output_tokens": 5, "cache_write_input_tokens": 2}
            ),
            "cache-write pricing requires",
        ),
        (
            lambda lines: lines[3]["payload"].update(
                usage={"input_tokens": -1, "cached_input_tokens": 0, "output_tokens": 5}
            ),
            "Invalid Codex usage component",
        ),
        (
            lambda lines: lines[3]["payload"].update(
                usage={"input_tokens": 10, "cached_input_tokens": 0, "output_tokens": 5, "total_tokens": 99}
            ),
            "total must equal input plus output",
        ),
    ],
)
def test_native_usage_event_validation_errors(mutate, match):
    rows = _base_codex_rows()
    mutate(rows)
    lines = _codex_usage._parse_jsonl(_jl(rows))
    with pytest.raises(ValueError, match=match):
        _codex_usage._native_usage_events(lines)


def test_native_usage_no_records_returns_none_and_missing_timestamp_key_rejected():
    lines = _codex_usage._parse_jsonl(_jl([{"type": "session_meta", "payload": {"id": "s"}}]))
    assert _codex_usage._native_usage_events(lines) is None

    rows = _base_codex_rows()
    # A `token_usage_record` whose payload lost `thread_id` key entirely -> lacks thread_id (not ValueError owner)
    rows[3]["payload"]["thread_id"] = None
    lines = _codex_usage._parse_jsonl(_jl(rows))
    with pytest.raises(ValueError, match="lacks thread_id"):
        _codex_usage._native_usage_events(lines)

    # Branch 157 partial: turn_context missing turn_id or model not usable -> models_by_turn not populated,
    # native event model falls back to "" (len(models) != 1 -> "").
    rows2 = _base_codex_rows()
    rows2[1]["payload"]["model"] = "<synthetic>"  # model_id_or_none rejects sentinel
    lines2 = _codex_usage._parse_jsonl(_jl(rows2))
    evs2 = _codex_usage._native_usage_events(lines2)
    assert evs2 and all(ev["model"] == "" for ev in evs2.values())

    # _parse_jsonl line 39: payload explicitly null after parse is skipped safely.
    raw_null = b'{"type":"response_item","payload":null}\n'
    assert len(_codex_usage._parse_jsonl(raw_null)) == 1

    # _reasoning_tokens line 119: negative/bool reasoning returns 0 without failing billing.
    rows3 = _base_codex_rows()
    rows3[3]["payload"]["usage"]["reasoning_output_tokens"] = -7
    evs3 = _codex_usage._native_usage_events(_codex_usage._parse_jsonl(_jl(rows3)))
    assert next(iter(evs3.values()))["reasoning_tokens"] == 0


def _write_claude_truncation_fixture(path: Path, *, give_noresult_late_result: bool) -> None:
    rows = [
        {"type": "user", "uuid": "u1", "sessionId": "s-tr", "cwd": "/repo", "timestamp": TS[0], "message": {"role": "user", "content": "start"}},
        {
            "type": "assistant",
            "timestamp": TS[1],
            "sessionId": "s-tr",
            "cwd": "/repo",
            "message": {
                "id": "m1",
                "model": "claude-sonnet-4-5",
                "role": "assistant",
                "content": [
                    {"type": "tool_use", "id": "t_cut", "name": "Read", "input": {"file_path": "/repo/cut.py"}},
                    {"type": "tool_use", "id": "t_nores", "name": "Read", "input": {"file_path": "/repo/nores.py"}},
                    # Third tool exceeds MAX_EVENTS=3: flips `b.truncated` without itself entering `b.events`,
                    # so `doc["events"]` holds ONLY `user` + the two calls below.
                    {"type": "tool_use", "id": "f_overflow", "name": "Read", "input": {"file_path": "/repo/overflow.py"}},
                ],
                "usage": {"input_tokens": 10, "output_tokens": 5},
            },
        },
        # Assistant message with model but NO usage dict creates a `msgs` entry with empty usage,
        # exercising `_builder_claude` `if not m["usage"]: continue` in the post-loop llm_event pass.
        {
            "type": "assistant",
            "timestamp": TS[1],
            "sessionId": "s-tr",
            "message": {
                "id": "m_no_usage",
                "model": "claude-sonnet-4-5",
                "role": "assistant",
                "content": [{"type": "text", "text": "note"}],
            },
        },
    ]
    # Everything after this point sits PAST the event cap and is never read by _read_claude_transcript.
    after_results = [
        {"type": "user", "timestamp": TS[2], "sessionId": "s-tr", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t_cut", "content": "late"}]}},
        {"type": "user", "timestamp": TS[3], "sessionId": "s-tr", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "f_overflow", "content": "late overflow"}]}},
    ]
    if give_noresult_late_result:
        after_results.append(
            {"type": "user", "timestamp": TS[4], "sessionId": "s-tr", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t_nores", "content": "also late"}]}}
        )
    path.write_text("\n".join(json.dumps(r) for r in [*rows, *after_results]) + "\n", encoding="utf-8")


def test_truncated_vs_no_result_branches_and_non_pollution(monkeypatch, tmp_path: Path):
    from agentplay._builder_outputs import classify_outcome

    monkeypatch.setattr(builder, "MAX_EVENTS", 3)

    # Mixed: one pending call has its result after cut, one has none anywhere.
    p1 = tmp_path / "mixed.jsonl"
    _write_claude_truncation_fixture(p1, give_noresult_late_result=False)
    doc = builder.build_claude_code_map(p1)

    assert doc["session"]["truncated"] is True
    assert len(doc["events"]) == 3, doc["events"]
    by_class = {e.get("errClass"): e for e in doc["events"] if e.get("errClass") in ("truncated", "no_result")}
    assert set(by_class) == {"truncated", "no_result"}, doc["events"]

    tr, nr = by_class["truncated"], by_class["no_result"]
    assert tr["err"] is False, "a tool whose result exists after the cut did not fail"
    assert nr["err"] is True
    assert doc["totals"]["errors"] == 1  # ONLY the no_result call is an error, truncated call is not
    assert doc["totals"]["errors"] == sum(1 for e in doc["events"] if e.get("err"))
    # Prove `err=False` on `truncated` prevents both totals.errors inflation (1 vs 2) and the
    # >=2 trailing_errors outcome flip to `unresolved_errors` that marking it err=True would cause.
    import copy as _copy

    simulated_old = _copy.deepcopy(doc["events"])
    next(e for e in simulated_old if e.get("errClass") == "truncated")["err"] = True
    assert sum(1 for e in simulated_old if e.get("err")) == 2
    assert classify_outcome(simulated_old, "") == "unresolved_errors"
    assert doc["session"]["outcome"] == classify_outcome(doc["events"], "") != "unresolved_errors"

    # Only-late-results case: every pending call has a result after cut -> ZERO no_result, ZERO errors,
    # all pending calls errClass == 'truncated' and outcome 'completed'.
    p2 = tmp_path / "only_late.jsonl"
    _write_claude_truncation_fixture(p2, give_noresult_late_result=True)
    doc2 = builder.build_claude_code_map(p2)
    assert doc2["session"]["truncated"] is True
    late_classes = [e.get("errClass") for e in doc2["events"] if e.get("errClass")]
    assert sorted(late_classes) == ["truncated", "truncated"], doc2["events"]
    assert doc2["totals"]["errors"] == 0
    assert all(not e.get("err") for e in doc2["events"])
    assert doc2["session"]["outcome"] == "completed"
