"""T21 tests: Trae opt-in preview, oversized skip accounting, OpenCode orphan pruning, extension guards."""

from __future__ import annotations

import inspect
import logging
import sqlite3
from dataclasses import fields
from pathlib import Path

import pytest

from agentplay import cli, discover, materialize, pipeline
from agentplay._core.ingestion.coding_agent._sources._base import OversizedSessionError
from agentplay._core.ingestion.coding_agent._sources.local import source as src_module
from agentplay._core.ingestion.coding_agent._sources.local.parsers import AgentType


class _FakeLocalSource:
    def discovery_stats(self):
        return {}


def _stub_discovery(monkeypatch):
    captured = {}

    def fake_mat(homes, agents):
        captured["mat_agents"] = set(agents)
        return {}

    def fake_ls(homes, agents):
        captured["ls_agents"] = set(agents)
        return _FakeLocalSource()

    monkeypatch.setattr(discover, "materialize_all", fake_mat)
    monkeypatch.setattr(discover, "local_source", fake_ls)
    monkeypatch.setattr(discover, "candidates", lambda source, since=None: [])
    return captured


def test_trae_default_scan_excluded_explicit_opt_in_allowed(monkeypatch) -> None:
    cap1 = _stub_discovery(monkeypatch)
    pipeline.build_all()
    assert "trae" not in cap1["mat_agents"] and "trae" not in cap1["ls_agents"]
    assert "claude-code" in cap1["ls_agents"]

    cap2 = _stub_discovery(monkeypatch)
    pipeline.build_all(agents={"trae"})
    assert "trae" in cap2["mat_agents"] and "trae" in cap2["ls_agents"]


def test_cli_default_agents_remains_none_for_pipeline_default(monkeypatch) -> None:
    seen = {}
    rep = pipeline.BuildReport()
    monkeypatch.setattr(pipeline, "build_all", lambda **kw: (seen.update(kw), rep)[1])
    assert cli.main(["build"]) == 0
    assert seen.get("agents") is None


def test_oversized_session_error_counted_as_skipped_not_failed(monkeypatch) -> None:
    cap = _stub_discovery(monkeypatch)
    _ = cap
    cand = discover.Candidate("local:codex:big1", "codex", "/nonexistent/big.jsonl", 1000.0)
    monkeypatch.setattr(discover, "candidates", lambda source, since=None: [cand])

    def raise_over(c, source, **kw):
        raise OversizedSessionError("over cap")

    monkeypatch.setattr(discover, "build_map", raise_over)
    rep = pipeline.build_all(agents={"codex"})
    assert rep.failed == 0, f"OversizedSessionError must be skipped not failed: {rep.errors}"
    assert rep.skipped == 1 and rep.skip_reasons.get("too_large") == 1


def test_discover_too_large_logs_warning_with_session_id(tmp_path: Path, monkeypatch, caplog) -> None:
    f = tmp_path / "big.jsonl"
    f.write_bytes(b"x" * 500)
    cand = discover.Candidate("local:codex:huge-session-42", "codex", str(f), 1000.0)
    monkeypatch.setattr(discover, "MAX_SOURCE_BYTES", 64)
    with caplog.at_level(logging.WARNING):
        with pytest.raises(discover.SkipSession):
            discover.build_map(cand, None)
    assert "local:codex:huge-session-42" in caplog.text


def test_opencode_prunes_cache_for_sessions_deleted_from_db(tmp_path: Path, monkeypatch) -> None:
    from agentplay.materialize import AgentKind, HomeSpec, _opencode

    home = tmp_path / "oc-home"
    home.mkdir()
    db = home / "opencode.db"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE session (id TEXT, project_id TEXT, directory TEXT, time_updated INTEGER)")
    con.executemany(
        "INSERT INTO session VALUES (?, ?, ?, ?)",
        [("s1", "p", "/w", 1_700_000_000_000), ("s2", "p", "/w", 1_700_000_100_000)],
    )
    con.commit()
    con.close()

    monkeypatch.setattr(_opencode, "_opencode_synthesize", lambda _c, sid: f'{{"id":"{sid}"}}\n'.encode())
    cache = tmp_path / "cache"
    spec = HomeSpec(kind=AgentKind.OPENCODE, path=home)

    first = list(materialize.find_opencode_candidates(spec, cache_root=cache))
    assert len(first) == 2
    f1 = cache / spec.label / "p" / "s1.jsonl"
    f2 = cache / spec.label / "p" / "s2.jsonl"
    d2 = cache / spec.label / "p" / "s2.jsonl.digest"
    assert f1.is_file() and f2.is_file() and d2.is_file()
    unrelated = cache / spec.label / "p" / "notes.txt"
    unrelated.write_text("keep me", encoding="utf-8")

    # Delete session s2 from the source database and materialize again.
    con = sqlite3.connect(str(db))
    con.execute("DELETE FROM session WHERE id = 's2'")
    con.commit()
    con.close()
    # Remove WAL/SHM if live db wrote journal (default rollback journal fine); also close copied tmp handled inside.

    second = list(materialize.find_opencode_candidates(spec, cache_root=cache))
    assert len(second) == 1
    assert f1.is_file(), "remaining session cache must be kept"
    assert not f2.exists(), f"deleted session orphan cache still present: {f2}"
    assert not d2.exists(), "deleted session orphan digest sidecar must also be pruned"
    assert unrelated.is_file(), "unrelated non-jsonl files must not be deleted"


def test_parser_registry_and_home_extension_guards() -> None:
    table = getattr(src_module, "_PARSER_BY_AGENT", None)
    assert table is not None, "_PARSER_BY_AGENT module table missing"
    assert set(AgentType) == set(table), f"parser registry mismatch: {set(AgentType) ^ set(table)}"
    assert "_PARSER_BY_AGENT" in inspect.getsource(src_module.LocalSource._parse_spans)
    build_index_src = inspect.getsource(src_module.LocalSource._build_index)
    for attr in src_module._LOCAL_HOME_ATTRS:
        assert f"self.{attr}" in build_index_src, f"_build_index never walks self.{attr}"


def test_ls_home_sources_raw_attr_consistency() -> None:
    homes_fields = {f.name for f in fields(discover.Homes)}
    label_to_field = {label: f for f, label in discover._AGENT_HOME_FIELDS}
    kwarg_to_attr = {row[0]: row for row in discover._LS_HOME_SOURCES}
    assert set(kwarg_to_attr) == set(src_module._LOCAL_HOME_ATTRS)
    for kwarg, label, raw_attr, _use_cache in discover._LS_HOME_SOURCES:
        assert label in label_to_field, f"unknown agent label {label}"
        if raw_attr is not None:
            assert raw_attr in homes_fields, f"{kwarg} raw_attr {raw_attr} is not a Homes field"
            assert label_to_field[label] == raw_attr, f"{kwarg} raw_attr {raw_attr} mismatches label {label}"
