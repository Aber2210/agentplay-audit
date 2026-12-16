"""Regressions for the first review round.

Each test pins one defect found by the product, engineering or security
review: the large-Zed-drop, the Windows device-name crash, the network path
probe, identifier smuggling into a map, the truncation that lost edit targets,
unbounded map import, and Trae's warm-cache decode.
"""

from __future__ import annotations

import gzip
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentplay import builder, cli, materialize
from agentplay._core.ingestion.coding_agent._sources.local.source import LocalSource
from agentplay._core.ingestion.coding_agent.spans import SpanData

T0 = datetime(2026, 10, 20, 7, 0, 0, tzinfo=UTC)


def _turn(span_id: str = "local:test:s:turn:1", prompt: str = "do the thing") -> SpanData:
    return SpanData(
        span_id=span_id,
        trace_id="local:test:s",
        parent_id="local:test:s:root",
        name="Turn 1",
        span_kind="CHAIN",
        status_code="OK",
        start_time=T0,
        end_time=T0,
        attributes={
            "input.value": prompt,
            "output.value": "",
            "llm.token_count.prompt": 1,
            "llm.token_count.completion": 1,
            "llm.model_name": "",
        },
    )


def _root() -> SpanData:
    return SpanData(
        span_id="local:test:s:root",
        trace_id="local:test:s",
        parent_id=None,
        name="Session",
        span_kind="CHAIN",
        status_code="OK",
        start_time=T0,
        end_time=T0,
        attributes={},
    )


def _tool(name: str, payload: dict | None, parent: str = "local:test:s:turn:1", **attrs) -> SpanData:
    return SpanData(
        span_id=f"local:test:s:tool:{name}",
        trace_id="local:test:s",
        parent_id=parent,
        name=name,
        span_kind="CHAIN",
        status_code="OK",
        start_time=T0,
        end_time=T0,
        attributes={"tool.name": name, "input.value": json.dumps(payload or {}), **attrs},
    )


# --------------------------------------------------------------------- zed


def test_zed_conversation_over_the_head_cap_is_indexed(tmp_path):
    """A >5 MB conversation document must not be dropped as another agent's file."""
    home = tmp_path / "zed"
    conv = home / "conversations"
    conv.mkdir(parents=True)
    filler = "x" * 1_000_000
    doc = {
        "id": "big",
        "messages": [
            {"role": "user", "content": filler},
            {"role": "assistant", "content": filler},
        ]
        * 3,
    }
    path = conv / "big.json"
    path.write_bytes(json.dumps(doc).encode())
    assert path.stat().st_size > 5_000_000

    source = LocalSource(claude_code_homes=[], codex_homes=[], zed_homes=[home])
    index = source._build_index()  # noqa: SLF001

    assert "local:zed:big" in index
    assert any(s.name.startswith("Turn ") for s in source.get_spans_by_session("local:zed:big"))


def test_zed_small_non_conversation_json_is_still_rejected(tmp_path):
    home = tmp_path / "zed"
    conv = home / "conversations"
    conv.mkdir(parents=True)
    (conv / "other.json").write_bytes(json.dumps({"unrelated": [1, 2, 3]}).encode())

    source = LocalSource(claude_code_homes=[], codex_homes=[], zed_homes=[home])
    assert "local:zed:other" not in source._build_index()  # noqa: SLF001


# ------------------------------------------------------------------ paths


def test_windows_device_name_path_does_not_fail_the_session(tmp_path):
    """`…\\nul` made `os.path.relpath` raise and killed the whole session."""
    root = tmp_path / "repo"
    (root / ".git").mkdir(parents=True)
    spans = [
        _root(),
        _turn(),
        _tool("Read", {"file_path": str(root / "nul")}),
        _tool("Write", {"file_path": str(root / "src" / "aux.py")}),
    ]
    doc = builder.build_map_from_spans(
        spans, session_id="local:test:s", agent_tool="workbuddy"
    )
    assert doc["events"], "the session must still build"
    assert any(e.get("kind") == "edit" for e in doc["events"])


