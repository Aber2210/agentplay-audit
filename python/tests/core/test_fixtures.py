"""File-based fixtures for the six newer agents.

The inline fixtures in `test_new_agent_parsers.py` prove the parsers run; these
files pin the on-disk shapes as data, so a shape change shows up as a diff
instead of hiding inside a Python literal. Each file is synthesized: real key
names, roles, tool-call and usage shapes, fabricated text.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentplay import builder
from agentplay._core.ingestion.coding_agent._sources.local.parsers import (
    detect_agent,
    parse_antigravity,
    parse_qoder,
    parse_trae,
    parse_workbuddy,
    parse_zcode,
    parse_zed,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers.base import AgentType

FIXTURES = Path(__file__).parent.parent / "fixtures"


def _turns(spans):
    return [s for s in spans if s.name.startswith("Turn ")]


def _tools(spans):
    root = next(s for s in spans if s.parent_id is None)
    return [s for s in spans if s.parent_id not in (None, root.span_id) and not s.name.startswith("Turn ")]


@pytest.mark.parametrize(
    ("agent", "rel_path", "parser", "expected"),
    [
        ("antigravity", "antigravity/transcript.jsonl", parse_antigravity, AgentType.ANTIGRAVITY),
        ("workbuddy", "workbuddy/session.jsonl", parse_workbuddy, AgentType.WORKBUDDY),
        ("zcode", "zcode/model_io.jsonl", parse_zcode, AgentType.ZCODE),
        ("trae", "trae/session.jsonl", parse_trae, AgentType.TRAE),
        ("qoder", "qoder/session.jsonl", parse_qoder, AgentType.QODER),
    ],
)
def test_jsonl_fixture_parses(agent, rel_path, parser, expected):
    data = (FIXTURES / rel_path).read_bytes()
    assert detect_agent(data) is expected
    _, spans = parser(data, f"local:{agent}:fixture")
    assert _turns(spans), "a fixture must produce at least one turn"
    assert _tools(spans), "a fixture must produce at least one tool span"


def test_zed_fixture_parses():
    data = (FIXTURES / "zed/conversation.json").read_bytes()
    _, spans = parse_zed(data, "local:zed:conv-fixture")
    assert _turns(spans)
    tools = _tools(spans)
    assert [t.name for t in tools] == ["Read"]
    assert tools[0].status_code == "OK"


def test_workbuddy_fixture_yields_a_title():
    """The harness envelope must not swallow the `<user_query>` prompt."""
    from agentplay.discover import Candidate, local_titles

    path = FIXTURES / "workbuddy/session.jsonl"
    c = Candidate(
        session_id="local:workbuddy:fixture",
        agent="workbuddy",
        path=str(path),
        mtime=path.stat().st_mtime,
    )
    title, _tasks = local_titles(c, source=None)
    assert title == "修改地图"


def test_zcode_fixture_usage_is_not_double_counted():
    """`inputTokens` already contains the cache read; `total == input + output`."""
    data = (FIXTURES / "zcode/model_io.jsonl").read_bytes()
    _, spans = parse_zcode(data, "local:zcode:sess_fixture")
    turns = _turns(spans)
    assert len(turns) == 1
    turn = turns[0]
    # Turn-level counters sum its two requests: (686824-683904) + (2000-1500).
    assert turn.attributes["llm.token_count.input_fresh"] == 2_920 + 500
    assert turn.attributes["llm.token_count.cache_read"] == 683_904 + 1_500

    doc = builder.build_map_from_spans(
        spans, session_id="local:zcode:sess_fixture", agent_tool="zcode"
    )
    assert doc["totals"]["requests"] == 2
    assert doc["totals"]["maxContext"] == 686_824
    llm = [e for e in doc["events"] if e["kind"] == "llm"]
    assert [e["in"] for e in llm] == [2_920, 500]


def test_trae_fixture_has_no_phantom_subagent():
    data = (FIXTURES / "trae/session.jsonl").read_bytes()
    _, spans = parse_trae(data, "local:trae:session-fixture")
    names = [t.name for t in _tools(spans)]
    assert "finish" in names
    assert "Task" not in names
    # Two identical calls in the same second must still get distinct ids.
    ids = [t.span_id for t in _tools(spans)]
    assert len(ids) == len(set(ids))


def test_fixtures_are_small_and_text_only():
    """Fixtures are committed test data: keep them tiny and free of binaries."""
    for path in FIXTURES.rglob("*"):
        if path.is_dir():
            continue
        assert path.stat().st_size < 64_000, path
        assert path.suffix in {".json", ".jsonl"}, path
        json.loads(path.read_text(encoding="utf-8").splitlines()[0]) if path.suffix == ".jsonl" else json.loads(
            path.read_text(encoding="utf-8")
        )
