"""Regressions for round-09 / B5: what the B3 narrow review left open.

NC-1  README still promised that every orphan needs --force
NC-2  adopting an orphan marked a *locally built* map as imported, so `build` skipped it forever
NC-3  a row whose key pointed at someone else's file hid a real orphan from the reconcile scan
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agentplay import cli
from agentplay.store import Store, map_key


def _map(sid: str, *, tool: str = "from-elsewhere") -> dict[str, Any]:
    return {
        "schema": "agentplay/v1",
        "session": {"id": sid, "startedAt": "2026-11-01T10:00:00Z", "durationMs": 60000,
                    "agentTool": tool, "models": ["m1"]},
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


def _write(path: Path, doc: dict[str, Any]) -> Path:
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def _local_map(home: Path, tmp_path: Path, sid: str) -> None:
    """A map this machine built: no provenance, straight into the store."""
    st = Store()
    st.put(_map(sid), {"sessionId": sid, "sessionDate": "2026-11-01",
                       "sessionTitle": None, "contentHash": "h", "key": map_key(sid)})
    st.save_index()


def _lose_row(home: Path, sid: str, *, ghost: str = "SESS-GHOST", ghost_key: str | None = None) -> None:
    raw = json.loads((home / "index.json").read_text(encoding="utf-8"))
    raw["sessions"].pop(sid, None)
    raw["sessions"][ghost] = {"sessionId": ghost, "sessionDate": "2026-11-01",
                              "key": ghost_key or map_key(ghost)}
    (home / "index.json").write_text(json.dumps(raw), encoding="utf-8")


# ---------------------------------------------------------------- NC-2

def test_adopting_a_local_map_does_not_mark_it_imported(home, tmp_path):
    """A map built here has no provenance. If adoption stamped `imported`, `build` would
    skip it forever (is_fresh short-circuits on that flag) and the map would never refresh.
    """
    _local_map(home, tmp_path, "SESS-LOCAL")
    _local_map(home, tmp_path, "SESS-OTHER")
    _lose_row(home, "SESS-LOCAL")           # 2 files, 2 rows -> the reconcile cannot rescue it

    src = _write(tmp_path / "local.json", _map("SESS-LOCAL"))
    assert cli.main(["import", str(src)]) == 0

    row = Store().index["SESS-LOCAL"]
    assert "imported" not in row, f"a locally built map was labelled imported: {row.get('imported')!r}"


def test_adopting_a_map_that_came_from_elsewhere_keeps_the_flag(home, tmp_path):
    """The guard on the other side: an imported map must keep the flag, or `build` starts
    overwriting someone else's only copy again (N-05)."""
    src = _write(tmp_path / "a.json", _map("SESS-A"))
    assert cli.main(["import", str(src)]) == 0
    _write(tmp_path / "b.json", _map("SESS-B"))
    assert cli.main(["import", str(tmp_path / "b.json")]) == 0
    _lose_row(home, "SESS-A")

    assert cli.main(["import", str(src)]) == 0
    row = Store().index["SESS-A"]
    assert row.get("imported"), "an imported map lost its provenance flag during adoption"


# ---------------------------------------------------------------- NC-3

def test_a_ghost_row_does_not_hide_a_real_orphan(home, tmp_path):
    """A row whose `key` points at another session's file used to satisfy the candidate
    filter, so the real orphan behind it was never scanned and stayed invisible."""
    for sid in ("SESS-A", "SESS-B", "SESS-C", "SESS-D", "SESS-E"):
        assert cli.main(["import", str(_write(tmp_path / f"{sid}.json", _map(sid)))]) == 0

    raw = json.loads((home / "index.json").read_text(encoding="utf-8"))
    # Two rows lost, one ghost added: files(5) > rows(4) so the reconcile runs, and only
    # SESS-GHOST's key sits on SESS-A's file -- that is the mask this test is about.
    raw["sessions"].pop("SESS-A")
    raw["sessions"].pop("SESS-E")
    raw["sessions"]["SESS-GHOST"] = {"sessionId": "SESS-GHOST", "sessionDate": "2026-11-01",
                                     "key": map_key("SESS-A")}          # points at A's file
    (home / "index.json").write_text(json.dumps(raw), encoding="utf-8")

    index = Store().index
    assert "SESS-A" in index, f"SESS-A has a map file but stayed unreachable: {sorted(index)}"
