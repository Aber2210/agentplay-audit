"""Regression tests for discovery, outcome classification and export edge cases."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
from pathlib import Path

from agentplay import builder as sm
from agentplay import cli, materialize
from agentplay.materialize import AgentKind, HomeSpec
from agentplay.store import Store


def test_classify_outcome_uses_seq_on_a_filtered_event_list():
    # A subagent's events are a filtered slice of the session, so their `seq`
    # values are global positions, not indexes into the slice.
    events = [
        {"kind": "verify", "seq": 10},
        {"kind": "edit", "seq": 11},
    ]
    assert sm.classify_outcome(events, "done") != "verified"


def test_classify_outcome_still_verifies_when_no_edit_follows():
    events = [
        {"kind": "edit", "seq": 10},
        {"kind": "verify", "seq": 11},
    ]
    assert sm.classify_outcome(events, "done") == "verified"


def test_opencode_session_with_out_of_range_time_does_not_abort_discovery(tmp_path, monkeypatch):
    home = tmp_path / "opencode"
    home.mkdir()
    con = sqlite3.connect(home / "opencode.db")
    con.execute("CREATE TABLE session (id TEXT, project_id TEXT, directory TEXT, time_updated INTEGER)")
    con.executemany(
        "INSERT INTO session VALUES (?, ?, ?, ?)",
        [("bad", "p", "/w", 10**18), ("good", "p", "/w", 1_700_000_000_000)],
    )
    con.commit()
    con.close()
    monkeypatch.setattr(materialize, "_opencode_synthesize", lambda _con, _sid: b"x\n")

    spec = HomeSpec(AgentKind.OPENCODE, home)
    sessions = list(materialize.find_opencode_candidates(spec, cache_root=tmp_path / "c"))

    assert sorted(s.rel_path.name for s in sessions) == ["bad.jsonl", "good.jsonl"]


def test_kiro_cache_survives_a_failed_rewrite(tmp_path, monkeypatch):
    home = tmp_path / "kiro"
    session_dir = home / "sessions" / "ws" / "s1"
    session_dir.mkdir(parents=True)
    (session_dir / "session.json").write_text(json.dumps({"id": "s1"}))
    messages = session_dir / "messages.jsonl"
    messages.write_text("{}\n")
    cache = tmp_path / "c"
    cached = cache / "ws" / "s1.jsonl"
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"OLD\n")
    os.utime(cached, (1_000_000, 1_000_000))  # older than messages.jsonl: forces a rewrite

    monkeypatch.setattr(materialize, "_kiro_synthesize", lambda *_a: b"NEW CONTENT\n")
    real_write = materialize._write_bytes_private

    def torn_write(path, data):
        # The write seam moved to a 0600 open (see `_write_bytes_private`), so
        # the torn write is injected there: half the bytes land, then the disk
        # reports full. The previous cache file must survive.
        if path.parent == cached.parent:
            real_write(path, data[:3])
            raise OSError("disk full")
        return real_write(path, data)

    monkeypatch.setattr(materialize, "_write_bytes_private", torn_write)
    list(materialize.find_kiro_candidates(HomeSpec(AgentKind.KIRO, home), cache_root=cache))

    assert cached.read_bytes() == b"OLD\n"
    assert [p.name for p in cached.parent.iterdir()] == ["s1.jsonl"]


def test_export_with_an_unnamed_repo(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AGENTPLAY_HOME", str(tmp_path / "home"))
    st = Store()
    doc = {
        "schema": sm.SCHEMA,
        "session": {"id": "sess-1", "pathMode": "relative"},
        "repos": [{"id": "r0", "name": None, "remote": None}, {"id": "r1", "name": "app", "remote": None}],
        "files": [],
    }
    st.put(doc, {"sessionId": "sess-1"})
    st.save_index()

    out = tmp_path / "out.json"
    assert cli.cmd_export(argparse.Namespace(session="sess-1", output=str(out))) == 0
    assert out.is_file()
    assert "repo names (app)" in capsys.readouterr().out


def test_opencode_cache_digest_avoids_rereading_unchanged_transcripts(tmp_path, monkeypatch):
    home = tmp_path / "opencode"
    home.mkdir()
    con = sqlite3.connect(home / "opencode.db")
    con.execute("CREATE TABLE session (id TEXT, project_id TEXT, directory TEXT, time_updated INTEGER)")
    con.execute("INSERT INTO session VALUES ('s1', 'p', '/w', 1700000000000)")
    con.commit()
    con.close()
    payload = b'{"m":1}\n'
    monkeypatch.setattr(materialize, "_opencode_synthesize", lambda _con, _sid: payload)
    spec = HomeSpec(AgentKind.OPENCODE, home)
    cache = tmp_path / "c"

    first = list(materialize.find_opencode_candidates(spec, cache_root=cache))
    assert [s.rel_path.name for s in first] == ["s1.jsonl"]
    cached = first[0].abs_path
    sidecar = cached.with_name(cached.name + ".digest")
    assert sidecar.is_file()

    real_read = Path.read_bytes

    def guarded(self):
        if self == cached:
            raise AssertionError("unchanged cache must be verified from its digest sidecar")
        return real_read(self)

    monkeypatch.setattr(Path, "read_bytes", guarded)
    second = list(materialize.find_opencode_candidates(spec, cache_root=cache))
    assert [s.rel_path.name for s in second] == ["s1.jsonl"]

    # A cache file rewritten behind our back (same size, new mtime) is repaired.
    monkeypatch.setattr(Path, "read_bytes", real_read)
    cached.write_bytes(b"Y" * len(payload))
    third = list(materialize.find_opencode_candidates(spec, cache_root=cache))
    assert [s.rel_path.name for s in third] == ["s1.jsonl"]
    assert cached.read_bytes() == payload
