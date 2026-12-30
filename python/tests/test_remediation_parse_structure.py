"""Regression tests for T07: dual-home conflicts, codex prompt/pending turns, builder file cap, source cache/size, qoder/zed."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentplay._core.ingestion.coding_agent._sources._base import OversizedSessionError
from agentplay._core.ingestion.coding_agent._sources.local import source as source_mod
from agentplay._core.ingestion.coding_agent._sources.local.parsers import parse_codex, parse_qoder, parse_zed
from agentplay._core.ingestion.coding_agent._sources.local.source import LocalSource
from agentplay.builder import MapBuilder


def _claude_lines(sid: str = "sess-1") -> str:
    rows = [
        {
            "type": "user", "sessionId": sid, "uuid": "u1", "timestamp": "2026-01-01T00:00:00Z",
            "message": {"role": "user", "content": "hello"},
        },
        {
            "type": "assistant", "sessionId": sid, "uuid": "a1", "timestamp": "2026-01-01T00:00:01Z",
            "message": {
                "id": "m1", "role": "assistant", "model": "claude-x",
                "content": [{"type": "text", "text": "hi"}], "usage": {"input_tokens": 2, "output_tokens": 3},
            },
        },
    ]
    return "\n".join(json.dumps(r) for r in rows) + "\n"


def _write_home_session(home: Path, sid: str = "sess-1") -> Path:
    p = home / "projects" / "-w"
    p.mkdir(parents=True, exist_ok=True)
    f = p / f"{sid}.jsonl"
    f.write_text(_claude_lines(sid), encoding="utf-8")
    return f


def _write_manifest(home: Path, *, user_uuid: str, org_uuid: str | None = None) -> None:
    mdir = home / "_manifest"
    mdir.mkdir(parents=True, exist_ok=True)
    (mdir / "20260101T000000Z.json").write_text(
        json.dumps({"entelligence": {"user_uuid": user_uuid, "org_uuid": org_uuid}}), encoding="utf-8"
    )


def test_dual_home_missing_manifest_on_one_side_indexes_once(tmp_path) -> None:
    h1, h2 = tmp_path / "h1", tmp_path / "h2"
    _write_home_session(h1)
    _write_home_session(h2)
    _write_manifest(h1, user_uuid="u1")

    ls = LocalSource(claude_code_homes=[h1, h2], codex_homes=[])
    idx = ls._build_index()  # noqa: SLF001
    assert list(idx) == ["local:claude-code:sess-1"]


def test_dual_home_real_owner_conflict_skips_duplicate_without_raising(tmp_path, caplog) -> None:
    h1, h2 = tmp_path / "h1", tmp_path / "h2"
    _write_home_session(h1)
    _write_home_session(h2)
    _write_manifest(h1, user_uuid="u1", org_uuid="o1")
    _write_manifest(h2, user_uuid="u2", org_uuid="o1")

    ls = LocalSource(claude_code_homes=[h1, h2], codex_homes=[])
    idx = ls._build_index()  # noqa: SLF001
    assert list(idx) == ["local:claude-code:sess-1"]
    assert any("conflicting owner identity" in r.getMessage() for r in caplog.records)
    # And spans still build cleanly for the surviving session.
    assert ls.get_spans_by_session("local:claude-code:sess-1")


def test_source_cache_returns_deep_copies_and_preflights_size(tmp_path, monkeypatch) -> None:
    h1 = tmp_path / "h1"
    jsonl = _write_home_session(h1)
    ls = LocalSource(claude_code_homes=[h1], codex_homes=[])

    s1 = ls.get_spans_by_session("local:claude-code:sess-1")
    assert s1
    orig_len = len(s1)
    orig_attr_keys = set(s1[0].attributes)
    # Mutate BOTH first-returned list and span attributes, then mutate again on hit.
    s1[0].attributes["polluted.first"] = 1
    s1.append(s1[0])
    s2 = ls.get_spans_by_session("local:claude-code:sess-1")
    assert len(s2) == orig_len
    assert set(s2[0].attributes) == orig_attr_keys
    s2[0].attributes["polluted.second"] = 2
    s3 = ls.get_spans_by_session("local:claude-code:sess-1")
    assert "polluted.second" not in s3[0].attributes

    # Pre-read stat size check must fire OversizedSessionError before read_bytes.
    monkeypatch.setattr(source_mod, "MAX_SESSION_BYTES", 10)
    real_read_bytes = Path.read_bytes

    def guarded_read(self):
        if self == jsonl:
            raise AssertionError("read_bytes called before size preflight rejected oversize file")
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", guarded_read)
    with pytest.raises(OversizedSessionError):
        ls._parse_spans("local:claude-code:sess-1")  # noqa: SLF001


class _RepoResolver:
    def __init__(self, root: str) -> None:
        self.root = root

    def resolve(self, path: str):
        norm = path.replace("\\", "/")
        if norm.startswith(self.root + "/"):
            return self.root, "repo", "acme/repo"
        return None


def test_builder_cap_prunes_phantom_files_and_keeps_dense_ids(monkeypatch) -> None:
    monkeypatch.setattr("agentplay.builder.MAX_EVENTS", 8)
    root = "C:/repo" if Path("C:/").drive else "/repo"
    mb = MapBuilder(resolver=_RepoResolver(root))
    for i in range(7):
        mb.add({"kind": "user", "agent": "main", "chars": 2}, 100.0 + i)
    # 1st tool event fits slot 8; next 3 are dropped by the MAX_EVENTS cap, but
    # `target()` already registered all four files before `add()` dropped them.
    for i in range(4):
        mb.tool_event(
            tool="Read", inp={"file_path": f"{root}/phantom_{i}.py"}, cwd=root, agent="main", ts=200.0 + i
        )

    doc = mb.finish(session={"id": "s-cap", "startedAt": "2026-01-01T00:00:00Z", "agentTool": "claude-code"})
    assert doc["session"]["truncated"] is True
    files = doc["files"]
    assert len(files) == 1 and files[0]["path"] == "phantom_0.py"
    assert [f["id"] for f in files] == list(range(len(files)))
    for f in files:
        assert f["first"] is not None and (f["reads"] + f["edits"] + f["hits"]) > 0
    assert doc["totals"]["filesTouched"] == len(files)
    for ev in doc["events"]:
        for tg in ev.get("targets", []):
            if "file" in tg:
                assert files[tg["file"]]["id"] == tg["file"]


def _codex_line(tp: str, ts: str, payload: dict) -> bytes:
    return json.dumps({"type": tp, "timestamp": ts, "payload": payload}).encode() + b"\n"


def _user_msg(text: str) -> dict:
    return {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}


def test_codex_hash_and_angle_prompts_open_turns_but_context_envelopes_do_not() -> None:
    ts = "2026-01-01T00:00:00Z"
    data = (
        _codex_line("response_item", "2026-01-01T00:00:00Z", _user_msg("first prompt"))
        + _codex_line("response_item", "2026-01-01T00:00:01Z", {
            "type": "function_call", "call_id": "c1", "name": "exec_command", "arguments": '{"command":"ls"}',
        })
        + _codex_line("response_item", "2026-01-01T00:00:02Z", _user_msg("# AGENTS.md instructions for repo\nrules"))
        + _codex_line("response_item", "2026-01-01T00:00:03Z", _user_msg("<environment_context>\n<cwd>/x</cwd>\n</environment_context>"))
        + _codex_line("response_item", "2026-01-01T00:00:04Z", _user_msg("<user_instructions>\nrules\n</user_instructions>"))
        + _codex_line("response_item", "2026-01-01T00:00:10Z", _user_msg("# Fix the bug in parser.py"))
        + _codex_line("response_item", "2026-01-01T00:00:11Z", {
            "type": "function_call", "call_id": "c2", "name": "exec_command", "arguments": '{"command":"pytest"}',
        })
        + _codex_line("response_item", "2026-01-01T00:00:12Z", {
            "type": "function_call_output", "call_id": "c2", "output": "passed",
        })
        + _codex_line("response_item", "2026-01-01T00:00:20Z", _user_msg("<custom>user snippet</custom> question"))
    )
    assert ts
    _trace, spans = parse_codex(data, "local:codex:cs1")
    turns = [s for s in spans if s.name.startswith("Turn ")]
    assert len(turns) == 3
    assert turns[0].attributes["input.value"] == "first prompt"
    assert turns[1].attributes["input.value"] == "# Fix the bug in parser.py"
    assert turns[2].attributes["input.value"] == "<custom>user snippet</custom> question"
    tool_c2 = next(s for s in spans if s.span_id.endswith(":tool:c2"))
    assert tool_c2.parent_id == turns[1].span_id


def test_codex_unpaired_and_late_tool_outputs_stay_with_issuing_turn() -> None:
    data = (
        _codex_line("response_item", "2026-01-01T00:00:00Z", _user_msg("turn 1"))
        + _codex_line("response_item", "2026-01-01T00:00:01Z", {
            "type": "function_call", "call_id": "dangling1", "name": "exec_command", "arguments": '{"command":"sleep 99"}',
        })
        + _codex_line("response_item", "2026-01-01T00:00:02Z", {
            "type": "function_call", "call_id": "late1", "name": "exec_command", "arguments": '{"command":"ls"}',
        })
        + _codex_line("response_item", "2026-01-01T00:00:10Z", _user_msg("turn 2"))
        + _codex_line("response_item", "2026-01-01T00:00:11Z", {
            "type": "function_call_output", "call_id": "late1", "output": "late result",
        })
    )
    _trace, spans = parse_codex(data, "local:codex:cs2")
    turns = [s for s in spans if s.name.startswith("Turn ")]
    assert len(turns) == 2
    t1, t2 = turns
    t1_tools = [s for s in spans if s.parent_id == t1.span_id and s.parent_id != s.trace_id and ":tool:" in s.span_id]
    t2_tools = [s for s in spans if s.parent_id == t2.span_id and ":tool:" in s.span_id]
    assert {s.span_id.rsplit(":", 1)[-1] for s in t1_tools} == {"dangling1", "late1"}
    assert t2_tools == []
    for tool in t1_tools:
        assert tool.start_time >= t1.start_time
        assert tool.start_time < t2.start_time
        assert tool.end_time <= t1.end_time


@pytest.mark.parametrize("bad_type", [[], {"t": 1}, 123])
def test_qoder_and_zed_shared_pending_anchors_and_type_guards(bad_type) -> None:
    qoder_rows = [
        {"role": "user", "parts": [{"type": "text", "text": "go"}], "timestamp": "2026-01-01T00:00:00Z"},
        {
            "role": "assistant", "timestamp": "2026-01-01T00:00:01Z",
            "parts": [
                {"type": "tool-invocation", "toolCallId": "d1", "toolName": "read_file", "args": {"path": "a.py"}},
                {"type": "tool-invocation", "toolName": "read_file", "args": {"path": "b.py"}},  # id-less
                {"type": "tool-result", "toolCallId": "orphan-q", "output": "orphan"},  # orphan result
                {"type": bad_type, "text": "non-str type part"},
            ],
        },
    ]
    qdata = b"".join(json.dumps(r).encode() + b"\n" for r in qoder_rows)
    _tq, qspans = parse_qoder(qdata, "local:qoder:q1")
    qtools = [s for s in qspans if s.parent_id and ":tool:" in s.span_id]
    assert len(qtools) == 3  # dangling + id-less immediate + orphan result
    for s in qtools:
        assert s.attributes.get("source.kind") == "jsonl"
        assert s.attributes.get("source.content_hash")
        assert s.attributes.get("source.byte_offset") is not None

    zdoc = {
        "id": "z1",
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "hi"}]},
            {
                "role": "assistant",
                "content": [
                    {"type": "tool_use", "id": "zd1", "name": "read", "input": {"path": "a"}},
                    {"type": "tool_use", "name": "read", "input": {"path": "b"}},  # id-less
                    {"type": "tool_result", "tool_call_id": "z-orphan", "content": "res"},
                ],
            },
            {
                "role": "tool",
                "content": [
                    {"type": bad_type, "tool_call_id": "bad"},
                    {"type": "tool_result", "tool_call_id": "z-orphan-2", "content": "text"},
                ],
            },
        ],
    }
    _tz, zspans = parse_zed(json.dumps(zdoc).encode(), "local:zed:z1")
    ztools = [s for s in zspans if s.parent_id and ":tool:" in s.span_id]
    # dangling `zd1` + id-less immediate + inline orphan `z-orphan` + one span for `role="tool"` msg = 4
    assert len(ztools) == 4
    for s in ztools:
        assert s.attributes.get("source.kind") == "json_doc"
        assert s.attributes.get("source.content_hash")
