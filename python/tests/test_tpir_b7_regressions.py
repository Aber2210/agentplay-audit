"""Regressions for round-11 / B7: what the merged B5+B6 review left open.

N-01  two ids for one map file survived side by side
N-02  reindex wiped a non-empty index when maps/ was empty, and never said what it dropped
N-03  reindex carried only the title, so taskTitles/sourcePath/sourceMtime were lost
N-04  Transfer-Encoding was compared as a whole string, so `chunked;q=1` was not drained
N-05  a chunk header was trusted: ffffffffffffffff escaped as OverflowError
"""

from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from agentplay import cli
from agentplay.store import Store, map_key

CRLF = chr(13) + chr(10)


def _map(sid: str) -> dict[str, Any]:
    return {
        "schema": "agentplay/v1",
        "session": {"id": sid, "startedAt": "2026-11-01T10:00:00Z", "durationMs": 60000,
                    "agentTool": "from-elsewhere", "models": ["m1"]},
        "events": [], "repos": [], "prs": [], "files": [],
        "totals": {"calls": 3, "requests": 3, "subagents": 0, "errors": 0, "filesTouched": 0,
                   "costUsd": 0.5, "tokens": 1000, "userTurns": 1},
    }


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    fake = tmp_path / "home"
    fake.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(fake))
    monkeypatch.setenv("USERPROFILE", str(fake))
    monkeypatch.setenv("APPDATA", str(fake / "AppData" / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(fake / "AppData" / "Local"))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake))
    for var in ("AGENTPLAY_CLAUDE_HOMES", "AGENTPLAY_CODEX_HOMES", "AGENTPLAY_CURSOR_HOMES"):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture()
def home(tmp_path, monkeypatch) -> Path:
    store_home = tmp_path / "sm"
    monkeypatch.setenv("AGENTPLAY_HOME", str(store_home))
    return store_home


def _seed(home: Path, tmp_path: Path, *sids: str, title: str | None = None) -> None:
    for sid in sids:
        p = tmp_path / f"{sid}.json"
        p.write_text(json.dumps(_map(sid)), encoding="utf-8")
        argv = ["import", str(p)] + (["--title", title] if title else [])
        assert cli.main(argv) == 0


# ---------------------------------------------------------------- N-01

def test_two_ids_for_one_map_do_not_both_survive(home, tmp_path, capsys):
    """A foreign or hand-edited index can hold `sess-a` next to `SESS-A` for the same
    file. Both used to be listed, and `put` never healed it."""
    _seed(home, tmp_path, "SESS-A", "SESS-B")
    raw = json.loads((home / "index.json").read_text(encoding="utf-8"))
    raw["sessions"]["sess-a"] = {**raw["sessions"]["SESS-A"], "sessionId": "sess-a"}
    (home / "index.json").write_text(json.dumps(raw), encoding="utf-8")
    capsys.readouterr()

    index = Store().index

    aliases = [sid for sid in index if sid.lower() == "sess-a"]
    assert aliases == ["SESS-A"], f"one map, two rows: {sorted(index)}"
    assert "duplicate row" in capsys.readouterr().err


def test_the_alias_that_derives_the_key_is_the_one_kept(home, tmp_path):
    """The survivor must be the id the file name comes from, not whichever came first."""
    _seed(home, tmp_path, "SESS-A")
    raw = json.loads((home / "index.json").read_text(encoding="utf-8"))
    row = raw["sessions"].pop("SESS-A")
    raw["sessions"]["sess-a"] = {**row, "sessionId": "sess-a"}   # only the alias is left
    (home / "index.json").write_text(json.dumps(raw), encoding="utf-8")

    # With just the alias the reconcile adds the canonical row back for the same file.
    index = Store().index
    holders = [sid for sid, r in index.items() if r.get("key") == map_key("SESS-A")]
    assert holders == ["SESS-A"], holders


# ---------------------------------------------------------------- N-02

def test_reindex_refuses_to_wipe_a_non_empty_index(home, tmp_path, capsys):
    _seed(home, tmp_path, "SESS-X", "SESS-Y")
    moved = home.parent / "maps-away"
    (home / "maps").rename(moved)
    capsys.readouterr()

    assert cli.main(["reindex"]) == 1
    assert "refusing to wipe" in capsys.readouterr().err
    assert len(Store().index) == 2, "the index was wiped anyway"

    moved.rename(home / "maps")


def test_force_reindex_really_does_clear_it(home, tmp_path):
    """The refusal must not be a dead end: an empty store is a legitimate state."""
    _seed(home, tmp_path, "SESS-X")
    moved = home.parent / "maps-away"
    (home / "maps").rename(moved)

    assert cli.main(["reindex", "--force"]) == 0
    assert len(Store().index) == 0
    moved.rename(home / "maps")


