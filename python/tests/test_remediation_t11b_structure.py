"""T11-B1 structural cleanups: single-pass local_titles, low-memory subagent merge,
and branch dead-chain removal.
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentplay._core.ingestion.coding_agent._sources.local._local_support import (
    _FileRef,
    _with_claude_code_subagents,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers.base import AgentType
from agentplay._core.ingestion.coding_agent._sources.local.source import LocalSource
from agentplay.discover import Candidate, local_titles
from agentplay.materialize import _common


def test_local_titles_queries_spans_once_and_preserves_exact_semantics():
    calls: list[str] = []

    class FakeSource:
        def get_spans_by_session(self, session_id: str):
            calls.append(session_id)
            return [
                SimpleNamespace(name="Root", attributes={"input.value": "not a turn"}),
                SimpleNamespace(name="Turn 1", attributes={"input.value": ""}),  # empty -> no task slot
                SimpleNamespace(
                    name="Turn 2",
                    attributes={"input.value": "<system-reminder>only harness</system-reminder>"},
                ),  # truthy but cleans to None -> task slot kept as None, title still unset
                SimpleNamespace(name="Turn 3", attributes={"input.value": "Real prompt " + "x" * 120}),
                SimpleNamespace(name="Turn 4", attributes={"input.value": "Second real prompt"}),
            ]

    c = Candidate(session_id="s1", agent="codex", path="/repo/f.jsonl", mtime=0.0)
    title, tasks = local_titles(c, FakeSource())

    assert calls == ["s1"], f"expected exactly one span lookup, got {calls}"
    expected_title = "Real prompt " + "x" * (90 - 12 - 11)  # _TITLE_MAX = 90 -> 89 chars + ellipsis
    assert title is not None and title.startswith("Real prompt ") and len(title) == 90 and title.endswith("…")
    assert title != expected_title  # sanity only that exact length formula differs
    assert isinstance(tasks, list) and len(tasks) == 3  # Turn 2, Turn 3, Turn 4 (Turn 1 empty skipped)
    assert tasks[0] is None
    assert tasks[1] is not None and len(tasks[1]) == 60 and tasks[1].endswith("…")
    assert tasks[2] == "Second real prompt"

    # `source=None` returns (None, None) without touching anything.
    assert local_titles(c, None) == (None, None)


def test_local_titles_title_found_on_later_turn_ignores_early_harness_only():
    class FakeSource:
        def get_spans_by_session(self, session_id: str):
            return [
                SimpleNamespace(name="Turn 1", attributes={"input.value": "  "}),
                SimpleNamespace(name="Turn 2", attributes={"input.value": "Fix the bug in module"}),
            ]

    c = Candidate(session_id="s2", agent="codex", path="/repo/f.jsonl", mtime=0.0)
    title, tasks = local_titles(c, FakeSource())
    # Turn 1 whitespace string is truthy -> occupies a task slot (None after cleaning), matching old rule.
    assert title == "Fix the bug in module"
    assert tasks == [None, "Fix the bug in module"]


def _legacy_with_subagents(data: bytes, transcript: Path, *, related_parents: tuple[Path, ...] = ()) -> bytes:
    """Reference oracle matching the pre-cleanup byte-level behavior."""
    directory_for = lambda t: t.with_suffix("") / "subagents"  # noqa: E731
    files = sorted(
        {
            child
            for parent in (transcript, *related_parents)
            for child in (
                sorted(p for p in directory_for(parent).glob("agent-*.jsonl")) if directory_for(parent).is_dir() else []
            )
        }
    )
    parts = [data]
    seen: set[bytes] = set()
    for path in files:
        extra = path.read_bytes()
        lines = extra.splitlines(keepends=True)
        unseen = [line for line in lines if line not in seen]
        seen.update(lines)
        extra = b"".join(unseen)
        if not extra:
            continue
        sep = b"" if parts[-1].endswith(b"\n") else b"\n"
        parts.extend((sep, extra))
    return b"".join(parts)


@pytest.mark.parametrize("parent_trailing_nl", [True, False])
def test_subagent_merge_byte_identical_to_legacy_and_uses_digests(tmp_path: Path, monkeypatch, parent_trailing_nl: bool):
    transcript = tmp_path / "sess.jsonl"
    sub = tmp_path / "sess" / "subagents"
    sub.mkdir(parents=True)
    nl = b"\n" if parent_trailing_nl else b""
    parent_data = b'{"id":"p1"}\n{"id":"shared"}' + nl

    # File 1: contains a line duplicated WITHIN file 1 (must keep both copies!),
    # plus a line repeated from parent (parent not in `seen`, so kept once), plus new lines.
    (sub / "agent-b.jsonl").write_bytes(b'{"id":"shared"}\n{"id":"w1"}\n{"id":"w1"}\nno-newline-tail')
    # File 2 (sorted after b): repeats whole lines from file 1 (dropped) and one tail variant (kept).
    (sub / "agent-c.jsonl").write_bytes(b'{"id":"w1"}\nno-newline-tail\n{"id":"unique-c"}\n')
    # Empty file: skipped cleanly.
    (sub / "agent-empty.jsonl").write_bytes(b"")
    # Related parent's child also folded in.
    rel = tmp_path / "rel.jsonl"
    (tmp_path / "rel" / "subagents").mkdir(parents=True)
    (tmp_path / "rel" / "subagents" / "agent-a.jsonl").write_bytes(b'{"id":"rel-only"}\n{"id":"rel-2"}\n')

    expected = _legacy_with_subagents(parent_data, transcript, related_parents=(rel,))

    seen_digest_sizes: list[int] = []
    real_blake2b = hashlib.blake2b

    def spy_blake2b(data: bytes = b"", *args, **kwargs):
        size = kwargs.get("digest_size", 64)
        seen_digest_sizes.append(size)
        return real_blake2b(data, *args, **kwargs)

    monkeypatch.setattr(hashlib, "blake2b", spy_blake2b)
    got = _with_claude_code_subagents(parent_data, transcript, related_parents=(rel,))

    assert got == expected
    assert got.startswith(parent_data)
    # Wholly deduped lines within one file keep both copies (check 'w1' count = 2, not 3):
    assert got.count(b'{"id":"w1"}') == 2
    assert b"rel-only" in got
    assert seen_digest_sizes and all(s == 16 for s in seen_digest_sizes)


def test_file_ref_has_no_dead_branch_slot():
    assert "branch" not in _FileRef.__slots__
    ref = _FileRef(Path("/repo/a.jsonl"), AgentType.CLAUDE_CODE, __import__("datetime").datetime(2026, 1, 1, tzinfo=__import__("datetime").UTC))
    assert not hasattr(ref, "branch")
    assert not hasattr(LocalSource.__new__(LocalSource), "_branch_history")


def test_get_spans_by_session_writes_no_branch_or_dead_repo_attrs(tmp_path: Path):
    home = tmp_path / "claude-home"
    proj = home / "projects" / "slug"
    proj.mkdir(parents=True)
    f = proj / "11111111-2222-4333-8444-555555555555.jsonl"
    lines = [
        {"type": "user", "sessionId": "11111111-2222-4333-8444-555555555555", "uuid": "u1", "timestamp": "2026-01-01T00:00:00Z", "cwd": "/repo", "gitBranch": "feat/one", "message": {"role": "user", "content": "hi"}},
        {"type": "assistant", "sessionId": "11111111-2222-4333-8444-555555555555", "timestamp": "2026-01-01T00:00:01Z", "gitBranch": "feat/two", "message": {"role": "assistant", "model": "claude-sonnet-4-5", "content": [{"type": "text", "text": "ok"}], "usage": {"input_tokens": 5, "output_tokens": 2}}},
    ]
    f.write_bytes(("\n".join(json.dumps(x) for x in lines)).encode())
    ls = LocalSource([home], [])
    sid = f"local:claude-code:{f.stem}"
    spans = ls.get_spans_by_session(sid)
    assert spans, "session should parse"
    for s in spans:
        assert "git.branch" not in s.attributes and "git.branches" not in s.attributes
        assert "harness.repo_name" not in s.attributes
        assert "harness.claude_cloud_session_ids" not in s.attributes
    assert not hasattr(ls, "_branch_history")


def test_reset_warnings_for_tests_clears_dedup_state(caplog):
    _common._reset_warnings_for_tests()
    key = "test-reset-hook-key"
    with caplog.at_level(logging.WARNING, logger="agentplay.materialize"):
        _common._warn_once(key, "boom %s", 1)
        _common._warn_once(key, "boom %s", 1)
    assert sum(1 for r in caplog.records if r.getMessage() == "boom 1") == 1
    _common._reset_warnings_for_tests()
    with caplog.at_level(logging.WARNING, logger="agentplay.materialize"):
        _common._warn_once(key, "boom %s", 1)
    assert sum(1 for r in caplog.records if r.getMessage() == "boom 1") == 2
    _common._reset_warnings_for_tests()


def test_agent_home_tables_cover_all_homes_fields_and_local_source_params():
    import dataclasses
    import inspect

    from agentplay import discover
    from agentplay._core.ingestion.coding_agent._sources.local.source import (
        _LOCAL_HOME_ATTRS,
    )

    homes_fields = {f.name for f in dataclasses.fields(discover.Homes)}
    table_fields = {attr for attr, _ in discover._AGENT_HOME_FIELDS}
    assert homes_fields == table_fields
    assert {label for _, label in discover._AGENT_HOME_FIELDS} == set(discover.AGENTS)

    sig_params = {k for k in inspect.signature(LocalSource.__init__).parameters if k.endswith("_homes")}
    assert sig_params == set(_LOCAL_HOME_ATTRS)

    ls_kwargs = {kw for kw, _, _, _ in discover._LS_HOME_SOURCES}
    assert ls_kwargs == set(_LOCAL_HOME_ATTRS)


def test_iter_session_refs_public_dto_and_local_source_table(tmp_path: Path, monkeypatch):
    from dataclasses import FrozenInstanceError

    from agentplay import discover
    from agentplay._core.ingestion.coding_agent._sources.local.source import SessionRef

    monkeypatch.setenv("AGENTPLAY_HOME", str(tmp_path / "aph-home"))
    claude_home = tmp_path / "claude"
    proj = claude_home / "projects" / "slug"
    proj.mkdir(parents=True)
    for i in (1, 2):
        sid = f"11111111-2222-4333-8444-55555555555{i}"
        f = proj / f"{sid}.jsonl"
        f.write_bytes(
            json.dumps(
                {
                    "type": "user",
                    "sessionId": sid,
                    "uuid": f"u{i}",
                    "timestamp": "2026-01-01T00:00:00Z",
                    "cwd": "/repo",
                    "message": {"role": "user", "content": f"hello {i}"},
                }
            ).encode()
            + b"\n"
        )

    homes = discover.Homes(**{attr: ([claude_home] if attr == "claude_code" else [tmp_path / "absent"]) for attr, _ in discover._AGENT_HOME_FIELDS})
    present = homes.present()
    assert list(present) == ["claude-code"]
    assert present["claude-code"] == [claude_home]

    ls = discover.local_source(homes, {"claude-code", "codex"})
    assert ls.claude_code_homes == [claude_home]
    assert ls.codex_homes == []  # absent dir filtered out
    assert ls.cursor_store_homes == []  # filtered agent off

    refs = list(ls.iter_session_refs())
    assert len(refs) == 2 and all(isinstance(r, SessionRef) for r in refs)
    with pytest.raises(FrozenInstanceError):
        refs[0].session_id = "changed"

    cands = discover.candidates(ls)
    by_id = {c.session_id: c for c in cands}
    assert set(by_id) == {r.session_id for r in refs}
    for r in refs:
        c = by_id[r.session_id]
        assert c.path == str(r.path)
        assert c.mtime == pytest.approx(r.mtime.timestamp())


def test_workbuddy_public_content_text():
    from agentplay._core.ingestion.coding_agent._sources.local.parsers.workbuddy import content_text

    assert content_text("plain") == "plain"
    assert content_text([{"type": "text", "text": "修改地图"}]) == "修改地图"


def test_shared_iso_dt_helpers_and_parse_ts_utc_consistency():
    from datetime import UTC, datetime

    from agentplay._builder_rules import _parse_ts
    from agentplay._core.ingestion.coding_agent._sources._jsonl_utils import (
        safe_parse_dt_utc,
    )
    from agentplay._core.ingestion.coding_agent._sources.local.parsers.workbuddy import _ms_to_dt

    utc_midnight = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    assert safe_parse_dt_utc("2026-01-01T00:00:00Z") == utc_midnight
    assert safe_parse_dt_utc("2026-01-01T08:00:00+08:00") == utc_midnight
    assert safe_parse_dt_utc("2026-01-01T00:00:00") == utc_midnight  # naive -> UTC
    assert safe_parse_dt_utc("2026-01-01T08:00:00+08:00").hour == 0  # normalized to UTC hour, not kept +8
    assert safe_parse_dt_utc(None) is None and safe_parse_dt_utc("not-a-date") is None

    assert _ms_to_dt("2026-01-01T00:00:00") == utc_midnight
    assert _ms_to_dt(True) is None and _ms_to_dt(float("nan")) is None
    assert _ms_to_dt(1_767_225_600_000) == utc_midnight

    # A4 timezone-drift regression: naive ISO parsed by builder._parse_ts must equal UTC epoch on any host TZ.
    assert _parse_ts("2026-01-01T00:00:00") == utc_midnight.timestamp()