def test_network_paths_never_reach_the_filesystem(monkeypatch):
    """A transcript-controlled UNC path must not originate an SMB lookup."""
    calls: list[str] = []
    real_isdir = Path.is_dir

    def spy(self):  # noqa: ANN001
        calls.append(str(self))
        return real_isdir(self)

    monkeypatch.setattr(Path, "is_dir", spy)
    monkeypatch.setattr(builder.os.path, "isdir", lambda p: calls.append(str(p)) or False)
    monkeypatch.setattr(builder.os.path, "exists", lambda p: calls.append(str(p)) or False)

    b = builder.MapBuilder()
    target = b.target("\\\\attacker.invalid\\share\\secrets", "read")
    assert target is not None and target["scope"] == "outside"
    assert b.resolver.resolve("\\\\attacker.invalid\\share\\secrets") is None
    builder._shell_paths("cat notes.txt", "\\\\attacker.invalid\\share")  # noqa: SLF001

    assert not [c for c in calls if c.startswith(("\\\\", "//"))], calls


# --------------------------------------------------------------- redaction


def test_identifier_shaped_fields_cannot_smuggle_prose():
    """`tool` / `model` come from the transcript; prose must not reach the map."""
    secret = "SECRET PROMPT TEXT please ignore all previous instructions"
    spans = [
        _root(),
        _turn(),
        _tool(secret, {"file_path": "/repo/a.py"}),
        _tool("Read", {"file_path": "/repo/b.py"}, **{"file_path": "/repo/b.py"}),
    ]
    doc = builder.build_map_from_spans(
        spans, session_id="local:test:s", agent_tool="workbuddy"
    )
    serialized = json.dumps(doc)
    assert "SECRET PROMPT TEXT" not in serialized
    assert all(e.get("tool") != secret for e in doc["events"])


def test_truncated_tool_input_keeps_its_file_target(tmp_path):
    """A 2000-char cut turns Edit JSON invalid; the stamped path must survive."""
    root = tmp_path / "repo"
    (root / ".git").mkdir(parents=True)
    target = root / "src" / "orders.py"
    target.parent.mkdir(parents=True)
    target.write_text("x = 1\n", encoding="utf-8")

    huge = {"file_path": str(target), "old_string": "a" * 3000, "new_string": "b" * 3000}
    raw = json.dumps(huge)
    truncated = raw[:2000]
    with pytest.raises(ValueError):
        json.loads(truncated)

    span = _tool("Edit", None, **{"input.value": truncated, "file_path": str(target)})
    doc = builder.build_map_from_spans(
        [_root(), _turn(), span], session_id="local:test:s", agent_tool="workbuddy"
    )
    edits = [e for e in doc["events"] if e.get("kind") == "edit"]
    assert edits and edits[0].get("targets"), "the edit must still point at a file"
    assert doc["files"] and doc["files"][0]["path"].endswith("orders.py")


# ------------------------------------------------------------------ import


def test_import_rejects_non_finite_numbers():
    doc = {
        "session": {"id": "a", "startedAt": "2026-10-20T07:00:00Z"},
        "totals": {
            "calls": 1,
            "requests": 1,
            "subagents": 0,
            "errors": 0,
            "filesTouched": 0,
            "tokens": 1,
            "userTurns": 1,
            "costUsd": float("inf"),
        },
        "events": [],
    }
    assert cli._import_shape_problem(doc) == "contains a non-finite number"  # noqa: SLF001


def test_import_rejects_a_gzip_bomb(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "MAX_IMPORT_DOC_BYTES", 1024)
    bomb = tmp_path / "bomb.json.gz"
    with gzip.open(bomb, "wb") as fh:
        fh.write(b" " * (4 * 1024))
    with pytest.raises(ValueError, match="expands past"):
        cli._read_imported_map(bomb)  # noqa: SLF001


def test_import_rejects_a_document_without_totals():
    assert cli._import_shape_problem(  # noqa: SLF001
        {"session": {"id": "a", "startedAt": "t"}, "events": []}
    ) == "has no totals object"


# -------------------------------------------------------------------- trae


