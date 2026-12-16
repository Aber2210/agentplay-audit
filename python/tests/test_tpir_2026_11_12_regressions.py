"""Regressions for the three F-IDs in ``REVIEW-2026-11-12-tpir.md``.

F-01 import of an existing ``session.id``, F-02 export into a missing directory,
F-03 a damaged index silently emptying the store. Each test names the acceptance
assertion it encodes, so a later change that reopens one of them fails here
instead of failing in a user's store.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agentplay import cli
from agentplay.store import Store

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


# ------------------------------------------------------------------ F-02 export
def test_export_into_a_missing_directory_is_one_line_and_exit_1(home, tmp_path, capsys):
    """F-02 acceptance: no parent directory -> exit 1, one stderr line, no traceback."""
    assert cli.main(["import", str(_write(tmp_path / "a.json", _map("SESS-A")))]) == 0
    capsys.readouterr()
    assert cli.main(["export", "SESS-A", "-o", str(tmp_path / "nodir" / "x.json")]) == 1
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err
    assert captured.err.count("\n") == 1
    assert "agentplay: can't write" in captured.err
    assert not (tmp_path / "nodir").exists()


def test_export_onto_a_directory_is_a_controlled_error(home, tmp_path, capsys):
    """The same guard has to cover the other `OSError` shapes a path can produce."""
    assert cli.main(["import", str(_write(tmp_path / "a.json", _map("SESS-A")))]) == 0
    (tmp_path / "adir").mkdir()
    capsys.readouterr()
    assert cli.main(["export", "SESS-A", "-o", str(tmp_path / "adir")]) == 1
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err
    assert "agentplay: can't write" in captured.err


# ------------------------------------------------------------------- F-03 index
def _two_imported(home: Path, tmp_path: Path) -> None:
    for sid in ("SESS-0", "SESS-1"):
        assert cli.main(["import", str(_write(tmp_path / f"{sid}.json", _map(sid)))]) == 0


def test_damaged_index_is_rebuilt_persisted_and_still_listed_on_the_next_run(home, tmp_path, capsys):
    """F-03 acceptance 1+2, and the part the first fix missed.

    The rebuilt rows must reach `index.json`: rebuilding only in memory made the
    *second* command after the crash print "No maps yet".
    """
    _two_imported(home, tmp_path)
    (home / "index.json").write_bytes(TRUNCATED_INDEX)
    capsys.readouterr()

    assert cli.main(["list"]) == 0
    first = capsys.readouterr()
    assert "rebuilt 2 session(s)" in first.err
    assert "SESS-0" in first.out and "SESS-1" in first.out

    backups = list(home.glob("index.json.corrupt-*"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == TRUNCATED_INDEX, "the damaged bytes must be kept, not overwritten"
    assert sorted(_rows(home)) == ["SESS-0", "SESS-1"]

    # The assertion the first-pass fix failed: a fresh process must not see an empty store.
    assert cli.main(["list"]) == 0
    second = capsys.readouterr()
    assert "SESS-0" in second.out and "SESS-1" in second.out
    assert "No maps yet" not in second.out
    assert sorted(Store(home).index) == ["SESS-0", "SESS-1"]


def test_damaged_index_with_no_readable_maps_says_so_instead_of_no_maps_yet(home, capsys):
    """F-03 acceptance 3: empty maps/ + damaged index is an error, not an empty store."""
    (home / "maps").mkdir(parents=True)
    (home / "index.json").write_bytes(TRUNCATED_INDEX)
    capsys.readouterr()

    assert cli.main(["list"]) == 1
    captured = capsys.readouterr()
    assert "index.json was unusable" in captured.err
    assert "nothing to list" in captured.err
    assert "No maps yet" not in captured.out


def test_unreadable_map_files_are_counted_not_silently_dropped(home, capsys):
    """A map that cannot be parsed is reported; it must not look like "the store is empty"."""
    (home / "maps").mkdir(parents=True)
    broken = "SESS-9-" + "0" * 10
    (home / "maps" / f"{broken}.json").write_text("{not json", encoding="utf-8")
    (home / "index.json").write_bytes(TRUNCATED_INDEX)
    capsys.readouterr()

    assert cli.main(["list"]) == 1
    captured = capsys.readouterr()
    assert "rebuilt 0 session(s)" in captured.err
    assert "1 map file(s) unreadable" in captured.err
    assert "1 unreadable map file(s)" in captured.err


def test_missing_index_is_rebuilt_from_maps(home, tmp_path, capsys):
    """An absent index strands every map just as a damaged one does."""
    _two_imported(home, tmp_path)
    (home / "index.json").unlink()
    capsys.readouterr()

    assert cli.main(["list"]) == 0
    captured = capsys.readouterr()
    assert "index.json is missing" in captured.err
    assert "SESS-0" in captured.out and "SESS-1" in captured.out
    assert (home / "index.json").is_file()


def test_a_fresh_store_does_not_rebuild_or_warn(home, capsys):
    """No maps and no index is the normal first run: stay quiet and exit 0."""
    assert cli.main(["list"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "No maps yet" in captured.out


def test_the_first_map_written_is_not_mistaken_for_a_rebuild(tmp_path, capsys):
    """`put` writes a map before touching the index; that must not look like recovery.

    Reading the index after the write made a brand-new store announce "index.json
    is missing; rebuilt 0 session(s)" on its very first build.
    """
    st = Store(tmp_path)
    st.put(_map("SESS-A"), {"sessionId": "SESS-A"})
    st.save_index()
    assert capsys.readouterr().err == ""
    assert sorted(_rows(tmp_path)) == ["SESS-A"]


# -------------------------------------------------------------------- F-01 import
def test_import_refuses_a_different_map_with_the_same_session_id(home, tmp_path, capsys):
    """F-01 acceptance 1: same id, different content -> exit 1 and the original stays."""
    assert cli.main(["import", str(_write(tmp_path / "a.json", _map("SESS-A")))]) == 0
    hijack = _write(tmp_path / "b.json", _map("SESS-A", tool="attacker", calls=999))
    capsys.readouterr()

    assert cli.main(["import", str(hijack)]) == 1
    captured = capsys.readouterr()
    assert "already exists" in captured.err and "--force" in captured.err
    assert Store(home).get("SESS-A")["session"]["agentTool"] == "claude-code"
    assert _rows(home)["SESS-A"]["calls"] == 3


def test_import_force_replaces_and_names_both_content_hashes(home, tmp_path, capsys):
    """F-01 acceptance 2: --force replaces, and says what it replaced."""
    assert cli.main(["import", str(_write(tmp_path / "a.json", _map("SESS-A")))]) == 0
    hijack = _write(tmp_path / "b.json", _map("SESS-A", tool="attacker", calls=999))
    capsys.readouterr()

    assert cli.main(["import", str(hijack), "--force"]) == 0
    captured = capsys.readouterr()
    assert "replaced existing session SESS-A" in captured.err
    assert "content hash" in captured.err
    assert Store(home).get("SESS-A")["session"]["agentTool"] == "attacker"


def test_import_of_identical_content_stays_idempotent_and_quiet(home, tmp_path, capsys):
    """F-01 acceptance 3: re-importing the same bytes is not a replacement."""
    doc = _write(tmp_path / "a.json", _map("SESS-A"))
    assert cli.main(["import", str(doc)]) == 0
    capsys.readouterr()

    assert cli.main(["import", str(doc)]) == 0
    captured = capsys.readouterr()
    assert "replaced" not in captured.err
    assert captured.err == ""


def test_import_refuses_to_replace_an_indexed_session_whose_map_is_unreadable(home, tmp_path, capsys):
    """An index row with a missing map file is still a record: replacing it needs --force."""
    assert cli.main(["import", str(_write(tmp_path / "a.json", _map("SESS-A")))]) == 0
    for stale in (home / "maps").glob("*.json"):
        stale.unlink()
    capsys.readouterr()

    another = _write(tmp_path / "b.json", _map("SESS-A", tool="attacker"))
    assert cli.main(["import", str(another)]) == 1
    captured = capsys.readouterr()
    assert "cannot be read" in captured.err and "--force" in captured.err
    assert "SESS-A" in _rows(home)

    assert cli.main(["import", str(another), "--force"]) == 0
    assert "previous map file was unreadable" in capsys.readouterr().err
    assert Store(home).get("SESS-A")["session"]["agentTool"] == "attacker"
