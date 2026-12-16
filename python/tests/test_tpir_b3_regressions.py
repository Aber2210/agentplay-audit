"""Regressions for round-07 / B3: the three items B2's re-review left behind.

N-16  a map file that can never be indexed made every command re-parse the whole store
N-17  re-importing the same bytes onto an orphaned map was refused instead of adopted
N-18  `--force` help text only mentioned the "content differs" case
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agentplay import cli
from agentplay.store import Store, map_key

TRUNCATED_INDEX = b'{"version":1,broken'
STRAY = "notes.json"  # name a map file could plausibly have, and _KEY_RE will not match


def _map(sid: str, *, tool: str = "from-elsewhere", calls: int = 3) -> dict[str, Any]:
    return {
        "schema": "agentplay/v1",
        "session": {"id": sid, "startedAt": "2026-11-01T10:00:00Z", "durationMs": 60000,
                    "agentTool": tool, "models": ["m1"]},
        "events": [], "repos": [], "prs": [], "files": [],
        "totals": {"calls": calls, "requests": calls, "subagents": 0, "errors": 0, "filesTouched": 0,
                   "costUsd": 0.5, "tokens": 1000, "userTurns": 1},
    }


@pytest.fixture(autouse=True)
def _isolated_discovery(tmp_path, monkeypatch):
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


def _import(home: Path, tmp_path: Path, sid: str, **kw) -> int:
    return cli.main(["import", str(_write(tmp_path / f"{sid}.json", _map(sid, **kw)))])


def _seed(home: Path, tmp_path: Path, n: int) -> Store:
    for i in range(n):
        assert _import(home, tmp_path, f"SESS-{i:03d}") == 0
    return Store()


def _count_map_reads(home: Path, monkeypatch) -> list[str]:
    """Record every map file a command reads, then hand back the list."""
    reads: list[str] = []
    maps_dir = home / "maps"
    original = Path.read_text

    def counting(self: Path, *a, **kw):
        if self.parent == maps_dir:
            reads.append(self.name)
        return original(self, *a, **kw)

    monkeypatch.setattr(Path, "read_text", counting)
    return reads


# ---------------------------------------------------------------- N-16

def test_a_stray_map_file_does_not_make_every_command_read_all_maps(home, tmp_path, monkeypatch):
    """The trigger `len(files) > len(rows)` stays true forever for a file that can never
    be indexed, so the reconcile used to re-parse the whole store on every command."""
    _seed(home, tmp_path, 40)
    assert cli.main(["list"]) == 0                 # index exists now
    (home / "maps" / STRAY).write_text("{not json", encoding="utf-8")

    reads = _count_map_reads(home, monkeypatch)
    assert cli.main(["list"]) == 0
    monkeypatch.undo()

    # Only the stray is worth parsing: every other file already has a row.
    assert len(reads) <= 2, f"re-read {len(reads)} map file(s) on a single command: {reads[:6]}…"


def test_a_stray_map_file_does_not_hide_a_real_orphan(home, tmp_path):
    """The cheap path must still find a genuine orphan sitting next to a stray."""
    _seed(home, tmp_path, 3)
    (home / "maps" / STRAY).write_text("{not json", encoding="utf-8")
    index = json.loads((home / "index.json").read_text(encoding="utf-8"))
    index["sessions"].pop("SESS-001", None)        # its map stays on disk
    (home / "index.json").write_text(json.dumps(index), encoding="utf-8")

    fresh = Store()
    assert "SESS-001" in fresh.index


# ---------------------------------------------------------------- N-17

def _orphan(home: Path, tmp_path: Path) -> None:
    """SESS-A with a map on disk and no row, with the counts balanced so that the
    N-07 reconcile path cannot quietly re-add the row and mask the import branch."""
    for sid in ("SESS-A", "SESS-B", "SESS-C"):
        assert _import(home, tmp_path, sid) == 0
    index = json.loads((home / "index.json").read_text(encoding="utf-8"))
    index["sessions"].pop("SESS-A", None)
    ghost = dict(next(iter(index["sessions"].values())))
    ghost["key"] = map_key("SESS-GHOST")
    index["sessions"]["SESS-GHOST"] = ghost
    (home / "index.json").write_text(json.dumps(index), encoding="utf-8")


def test_importing_the_same_bytes_onto_an_orphan_adopts_it(home, tmp_path):
    _orphan(home, tmp_path)
    map_file = home / "maps" / f"{map_key('SESS-A')}.json"
    before = map_file.read_bytes()

    assert cli.main(["import", str(tmp_path / "SESS-A.json")]) == 0
    assert map_file.read_bytes() == before, "an adoption must not rewrite the map"
    assert "SESS-A" in Store().index, "the point of adopting is that list now sees it"


def test_importing_different_bytes_onto_an_orphan_still_needs_force(home, tmp_path):
    _orphan(home, tmp_path)
    map_file = home / "maps" / f"{map_key('SESS-A')}.json"
    before = map_file.read_bytes()

    other = _write(tmp_path / "a2.json", _map("SESS-A", calls=99))
    assert cli.main(["import", str(other)]) == 1
    assert map_file.read_bytes() == before
    assert cli.main(["import", str(other), "--force"]) == 0
    assert map_file.read_bytes() != before


# ---------------------------------------------------------------- N-18

def test_force_help_mentions_the_orphan_case(capsys):
    with pytest.raises(SystemExit):
        cli.main(["import", "--help"])
    # argparse wraps the help to the terminal width, so compare on collapsed whitespace.
    help_text = " ".join(capsys.readouterr().out.lower().split())
    assert "--force" in help_text
    assert "no index row" in help_text or "orphan" in help_text
