"""Cross-process Store index writers must not erase each other's rows."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import agentplay
from agentplay.store import Store

_CHILD = """
import sys, time
from pathlib import Path
from agentplay.store import Store

st = Store(Path(sys.argv[1]))
st.index  # load before racing
time.sleep(0.05)
sid = "p" + sys.argv[2]
st.put({"session": {"id": sid}}, {"sessionId": sid})
st.save_index()
"""


def _child_env() -> dict[str, str]:
    src = str(Path(agentplay.__file__).resolve().parents[1])
    env = dict(os.environ)
    env["PYTHONPATH"] = src + os.pathsep + env.get("PYTHONPATH", "")
    return env


def test_concurrent_processes_saving_keep_every_row(tmp_path) -> None:
    base = tmp_path / "store"
    env = _child_env()
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", _CHILD, str(base), str(i)], env=env
        )
        for i in range(4)
    ]
    codes = [p.wait(timeout=60) for p in procs]
    assert codes == [0, 0, 0, 0]
    assert {f"p{i}" for i in range(4)} <= set(Store(base).index)
