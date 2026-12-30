"""Regression tests for T08: classify_outcome rules, contentHash docs/parity, linear _tool_result_ids, shared _index_* skeleton."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from agentplay import cli
from agentplay._builder_claude import _tool_result_ids, build_claude_code_map  # noqa: SLF001
from agentplay._builder_outputs import classify_outcome  # noqa: SLF001
from agentplay._core.ingestion.coding_agent._sources.local.source import LocalSource
from agentplay.builder import content_hash
from agentplay.store import Store

INDEX_METHODS = [
    "_index_cc_file",
    "_index_codex_file",
    "_index_opencode_file",
    "_index_kiro_file",
    "_index_copilot_file",
    "_index_copilot_vscode_file",
    "_index_cursor_store_file",
    "_index_antigravity_file",
    "_index_zed_file",
    "_index_workbuddy_file",
    "_index_zcode_file",
    "_index_trae_file",
    "_index_qoder_file",
]


def test_classify_outcome_counts_mixed_and_standalone_errors_together() -> None:
    mixed = [
        {"kind": "exec", "err": True, "seq": 0},
        {"kind": "error", "err": True, "seq": 1},
    ]
    assert classify_outcome(mixed, "reply") == "unresolved_errors"

    standalone_no_err_flag = [
        {"kind": "error", "seq": 0},
        {"kind": "error", "seq": 1},
    ]
    assert classify_outcome(standalone_no_err_flag, "reply") == "unresolved_errors"

    # Only 1 error in the tail window (older errors outside last 12 do not count).
    window = [{"kind": "exec", "err": True, "seq": 0}, {"kind": "error", "seq": 1}] + [
        {"kind": "read", "seq": i} for i in range(2, 14)
    ]
    assert classify_outcome(window, "reply") != "unresolved_errors"


def test_classify_outcome_incomplete_after_trailing_textless_llm() -> None:
    evs = [{"kind": "user", "seq": 0}, {"kind": "edit", "seq": 1}, {"kind": "llm", "seq": 2}]
    assert classify_outcome(evs, "") == "incomplete"
    # A trailing user prompt after the edit means the lane moved on (not ending on edit).
    evs_user = [*evs, {"kind": "user", "seq": 3}]
    assert classify_outcome(evs_user, "") != "incomplete"
    # Trailing llm WITH assistant text after the edit means assistant replied after work.
    evs_text = [evs[0], evs[1], {"kind": "llm", "seq": 2, "textChars": 12}]
    assert classify_outcome(evs_text, "all done") != "incomplete"
    # Work followed by a confirmed pr_merge outcome did NOT end on the exec itself.
    evs_pr = [{"kind": "exec", "seq": 0}, {"kind": "pr_merge", "seq": 1}, {"kind": "llm", "seq": 2}]
    assert classify_outcome(evs_pr, "") == "completed"


def test_build_claude_map_pure_edit_tail_is_incomplete_and_text_tail_is_not(tmp_path) -> None:
    base = [
        {"type": "user", "sessionId": "s1", "uuid": "u1", "timestamp": "2026-01-01T00:00:00Z",
         "message": {"role": "user", "content": "edit please"}},
        {"type": "assistant", "sessionId": "s1", "uuid": "a1", "timestamp": "2026-01-01T00:00:01Z",
         "message": {
             "id": "m1", "role": "assistant", "model": "claude-x",
             "content": [{"type": "tool_use", "id": "t1", "name": "Edit",
                          "input": {"file_path": "/repo/a.py", "old_string": "a", "new_string": "b"}}],
             "usage": {"input_tokens": 5, "output_tokens": 2},
         }},
        {"type": "user", "sessionId": "s1", "uuid": "u2", "timestamp": "2026-01-01T00:00:02Z",
         "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}},
    ]
    p1 = tmp_path / "pure_edit.jsonl"
    p1.write_text("\n".join(json.dumps(r) for r in base) + "\n", encoding="utf-8")
    doc1 = build_claude_code_map(p1)
    assert [e["kind"] for e in doc1["events"]][-2:] == ["edit", "llm"]
    assert doc1["session"]["outcome"] == "incomplete"

    text_row = {
        "type": "assistant", "sessionId": "s1", "uuid": "a2", "timestamp": "2026-01-01T00:00:03Z",
        "message": {"id": "m2", "role": "assistant", "model": "claude-x",
                    "content": [{"type": "text", "text": "Done editing the file."}],
                    "usage": {"input_tokens": 3, "output_tokens": 4}},
    }
    p2 = tmp_path / "with_reply.jsonl"
    p2.write_text("\n".join(json.dumps(r) for r in [*base, text_row]) + "\n", encoding="utf-8")
    doc2 = build_claude_code_map(p2)
    assert doc2["session"]["outcome"] != "incomplete"


def test_content_hash_matches_doc_formula_after_import(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("AGENTPLAY_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("AGENTPLAY_NO_NETWORK", "1")
    doc = {
        "schema": "agentplay/v1",
        "session": {
            "id": "local:claude-code:hash1", "startedAt": "2026-01-01T00:00:00Z", "durationMs": 10,
            "agentTool": "claude-code", "models": ["m"], "pathMode": "relative", "cliVersion": "9.9.9",
        },
        "totals": {
            "calls": 1, "requests": 1, "subagents": 0, "errors": 0,
            "filesTouched": 0, "costUsd": 0.01, "tokens": 10, "userTurns": 1,
        },
        "events": [{"seq": 0, "t": 0, "kind": "read", "agent": "main"}],
        "repos": [], "prs": [], "files": [],
    }
    p = tmp_path / "in.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    assert cli.main(["import", str(p)]) == 0

    st = Store()
    sid = doc["session"]["id"]
    stored_doc = st.get(sid)
    assert stored_doc is not None and "provenance" in stored_doc
    row_hash = st.index[sid]["contentHash"]

    # Independent third-party recompute following docs/format.md exactly:
    # strip session.cliVersion AND top-level provenance, canonical sorted/compact/UTF-8.
    recomputed_src = {k: v for k, v in stored_doc.items() if k != "provenance"}
    recomputed_src["session"] = {k: v for k, v in stored_doc["session"].items() if k != "cliVersion"}
    blob = json.dumps(recomputed_src, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    assert hashlib.sha256(blob).hexdigest() == row_hash
    assert content_hash(stored_doc) == row_hash

    text = Path(__file__).resolve().parents[2].joinpath("docs/format.md").read_text(encoding="utf-8")
    ch_section = text.split("## Content hash", 1)[1].split("## ", 1)[0]
    assert "`provenance`" in ch_section and "`session.cliVersion`" in ch_section
    assert "`truncated`" in text.split("### Signals", 1)[1].split("## Outcomes", 1)[0]


def test_tool_result_ids_linear_and_exact(tmp_path) -> None:
    import os

    wanted = {f"missing-{i:05d}" for i in range(5000)} | {'present"esc\\id', "present-b", "decoy-only"}
    lines = []
    # 5,000 tool_result lines for other calls (worst case: zero hits for most wanted).
    for i in range(5000):
        lines.append(json.dumps({
            "type": "user",
            "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"other-{i}", "content": "x" * 100}]},
        }))
    # Escaped id that IS in wanted and has a real tool_result block.
    lines.append(json.dumps({
        "type": "user",
        "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": 'present"esc\\id', "content": "ok"}]},
    }))
    lines.append(json.dumps({
        "type": "user",
        "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "present-b", "content": "ok"}]},
    }))
    # Decoy: contains '"tool_result"' text and wanted id, but block type is tool_use (or text mention) ->
    # exact json verification must NOT count it as a tool_result.
    lines.append(json.dumps({
        "type": "assistant",
        "message": {"role": "assistant", "content": [
            {"type": "text", "text": 'mentions "tool_result" and decoy-only'},
            {"type": "tool_use", "id": "x", "name": "echo", "input": {"tool_use_id": "decoy-only"}},
        ]},
    }))
    f = tmp_path / "big.jsonl"
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")

    t0 = time.perf_counter()
    got = _tool_result_ids(f, wanted)
    elapsed = time.perf_counter() - t0
    assert got == {'present"esc\\id', "present-b"}, f"unexpected ids: {got}"
    assert elapsed < 2.0, f"_tool_result_ids too slow ({elapsed:.3f}s); quadratic scan regressed?"

    assert _tool_result_ids(tmp_path / "does-not-exist.jsonl", wanted) == set()
    assert os.path.isfile(f)


def test_all_index_methods_share_skeleton_for_missing_dir_and_empty_files(tmp_path) -> None:
    ls = LocalSource(
        claude_code_homes=[tmp_path / "home"], codex_homes=[], cursor_store_homes=[tmp_path / "home"],
        workbuddy_homes=[tmp_path / "home"],
    )
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)

    def call(method_name: str, p: Path):
        fn = getattr(ls, method_name)
        if method_name == "_index_cc_file":
            return fn(p, home / "projects", home=home)
        return fn(p, home=home)

    # 1) Missing file and 2) directory named *.jsonl: skip WITHOUT tallying a phantom file.
    for m in INDEX_METHODS:
        missing = tmp_path / f"missing-{m}.jsonl"
        assert call(m, missing) is None, f"{m} indexed a missing file"
        d = tmp_path / f"dir-{m}.jsonl"
        d.mkdir()
        assert call(m, d) is None, f"{m} indexed a directory"
    assert ls.discovery_stats() == {}, f"non-files were tallied: {ls.discovery_stats()}"

    # 3) Empty real file: each records exactly one `empty_or_unreadable` skip and returns None.
    for m in INDEX_METHODS:
        label = {
            "_index_cc_file": "claude-code",
            "_index_codex_file": "codex",
            "_index_opencode_file": "opencode",
            "_index_kiro_file": "kiro",
            "_index_copilot_file": "copilot",
            "_index_copilot_vscode_file": "copilot-vscode",
            "_index_cursor_store_file": "cursor",
            "_index_antigravity_file": "antigravity",
            "_index_zed_file": "zed",
            "_index_workbuddy_file": "workbuddy",
            "_index_zcode_file": "zcode",
            "_index_trae_file": "trae",
            "_index_qoder_file": "qoder",
        }[m]
        # discovery_stats() returns the live internal dict: snapshot ints BEFORE calling.
        prev_n = ls.discovery_stats().get(label, {}).get("skipped", {}).get("empty_or_unreadable", 0)
        empty = tmp_path / f"empty-{m}.jsonl"
        empty.write_bytes(b"")
        assert call(m, empty) is None
        now_n = ls.discovery_stats().get(label, {}).get("skipped", {}).get("empty_or_unreadable", 0)
        assert now_n == prev_n + 1, f"{m} did not tally empty_or_unreadable once ({prev_n} -> {now_n})"
