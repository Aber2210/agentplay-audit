"""Regressions for round-10 / B6: the three residuals the earlier rounds left open.

R-1  no whole-index rebuild entry point (`build --rebuild` rebuilds maps, not the index)
R-2  a chunked body was never consumed, so closing the socket destroyed the 400 (N-15's
     mechanism on a path the length-based pre-read cannot cover)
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


def _seed(home: Path, tmp_path: Path, *sids: str) -> None:
    for sid in sids:
        p = tmp_path / f"{sid}.json"
        p.write_text(json.dumps(_map(sid)), encoding="utf-8")
        assert cli.main(["import", str(p)]) == 0


# ---------------------------------------------------------------- R-1 reindex

def test_reindex_recovers_a_map_a_ghost_row_was_hiding(home, tmp_path):
    """The shape the reconcile cannot see: files == rows, so it never runs, and one row's
    key sits on another session's file. Only a rebuild from maps/ gets SESS-A back.
    """
    _seed(home, tmp_path, "SESS-A", "SESS-B", "SESS-C", "SESS-D", "SESS-E")
    raw = json.loads((home / "index.json").read_text(encoding="utf-8"))
    # The ghost keeps a canonical key of its own, so the reconcile still cannot see the
    # problem: counts balance and no row is stale. A row whose key points at another
    # session's file used to be the only shape that reached reindex; B7 taught the
    # reconcile to heal that one, so the remaining "only reindex fixes this" case is a
    # row with no map file at all.
    raw["sessions"]["SESS-GHOST"] = {"sessionId": "SESS-GHOST", "sessionDate": "2026-11-01",
                                     "key": map_key("SESS-GHOST")}
    (home / "index.json").write_text(json.dumps(raw), encoding="utf-8")
    assert "SESS-GHOST" in Store().index

    assert cli.main(["reindex"]) == 0

    index = Store().index
    assert "SESS-A" in index, f"reindex lost a session that has a map: {sorted(index)}"
    assert "SESS-GHOST" not in index, "a rebuild must not keep rows with no map file"


def test_reindex_reports_unreadable_maps_without_aborting(home, tmp_path, capsys):
    _seed(home, tmp_path, "SESS-A")
    (home / "maps" / "notes.json").write_text("{not json", encoding="utf-8")
    capsys.readouterr()

    assert cli.main(["reindex"]) == 0
    out = capsys.readouterr().out
    assert "1 session" in out
    assert "unreadable" in out


def test_reindex_keeps_the_imported_flag(home, tmp_path):
    """Rebuilding reads provenance back out of the map, so `build` still leaves it alone."""
    _seed(home, tmp_path, "SESS-A")
    assert cli.main(["reindex"]) == 0
    assert Store().index["SESS-A"].get("imported"), "reindex dropped the imported flag"


# ---------------------------------------------------------------- R-2 chunked

def test_a_chunked_body_still_gets_its_rejection(tmp_path, monkeypatch):
    """No endpoint accepts chunked, but the 400 has to survive the close. Without the
    drain the frames stay unread and the response is destroyed exactly as in N-15.
    """
    import agentplay.server as server_mod

    home = tmp_path / "sm"
    monkeypatch.setenv("AGENTPLAY_HOME", str(home))
    srv = server_mod.serve(0, store=Store(home))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    head = CRLF.join([
        "POST /api/account HTTP/1.0",
        "Host: localhost",
        "Origin: http://evil.example",
        "Content-Type: application/json",
        "Transfer-Encoding: chunked",
        "", "",
    ]).encode()
    frames = b"2\r\n{}\r\n0\r\n\r\n"

    lost = []
    try:
        for _ in range(6):
            sock = socket.create_connection(("127.0.0.1", port), timeout=5)
            try:
                sock.sendall(head)
                time.sleep(0.02)
                sock.sendall(frames)
                sock.settimeout(3)
                if not sock.recv(4096).startswith(b"HTTP/1."):
                    lost.append("empty")
            except OSError as exc:
                lost.append(type(exc).__name__)
            finally:
                sock.close()
    finally:
        srv.shutdown()
        srv.server_close()

    assert not lost, f"{len(lost)}/6 chunked rejections lost their response: {lost}"


def test_reindex_keeps_the_labels_users_set(home, tmp_path):
    """A title exists only in the index, so a rebuild would silently wipe it -- and the
    only way to set one is `import --title`, which the user typed by hand."""
    p = tmp_path / "SESS-A.json"
    p.write_text(json.dumps(_map("SESS-A")), encoding="utf-8")
    assert cli.main(["import", str(p), "--title", "from the mobile repo"]) == 0
    assert Store().index["SESS-A"]["sessionTitle"] == "from the mobile repo"

    assert cli.main(["reindex"]) == 0

    assert Store().index["SESS-A"].get("sessionTitle") == "from the mobile repo", \
        "reindex wiped a label the user typed"
