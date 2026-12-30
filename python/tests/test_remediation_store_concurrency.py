"""Regression tests for three-way index merge, Windows sharing retries and key identity."""

from __future__ import annotations

import http.client
import json
import multiprocessing as mp
import os
import threading
from pathlib import Path

import pytest

from agentplay.server import serve
from agentplay.store import INDEX_VERSION, Store, map_key


def _doc(sid: str) -> dict:
    return {
        "schema": "agentplay/v1",
        "session": {"id": sid, "startedAt": "2026-01-01T00:00:00Z", "agentTool": "claude-code"},
        "totals": {
            "calls": 1, "requests": 1, "subagents": 0, "errors": 0,
            "filesTouched": 0, "costUsd": 0.01, "tokens": 5, "userTurns": 1,
        },
        "repos": [],
        "files": [],
        "events": [],
    }


def _writer_process(base: str, wid: int, rounds: int, q) -> None:
    try:
        os.environ["AGENTPLAY_HOME"] = base
        os.environ["AGENTPLAY_NO_NETWORK"] = "1"
        st = Store(Path(base))
        for r in range(rounds):
            sid = f"local:claude-code:w{wid}-r{r}"
            st.put(_doc(sid), {"sessionId": sid, "sessionTitle": f"title-{wid}-{r}"})
            st.save_index()
        q.put((wid, None))
    except Exception as exc:  # pragma: no cover - child process failure reporting
        q.put((wid, f"{type(exc).__name__}: {exc}"))


def test_concurrent_update_and_add_keep_both_writers_changes(tmp_path: Path) -> None:
    st0 = Store(tmp_path)
    st0.put(_doc("A"), {"sessionId": "A", "sessionTitle": "old"})
    st0.save_index()

    s1 = Store(tmp_path)
    s2 = Store(tmp_path)
    _ = s1.index
    _ = s2.index
    # s1 updates an existing row; s2 adds a new row from its stale snapshot.
    s1.put(_doc("A"), {"sessionId": "A", "sessionTitle": "new-from-s1", "contentHash": "h2"})
    s1.save_index()
    s2.put(_doc("B"), {"sessionId": "B", "sessionTitle": "rowB"})
    s2.save_index()

    disk = json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))["sessions"]
    assert set(disk) == {"A", "B"}
    assert disk["A"]["sessionTitle"] == "new-from-s1"
    assert s2.index["A"]["sessionTitle"] == "new-from-s1"


def test_reconcile_preserves_concurrent_commit_and_fields(tmp_path: Path, monkeypatch) -> None:
    s0 = Store(tmp_path)
    s0.put(_doc("seed"), {"sessionId": "seed"})
    s0.save_index()

    # Pre-place an orphan map file so maps/ count exceeds index rows.
    import agentplay.store as smod

    smod._atomic_write(tmp_path / "maps" / f"{map_key('orphan')} .json".replace(" ", ""), smod._canonical(_doc("orphan")))
    st = Store(tmp_path)
    orig_scan = st._scan_maps

    def interleaved_scan(paths=None):
        res = orig_scan(paths)
        # While A finishes its scan, B commits rowB from another Store instance.
        other = Store(tmp_path)
        other.put(
            _doc("rowB"),
            {
                "sessionId": "rowB",
                "sessionTitle": "B title",
                "taskTitles": ["task B"],
                "sourcePath": "D:/t/b.jsonl",
                "sourceMtime": 123.5,
            },
        )
        other.save_index()
        return res

    monkeypatch.setattr(st, "_scan_maps", interleaved_scan)
    index = st.index
    assert "rowB" in index and "orphan" in index
    assert index["rowB"]["sessionTitle"] == "B title"
    disk = json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))["sessions"]
    assert disk["rowB"]["taskTitles"] == ["task B"]
    assert disk["rowB"]["sourcePath"] == "D:/t/b.jsonl"


