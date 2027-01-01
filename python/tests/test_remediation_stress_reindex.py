"""Cross-platform multi-process stress and real filesystem reindex write-failure tests.

Runs in GitHub Actions on Linux, Windows and macOS via the normal pytest suite.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from agentplay import builder
from agentplay.store import Store

ROOT = Path(__file__).resolve().parents[2]
VENV_PY = ROOT / "python" / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
PYTHON_EXE = str(VENV_PY) if VENV_PY.is_file() else sys.executable
SRC = str(ROOT / "python" / "src")

_CHILD = r"""
import json
import sys
import time
import traceback
from pathlib import Path
from agentplay.store import Store

base = Path(sys.argv[1])
bdir = Path(sys.argv[2])
role = sys.argv[3]
doc = json.loads(sys.argv[4])
row = json.loads(sys.argv[5])

def wait_for_file(path: Path, timeout: float = 60.0) -> None:
    deadline = time.monotonic() + timeout
    while not path.is_file():
        if time.monotonic() > deadline:
            raise TimeoutError(f"timed out waiting for barrier file {path.name}")
        time.sleep(0.01)

try:
    st = Store(base)
    st.index
    st.put(doc, row)
    (bdir / f"ready_{role}").write_text("1", encoding="utf-8")
    wait_for_file(bdir / "go")
    st.save_index()
except BaseException:
    err = traceback.format_exc()
    try:
        (bdir / f"error_{role}.txt").write_text(err, encoding="utf-8")
    except OSError:
        pass
    print(err, file=sys.stderr, flush=True)
    sys.exit(1)
"""


def test_sixteen_process_store_writes_keep_all_rows(tmp_path: Path) -> None:
    base = tmp_path / "store"
    bdir = tmp_path / "barrier"
    bdir.mkdir(parents=True)
    template = builder.build_map_from_spans(
        [], session_id="template", agent_tool="codex", started_at_hint=1_700_000_000.0
    )
    n = 16
    specs = []
    for i in range(n):
        sid = f"local:codex:stress-p{i:02d}"
        doc = copy.deepcopy(template)
        doc["session"]["id"] = sid
        doc["marker"] = f"m{i}"
        row = {"sessionId": sid, "contentHash": f"h{i}", "sessionTitle": f"title-{i}"}
        specs.append((f"p{i}", sid, doc, row))

    env = dict(os.environ)
    env["PYTHONPATH"] = SRC + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["AGENTPLAY_NO_NETWORK"] = "1"

    procs: list[tuple[str, subprocess.Popen[str]]] = []
    for role, _sid, doc, row in specs:
        p = subprocess.Popen(
            [PYTHON_EXE, "-c", _CHILD, str(base), str(bdir), role, json.dumps(doc), json.dumps(row)],
            env=env,
            cwd=str(ROOT / "python"),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        procs.append((role, p))

    try:
        deadline = time.monotonic() + 60
        while True:
            ready = [r for r, _p in procs if (bdir / f"ready_{r}").is_file()]
            early = [(r, p.returncode) for r, p in procs if p.poll() not in (None, 0)]
            if len(ready) == len(procs) or early or time.monotonic() > deadline:
                break
            time.sleep(0.01)

        all_ready = len(ready) == len(procs)
        if all_ready:
            (bdir / "go").write_text("go", encoding="utf-8")
        else:
            (bdir / "go").write_text("abort", encoding="utf-8")

        errs: list[str] = []
        codes: list[int] = []
        for role, p in procs:
            out, err = p.communicate(timeout=90)
            codes.append(p.returncode if p.returncode is not None else -1)
            if p.returncode != 0 or out:
                errs.append(f"[{role}] rc={p.returncode}\n{out}\n{err}")
        assert all_ready, f"children did not all reach barrier: {errs}"
        assert codes == [0] * n, f"child failures: {errs}"
    finally:
        for _role, p in procs:
            if p.poll() is None:
                p.kill()
                try:
                    p.communicate(timeout=10)
                except subprocess.TimeoutExpired:
                    pass

    final = Store(base)
    assert len(final.index) == n
    for _role, sid, doc, row in specs:
        assert final.index[sid]["contentHash"] == row["contentHash"]
        assert final.index[sid]["sessionTitle"] == row["sessionTitle"]
        got = final.get(sid)
        assert got is not None and got.get("marker") == doc["marker"] and got["session"]["id"] == sid
    json.loads((base / "index.json").read_text(encoding="utf-8"))
    assert not list(base.rglob("*.corrupt-*"))


def test_reindex_write_failure_is_nonzero_and_recovers(tmp_path: Path) -> None:
    base = tmp_path / "reindex_store"
    base.mkdir(parents=True)
    template = builder.build_map_from_spans(
        [], session_id="local:codex:reindex-ok-1", agent_tool="codex", started_at_hint=1_700_000_000.0
    )
    sid = template["session"]["id"]
    st = Store(base)
    st.put(template, {"sessionId": sid, "contentHash": "reindex-h1", "sessionTitle": "reindex check"})
    st.save_index()
    index_path = base / "index.json"
    assert index_path.is_file()

    # Put a non-empty directory where index.json belongs so atomic replace raises
    # OSError (PermissionError/WinError 5 on Windows, IsADirectoryError/ENOTEMPTY on POSIX).
    bak = base / "index.json.saved"
    index_path.rename(bak)
    index_path.mkdir()
    (index_path / "blocker.txt").write_text("block", encoding="utf-8")

    env = dict(os.environ)
    env["AGENTPLAY_HOME"] = str(base)
    env["PYTHONPATH"] = SRC
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["AGENTPLAY_NO_NETWORK"] = "1"

    try:
        p = subprocess.run(
            [PYTHON_EXE, "-m", "agentplay", "reindex", "--force"],
            cwd=str(ROOT / "python"),
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
    finally:
        if index_path.is_dir():
            shutil.rmtree(index_path, ignore_errors=True)
        if not index_path.exists() and bak.exists():
            bak.rename(index_path)

    assert p.returncode == 1, f"expected rc=1, got {p.returncode}; stderr={p.stderr!r}"
    assert "could not write rebuilt index" in p.stderr, p.stderr
    assert "Reindexed " not in p.stdout, p.stdout

    # Positive control: removing the write blocker makes the identical command succeed.
    p2 = subprocess.run(
        [PYTHON_EXE, "-m", "agentplay", "reindex", "--force"],
        cwd=str(ROOT / "python"),
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert p2.returncode == 0 and "Reindexed " in p2.stdout, (p2.stdout, p2.stderr)