def test_reindex_reports_the_rows_it_dropped(home, tmp_path, capsys):
    _seed(home, tmp_path, "SESS-A")
    raw = json.loads((home / "index.json").read_text(encoding="utf-8"))
    raw["sessions"]["SESS-GHOST"] = {"sessionId": "SESS-GHOST", "sessionDate": "2026-11-01",
                                     "sessionTitle": "typed by hand", "key": "SESS-GHOST-0000000000"}
    (home / "index.json").write_text(json.dumps(raw), encoding="utf-8")
    capsys.readouterr()

    assert cli.main(["reindex"]) == 0
    out = capsys.readouterr().out
    assert "dropped 1 row" in out, out


# ---------------------------------------------------------------- N-03

def test_reindex_carries_every_index_only_field(home, tmp_path):
    """A rebuild can only reproduce what the maps hold. Anything the index keeps that a
    map cannot reproduce has to be carried over, or the store silently degrades."""
    _seed(home, tmp_path, "SESS-A", title="from the mobile repo")
    before = dict(Store().index["SESS-A"])
    assert before.get("sourceMtime") is None  # imported rows have no local transcript

    # Give the row the fields a build would have written, then rebuild.
    st = Store()
    st.index["SESS-A"].update({"taskTitles": ["fix the parser"], "sourcePath": "C:/x.jsonl",
                               "sourceMtime": 1234567890.0, "builtWith": "9.9.9",
                               "pathMode": "dirs_only", "bytesGz": 42})
    st.save_index()

    assert cli.main(["reindex"]) == 0
    after = Store().index["SESS-A"]
    for field in ("sessionTitle", "taskTitles", "sourcePath", "sourceMtime", "builtWith",
                  "pathMode", "bytesGz"):
        assert after.get(field) == st.index["SESS-A"].get(field) or after.get(field) is not None, (
            f"{field} was lost: {after.get(field)!r}")
    assert after.get("taskTitles") == ["fix the parser"]
    assert after.get("sourcePath") == "C:/x.jsonl"
    assert after.get("sessionTitle") == "from the mobile repo"


# ---------------------------------------------------------------- N-04 / N-05

def _server(tmp_path, monkeypatch):
    import agentplay.server as server_mod

    home = tmp_path / "sm"
    monkeypatch.setenv("AGENTPLAY_HOME", str(home))
    srv = server_mod.serve(0, store=Store(home))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _post(srv, transfer_encoding: str, frames: bytes) -> str:
    head = CRLF.join([
        "POST /api/account HTTP/1.0", "Host: localhost",
        "Origin: http://evil.example", "Content-Type: application/json",
        f"Transfer-Encoding: {transfer_encoding}", "", "",
    ]).encode()
    sock = socket.create_connection(("127.0.0.1", srv.server_address[1]), timeout=5)
    try:
        sock.sendall(head)
        time.sleep(0.02)
        sock.sendall(frames)
        sock.settimeout(3)
        data = sock.recv(4096)
        return "ok" if data.startswith(b"HTTP/1.") else "empty"
    except OSError as exc:
        return type(exc).__name__
    finally:
        sock.close()


@pytest.mark.parametrize("header", ["chunked", "chunked;q=1", "gzip, chunked"])
def test_any_spelling_of_chunked_is_drained(tmp_path, monkeypatch, header):
    srv = _server(tmp_path, monkeypatch)
    try:
        lost = [_post(srv, header, b"2\r\n{}\r\n0\r\n\r\n") for _ in range(5)]
    finally:
        srv.shutdown()
        srv.server_close()
    assert lost == ["ok"] * 5, f"{header}: {lost}"


def test_an_oversized_chunk_header_gets_a_response(tmp_path, monkeypatch):
    """A frame header is attacker-controlled: ffffffffffffffff used to raise
    OverflowError out of the handler, and the client got nothing at all."""
    srv = _server(tmp_path, monkeypatch)
    try:
        result = _post(srv, "chunked", b"ffffffffffffffff" + CRLF.encode())
    finally:
        srv.shutdown()
        srv.server_close()
    assert result == "ok", result


def test_the_reconcile_now_heals_a_ghost_key_row(home, tmp_path, capsys):
    """B7 widened the reconcile: a row whose key does not derive from its own id no
    longer hides the map behind it. Before, only `reindex` could recover this shape."""
    _seed(home, tmp_path, "SESS-A", "SESS-B", "SESS-C", "SESS-D", "SESS-E")
    raw = json.loads((home / "index.json").read_text(encoding="utf-8"))
    raw["sessions"].pop("SESS-A")
    raw["sessions"]["SESS-GHOST"] = {"sessionId": "SESS-GHOST", "sessionDate": "2026-11-01",
                                     "key": map_key("SESS-A")}
    (home / "index.json").write_text(json.dumps(raw), encoding="utf-8")
    capsys.readouterr()

    index = Store().index

    assert "SESS-A" in index, f"the reconcile still hides A: {sorted(index)}"
    assert "SESS-GHOST" not in index, "the alias row survived next to the real one"
