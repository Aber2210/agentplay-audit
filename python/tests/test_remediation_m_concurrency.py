"""Cross-process materialize lock and OpenCode single-flight tests."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

from agentplay.materialize import AgentKind, HomeSpec
from agentplay.materialize._common import materialize_lock

_WORKER = r'''
import os
import sys
import time
from pathlib import Path

import agentplay.materialize._opencode as oc
from agentplay.materialize import AgentKind, HomeSpec

home, cache_dir, counter_log, barrier = sys.argv[1:5]
orig = oc._opencode_synthesize


def wrapped(con, sid):
    with open(counter_log, "a", encoding="utf-8") as fh:
        fh.write(sid + "\n")
        fh.flush()
    time.sleep(0.05)
    return orig(con, sid)


oc._opencode_synthesize = wrapped
deadline = time.time() + 20
while not os.path.exists(barrier):
    if time.time() > deadline:
        sys.exit(3)
    time.sleep(0.02)

spec = HomeSpec(kind=AgentKind.OPENCODE, path=Path(home))
out = list(oc.find_opencode_candidates(spec, cache_root=Path(cache_dir)))
print(len(out))
'''


def test_materialize_lock_creates_lock_in_given_cache_dir(tmp_path: Path) -> None:
    lock_file = tmp_path / "cache" / ".materialize.lock"
    with materialize_lock(lock_file, timeout=5.0):
        assert lock_file.is_file()
    with materialize_lock(lock_file, timeout=5.0):
        assert lock_file.is_file()


def test_opencode_multiprocess_single_flight_and_complete_artifacts(tmp_path: Path) -> None:
    home = tmp_path / "oc-home"
    home.mkdir(parents=True)
    db = home / "opencode.db"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE session (id TEXT, project_id TEXT, directory TEXT, time_updated INTEGER)")
    con.execute("CREATE TABLE message (id TEXT, session_id TEXT, time_created INTEGER, data TEXT)")
    con.execute("CREATE TABLE part (message_id TEXT, time_created INTEGER, id TEXT, data TEXT)")
    sids = ("s1", "s2", "s3")
    for i, sid in enumerate(sids):
        con.execute("INSERT INTO session VALUES (?, ?, ?, ?)", (sid, "p", "/w", 1_700_000_000_000 + i * 1000))
        con.execute(
            "INSERT INTO message VALUES (?, ?, ?, ?)",
            (f"m{i}", sid, i, json.dumps({"role": "user", "content": f"prompt {sid}"})),
        )
    con.commit()
    con.close()

    worker = tmp_path / "worker.py"
    worker.write_text(_WORKER, encoding="utf-8")
    cache_dir = tmp_path / "cache"
    counter_log = tmp_path / "synth.log"
    barrier = tmp_path / "start.flag"
    ag_home = tmp_path / "aghome"
    fake_home = tmp_path / "fakehome"
    fake_home.mkdir()

    env = dict(os.environ)
    src_root = str(Path(__file__).resolve().parents[1] / "src")
    env.update({
        "PYTHONPATH": src_root,
        "PYTHONDONTWRITEBYTECODE": "1",
        "AGENTPLAY_HOME": str(ag_home),
        "HOME": str(fake_home),
        "USERPROFILE": str(fake_home),
        "TEMP": str(tmp_path / "tmp"),
        "TMP": str(tmp_path / "tmp"),
        "AGENTPLAY_NO_NETWORK": "1",
    })
    Path(env["TEMP"]).mkdir(exist_ok=True)

    procs: list[subprocess.Popen[str]] = []
    try:
        for _ in range(4):
            p = subprocess.Popen(
                [sys.executable, "-u", str(worker), str(home), str(cache_dir), str(counter_log), str(barrier)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                text=True,
            )
            procs.append(p)
        time.sleep(0.3)  # let all children reach the barrier and prepare to contend
        barrier.write_text("go", encoding="utf-8")
        for p in procs:
            stdout, stderr = p.communicate(timeout=90)
            assert p.returncode == 0, f"worker failed rc={p.returncode}: {stderr}\n{stdout}"
            assert stdout.strip().splitlines()[-1].strip() == "3"
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
                p.communicate(timeout=10)

    lines = counter_log.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3, f"expected single-flight decode of 3 sessions, got {lines}"
    assert set(lines) == set(sids)
    spec = HomeSpec(kind=AgentKind.OPENCODE, path=home)
    root = cache_dir / spec.label
    stamp = json.loads((root / ".agentplay-stamp.json").read_text(encoding="utf-8"))
    assert set(stamp["files"]) == {f"p/{sid}.jsonl" for sid in sids}
    for sid in sids:
        cached = root / "p" / f"{sid}.jsonl"
        assert cached.is_file() and f"prompt {sid}" in cached.read_text(encoding="utf-8")
