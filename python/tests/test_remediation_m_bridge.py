"""Retained-boundary tests for the span-to-map bridge, retry, remote and JSON rules."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentplay import _builder_rules, builder
from agentplay._builder_rules import RepoResolver, _remote_repo_slug
from agentplay._core.ingestion.coding_agent._sources.local.parsers.antigravity import (
    parse_antigravity,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers.claude_code import (
    parse_claude_code,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers.codex import parse_codex
from agentplay._core.ingestion.coding_agent._sources.local.parsers.copilot import parse_copilot
from agentplay._core.ingestion.coding_agent._sources.local.parsers.copilot_vscode import (
    parse_copilot_vscode,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers.cursor_agent_transcript import (
    parse_cursor_agent_transcript,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers.cursor_store import (
    parse_cursor_store,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers.kiro import parse_kiro
from agentplay._core.ingestion.coding_agent._sources.local.parsers.opencode import parse_opencode
from agentplay._core.ingestion.coding_agent._sources.local.parsers.qoder import parse_qoder
from agentplay._core.ingestion.coding_agent._sources.local.parsers.trae import parse_trae
from agentplay._core.ingestion.coding_agent._sources.local.parsers.workbuddy import (
    parse_workbuddy,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers.zcode import parse_zcode
from agentplay._core.ingestion.coding_agent._sources.local.parsers.zed import parse_zed
from agentplay._core.ingestion.coding_agent.spans import SpanData

_TS = "2026-03-01T10:00:00Z"
_T2 = "2026-03-01T10:00:05Z"


def _jl(*rows: object) -> bytes:
    return ("\n".join(json.dumps(r) for r in rows) + "\n").encode("utf-8")


def _prompt_cases(prompt: str) -> dict[str, tuple[object, bytes]]:
    ms = 1_780_000_000_000
    return {
        "antigravity": (
            parse_antigravity,
            _jl(
                {"step_index": 1, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": _TS, "content": prompt},
                {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": _T2, "content": "ok"},
            ),
        ),
        "claude-code": (
            parse_claude_code,
            _jl(
                {"type": "user", "sessionId": "s", "timestamp": _TS, "message": {"role": "user", "content": prompt}},
                {"type": "assistant", "sessionId": "s", "timestamp": _T2, "message": {"model": "m", "content": [{"type": "text", "text": "ok"}], "usage": {"input_tokens": 1, "output_tokens": 1}}},
            ),
        ),
        "codex": (
            parse_codex,
            _jl(
                {"type": "session_meta", "timestamp": _TS, "payload": {"id": "s", "originator": "codex_cli_rs"}},
                {"type": "response_item", "timestamp": _TS, "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": prompt}]}},
                {"type": "event_msg", "timestamp": _T2, "payload": {"type": "agent_message", "message": "ok"}},
            ),
        ),
        "copilot": (
            parse_copilot,
            _jl(
                {"type": "session.start", "timestamp": _TS, "data": {"sessionId": "s", "producer": "copilot-agent"}},
                {"type": "user.message", "timestamp": _TS, "data": {"content": prompt}},
                {"type": "assistant.message", "timestamp": _T2, "data": {"messageId": "m1", "content": "ok"}},
                {"type": "assistant.turn_end", "timestamp": _T2, "data": {}},
            ),
        ),
        "copilot-vscode": (
            parse_copilot_vscode,
            json.dumps(
                {
                    "sessionId": "s",
                    "creationDate": ms,
                    "requests": [
                        {
                            "requestId": "r1",
                            "timestamp": ms + 1000,
                            "isComplete": True,
                            "result": {"metadata": {"renderedUserMessage": [{"type": 1, "text": prompt}]}, "usage": {"promptTokens": 2, "completionTokens": 3}},
                            "response": [{"value": "ok"}],
                        }
                    ],
                }
            ).encode(),
        ),
        "cursor-agent-transcript": (
            parse_cursor_agent_transcript,
            _jl(
                {"role": "user", "message": {"content": [{"type": "text", "text": prompt}]}},
                {"role": "assistant", "message": {"content": [{"type": "text", "text": "ok"}]}},
            ),
        ),
        "cursor-store": (
            parse_cursor_store,
            _jl(
                {"type": "cursor_store_session", "agentId": "c1", "createdAt": ms, "updatedAt": ms + 60000},
                {"role": "user", "content": [{"type": "text", "text": prompt}]},
                {"role": "assistant", "content": [{"type": "text", "text": "ok"}]},
            ),
        ),
        "kiro": (
            parse_kiro,
            _jl(
                {"type": "kiro_session", "id": "k1", "createdAt": _TS},
                {"id": "e1", "timestamp": _TS, "payload": {"type": "user", "content": prompt}},
                {"id": "e2", "timestamp": _T2, "payload": {"type": "assistant", "content": "ok"}},
                {"id": "e3", "timestamp": _T2, "payload": {"type": "turn_end"}},
            ),
        ),
        "opencode": (
            parse_opencode,
            _jl(
                {"id": "m1", "sessionID": "o1", "message": {"role": "user", "time": {"created": ms}}, "parts": [{"type": "text", "text": prompt}]},
                {"id": "m2", "sessionID": "o1", "message": {"role": "assistant", "time": {"created": ms + 1000}}, "parts": [{"type": "text", "text": "ok"}]},
            ),
        ),
        "qoder": (
            parse_qoder,
            _jl(
                {"message": {"role": "user", "content": prompt}, "timestamp": _TS},
                {"message": {"role": "assistant", "content": "ok"}, "timestamp": _T2},
            ),
        ),
        "trae": (
            parse_trae,
            _jl(
                {"type": "trae_session", "id": "t1", "createdAt": _TS},
                {"timestamp": _TS, "payload": {"type": "user", "content": prompt}},
                {"timestamp": _T2, "payload": {"type": "assistant", "content": "ok"}},
            ),
        ),
        "workbuddy": (
            parse_workbuddy,
            _jl(
                {"type": "message", "role": "user", "timestamp": _TS, "content": [{"type": "input_text", "text": prompt}]},
                {"type": "message", "role": "assistant", "timestamp": _T2, "content": [{"type": "output_text", "text": "ok"}]},
            ),
        ),
        "zcode": (
            parse_zcode,
            _jl(
                {"type": "model_io", "sessionId": "z1", "turnId": "t1", "requestId": "r1", "startedAt": _TS, "request": {"messages": [{"role": "user", "content": prompt}]}, "response": {"text": "ok", "usage": {"inputTokens": 1, "outputTokens": 1}}},
            ),
        ),
        "zed": (
            parse_zed,
            json.dumps({"id": "z1", "created_at": _TS, "updated_at": _T2, "messages": [{"role": "user", "content": prompt}, {"role": "assistant", "content": "ok"}]}).encode(),
        ),
    }


@pytest.mark.parametrize("agent_key", sorted(_prompt_cases("x").keys()))
def test_prompt_chars_full_length_across_all_span_parsers(agent_key: str) -> None:
    prompt = "q" * 5000
    parser, raw = _prompt_cases(prompt)[agent_key]
    _, spans = parser(raw, f"local:{agent_key}:long")
    turns = [s for s in spans if s.name.startswith("Turn ")]
    assert turns, f"no turn spans for {agent_key}"
    for t in turns:
        assert len(t.attributes["input.value"]) <= 2000
        assert t.attributes.get("prompt.chars") == 5000, (agent_key, t.attributes.get("prompt.chars"))
    doc = builder.build_map_from_spans(spans, session_id=f"local:{agent_key}:long", agent_tool=agent_key)
    user_evs = [e for e in doc["events"] if e["kind"] == "user"]
    assert user_evs, f"no user events for {agent_key}"
    assert all(e["chars"] == 5000 for e in user_evs)
    assert doc["totals"]["promptChars"] == 5000 * len(user_evs)
    assert prompt not in json.dumps(doc)


def test_compaction_bridge_copilot_truncation_and_trigger_fields() -> None:
    raw = _jl(
        {"type": "session.start", "timestamp": _TS, "data": {"sessionId": "s", "producer": "copilot-agent"}},
        {"type": "user.message", "timestamp": _TS, "data": {"content": "hello"}},
        {"type": "session.truncation", "timestamp": _T2, "data": {"trigger": "auto", "note": "keep-me-not"}},
        {"type": "session.truncation", "timestamp": "2026-03-01T10:00:20Z", "data": {}},
        {"type": "assistant.message", "timestamp": "2026-03-01T10:00:25Z", "data": {"messageId": "m1", "content": "reply text"}},
        {"type": "assistant.turn_end", "timestamp": "2026-03-01T10:00:26Z", "data": {}},
    )
    _, spans = parse_copilot(raw, "local:copilot:comp")
    doc = builder.build_map_from_spans(spans, session_id="local:copilot:comp", agent_tool="copilot")
    comps = [e for e in doc["events"] if e["kind"] == "compaction"]
    assert len(comps) == 2
    assert doc["totals"]["compactions"] == 2
    assert comps[0]["trigger"] == "auto"
    assert "trigger" not in comps[1]
    assert "keep-me-not" not in json.dumps(doc)
    assert comps[0]["t"] < comps[1]["t"]


def test_compaction_bridge_codex_compacted_and_context_compacted_dedup() -> None:
    raw = _jl(
        {"type": "session_meta", "timestamp": _TS, "payload": {"id": "c", "originator": "codex_cli_rs"}},
        {"type": "response_item", "timestamp": _TS, "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "start"}]}},
        {"type": "compacted", "timestamp": _T2, "payload": {"message": "PRIVATESUMMARY"}},
        {"type": "event_msg", "timestamp": _T2, "payload": {"type": "context_compacted"}},
        {"type": "event_msg", "timestamp": "2026-03-01T10:00:20Z", "payload": {"type": "context_compacted"}},
    )
    _, spans = parse_codex(raw, "local:codex:comp")
    doc = builder.build_map_from_spans(spans, session_id="local:codex:comp", agent_tool="codex")
    comps = [e for e in doc["events"] if e["kind"] == "compaction"]
    assert len(comps) == 2
    assert doc["totals"]["compactions"] == 2
    assert "PRIVATESUMMARY" not in json.dumps(doc)


def test_compaction_bridge_span_token_fields_and_clean_trigger() -> None:
    t0 = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)
    root = SpanData("r", "t", None, "Session", "CHAIN", "OK", t0, t0, {})
    turn = SpanData("t1", "t", "r", "Turn 1", "CHAIN", "OK", t0, t0, {"input.value": "hi", "prompt.chars": 2})
    comp = SpanData(
        "c1", "t", "r", "Compaction", "CHAIN", "OK", t0, t0,
        {"compaction": True, "compaction.trigger": "manual", "preTokens": 8000, "postTokens": 900},
    )
    doc = builder.build_map_from_spans([root, turn, comp], session_id="s", agent_tool="x")
    c = next(e for e in doc["events"] if e["kind"] == "compaction")
    assert c["preTokens"] == 8000 and c["postTokens"] == 900 and c["trigger"] == "manual"
    assert doc["totals"]["compactions"] == 1
    bad = SpanData("c2", "t", "r", "Compaction", "CHAIN", "OK", t0, t0, {"compaction": True, "compaction.trigger": "free text prose"})
    doc2 = builder.build_map_from_spans([root, turn, bad], session_id="s", agent_tool="x")
    c2 = next(e for e in doc2["events"] if e["kind"] == "compaction")
    assert "trigger" not in c2


def _claude_retry_rows(cmds: list[tuple[str, bool]]) -> list[dict]:
    rows = []
    base = 1772000000.0
    for i, (cmd, fails) in enumerate(cmds):
        ts_user = datetime.fromtimestamp(base + i * 10, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        ts_asst = datetime.fromtimestamp(base + i * 10 + 1, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        ts_res = datetime.fromtimestamp(base + i * 10 + 2, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        cid = f"call_{i}"
        rows.append({"type": "user", "uuid": f"u{i:08d}-1111-4111-8111-111111111111", "sessionId": "r", "timestamp": ts_user, "message": {"role": "user", "content": f"step {i}"}})
        rows.append({
            "type": "assistant", "uuid": f"a{i:08d}-1111-4111-8111-111111111111", "sessionId": "r", "timestamp": ts_asst,
            "message": {"id": f"m{i}", "model": "claude-sonnet-4-5", "role": "assistant", "stop_reason": "tool_use",
                        "content": [{"type": "tool_use", "id": cid, "name": "Bash", "input": {"command": cmd}}],
                        "usage": {"input_tokens": 5, "output_tokens": 5}},
        })
        rows.append({"type": "user", "sessionId": "r", "timestamp": ts_res, "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": cid, "is_error": fails, "content": "Exit code 1\nfailed" if fails else "ok"}]}})
    return rows


def test_retry_grouping_distinguishes_same_verb_scripts_both_paths(tmp_path: Path) -> None:
    cmds = [
        ("npm run build", True),
        ("npm run lint", True),
        ("npm run build", True),
        ("npm run build", False),
        ("npm run build", False),
    ]
    rows = _claude_retry_rows(cmds)
    p = tmp_path / "retry.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    direct = builder.build_claude_code_map(p)

    _, spans = parse_claude_code(p.read_bytes(), "local:claude-code:retry")
    via_spans = builder.build_map_from_spans(spans, session_id="local:claude-code:retry", agent_tool="claude-code")

    for doc in (direct, via_spans):
        calls = [e for e in doc["events"] if e.get("tool") == "Bash"]
        assert len(calls) == 5
        assert "retryOf" not in calls[1] and "attempt" not in calls[1]
        assert calls[2]["retryOf"] == calls[0]["seq"] and calls[2]["attempt"] == 2
        for c in calls:
            assert not [k for k in c if k.startswith("_")]


def test_retry_command_with_secret_flag_never_leaks_and_matches_itself(tmp_path: Path) -> None:
    secret = "topsecret" + "tokenvalue"
    cmds = [
        (f"deploy-tool run --auth={secret} --target east", True),
        (f"deploy-tool run --auth={secret} --target west", True),
        (f"deploy-tool run --auth={secret} --target east", True),
    ]
    rows = _claude_retry_rows(cmds)
    fp = tmp_path / "s.jsonl"
    fp.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    doc = builder.build_claude_code_map(fp)
    raw_json = json.dumps(doc)
    assert secret not in raw_json
    calls = [e for e in doc["events"] if e.get("tool") == "Bash"]
    assert "retryOf" not in calls[1]
    assert calls[2]["retryOf"] == calls[0]["seq"] and calls[2]["attempt"] == 2


def test_debug_logs_emitted_on_swallowed_exceptions(monkeypatch, caplog) -> None:
    from agentplay._core.ingestion.coding_agent import produced

    def boom(*a, **kw):
        raise RuntimeError("detector exploded")

    monkeypatch.setattr(produced, "creation_command_attributes", boom)
    with caplog.at_level(logging.DEBUG):
        _builder_rules.pr_create_intent("Bash", {"command": "gh pr create --title x"})
    assert "pr create intent detection failed" in caplog.text

    class BadResolver:
        def resolve(self, path):
            raise RuntimeError("resolve exploded")

    caplog.clear()
    mb = builder.MapBuilder(resolver=BadResolver())
    with caplog.at_level(logging.DEBUG):
        out = mb.target(str(Path.cwd() / "no-such-dir" / "a.py"), "read")
    assert out is not None and out.get("scope") == "outside"
    assert "repo resolution failed" in caplog.text


def test_canonical_bytes_rejects_nan_and_inf_and_keeps_format() -> None:
    normal = {"b": 1, "a": ["x", 2.5], "session": {"id": "s"}}
    expected = json.dumps(normal, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    assert builder.canonical_bytes(normal) == expected
    for bad_val in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            builder.canonical_bytes({"v": bad_val})
        with pytest.raises(ValueError):
            builder.content_hash({"session": {"id": "s"}, "v": bad_val})


@pytest.mark.parametrize(
    ("url", "expected_slug"),
    [
        ("https://github.com/org/repo.git", "org/repo"),
        ("git@github.com:org/repo.git", "org/repo"),
        ("ssh://git@gitlab.example.com/org/repo.git", "org/repo"),
        ("https://user:token@host/org/repo.git", "org/repo"),
        ("https://user:s3cr3tpw@host.example/org/repo.git", "org/repo"),
        ("ssh://git@gitlab.example.com:2222/org/repo.git", "org/repo"),
    ],
)
def test_remote_repo_slug_strips_userinfo_and_scheme(url: str, expected_slug: str) -> None:
    slug = _remote_repo_slug(url)
    assert slug == expected_slug
    assert "token" not in slug and "s3cr3tpw" not in slug and "git@" not in slug


@pytest.mark.parametrize(
    "url",
    [
        "git@" + "gitlab.example.com:org/repo.git",
        "git@" + "bitbucket.org:org/repo.git",
        "alice@" + "gitlab.example.com:org/repo.git",
    ],
)
def test_remote_repo_slug_scp_user_not_leaked(url: str) -> None:
    slug = _remote_repo_slug(url)
    assert slug == "org/repo"
    assert "@" not in slug and "alice" not in slug


def test_repo_resolver_and_map_remote_field_clean_scp_and_credentials(tmp_path: Path) -> None:
    secret = "pw" + "private99"
    git_dir = tmp_path / "checkout" / ".git"
    git_dir.mkdir(parents=True)
    cfg = git_dir / "config"
    url = (
        "https://botuser:"
        + secret
        + "@selfhosted.invalid/org/repo.git"
    )
    cfg.write_text(f'[remote "origin"]\n\turl = {url}\n', encoding="utf-8")
    repo_dir = tmp_path / "checkout"
    target_file = repo_dir / "src" / "a.py"
    res = RepoResolver().resolve(str(target_file))
    assert res is not None
    _, name, slug = res
    assert name == "repo" and slug == "org/repo"

    scp_cfg = (
        "git@"
        + "gitlab.example.com:team/proj.git"
    )
    (git_dir / "config").write_text(f'[remote "origin"]\n\turl = {scp_cfg}\n', encoding="utf-8")
    res2 = RepoResolver().resolve(str(target_file))
    assert res2 is not None and res2[1] == "proj" and res2[2] == "team/proj"