def test_lock_open_and_replace_retry_transient_permission_error(tmp_path: Path, monkeypatch) -> None:
    st = Store(tmp_path)
    st.put(_doc("s1"), {"sessionId": "s1"})
    real_open = open
    calls = {"lock": 0, "replace": 0}

    def flaky_open(file, mode="r", *args, **kwargs):
        if str(file).endswith("index.lock"):
            calls["lock"] += 1
            if calls["lock"] == 1:
                raise PermissionError(13, "Permission denied")
        return real_open(file, mode, *args, **kwargs)

    import agentplay.store as smod

    real_replace = smod.os.replace

    def flaky_replace(a, b, *args, **kwargs):
        calls["replace"] += 1
        if calls["replace"] == 1:
            raise PermissionError(5, "Access denied")
        return real_replace(a, b, *args, **kwargs)

    monkeypatch.setattr("builtins.open", flaky_open)
    monkeypatch.setattr(smod.os, "replace", flaky_replace)
    st.save_index()
    assert calls["lock"] >= 2 and calls["replace"] >= 2
    assert "s1" in json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))["sessions"]


def test_transient_permission_error_is_not_renamed_as_corrupt(tmp_path: Path, monkeypatch) -> None:
    st = Store(tmp_path)
    st.put(_doc("keep"), {"sessionId": "keep"})
    st.save_index()
    orig_bytes = (tmp_path / "index.json").read_bytes()

    import agentplay.store as smod

    def deny_read(_path):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(smod, "_read_text", deny_read)
    with pytest.raises(PermissionError):
        _ = Store(tmp_path).index
    assert (tmp_path / "index.json").read_bytes() == orig_bytes
    assert not list(tmp_path.glob("index.json.corrupt-*"))


def test_reindex_propagates_write_failure(tmp_path: Path, monkeypatch) -> None:
    st = Store(tmp_path)
    st.put(_doc("S1"), {"sessionId": "S1"})
    st.save_index()
    import agentplay.store as smod

    real_atomic = smod._atomic_write

    def fail_index(path, data):
        if Path(path).name == "index.json":
            raise OSError(5, "Input/output error")
        return real_atomic(path, data)

    monkeypatch.setattr(smod, "_atomic_write", fail_index)
    with pytest.raises(OSError):
        Store(tmp_path).reindex()


def test_mismatched_index_key_is_reconciled_to_real_session(tmp_path: Path) -> None:
    st = Store(tmp_path)
    st.put(_doc("s1"), {"sessionId": "s1"})
    st.put(_doc("s2"), {"sessionId": "s2", "sessionTitle": "real s2"})
    st.save_index()
    (tmp_path / "index.json").write_text(
        json.dumps(
            {
                "version": INDEX_VERSION,
                "sessions": {
                    "s1": {"sessionId": "s1", "key": map_key("s1")},
                    "s_evil": {"sessionId": "s2", "key": map_key("s2")},
                },
            }
        ),
        encoding="utf-8",
    )
    st2 = Store(tmp_path)
    got = st2.get("s_evil")
    assert got is None
    assert (st2.get("s2") or {}).get("session", {}).get("id") == "s2"


@pytest.mark.skipif(os.name != "nt", reason="16-process cross-process stress runs on every OS but focuses Windows CI/local")
def test_multiprocess_natural_stress_no_lost_rows(tmp_path: Path) -> None:
    ctx = mp.get_context("spawn")
    q = ctx.Queue()
    base = str(tmp_path / "stress")
    Path(base).mkdir()
    procs = [ctx.Process(target=_writer_process, args=(base, i, 4, q)) for i in range(10)]
    for p in procs:
        p.start()
    msgs = [q.get(timeout=60) for _ in procs]
    for p in procs:
        p.join(timeout=20)
    errs = [m for m in msgs if m[1] is not None]
    assert not errs, errs
    assert all(p.exitcode == 0 for p in procs)
    sessions = json.loads((Path(base) / "index.json").read_text(encoding="utf-8"))["sessions"]
    assert len(sessions) == 40
    assert not list(Path(base).glob("index.json.corrupt-*"))


