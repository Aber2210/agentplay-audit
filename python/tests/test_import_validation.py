"""Untrusted map imports must fail cleanly, never with a traceback or orphan."""

from __future__ import annotations

import gzip
import json
import re
from pathlib import Path

import pytest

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
    assert cli._import_shape_problem(_doc(123)) == "has no string session.id"


def test_import_shape_rejects_malformed_repos_and_prs():
    assert cli._import_shape_problem(_doc(repos=["oops"])) == "has malformed repos entries"
    assert cli._import_shape_problem(_doc(repos=[{"name": 1}])) == "has malformed repos entries"
    assert cli._import_shape_problem(_doc(prs=[1])) == "has malformed prs entries"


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


def test_import_doc_cap_is_96_mib_and_matches_viewer_ts() -> None:
    assert cli.MAX_IMPORT_BYTES == 64 * 1024 * 1024  # compressed input cap unchanged
    assert cli.MAX_IMPORT_DOC_BYTES == 96 * 1024 * 1024
    parse_ts = Path(__file__).resolve().parents[2] / "viewer" / "src" / "data" / "parse.ts"
    text = parse_ts.read_text(encoding="utf-8")
    m = re.search(r"MAX_IMPORT_DOC_BYTES\s*=\s*(\d+)\s*\*\s*1024\s*\*\s*1024", text)
    assert m, "MAX_IMPORT_DOC_BYTES definition not found in viewer/src/data/parse.ts"
    assert int(m.group(1)) * 1024 * 1024 == cli.MAX_IMPORT_DOC_BYTES


def test_import_rejects_gzip_expanding_past_doc_cap_and_reports_mb_cap(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AGENTPLAY_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(cli, "MAX_IMPORT_DOC_BYTES", 2 * 1024 * 1024)
    # Highly compressible payload stays tiny on disk but expands past the 2 MiB doc cap.
    payload = json.dumps({"schema": "agentplay/v1", "pad": "x" * (3 * 1024 * 1024)}).encode("utf-8")
    gz_path = tmp_path / "bomb.json.gz"
    gz_path.write_bytes(gzip.compress(payload))

    assert cli.main(["import", str(gz_path)]) == 1
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err
    assert "expands past the 2 MB cap" in captured.err


@pytest.mark.parametrize("size_bytes", [1024, 4096])
def test_import_doc_cap_monkeypatched_boundary(tmp_path, monkeypatch, size_bytes):
    monkeypatch.setattr(cli, "MAX_IMPORT_DOC_BYTES", 1024)
    raw = b"[" + b"1," * (size_bytes // 2) + b"1]"
    p = tmp_path / "pad.json.gz"
    p.write_bytes(gzip.compress(raw))
    if size_bytes > 1024 + 2:
        with pytest.raises(ValueError, match="cap"):
            cli._read_imported_map(p)
