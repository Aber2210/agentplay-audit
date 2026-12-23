"""Untrusted map imports must fail cleanly, never with a traceback or orphan."""

from __future__ import annotations

import json
from pathlib import Path

from agentplay import cli
from agentplay.store import Store, map_key


def _doc(sid: object = "SESS-A", **over: object) -> dict:
    doc = {
        "schema": "agentplay/v1",
        "session": {"id": sid, "startedAt": "2026-11-01T10:00:00Z", "durationMs": 1000,
                    "agentTool": "claude-code", "models": ["m1"]},
        "events": [],
        "repos": [],
        "prs": [],
        "files": [],
        "totals": {"calls": 1, "requests": 1, "subagents": 0, "errors": 0,
                   "filesTouched": 0, "costUsd": 0.5, "tokens": 1000, "userTurns": 1},
    }
    doc.update(over)
    return doc


def test_import_shape_rejects_non_string_id():
    assert cli._import_shape_problem(_doc(123)) == "has no string session.id"  # noqa: SLF001


def test_import_shape_rejects_malformed_repos_and_prs():
    assert cli._import_shape_problem(_doc(repos=["oops"])) == "has malformed repos entries"  # noqa: SLF001
    assert cli._import_shape_problem(_doc(repos=[{"name": 1}])) == "has malformed repos entries"  # noqa: SLF001
    assert cli._import_shape_problem(_doc(prs=[1])) == "has malformed prs entries"  # noqa: SLF001


def _write(path: Path, doc: dict) -> Path:
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_import_cli_reports_bad_shape_without_traceback(tmp_path, monkeypatch, capsys):
    home = tmp_path / "home"
    monkeypatch.setenv("AGENTPLAY_HOME", str(home))
    bad = _write(tmp_path / "bad.json", _doc(repos=["oops"]))

    assert cli.main(["import", str(bad)]) == 1
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err
    assert "malformed repos" in captured.err
    assert not (home / "maps").exists()


def test_import_cli_saves_earlier_valid_maps_when_later_file_fails(tmp_path, monkeypatch, capsys):
    home = tmp_path / "home"
    monkeypatch.setenv("AGENTPLAY_HOME", str(home))
    good = _write(tmp_path / "good.json", _doc("SESS-GOOD"))
    bad = _write(tmp_path / "bad.json", _doc("SESS-BAD", prs=[1]))

    assert cli.main(["import", str(good), str(bad)]) == 1
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err
    rows = json.loads((home / "index.json").read_text(encoding="utf-8"))["sessions"]
    assert "SESS-GOOD" in rows
    assert "SESS-BAD" not in rows
    assert (home / "maps" / f"{map_key('SESS-GOOD')}.json").is_file()


def test_store_get_and_export_handle_non_object_map_file(tmp_path, monkeypatch, capsys):
    home = tmp_path / "home"
    monkeypatch.setenv("AGENTPLAY_HOME", str(home))
    store = Store(home)
    store.put(_doc("SESS-OBJ"), {})
    store.save_index()
    map_file = home / "maps" / f"{map_key('SESS-OBJ')}.json"
    map_file.write_text("[]", encoding="utf-8")

    assert Store(home).get("SESS-OBJ") is None
    assert cli.main(["export", "SESS-OBJ"]) == 1
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err
    assert "map file missing" in captured.err