def test_mismatched_row_dropped_even_when_scan_skips_minimal_maps(tmp_path: Path) -> None:
    """Rows whose explicit sessionId contradicts their key are dropped and unpersisted.

    Minimal map files without `totals` are skipped by `_scan_maps`, so reconciliation
    cannot rely on re-scanning the map to overwrite or dedupe the bogus row.
    """
    st = Store(tmp_path)
    maps = st.maps_dir
    maps.mkdir(parents=True, exist_ok=True)
    doc1 = {"session": {"id": "s1"}, "tag": "one"}
    doc2 = {"session": {"id": "s2"}, "tag": "two"}
    (maps / f"{map_key('s1')}.json").write_text(json.dumps(doc1), encoding="utf-8")
    (maps / f"{map_key('s2')}.json").write_text(json.dumps(doc2), encoding="utf-8")
    (tmp_path / "index.json").write_text(
        json.dumps(
            {
                "version": INDEX_VERSION,
                "sessions": {
                    "s1": {"sessionId": "s1", "key": map_key("s1")},
                    "s_evil": {"sessionId": "s2", "key": map_key("s2")},
                },
            }
        ),
        encoding="utf-8",
    )
    fresh = Store(tmp_path)
    assert fresh.get("s_evil") is None
    assert "s_evil" not in fresh.index
    assert fresh.get("s1") == doc1
    on_disk = json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))["sessions"]
    assert "s_evil" not in on_disk
    assert "s1" in on_disk


def test_get_refuses_mismatched_rows_and_foreign_docs_in_memory(tmp_path: Path) -> None:
    st = Store(tmp_path)
    st.put(_doc("s1"), {"sessionId": "s1"})
    st.put(_doc("s2"), {"sessionId": "s2"})
    st.save_index()
    _ = st.index
    st.index["s_evil"] = {"sessionId": "s2", "key": map_key("s2")}
    st.index["s_evil_no_sid"] = {"key": map_key("s2")}
    st.index["s1_liar_row"] = {"sessionId": "s1", "key": map_key("s2")}
    st.index["not_a_dict"] = "broken"
    assert st.get("s_evil") is None
    assert st.get("s_evil_no_sid") is None
    assert st.get("s1_liar_row") is None
    assert st.get("not_a_dict") is None
    assert st.get("s2") == _doc("s2")

    # A custom file stem still resolves when both row sessionId and doc id match.
    custom_key = "custom-stem-0123456789"
    custom_doc = _doc("custom-session")
    (st.maps_dir / f"{custom_key}.json").write_text(json.dumps(custom_doc), encoding="utf-8")
    st.index["custom-session"] = {"sessionId": "custom-session", "key": custom_key}
    assert st.get("custom-session") == custom_doc


def _http_get(server, path: str) -> tuple[int, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


def test_http_map_doc_never_serves_mismatched_index_row(tmp_path: Path) -> None:
    st = Store(tmp_path)
    st.put(_doc("s1"), {"sessionId": "s1", "contentHash": "h1"})
    st.put(_doc("s2"), {"sessionId": "s2", "contentHash": "h2"})
    st.save_index()
    st.index["s_evil_mem"] = {"sessionId": "s2", "key": map_key("s2"), "contentHash": "h2"}
    server = serve(port=0, store=st)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, body = _http_get(server, "/api/map-doc?id=s_evil_mem")
        assert status != 200 and b'"s2"' not in body

        (tmp_path / "index.json").write_text(
            json.dumps(
                {
                    "version": INDEX_VERSION,
                    "sessions": {
                        "s1": {"sessionId": "s1", "key": map_key("s1"), "contentHash": "h1"},
                        "s_evil": {"sessionId": "s2", "key": map_key("s2"), "contentHash": "h2"},
                    },
                }
            ),
            encoding="utf-8",
        )
        fresh_store = Store(tmp_path)
        server2 = serve(port=0, store=fresh_store)
        thread2 = threading.Thread(target=server2.serve_forever, daemon=True)
        thread2.start()
        try:
            status2, body2 = _http_get(server2, "/api/map-doc?id=s_evil")
            assert status2 != 200 and b'"s2"' not in body2
            ok_status, ok_body = _http_get(server2, "/api/map-doc?id=s1")
            assert ok_status == 200 and json.loads(ok_body)["session"]["id"] == "s1"
        finally:
            server2.shutdown()
            server2.server_close()
            thread2.join(timeout=5)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
