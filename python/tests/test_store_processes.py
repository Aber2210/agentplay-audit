"""Cross-process Store index writers must not erase each other's rows.

Synchronization uses parent-controlled file-marker barriers (all children
preload `st.index` and stage `put` BEFORE writing `ready_<role>`; the parent only
releases the shared `go` file once every child's `ready` marker exists), never a
fixed `time.sleep(0.05)`. Child tracebacks are captured both to a file in the
barrier directory and to stderr, and surfaced in parent assertion messages.
"""

from __future__ import annotations

import builtins
import copy
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import agentplay
from agentplay import builder
from agentplay.store import Store, _exclusive_index_lock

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


def wait_for_file(path: Path, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while not path.is_file():
        if time.monotonic() > deadline:
            raise TimeoutError(f"timed out waiting for barrier file {path.name}")
        time.sleep(0.01)


try:
    st = Store(base)
    st.index  # load base snapshot before staging or racing
    st.put(doc, row)  # stages map file + in-memory row BEFORE the barrier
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


def _child_env() -> dict[str, str]:
    src = str(Path(agentplay.__file__).resolve().parents[1])
    env = dict(os.environ)
    env["PYTHONPATH"] = src + os.pathsep + env.get("PYTHONPATH", "")
    return env


def _barrier_release_children(base: Path, bdir: Path, specs: list[tuple[str, dict, dict]]) -> None:
    bdir.mkdir(parents=True, exist_ok=True)
    procs: list[tuple[str, subprocess.Popen]] = []
    outputs: list[str] = []
    try:
        for role, doc, row in specs:
            p = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    _CHILD,
                    str(base),
                    str(bdir),
                    role,
                    json.dumps(doc),
                    json.dumps(row),
                ],
                env=_child_env(),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            )
            procs.append((role, p))

        # Wait for ALL ready markers (or fail fast if a child died before staging).
        deadline = time.monotonic() + 30
        while True:
            ready = [r for r, _, _ in specs if (bdir / f"ready_{r}").is_file()]
            early_exit = [r for r, p in procs if p.poll() not in (None, 0)]
            if len(ready) == len(specs):
                break
            if early_exit or time.monotonic() > deadline:
                break
            time.sleep(0.01)

        for role, _p in procs:
            err_file = bdir / f"error_{role}.txt"
            if err_file.is_file():
                outputs.append(f"[child {role} traceback file]\n{err_file.read_text(encoding='utf-8')}")
        all_ready = all((bdir / f"ready_{r}").is_file() for r, _, _ in specs)
        if all_ready:
            (bdir / "go").write_text("go", encoding="utf-8")

        codes: list[int | None] = []
        for role, p in procs:
            try:
                out, err = p.communicate(timeout=60)
            except subprocess.TimeoutExpired:
                p.kill()
                out, err = p.communicate(timeout=10)
                err = (err or "") + f"\n[child {role} killed after communicate timeout]"
            codes.append(p.returncode)
            if out:
                outputs.append(f"[child {role} stdout]\n{out}")
            if err:
                outputs.append(f"[child {role} stderr]\n{err}")
        assert all_ready, "children did not all reach ready barrier:\n" + "\n".join(outputs)
        assert codes == [0] * len(specs), f"child exit codes {codes}:\n" + "\n".join(outputs)
    finally:
        for _, p in procs:
            if p.poll() is None:
                p.kill()
                p.communicate(timeout=10)


_TEMPLATE_MAP = builder.build_map_from_spans(
    [], session_id="template", agent_tool="codex", started_at_hint=1_700_000_000.0
)


def _doc(sid: str, marker: str) -> dict:
    doc = copy.deepcopy(_TEMPLATE_MAP)
    doc["session"]["id"] = sid
    doc["marker"] = marker
    return doc


def test_concurrent_processes_saving_keep_every_row(tmp_path) -> None:
    base = tmp_path / "store"
    bdir = tmp_path / "barrier"
    specs = [
        (f"p{i}", _doc(f"p{i}", f"m{i}"), {"sessionId": f"p{i}", "contentHash": f"h{i}"})
        for i in range(4)
    ]
    _barrier_release_children(base, bdir, specs)

    final = Store(base)
    assert {f"p{i}" for i in range(4)} <= set(final.index)
    for i in range(4):
        assert final.index[f"p{i}"]["contentHash"] == f"h{i}"
        assert final.get(f"p{i}") == _doc(f"p{i}", f"m{i}")


def test_concurrent_process_update_and_insert_preserve_both(tmp_path) -> None:
    """T2B-01: one process updates an existing row while another inserts a new one.

    Both preload the OLD base snapshot and stage their writes before releasing
    together; three-way merge must keep BOTH the updated row (and its map file)
    and the newly inserted row.
    """
    base = tmp_path / "store"
    seed = Store(base)
    seed.put(_doc("s_shared", "old"), {"sessionId": "s_shared", "contentHash": "h_old", "sessionTitle": "old"})
    seed.save_index()

    _barrier_release_children(
        base,
        tmp_path / "barrier-ab",
        [
            (
                "upd",
                _doc("s_shared", "new-A"),
                {"sessionId": "s_shared", "contentHash": "h_new_A", "sessionTitle": "from A"},
            ),
            (
                "ins",
                _doc("s_new", "insert-B"),
                {"sessionId": "s_new", "contentHash": "h_new_B", "sessionTitle": "from B"},
            ),
        ],
    )

    final = Store(base)
    assert final.index["s_shared"]["contentHash"] == "h_new_A"
    assert final.index["s_shared"]["sessionTitle"] == "from A"
    assert final.get("s_shared") == _doc("s_shared", "new-A")
    assert final.index["s_new"]["contentHash"] == "h_new_B"
    assert final.get("s_new") == _doc("s_new", "insert-B")