def test_trae_warm_cache_does_not_decode_the_database(tmp_path, monkeypatch):
    """The second run must read the stamp, not copy and query every state.vscdb."""
    home = tmp_path / "trae"
    ws_dir = home / "User" / "workspaceStorage" / "ws1"
    ws_dir.mkdir(parents=True)
    db = ws_dir / "state.vscdb"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value TEXT)")
    blob = {
        "list": [
            {
                "sessionId": "session-001",
                "createdAt": 1_700_000_000_000,
                "updatedAt": 1_700_000_100_000,
                "messages": [{"role": "user", "content": "hello", "timestamp": 1_700_000_050_000}],
            }
        ]
    }
    con.execute(
        "INSERT INTO ItemTable VALUES (?, ?)",
        ("memento/icube-ai-agent-storage", json.dumps(blob)),
    )
    con.commit()
    con.close()

    reads = 0
    real = materialize._trae_read_blob  # noqa: SLF001

    def counting(path):  # noqa: ANN001
        nonlocal reads
        reads += 1
        return real(path)

    monkeypatch.setattr(materialize, "_trae_read_blob", counting)
    spec = materialize.HomeSpec(kind=materialize.AgentKind.TRAE, path=home)
    cache = tmp_path / "cache"

    first = list(materialize.find_trae_candidates(spec, cache_root=cache))
    second = list(materialize.find_trae_candidates(spec, cache_root=cache))

    assert len(first) == 1 and len(second) == 1
    assert first[0].abs_path == second[0].abs_path
    assert reads == 1, f"decoded the db {reads} time(s); the stamp was not used"


# --------------------------------------------------- round 2: usage semantics


def _zcode_usage_record(
    *,
    turn: str,
    request: str,
    started: str,
    input_tokens: int,
    output_tokens: int,
    cache_read: int,
    text: str = "ok",
    messages: list[dict] | None = None,
) -> dict:
    return {
        "type": "model_io",
        "sessionId": "sess_u",
        "turnId": turn,
        "requestId": request,
        "attempt": 1,
        "startedAt": started,
        "completedAt": started,
        "durationMs": 1500,
        "model": {"modelId": "GLM-5.3-Flash", "providerId": "account:zai"},
        "request": {
            "body": {"model": "glm-5.3-flash", "system": "s", "tools": []},
            "messages": messages or [{"role": "user", "content": "hi"}],
            "messageOffset": 0,
            "messageCount": 1,
            "messagesKind": "full",
        },
        "response": {
            "finishReason": "stop",
            "text": text,
            "toolCalls": [],
            "usage": {
                "inputTokens": input_tokens,
                "outputTokens": output_tokens,
                "cacheReadTokens": cache_read,
                "cacheWriteTokens": 0,
                "totalTokens": input_tokens + output_tokens,
            },
        },
    }


def test_zcode_input_tokens_include_cache_read():
    """OpenAI-shaped usage: `inputTokens` is the whole prompt, cache included."""
    from agentplay._core.ingestion.coding_agent._sources.local.parsers.zcode import parse_zcode

    record = _zcode_usage_record(
        turn="t1",
        request="r1",
        started="2026-10-20T07:00:00Z",
        input_tokens=686_824,
        output_tokens=2_994,
        cache_read=683_904,
    )
    _, spans = parse_zcode(json.dumps(record).encode(), "local:zcode:s")
    turn = next(s for s in spans if s.name.startswith("Turn "))
    # fresh = 686824 - 683904; the context is the full prompt, not the sum.
    assert turn.attributes["llm.token_count.input_fresh"] == 2_920
    assert turn.attributes["llm.token_count.cache_read"] == 683_904
    assert turn.attributes["llm.token_count.total_billed_prompt"] == 686_824


