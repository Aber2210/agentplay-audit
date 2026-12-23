"""Head-scan helpers must ignore valid JSON that is not an object.

A corrupt or hand-edited transcript can open with a JSON scalar/array line
(`[]`, `null`, `123`). That is valid JSON, so `json.loads` succeeds, but the
old helpers called `obj.get(...)` and raised AttributeError out of the whole
index build. These tests pin the skip-and-continue behaviour.
"""

from __future__ import annotations

import json
from pathlib import Path

from agentplay._core.ingestion.coding_agent._sources.local._local_support import (
    _cwd_from_codex_head,
    _cwd_from_cursor_store_head,
    _cwd_from_kiro_head,
    _cwd_from_opencode_head,
    _first_field_in_cc_head,
)
from agentplay._core.ingestion.coding_agent._sources.local.source import LocalSource


def _jsonl(records: list[object]) -> bytes:
    return b"\n".join(json.dumps(r).encode() for r in records) + b"\n"


def test_codex_head_skips_non_objects_and_bad_payload():
    head = b"[]\nnull\n" + json.dumps({"type": "session_meta", "payload": "bad"}).encode() + b"\n"
    assert _cwd_from_codex_head(head) is None
    valid = head + json.dumps({"type": "session_meta", "payload": {"cwd": "/repo/"}}).encode() + b"\n"
    assert _cwd_from_codex_head(valid) == "/repo"


def test_cc_head_skips_non_objects():
    head = b"[]\nnull\n" + json.dumps({"cwd": "/repo"}).encode() + b"\n"
    assert _first_field_in_cc_head(head, "cwd") == "/repo"


def test_opencode_head_skips_non_objects_and_bad_path():
    head = (
        b"[]\n"
        + json.dumps({"message": {"path": "not-a-dict"}}).encode()
        + b"\n"
        + json.dumps({"message": {"path": {"cwd": "/ws/"}}}).encode()
        + b"\n"
    )
    assert _cwd_from_opencode_head(head) == "/ws"


def test_cursor_and_kiro_heads_skip_non_objects():
    cursor = b"[]\n" + json.dumps({"type": "cursor_store_session", "cwd": "/cursor/"}).encode() + b"\n"
    kiro = b"null\n" + json.dumps({"type": "kiro_session", "workspacePaths": ["/kiro/"]}).encode() + b"\n"
    assert _cwd_from_cursor_store_head(cursor) == "/cursor"
    assert _cwd_from_kiro_head(kiro) == "/kiro"


def test_claude_index_survives_non_object_first_line(tmp_path: Path):
    home = tmp_path / ".claude"
    slug = home / "projects" / "-repo"
    slug.mkdir(parents=True)
    sid = "9f1c3c2a-0000-4000-8000-000000000099"
    user = {
        "type": "user",
        "timestamp": "2026-09-01T00:00:00Z",
        "sessionId": sid,
        "cwd": "/repo",
        "message": {"role": "user", "content": "hi"},
    }
    assistant = {
        "type": "assistant",
        "timestamp": "2026-09-01T00:00:01Z",
        "sessionId": sid,
        "cwd": "/repo",
        "message": {"id": "m1", "model": "claude-opus-5", "role": "assistant", "content": []},
    }
    (slug / f"{sid}.jsonl").write_bytes(b"[]\n" + _jsonl([user, assistant]))
    source = LocalSource(claude_code_homes=[home], codex_homes=[])
    found = source.discover_sessions()
    assert len(found) == 1
    assert found[0].session_id == f"local:claude-code:{sid}"