def test_concurrent_threads_same_sid_update_and_insert_preserve_both(tmp_path) -> None:
    base = tmp_path / "store"
    seed = Store(base)
    seed.put(_doc("s_shared", "old"), {"sessionId": "s_shared", "contentHash": "h_old"})
    seed.save_index()

    a, b = Store(base), Store(base)
    a.put(_doc("s_shared", "thread-A"), {"sessionId": "s_shared", "contentHash": "h_A"})
    b.put(_doc("s_thread_new", "thread-B"), {"sessionId": "s_thread_new", "contentHash": "h_B"})
    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def save(st: Store) -> None:
        try:
            barrier.wait(timeout=10)
            st.save_index()
        except BaseException as exc:
            errors.append(exc)

    t1 = threading.Thread(target=save, args=(a,))
    t2 = threading.Thread(target=save, args=(b,))
    t1.start()
    t2.start()
    t1.join(timeout=20)
    t2.join(timeout=20)
    assert not errors, [repr(e) for e in errors]
    assert not t1.is_alive() and not t2.is_alive()
    final = Store(base)
    assert final.index["s_shared"]["contentHash"] == "h_A"
    assert final.get("s_shared") == _doc("s_shared", "thread-A")
    assert final.index["s_thread_new"]["contentHash"] == "h_B"
    assert final.get("s_thread_new") == _doc("s_thread_new", "thread-B")


def test_concurrent_write_during_orphan_reconcile_window(tmp_path, monkeypatch) -> None:
    """T2B-02: a writer committing during an index repair/orphan-reconcile scan survives.

    Pauses the reading Store deterministically inside `_scan_maps` (orphan scan
    step of lazy index load) using `threading.Event` handshakes (no sleeps), lets a
    concurrent Store `put` + `save_index` commit a new row, then resumes the repair
    and its merge-save. All three of seed, concurrent row and reconciled orphan must survive.
    """
    base = tmp_path / "store"
    seed = Store(base)
    seed.put(_doc("s_base", "base"), {"sessionId": "s_base", "contentHash": "hb"})
    seed.save_index()

    # Orphan map file on disk with NO index.json row (crash between put and save).
    orphan = Store(base)
    orphan.put(_doc("s_orphan", "orphan"), {"sessionId": "s_orphan", "contentHash": "h_orphan"})

    reader = Store(base)
    assert reader._index is None
    real_scan_maps = reader._scan_maps
    scan_entered = threading.Event()
    writer_saved = threading.Event()
    errors: list[BaseException] = []
    hooked = False

    def wrapped_scan_maps(paths=None):
        nonlocal hooked
        if not hooked and paths:
            hooked = True
            scan_entered.set()
            assert writer_saved.wait(timeout=15), "writer never completed concurrent save during reconcile window"
        return real_scan_maps(paths)

    monkeypatch.setattr(reader, "_scan_maps", wrapped_scan_maps)

    def run_reader() -> None:
        try:
            _ = reader.index
        except BaseException as exc:
            errors.append(exc)

    t = threading.Thread(target=run_reader)
    t.start()
    assert scan_entered.wait(timeout=15), "reader never entered orphan reconcile scan window"

    writer = Store(base)
    writer.put(_doc("s_concurrent", "during-repair"), {"sessionId": "s_concurrent", "contentHash": "h_conc"})
    writer.save_index()
    writer_saved.set()
    t.join(timeout=30)

    assert not t.is_alive()
    assert not errors, [repr(e) for e in errors]
    final = Store(base)
    for sid in ("s_base", "s_concurrent", "s_orphan"):
        assert sid in final.index, f"{sid} missing from reconciled index: {list(final.index)}"
    assert final.get("s_concurrent") == _doc("s_concurrent", "during-repair")
    assert final.get("s_orphan") == _doc("s_orphan", "orphan")


def test_lock_open_transient_permission_error_is_retried(tmp_path, monkeypatch) -> None:
    """T2B-03: transient PermissionError on index.lock open retries and succeeds."""
    base = tmp_path / "store"
    real_open = builtins.open
    attempts = {"lock_open": 0}

    def flaky_open(file, *args, **kwargs):
        if isinstance(file, (str, os.PathLike)) and Path(file).name == "index.lock":
            attempts["lock_open"] += 1
            if attempts["lock_open"] <= 2:
                raise PermissionError(13, "simulated Windows sharing collision")
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", flaky_open)
    st = Store(base)
    st.put(_doc("s_retry", "ok"), {"sessionId": "s_retry"})
    st.save_index()
    assert attempts["lock_open"] >= 3, f"lock open did not retry: {attempts}"
    monkeypatch.undo()
    assert "s_retry" in Store(base).index


def test_lock_open_persistent_permission_error_times_out_bounded(tmp_path, monkeypatch) -> None:
    real_open = builtins.open

    def always_denied(file, *args, **kwargs):
        if isinstance(file, (str, os.PathLike)) and Path(file).name == "index.lock":
            raise PermissionError(13, "persistent lock denial")
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", always_denied)
    started = time.monotonic()
    with pytest.raises(PermissionError):
        with _exclusive_index_lock(tmp_path / "locked", timeout=0.2):
            pass  # pragma: no cover - never entered
    elapsed = time.monotonic() - started
    assert elapsed < 3.0, f"lock timeout took too long: {elapsed:.2f}s"