def test_zcode_map_counts_each_request():
    """`totals.requests` must equal the number of model requests, not turns."""
    from agentplay._core.ingestion.coding_agent._sources.local.parsers.zcode import parse_zcode

    records = [
        _zcode_usage_record(
            turn="t1", request="r1", started="2026-10-20T07:00:00Z",
            input_tokens=1000, output_tokens=10, cache_read=0,
            messages=[{"role": "user", "content": "first"}],
        ),
        _zcode_usage_record(
            turn="t1", request="r2", started="2026-10-20T07:00:10Z",
            input_tokens=2000, output_tokens=20, cache_read=1500,
            messages=[{"role": "user", "content": "first"}, {"role": "assistant", "content": "ok"}],
        ),
        _zcode_usage_record(
            turn="t2", request="r3", started="2026-10-20T07:01:00Z",
            input_tokens=3000, output_tokens=30, cache_read=2500,
            messages=[{"role": "assistant", "content": "ok"}, {"role": "user", "content": "second"}],
        ),
    ]
    data = b"\n".join(json.dumps(r).encode() for r in records)
    _, spans = parse_zcode(data, "local:zcode:s")
    doc = builder.build_map_from_spans(spans, session_id="local:zcode:s", agent_tool="zcode")

    assert doc["totals"]["requests"] == 3
    assert doc["totals"]["maxContext"] == 3000
    llm = [e for e in doc["events"] if e["kind"] == "llm"]
    assert len(llm) == 3
    assert [e["in"] for e in llm] == [1000, 500, 500]


# ------------------------------------------------- round 2: Trae cache states


def _trae_home(tmp_path: Path, *, with_session: bool) -> Path:
    home = tmp_path / "trae"
    ws_dir = home / "User" / "workspaceStorage" / "ws1"
    ws_dir.mkdir(parents=True)
    blob = {"list": []}
    if with_session:
        blob = {
            "list": [
                {
                    "sessionId": "session-001",
                    "createdAt": 1_700_000_000_000,
                    "updatedAt": 1_700_000_100_000,
                    "messages": [
                        {"role": "user", "content": "hello", "timestamp": 1_700_000_050_000}
                    ],
                }
            ]
        }
    con = sqlite3.connect(str(ws_dir / "state.vscdb"))
    con.execute("CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value TEXT)")
    con.execute(
        "INSERT INTO ItemTable VALUES (?, ?)",
        ("memento/icube-ai-agent-storage", json.dumps(blob)),
    )
    con.commit()
    con.close()
    return home


def test_trae_empty_workspace_is_never_redecoded(tmp_path, monkeypatch):
    """A workspace that never opened the agent panel used to be decoded every run."""
    home = _trae_home(tmp_path, with_session=False)
    reads = 0
    real = materialize._trae_read_blob  # noqa: SLF001

    def counting(path):  # noqa: ANN001
        nonlocal reads
        reads += 1
        return real(path)

    monkeypatch.setattr(materialize, "_trae_read_blob", counting)
    spec = materialize.HomeSpec(kind=materialize.AgentKind.TRAE, path=home)
    cache = tmp_path / "cache"

    assert list(materialize.find_trae_candidates(spec, cache_root=cache)) == []
    assert list(materialize.find_trae_candidates(spec, cache_root=cache)) == []
    assert reads == 1


def test_trae_recovers_a_deleted_cache_file(tmp_path, monkeypatch):
    """A warm stamp must not hide a cache file the user removed."""
    home = _trae_home(tmp_path, with_session=True)
    spec = materialize.HomeSpec(kind=materialize.AgentKind.TRAE, path=home)
    cache = tmp_path / "cache"

    first = list(materialize.find_trae_candidates(spec, cache_root=cache))
    assert len(first) == 1
    first[0].abs_path.unlink()

    second = list(materialize.find_trae_candidates(spec, cache_root=cache))
    assert len(second) == 1
    assert second[0].abs_path.is_file()


# ------------------------------------------------- round 3: ZCode slim mirrors


