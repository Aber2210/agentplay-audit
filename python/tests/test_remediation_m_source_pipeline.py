"""Retained-boundary tests for ZCode, Cursor override, OpenCode stamp, caps and caches."""

from __future__ import annotations

import ast
import builtins
import inspect
import io
import json
import logging
import os
import sqlite3
import textwrap
import threading
from dataclasses import fields
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentplay import builder, discover, materialize, pipeline
from agentplay._core.ingestion.coding_agent._sources import _base
from agentplay._core.ingestion.coding_agent._sources._base import NoParserError
from agentplay._core.ingestion.coding_agent._sources.local import source as source_mod
from agentplay._core.ingestion.coding_agent._sources.local._head_scan import (
    _looks_like_zed_conversation,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers.base import (
    AgentType,
    detect_agent,
)
from agentplay._core.ingestion.coding_agent.spans import SpanData
from agentplay.materialize import AgentKind, HomeSpec, _opencode
from agentplay.materialize._opencode import find_opencode_candidates
from agentplay.store import Store

_TS = "2026-03-01T10:00:00Z"
_T2 = "2026-03-01T10:00:05Z"


def _jl(*rows: object) -> bytes:
    return ("\n".join(json.dumps(r) for r in rows) + "\n").encode("utf-8")


def _zcode_rows(sid: str, prompt: str = "hello zcode") -> bytes:
    return _jl(
        {
            "type": "model_io",
            "sessionId": sid,
            "turnId": "turn1",
            "requestId": "req1",
            "startedAt": _TS,
            "completedAt": _T2,
            "request": {"messages": [{"role": "user", "content": prompt}]},
            "response": {"text": "done", "usage": {"inputTokens": 12, "outputTokens": 3}},
            "model": {"modelId": "glm-4.6", "providerId": "zai"},
        }
    )


def test_zcode_subagent_rollout_not_a_top_level_session(tmp_path: Path, monkeypatch) -> None:
    zhome = tmp_path / "zcode"
    rollout = zhome / "cli" / "rollout"
    (rollout / "slim").mkdir(parents=True)
    (rollout / "model-io-sess_main01.jsonl").write_bytes(_zcode_rows("sess_main01"))
    (rollout / "model-io-sess_subagent_agent9.jsonl").write_bytes(_zcode_rows("sess_subagent_agent9", "sub prompt"))
    (rollout / "slim" / "model-io-sess_subagent_agent9.jsonl.slim.jsonl").write_bytes(
        _zcode_rows("sess_subagent_agent9", "sub prompt slim")
    )
    monkeypatch.setenv("AGENTPLAY_ZCODE_HOMES", str(zhome))

    # Direct walker check: both subagent files counted as subagent_component.
    ls = discover.local_source(discover.Homes.default(), {"zcode"})
    sids = [r.session_id for r in ls.iter_session_refs()]
    assert sids == ["local:zcode:sess_main01"]
    skipped = ls.discovery_stats()["zcode"]["skipped"]
    assert skipped.get("subagent_component") == 2

    store = Store(tmp_path / "store")
    rep = pipeline.build_all(agents={"zcode"}, store=store, rebuild=True)
    assert rep.failed == 0 and rep.built == 1 and rep.found == 1
    assert set(store.index) == {"local:zcode:sess_main01"}
    rows = store.rows() if hasattr(store, "rows") else list(store.index.values())
    main_visible = [r for r in rows if r.get("role") not in ("subagent", "helper")]
    assert len(main_visible) == 1
    assert main_visible[0]["sessionId"] == "local:zcode:sess_main01"
    assert "role" in main_visible[0]
    doc = store.get("local:zcode:sess_main01")
    assert doc is not None and doc["events"]


def _cursor_homes(cursor_dirs: list[Path]) -> discover.Homes:
    h = discover.Homes.default()
    from dataclasses import replace

    return replace(h, cursor=cursor_dirs)


def test_cursor_composer_honors_explicit_homes_override_only(tmp_path: Path, monkeypatch) -> None:
    custom_home = tmp_path / "custom-cursor"
    custom_db = custom_home / "User" / "globalStorage" / "state.vscdb"
    custom_db.parent.mkdir(parents=True)
    custom_db.write_bytes(b"custom-db")
    default_db = tmp_path / "default" / "state.vscdb"
    default_db.parent.mkdir(parents=True)
    default_db.write_bytes(b"default-db")

    default_calls: list[int] = []
    monkeypatch.setattr(
        materialize,
        "default_state_db_path",
        lambda: (default_calls.append(1), default_db)[1],
    )
    seen_dbs: list[Path | None] = []
    monkeypatch.setattr(
        materialize,
        "find_cursor_composer_candidates",
        lambda *, state_db=None, cache_root=None: (seen_dbs.append(state_db), iter([]))[1],
    )
    monkeypatch.setattr(
        materialize, "find_cursor_store_candidates", lambda *a, **kw: iter([])
    )
    monkeypatch.setenv("AGENTPLAY_CURSOR_HOMES", str(custom_home))

    homes = _cursor_homes([custom_home])
    assert discover._cursor_composer_dbs(homes) == [custom_db]
    discover.materialize_all(homes, {"cursor"})
    assert seen_dbs == [custom_db]
    assert default_calls == []  # default global DB never even resolved


def test_cursor_composer_without_override_uses_default(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("AGENTPLAY_CURSOR_HOMES", raising=False)
    default_db = tmp_path / "default" / "state.vscdb"
    default_db.parent.mkdir(parents=True)
    default_db.write_bytes(b"default-db")
    monkeypatch.setattr(materialize, "default_state_db_path", lambda: default_db)
    seen_dbs: list[Path | None] = []
    monkeypatch.setattr(
        materialize,
        "find_cursor_composer_candidates",
        lambda *, state_db=None, cache_root=None: (seen_dbs.append(state_db), iter([]))[1],
    )
    monkeypatch.setattr(materialize, "find_cursor_store_candidates", lambda *a, **kw: iter([]))
    homes = _cursor_homes([tmp_path / "cursor-h"])
    assert discover._cursor_composer_dbs(homes) == [default_db]
    discover.materialize_all(homes, {"cursor"})
    assert seen_dbs == [default_db]


def _make_oc_db(path: Path, sessions: list[tuple[str, str, int]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE IF NOT EXISTS session (id TEXT, project_id TEXT, directory TEXT, time_updated INTEGER)")
    con.execute("CREATE TABLE IF NOT EXISTS message (id TEXT, session_id TEXT, time_created INTEGER, data TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS part (message_id TEXT, time_created INTEGER, id TEXT, data TEXT)")
    for sid, proj, updated in sessions:
        con.execute("INSERT OR REPLACE INTO session VALUES (?, ?, ?, ?)", (sid, proj, "/work", updated))
        con.execute(
            "INSERT INTO message VALUES (?, ?, ?, ?)",
            (f"m_{sid}", sid, updated, json.dumps({"role": "user", "content": f"hello {sid}"})),
        )
    con.commit()
    con.close()


def test_opencode_stamp_warm_hit_skips_decode_and_rebuilds_on_change(tmp_path: Path, monkeypatch) -> None:
    home = tmp_path / "oc-home"
    db = home / "opencode.db"
    _make_oc_db(db, [("s1", "p", 1_700_000_000_000), ("s2", "p", 1_700_000_010_000)])
    spec = HomeSpec(kind=AgentKind.OPENCODE, path=home)
    cache = tmp_path / "cache"

    first = list(find_opencode_candidates(spec, cache_root=cache))
    assert len(first) == 2
    stamp = cache / spec.label / ".agentplay-stamp.json"
    assert stamp.is_file()

    strict = False
    synth_calls: list[str] = []
    orig_synth = _opencode._opencode_synthesize
    orig_copy = _opencode.shutil.copyfile

    def counting_synth(con, sid):
        synth_calls.append(sid)
        if strict:
            raise AssertionError("warm stamp hit must not synthesize sessions")
        return orig_synth(con, sid)

    def strict_copy(*a, **kw):
        if strict:
            raise AssertionError("warm stamp hit must not copy the database")
        return orig_copy(*a, **kw)

    monkeypatch.setattr(_opencode, "_opencode_synthesize", counting_synth)
    monkeypatch.setattr(_opencode.shutil, "copyfile", strict_copy)

    strict = True
    second = list(find_opencode_candidates(spec, cache_root=cache))
    assert {s.rel_path for s in second} == {s.rel_path for s in first}
    assert synth_calls == []
    for s in second:
        assert s.abs_path.is_file() and b"hello" in s.abs_path.read_bytes()

    # Source DB content changes -> stamp mismatch -> decode runs again and writes new content.
    strict = False
    con = sqlite3.connect(str(db))
    con.execute(
        "INSERT INTO message VALUES (?, ?, ?, ?)",
        ("m_extra", "s1", 1_700_000_020_000, json.dumps({"role": "user", "content": "changed body marker"})),
    )
    con.commit()
    con.close()
    third = list(find_opencode_candidates(spec, cache_root=cache))
    assert synth_calls, "changed DB must re-synthesize"
    s1_path = next(s.abs_path for s in third if s.rel_path.name == "s1.jsonl")
    assert b"changed body marker" in s1_path.read_bytes()


def test_opencode_stamp_orphan_cleanup_and_deleted_cache_rebuild(tmp_path: Path) -> None:
    home = tmp_path / "oc-home"
    db = home / "opencode.db"
    _make_oc_db(db, [("s1", "p", 1_700_000_000_000), ("s2", "p", 1_700_000_010_000)])
    spec = HomeSpec(kind=AgentKind.OPENCODE, path=home)
    cache = tmp_path / "cache"
    list(find_opencode_candidates(spec, cache_root=cache))

    s2_file = cache / spec.label / "p" / "s2.jsonl"
    assert s2_file.is_file()
    con = sqlite3.connect(str(db))
    con.execute("DELETE FROM session WHERE id = 's2'")
    con.commit()
    con.close()

    out2 = list(find_opencode_candidates(spec, cache_root=cache))
    assert len(out2) == 1
    assert not s2_file.exists() and not Path(str(s2_file) + ".digest").exists()

    # Extra orphan planted in cache with an unchanged DB must still be reconciled.
    orphan = cache / spec.label / "p" / "ghost.jsonl"
    orphan.write_bytes(b'{"stale": true}\n')
    out3 = list(find_opencode_candidates(spec, cache_root=cache))
    assert len(out3) == 1 and not orphan.exists()

    # A missing expected cache file must never be short-circuited as complete.
    s1_file = cache / spec.label / "p" / "s1.jsonl"
    s1_file.unlink()
    out4 = list(find_opencode_candidates(spec, cache_root=cache))
    assert len(out4) == 1 and s1_file.is_file() and b"hello s1" in s1_file.read_bytes()


def _write_codex_session(home: Path, name: str = "rollout-abc") -> Path:
    f = home / "sessions" / f"{name}.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(
        _jl(
            {"type": "session_meta", "timestamp": _TS, "payload": {"id": name, "originator": "codex_cli_rs", "cwd": "/repo"}},
            {"type": "response_item", "timestamp": _TS, "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "fix a bug in parser"}]}},
            {"type": "event_msg", "timestamp": _T2, "payload": {"type": "agent_message", "message": "done"}},
        )
    )
    return f


def test_byte_cap_single_source_and_both_too_large_paths_in_build_all(tmp_path: Path, monkeypatch, caplog) -> None:
    assert discover.MAX_SOURCE_BYTES == source_mod.MAX_SESSION_BYTES == _base.MAX_SESSION_BYTES
    chome = tmp_path / "codex-home"
    f = _write_codex_session(chome)
    monkeypatch.setenv("AGENTPLAY_CODEX_HOMES", str(chome))
    monkeypatch.setenv("AGENTPLAY_HOME", str(tmp_path / "aghome"))
    ls = discover.local_source(discover.Homes.default(), {"codex"})
    cands = discover.candidates(ls)
    assert len(cands) == 1
    cand_sid = cands[0].session_id

    # 1) discover-layer cap -> SkipSession('too_large') -> build_all skip_reasons['too_large'].
    monkeypatch.setattr(discover, "MAX_SOURCE_BYTES", 50)
    with caplog.at_level(logging.WARNING):
        rep1 = pipeline.build_all(agents={"codex"}, store=Store(tmp_path / "st1"), rebuild=True)
    assert rep1.failed == 0 and rep1.skipped == 1 and rep1.skip_reasons["too_large"] == 1
    assert cand_sid in caplog.text

    # 2) parser-layer MAX_SESSION_BYTES cap -> OversizedSessionError -> build_all skip.
    caplog.clear()
    monkeypatch.setattr(discover, "MAX_SOURCE_BYTES", 1024 * 1024 * 1024)
    monkeypatch.setattr(source_mod, "MAX_SESSION_BYTES", 50)
    with caplog.at_level(logging.WARNING), pytest.MonkeyPatch.context():
        rep2 = pipeline.build_all(agents={"codex"}, store=Store(tmp_path / "st2"), rebuild=True)
    assert rep2.failed == 0 and rep2.skipped == 1 and rep2.skip_reasons["too_large"] == 1
    assert cand_sid in caplog.text and f.stat().st_size > 50


def _write_claude_session(home: Path, sid: str, repo_dir: Path | None = None) -> Path:
    p = home / "projects" / "proj" / f"{sid}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    cwd = str(repo_dir) if repo_dir is not None else "/repo"
    rows = [
        {"type": "ai-title", "sessionId": sid, "title": f"Title for {sid}", "timestamp": _TS},
        {"type": "user", "uuid": f"11111111-1111-4111-8111-{abs(hash(sid)) % 10**12:012d}", "sessionId": sid, "cwd": cwd, "timestamp": _TS, "message": {"role": "user", "content": f"Prompt one for {sid}"}},
        {"type": "assistant", "sessionId": sid, "cwd": cwd, "timestamp": _T2, "message": {"id": f"m_{sid}", "model": "claude-sonnet-4-5", "role": "assistant", "content": [{"type": "text", "text": "Working on it."}, {"type": "tool_use", "id": f"tu_{sid}", "name": "Bash", "input": {"command": "pytest"}}, {"type": "tool_use", "id": f"tr_{sid}", "name": "Read", "input": {"file_path": str(Path(cwd) / "src" / "a.py")}}], "usage": {"input_tokens": 20, "output_tokens": 8}}},
        {"type": "user", "sessionId": sid, "cwd": cwd, "timestamp": _T2, "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"tu_{sid}", "content": "passed"}]}},
    ]
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return p


def test_claude_cold_build_open_count_reduced_and_outputs_match(tmp_path: Path, monkeypatch) -> None:
    chome = tmp_path / "claude-home"
    jsonl = _write_claude_session(chome, "sessopen1")
    monkeypatch.setenv("AGENTPLAY_CLAUDE_HOMES", str(chome))
    monkeypatch.setenv("AGENTPLAY_HOME", str(tmp_path / "aghome"))

    open_counts = {"total": 0, "bytes_read": 0}
    tls = threading.local()
    real_io_open = io.open

    class _CountingFile:
        def __init__(self, fh):
            self._fh = fh

        def __getattr__(self, name):
            return getattr(self._fh, name)

        def __enter__(self):
            self._fh.__enter__()
            return self

        def __exit__(self, *exc):
            return self._fh.__exit__(*exc)

        def read(self, *a, **kw):
            data = self._fh.read(*a, **kw)
            open_counts["bytes_read"] += len(data)
            return data

        def __iter__(self):
            return self

        def __next__(self):
            line = self._fh.readline()
            if not line:
                raise StopIteration
            open_counts["bytes_read"] += len(line)
            return line

    def counted_io(file, *a, **kw):
        depth = getattr(tls, "depth", 0)
        tls.depth = depth + 1
        try:
            fh = real_io_open(file, *a, **kw)
        finally:
            tls.depth = depth
        if depth == 0 and str(getattr(fh, "name", "")) == str(jsonl):
            open_counts["total"] += 1
            return _CountingFile(fh)
        return fh

    monkeypatch.setattr(io, "open", counted_io)
    monkeypatch.setattr(builtins, "open", counted_io)
    store = Store(tmp_path / "store")
    rep = pipeline.build_all(agents={"claude-code"}, store=store, rebuild=True)
    assert rep.built == 1 and rep.failed == 0
    monkeypatch.setattr(io, "open", real_io_open)
    monkeypatch.setattr(builtins, "open", real_io_open)
    ref_title, ref_tasks = discover._claude_head_titles(str(jsonl))
    ref_doc = builder.build_claude_code_map(jsonl)
    assert open_counts["total"] <= 2, f"expected <=2 opens per JSONL, got {open_counts}"
    assert open_counts["bytes_read"] <= jsonl.stat().st_size + 4096, open_counts

    row = next(iter(store.index.values()))
    assert row["sessionTitle"] == ref_title
    assert row["taskTitles"] == ref_tasks
    assert row["role"] == ref_doc["session"]["role"] == "root"
    doc = store.get(row["sessionId"])
    assert doc is not None
    assert builder.content_hash(doc) == builder.content_hash(ref_doc)


def test_repo_resolver_shared_across_build_all(tmp_path: Path, monkeypatch) -> None:
    chome = tmp_path / "claude-home"
    repo_dir = tmp_path / "repo"
    (repo_dir / ".git").mkdir(parents=True)
    (repo_dir / ".git" / "config").write_text('[remote "origin"]\n\turl = https://github.com/org/repo.git\n', encoding="utf-8")
    for i in range(3):
        _write_claude_session(chome, f"respsess{i}", repo_dir=repo_dir)
    monkeypatch.setenv("AGENTPLAY_CLAUDE_HOMES", str(chome))

    inits: list[int] = []
    orig_init = builder.RepoResolver.__init__

    def spy_init(self):
        inits.append(1)
        orig_init(self)

    monkeypatch.setattr(builder.RepoResolver, "__init__", spy_init)
    store = Store(tmp_path / "store")
    rep = pipeline.build_all(agents={"claude-code"}, store=store, rebuild=True)
    assert rep.built == 3 and rep.failed == 0
    assert len(inits) == 1, f"RepoResolver initialized {len(inits)} times in build_all"
    assert all(doc["repos"] for doc in [store.get(r["sessionId"]) for r in store.index.values()] if doc)

    # Backward compatibility: discover.build_map without repo_resolver still works.
    ls = discover.local_source(discover.Homes.default(), {"claude-code"})
    cand = discover.candidates(ls)[0]
    doc = discover.build_map(cand, ls)
    assert doc["repos"]


def test_get_spans_by_session_bounded_lru_deepcopy_and_file_invalidation(tmp_path: Path, monkeypatch) -> None:
    ls = source_mod.LocalSource(claude_code_homes=[], codex_homes=[])
    idx: dict[str, object] = {}
    for i in range(40):
        sid = f"local:x:s{i}"
        p = tmp_path / f"s{i}.jsonl"
        p.write_bytes(b"init")
        idx[sid] = SimpleNamespace(path=p, mtime=datetime(2026, 1, 1, tzinfo=UTC))

    monkeypatch.setattr(ls, "_build_index", lambda: idx)
    parse_calls: list[str] = []

    def fake_parse(sid: str):
        parse_calls.append(sid)
        return [SpanData(f"{sid}-1", sid, None, "Session", "CHAIN", "OK", None, None, {"tag": "v1"})]

    monkeypatch.setattr(ls, "_parse_spans", fake_parse)
    for i in range(32):
        ls.get_spans_by_session(f"local:x:s{i}")
    assert len(ls._spans_cache) == 32
    ls.get_spans_by_session("local:x:s0")  # touch -> s1 becomes LRU tail-oldest
    ls.get_spans_by_session("local:x:s32")
    assert len(ls._spans_cache) == 32
    assert "local:x:s1" not in ls._spans_cache and "local:x:s0" in ls._spans_cache

    before = len(parse_calls)
    ls.get_spans_by_session("local:x:s0")
    assert len(parse_calls) == before  # cache hit, no re-parse

    # Deep copy isolation.
    first = ls.get_spans_by_session("local:x:s2")
    first[0].attributes["mutated"] = True
    assert "mutated" not in ls.get_spans_by_session("local:x:s2")[0].attributes

    # File content/mtime change invalidates the cache entry even with same index ref.
    target = "local:x:s3"
    before_target = sum(1 for c in parse_calls if c == target)
    p3 = idx[target].path  # type: ignore[attr-defined]
    p3.write_bytes(b"changed content with different length")
    os.utime(p3, ns=(p3.stat().st_atime_ns, p3.stat().st_mtime_ns + 10_000_000))
    def fake_parse_v2(sid: str):
        parse_calls.append(sid)
        return [SpanData(f"{sid}-2", sid, None, "Session", "CHAIN", "OK", None, None, {"tag": "v2"})]

    monkeypatch.setattr(ls, "_parse_spans", fake_parse_v2)
    out = ls.get_spans_by_session(target)
    assert out[0].attributes.get("tag") == "v2"
    assert sum(1 for c in parse_calls if c == target) > before_target


def test_declarative_materialize_table_and_home_guards(tmp_path: Path, monkeypatch) -> None:
    specs = discover._MATERIALIZE_SPECS
    spec_agents = {s.agent for s in specs}
    assert spec_agents == {"opencode", "kiro", "cursor", "trae"}
    homes_fields = {f.name for f in fields(discover.Homes)}
    for s in specs:
        assert hasattr(materialize, s.finder), s.finder
        assert s.kind in AgentKind
        assert s.homes_attr in homes_fields
        assert s.cache_subdirs and len(set(s.cache_subdirs)) == len(s.cache_subdirs)

    # _cache_dirs is driven by the same table.
    fake_root = tmp_path / "mat-cache"
    for s in specs:
        for sub in s.cache_subdirs:
            (fake_root / sub / "h1").mkdir(parents=True)
    monkeypatch.setattr(materialize, "cache_root", lambda: fake_root)
    for s in specs:
        got = discover._cache_dirs(s.agent)
        assert len(got) == len(s.cache_subdirs), (s.agent, got)
    assert discover._cache_dirs("zed") == []

    raw_attrs = [row[2] for row in discover._LS_HOME_SOURCES if row[2] is not None]
    assert len(raw_attrs) == len(set(raw_attrs)), "non-null _LS_HOME_SOURCES raw_attr must be unique"
    assert all(a in homes_fields for a in raw_attrs)

    tree = ast.parse(textwrap.dedent(inspect.getsource(source_mod.LocalSource._build_index)))
    self_attrs = {
        n.attr for n in ast.walk(tree)
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "self"
    }
    for attr in source_mod._LOCAL_HOME_ATTRS:
        assert attr in self_attrs, f"_build_index AST does not reference {attr}"


def test_detect_agent_fixtures_and_cross_agent_minimal_samples() -> None:
    fix = Path(__file__).parent / "fixtures"
    expected_fix = {
        "antigravity/transcript.jsonl": AgentType.ANTIGRAVITY,
        "qoder/session.jsonl": AgentType.QODER,
        "trae/session.jsonl": AgentType.TRAE,
        "workbuddy/session.jsonl": AgentType.WORKBUDDY,
        "zcode/model_io.jsonl": AgentType.ZCODE,
    }
    for rel, expected in expected_fix.items():
        assert detect_agent((fix / rel).read_bytes()) == expected, rel
    # Zed stores a pretty-printed JSON document (documented non-line format): detection
    # is shape-confirmed by the indexer, never hijacked into another agent by detect_agent.
    zed_raw = (fix / "zed/conversation.json").read_bytes()
    assert detect_agent(zed_raw) is None
    assert _looks_like_zed_conversation(zed_raw)

    samples = [
        (AgentType.CLAUDE_CODE, _jl({"type": "user", "sessionId": "x", "message": {"role": "user", "content": "hi"}})),
        (AgentType.CODEX, _jl({"type": "session_meta", "payload": {"id": "x", "originator": "codex_cli_rs"}})),
        (AgentType.COPILOT, _jl({"type": "session.start", "data": {"producer": "copilot-agent"}})),
        (AgentType.COPILOT_VSCODE, _jl({"kind": 0, "v": {"sessionId": "x", "requests": []}})),
        (AgentType.CURSOR, _jl({"type": "cursor_store_session", "agentId": "x"})),
        (AgentType.CURSOR, _jl({"role": "user", "message": {"content": [{"type": "text", "text": "hi"}]}})),
        (AgentType.KIRO, _jl({"type": "kiro_session", "id": "k"})),
        (AgentType.TRAE, _jl({"type": "trae_session", "id": "t"})),
        (AgentType.OPENCODE, _jl({"id": "m1", "sessionID": "o", "message": {"role": "user"}, "parts": []})),
        (AgentType.QODER, _jl({"role": "user", "parts": [{"type": "text", "text": "hi"}]})),
    ]
    for expected, raw in samples:
        assert detect_agent(raw) == expected, (expected, raw[:80])


def test_missing_parser_raises_no_parser_and_pipeline_skips_no_parser(tmp_path: Path, monkeypatch, caplog) -> None:
    chome = tmp_path / "codex-home"
    _write_codex_session(chome)
    monkeypatch.setenv("AGENTPLAY_CODEX_HOMES", str(chome))
    monkeypatch.setenv("AGENTPLAY_HOME", str(tmp_path / "aghome"))

    # Control: parser present -> builds normally.
    ctrl = pipeline.build_all(agents={"codex"}, store=Store(tmp_path / "st_ok"), rebuild=True)
    assert ctrl.built == 1 and ctrl.failed == 0

    ls = discover.local_source(discover.Homes.default(), {"codex"})
    sid = discover.candidates(ls)[0].session_id
    monkeypatch.delitem(source_mod._PARSER_BY_AGENT, AgentType.CODEX)
    with caplog.at_level(logging.WARNING), pytest.raises(NoParserError):
        ls.get_spans_by_session(sid)
    assert "No parser registered" in caplog.text

    caplog.clear()
    with caplog.at_level(logging.WARNING):
        rep = pipeline.build_all(agents={"codex"}, store=Store(tmp_path / "st_missing"), rebuild=True)
    assert rep.failed == 0 and rep.built == 0 and rep.skipped == 1
    assert rep.skip_reasons.get("no_parser") == 1
    assert "No parser registered" in caplog.text
