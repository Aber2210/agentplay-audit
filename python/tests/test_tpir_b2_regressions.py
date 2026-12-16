"""Regressions for round-06 / B2: the seven items left open by round-05.

Every test names the backlog ID it pins. The theme is the same in four of them:
the index is derived data, so anything the code must not forget (that a map came
from another machine, that a map exists at all, that a row is a row) has to be
recoverable from `maps/` alone.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agentplay import cli, pipeline
from agentplay.store import Store, map_key

TRUNCATED_INDEX = b'{"version":1,broken'


def _map(sid: str, *, tool: str = "claude-code", calls: int = 3, started: str = "2026-11-01T10:00:00Z") -> dict[str, Any]:
    """The smallest document `_import_shape_problem` accepts."""
    return {
        "schema": "agentplay/v1",
        "session": {"id": sid, "startedAt": started, "durationMs": 60000, "agentTool": tool, "models": ["m1"]},
        "events": [],
        "repos": [],
        "prs": [],
        "files": [],
        "totals": {"calls": calls, "requests": calls, "subagents": 0, "errors": 0, "filesTouched": 0,
                   "costUsd": 0.5, "tokens": 1000, "userTurns": 1},
    }


@pytest.fixture(autouse=True)
def _isolated_discovery(tmp_path, monkeypatch):
    """Keep `discover` from reading the developer's real agent homes."""
    fake_home = tmp_path / "home"
    fake_home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    monkeypatch.setenv("APPDATA", str(fake_home / "AppData" / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(fake_home / "AppData" / "Local"))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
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


def _rows(store_home: Path) -> dict[str, Any]:
    return json.loads((store_home / "index.json").read_text(encoding="utf-8"))["sessions"]


def _map_bytes(store_home: Path, sid: str) -> bytes:
    """Read a session's map without the index: the point of several tests is that the row is gone."""
    return (store_home / "maps" / f"{map_key(sid)}.json").read_bytes()


# ------------------------------------------------------------------- N-09 / N-08
def test_list_json_reports_an_unusable_index_instead_of_an_empty_store(home, capsys):
    """N-09: `--json` used to print [] with status 0 for the same damage `list` rejected."""
    (home / "maps").mkdir(parents=True)
    (home / "index.json").write_bytes(TRUNCATED_INDEX)
    capsys.readouterr()

    assert cli.main(["list", "--json"]) == 1
    captured = capsys.readouterr()
    assert "index.json was unusable" in captured.err
    assert json.loads(captured.out) == []


def test_list_json_on_a_healthy_empty_store_still_succeeds(home, capsys):
    """The guard must not turn the ordinary "no maps yet" case into an error."""
    assert cli.main(["list", "--json"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == []
    assert captured.err == ""


def test_export_reports_the_size_without_stat_after_the_write(home, tmp_path, capsys, monkeypatch):
    """N-08: `out.stat()` sat outside the try, so a removed file became a traceback."""
    assert cli.main(["import", str(_write(tmp_path / "a.json", _map("SESS-A")))]) == 0
    capsys.readouterr()
    real_stat = Path.stat

    def fake_stat(self, *args, **kwargs):
        if self.name == "s.json":
            raise OSError("file vanished after the write")
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", fake_stat)
    assert cli.main(["export", "SESS-A", "-o", str(tmp_path / "s.json")]) == 0
    assert "Wrote" in capsys.readouterr().out


# ----------------------------------------------------------------------- N-10
def test_a_row_that_is_not_an_object_is_dropped_instead_of_crashing(home, tmp_path, capsys):
    """N-10: one string row used to break `rows()` with AttributeError on every command."""
    assert cli.main(["import", str(_write(tmp_path / "a.json", _map("SESS-A")))]) == 0
    raw = json.loads((home / "index.json").read_text(encoding="utf-8"))
    raw["sessions"]["SESS-BROKEN"] = "oops"
    (home / "index.json").write_text(json.dumps(raw), encoding="utf-8")
    capsys.readouterr()

    assert cli.main(["list"]) == 0
    captured = capsys.readouterr()
    assert "dropped 1 malformed index row(s)" in captured.err
    assert "SESS-A" in captured.out
    assert "Traceback" not in captured.err
    assert sorted(_rows(home)) == ["SESS-A"], "the repaired index must be persisted once"


# ----------------------------------------------------------------------- N-07
def test_a_map_with_no_index_row_is_re_added(home, tmp_path, capsys):
    """N-07: a crash between the map write and save_index left the map unreachable."""
    assert cli.main(["import", str(_write(tmp_path / "a.json", _map("SESS-A")))]) == 0
    raw = json.loads((home / "index.json").read_text(encoding="utf-8"))
    raw["sessions"] = {}
    (home / "index.json").write_text(json.dumps(raw), encoding="utf-8")
    capsys.readouterr()

    assert cli.main(["list"]) == 0
    captured = capsys.readouterr()
    assert "re-added 1 map(s) that had no index row" in captured.err
    assert "SESS-A" in captured.out
    assert sorted(_rows(home)) == ["SESS-A"]


# --------------------------------------------------------------- N-05 / N-11
def test_import_refuses_an_orphaned_map_without_force(home, tmp_path, capsys):
    """N-11: a map whose row is gone is still the only copy of that session.

    The state is built so the orphan *cannot* be repaired by the reconcile pass:
    two map files and two index rows, one of which points at nothing. Otherwise
    N-07's reconcile would add the row first and this test would pass without the
    import guard existing at all (mutation M4 survived exactly that way).
    """
    for sid in ("SESS-A", "SESS-B"):
        assert cli.main(["import", str(_write(tmp_path / f"{sid}.json", _map(sid)))]) == 0
    before = _map_bytes(home, "SESS-B")
    raw = json.loads((home / "index.json").read_text(encoding="utf-8"))
    del raw["sessions"]["SESS-B"]
    raw["sessions"]["SESS-GHOST"] = {"sessionId": "SESS-GHOST", "key": "SESS-GHOST-0123456789"}
    (home / "index.json").write_text(json.dumps(raw), encoding="utf-8")
    capsys.readouterr()

    hijack = _write(tmp_path / "b.json", _map("SESS-B", tool="attacker"))
    assert cli.main(["import", str(hijack)]) == 1
    captured = capsys.readouterr()
    assert "--force" in captured.err
    assert "no index row" in captured.err
    assert _map_bytes(home, "SESS-B") == before, "a refused import must not touch the map"

    assert cli.main(["import", str(hijack), "--force"]) == 0
    assert json.loads(_map_bytes(home, "SESS-B"))["session"]["agentTool"] == "attacker"


def test_importing_the_same_bytes_does_not_rewrite_the_map(home, tmp_path, capsys):
    """The idempotent path must stay a no-op now that imports carry provenance."""
    doc = _write(tmp_path / "a.json", _map("SESS-A"))
    assert cli.main(["import", str(doc)]) == 0
    planted = json.loads(_map_bytes(home, "SESS-A"))["provenance"]["at"]
    capsys.readouterr()

    assert cli.main(["import", str(doc)]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(_map_bytes(home, "SESS-A"))["provenance"]["at"] == planted


def test_an_imported_map_is_never_overwritten_by_build(home, tmp_path, capsys, monkeypatch):
    """N-05: `build --rebuild` must not clobber a map that came from another machine."""
    repo = tmp_path / "work" / "app"
    (repo / ".git").mkdir(parents=True)
    (repo / ".git" / "config").write_text('[remote "origin"]\n\turl = git@github.com:acme/app.git\n')
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("x = 1\n")
    monkeypatch.chdir(repo)
    _write_transcript(tmp_path, repo)
    monkeypatch.setenv("AGENTPLAY_HOME", str(home))
    assert pipeline.build_all(agents={"claude-code"}, store=Store(home)).built == 1
    # A local session is indexed as `local:<agent>:<id>`, so that is the id a map
    # for this same session has to carry to collide with it.
    (sid,) = Store(home).index

    imported = _map(sid, tool="from-a-teammate", calls=999)
    imported["session"]["startedAt"] = "2026-09-10T01:00:00Z"
    assert cli.main(["import", str(_write(tmp_path / "other.json", imported)), "--force"]) == 0
    after_import = _map_bytes(home, sid)
    capsys.readouterr()

    assert cli.main(["build", "--rebuild", "--agents", "claude-code"]) == 0
    captured = capsys.readouterr()
    assert "imported (kept)" in captured.out
    assert _map_bytes(home, sid) == after_import, "build --rebuild overwrote an imported map"


def test_a_rebuilt_index_still_knows_which_maps_were_imported(home, tmp_path, capsys):
    """N-04: provenance in the map is what lets a rebuilt index keep the flag."""
    assert cli.main(["import", str(_write(tmp_path / "a.json", _map("SESS-A")))]) == 0
    (home / "index.json").write_bytes(TRUNCATED_INDEX)
    capsys.readouterr()

    assert cli.main(["list"]) == 0
    assert Store(home).index["SESS-A"].get("imported"), "the rebuilt row lost the imported flag"


def _write_transcript(tmp_path: Path, repo: Path) -> str:
    """One minimal Claude Code session, enough for the builder to emit events."""
    sid = "77777777-0000-0000-0000-00000000000b"
    proj = tmp_path / "home" / ".claude" / "projects" / "-work-app"
    proj.mkdir(parents=True, exist_ok=True)
    target = f"{repo}/src/app.py"
    lines = [
        {"type": "user", "timestamp": "2026-09-10T01:00:00Z", "cwd": str(repo), "sessionId": sid,
         "message": {"role": "user", "content": "please fix the bug"}},
        {"type": "assistant", "timestamp": "2026-09-10T01:00:01Z", "cwd": str(repo), "sessionId": sid,
         "message": {"id": "m1", "model": "claude-sonnet-5", "role": "assistant",
                     "usage": {"input_tokens": 10, "output_tokens": 5},
                     "content": [{"type": "tool_use", "id": "r1", "name": "Read", "input": {"file_path": target}}]}},
        {"type": "user", "timestamp": "2026-09-10T01:00:02Z", "cwd": str(repo), "sessionId": sid,
         "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "r1", "content": "x = 1"}]}},
        {"type": "assistant", "timestamp": "2026-09-10T01:00:03Z", "cwd": str(repo), "sessionId": sid,
         "message": {"id": "m2", "model": "claude-sonnet-5", "role": "assistant",
                     "usage": {"input_tokens": 10, "output_tokens": 5},
                     "content": [{"type": "tool_use", "id": "e1", "name": "Edit",
                                  "input": {"file_path": target, "old_string": "x = 1", "new_string": "x = 2"}}]}},
        {"type": "user", "timestamp": "2026-09-10T01:00:04Z", "cwd": str(repo), "sessionId": sid,
         "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "e1", "content": "ok"}]}},
    ]
    (proj / f"{sid}.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    return sid