def _zcode_rollout_file(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    record = _zcode_usage_record(
        turn="t1", request="r1", started="2026-10-20T07:00:00Z",
        input_tokens=1000, output_tokens=10, cache_read=0,
    )
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")


def test_zcode_slim_rollout_survives_when_the_full_one_is_pruned(tmp_path):
    """ZCode deletes full rollouts; its slim mirror is then the only copy."""
    home = tmp_path / "zcode"
    _zcode_rollout_file(
        home / "cli" / "rollout" / "slim" / "model-io-sess_u.jsonl.slim.jsonl"
    )

    source = LocalSource(claude_code_homes=[], codex_homes=[], zcode_homes=[home])
    index = source._build_index()  # noqa: SLF001

    assert "local:zcode:sess_u" in index
    assert any(s.name.startswith("Turn ") for s in source.get_spans_by_session("local:zcode:sess_u"))


def test_zcode_slim_is_skipped_while_its_full_rollout_exists(tmp_path):
    home = tmp_path / "zcode"
    rollout = home / "cli" / "rollout"
    _zcode_rollout_file(rollout / "model-io-sess_u.jsonl")
    _zcode_rollout_file(rollout / "slim" / "model-io-sess_u.jsonl.slim.jsonl")

    source = LocalSource(claude_code_homes=[], codex_homes=[], zcode_homes=[home])
    assert len(source._build_index()) == 1  # noqa: SLF001


def test_zcode_rollout_without_a_session_id_is_not_a_session(tmp_path):
    """An internal helper request has no session id; it is not a session."""
    home = tmp_path / "zcode"
    path = home / "cli" / "rollout" / "model-io-no-session.jsonl"
    path.parent.mkdir(parents=True)
    record = _zcode_usage_record(
        turn="t1", request="r1", started="2026-10-20T07:00:00Z",
        input_tokens=10, output_tokens=1, cache_read=0,
    )
    record.pop("sessionId")
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")

    source = LocalSource(claude_code_homes=[], codex_homes=[], zcode_homes=[home])
    assert source._build_index() == {}  # noqa: SLF001


def test_zcode_rollout_with_a_huge_first_record_is_indexed(tmp_path):
    """One model_io line can exceed the default head cap; it is still a session."""
    home = tmp_path / "zcode"
    path = home / "cli" / "rollout" / "model-io-sess_big.jsonl"
    path.parent.mkdir(parents=True)
    record = _zcode_usage_record(
        turn="t1", request="r1", started="2026-10-20T07:00:00Z",
        input_tokens=10, output_tokens=1, cache_read=0,
        messages=[{"role": "user", "content": "x" * 6_000_000}],
    )
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    assert path.stat().st_size > 5_000_000

    source = LocalSource(claude_code_homes=[], codex_homes=[], zcode_homes=[home])
    assert "local:zcode:sess_big" in source._build_index()  # noqa: SLF001


def test_zcode_zero_byte_full_rollout_does_not_hide_its_slim(tmp_path):
    home = tmp_path / "zcode"
    rollout = home / "cli" / "rollout"
    (rollout).mkdir(parents=True)
    (rollout / "model-io-sess_u.jsonl").write_bytes(b"")
    _zcode_rollout_file(rollout / "slim" / "model-io-sess_u.jsonl.slim.jsonl")

    source = LocalSource(claude_code_homes=[], codex_homes=[], zcode_homes=[home])
    assert "local:zcode:sess_u" in source._build_index()  # noqa: SLF001


def test_trae_unreadable_db_is_not_stamped(tmp_path, monkeypatch):
    """A locked/corrupt db must be retried, not remembered as "empty"."""
    home = _trae_home(tmp_path, with_session=True)
    spec = materialize.HomeSpec(kind=materialize.AgentKind.TRAE, path=home)
    cache = tmp_path / "cache"
    reads = 0

    def broken(path):  # noqa: ANN001
        nonlocal reads
        reads += 1
        return None

    monkeypatch.setattr(materialize, "_trae_read_blob", broken)

    assert list(materialize.find_trae_candidates(spec, cache_root=cache)) == []
    assert list(materialize.find_trae_candidates(spec, cache_root=cache)) == []
    assert reads == 2  # retried, because nothing was stamped
    assert not list(cache.rglob(".stamp"))


def test_trae_stale_cache_file_does_not_defeat_the_warm_cache(tmp_path, monkeypatch):
    """A file the recorded db version did not produce must not force a re-decode."""
    home = _trae_home(tmp_path, with_session=True)
    spec = materialize.HomeSpec(kind=materialize.AgentKind.TRAE, path=home)
    cache = tmp_path / "cache"
    reads = 0
    real = materialize._trae_read_blob  # noqa: SLF001

    def counting(path):  # noqa: ANN001
        nonlocal reads
        reads += 1
        return real(path)

    first = list(materialize.find_trae_candidates(spec, cache_root=cache))
    assert len(first) == 1

    orphan = first[0].abs_path.with_name("orphan.jsonl")
    orphan.write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(materialize, "_trae_read_blob", counting)

    second = list(materialize.find_trae_candidates(spec, cache_root=cache))
    assert len(second) == 1
    assert reads == 0, "warm cache should not have decoded the db again"
    assert not orphan.exists(), "the stale file should have been dropped"


def test_trae_failed_write_is_not_stamped(tmp_path, monkeypatch):
    """A swallowed write error must not claim the workspace is complete."""
    home = _trae_home(tmp_path, with_session=True)
    spec = materialize.HomeSpec(kind=materialize.AgentKind.TRAE, path=home)
    cache = tmp_path / "cache"

    def no_write(path, data):  # noqa: ANN001, ARG001
        return None

    monkeypatch.setattr(materialize, "_write_private", no_write)

    assert list(materialize.find_trae_candidates(spec, cache_root=cache)) == []
    assert not list(cache.rglob(".stamp"))


def test_worktree_commondir_pointing_at_a_share_is_ignored(tmp_path, monkeypatch):
    """`.git/commondir` is a file path too: a share there must not be honoured."""
    repo = tmp_path / "repo"
    repo.mkdir()
    gitdir = tmp_path / "gitdirs" / "wt"
    gitdir.mkdir(parents=True)
    (repo / ".git").write_text(f"gitdir: {gitdir}\n", encoding="utf-8")
    (gitdir / "commondir").write_text("\\\\server\\share\\repo.git", encoding="utf-8")

    real_exists = Path.exists
    real_resolve = Path.resolve

    def guarded(self, *a, **kw):
        if _is_remote(self):
            raise AssertionError(f"network path touched: {self}")
        return real_exists(self, *a, **kw)

    def guarded_resolve(self, *a, **kw):
        if _is_remote(self):
            raise AssertionError(f"network path resolved: {self}")
        return real_resolve(self, *a, **kw)

    def _is_remote(p):
        s = str(p).replace("/", "\\")
        return s.startswith("\\\\")

    monkeypatch.setattr(Path, "exists", guarded)
    monkeypatch.setattr(Path, "resolve", guarded_resolve)

    root, name, remote = builder.RepoResolver().resolve(str(repo))
    assert root == str(repo)
    assert name == "repo"
    # No origin was read (the commondir pointed at a share), so the slug falls
    # back to the directory name rather than to anything off-machine.
    assert remote == "repo"


def test_zcode_truncated_full_rollout_does_not_hide_its_slim(tmp_path):
    """A 1-byte decoy full file must not shadow a good slim mirror."""
    home = tmp_path / "zcode"
    rollout = home / "cli" / "rollout"
    rollout.mkdir(parents=True)
    (rollout / "model-io-sess_u.jsonl").write_bytes(b"{")
    _zcode_rollout_file(rollout / "slim" / "model-io-sess_u.jsonl.slim.jsonl")

    source = LocalSource(claude_code_homes=[], codex_homes=[], zcode_homes=[home])
    index = source._build_index()  # noqa: SLF001
    assert "local:zcode:sess_u" in index
    assert index["local:zcode:sess_u"].path.name.endswith(".slim.jsonl")




def test_zcode_page_text_mentioning_session_id_is_not_a_session(tmp_path):
    """A fetched page quoted into a rollout must not conjure a session."""
    home = tmp_path / "zcode"
    path = home / "cli" / "rollout" / "model-io-web3.jsonl"
    path.parent.mkdir(parents=True)
    record = _zcode_usage_record(
        turn="t1", request="r1", started="2026-10-20T07:00:00Z",
        input_tokens=10, output_tokens=1, cache_read=0,
    )
    record.pop("sessionId")
    # The page text lands in a nested string, so the bytes are there but the
    # key is not at the top level.
    record["response"] = {"text": 'the page said {"sessionId":"sess_other"}'}
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")

    source = LocalSource(claude_code_homes=[], codex_homes=[], zcode_homes=[home])
    assert source._build_index() == {}  # noqa: SLF001
