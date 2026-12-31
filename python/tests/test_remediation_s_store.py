"""Store cache admin, taskTitles budget, stale put guard, and finite/deepcopy regressions."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from agentplay import server as server_mod
from agentplay import store as store_mod
from agentplay.store import Store, _canonical, cache_status, clear_cache, map_key


def _make_link(target: Path, link: Path) -> str:
    """Create a directory symlink, falling back to a Windows junction; return kind."""
    try:
        os.symlink(target, link, target_is_directory=True)
        return "symlink"
    except (OSError, NotImplementedError):
        if not hasattr(os, "junction"):
            pytest.skip("symlink privilege unavailable on this runner")
        os.junction(str(target), str(link))  # type: ignore[attr-defined]
        return "junction"


def _populated_cache(base: Path) -> None:
    (base / "cache" / "a" / "sub").mkdir(parents=True)
    (base / "cache" / "b").mkdir(parents=True)
    (base / "cache" / "a" / "x.jsonl").write_bytes(b"12345")
    (base / "cache" / "a" / "sub" / "y.jsonl").write_bytes(b"abc")
    (base / "cache" / "b" / "y.jsonl").write_bytes(b"1234567")
    (base / "maps").mkdir(exist_ok=True)
    (base / "maps" / "m.json").write_text("{}", encoding="utf-8")
    (base / "index.json").write_text('{"version":1,"sessions":{}}', encoding="utf-8")
    (base / "account.json").write_text('{"status":"skipped"}', encoding="utf-8")


def test_cache_status_and_clear_scoping(tmp_path: Path) -> None:
    base = tmp_path / "store"
    _populated_cache(base)

    st = cache_status(base)
    assert st["cacheRoot"] == str(base / "cache")
    assert st["agents"] == {"a": {"files": 2, "bytes": 8}, "b": {"files": 1, "bytes": 7}}
    assert cache_status(base, agent="b") == {
        "cacheRoot": str(base / "cache"),
        "agents": {"b": {"files": 1, "bytes": 7}},
    }
    assert cache_status(base, agent="missing") == {
        "cacheRoot": str(base / "cache"),
        "agents": {"missing": {"files": 0, "bytes": 0}},
    }

    one = clear_cache(base, agent="a")
    assert one == {"cacheRoot": str(base / "cache"), "cleared": ["a"], "bytesFreed": 8}
    assert not (base / "cache" / "a").exists()
    assert (base / "cache" / "b" / "y.jsonl").is_file()

    all_res = clear_cache(base)
    assert all_res == {"cacheRoot": str(base / "cache"), "cleared": ["b"], "bytesFreed": 7}
    assert (base / "cache").is_dir() and list((base / "cache").iterdir()) == []
    assert (base / "maps" / "m.json").is_file()
    assert (base / "index.json").is_file()
    assert (base / "account.json").is_file()
    # Idempotent on an empty cache root.
    assert clear_cache(base) == {"cacheRoot": str(base / "cache"), "cleared": [], "bytesFreed": 0}


def test_cache_agent_validation_rejects_traversal_and_case(tmp_path: Path) -> None:
    base = tmp_path / "store"
    _populated_cache(base)
    for bad in ("../maps", "..", "a/b", "a\\b", "A", "", ".hidden", "-x", "a" * 65, "a b"):
        with pytest.raises(ValueError):
            cache_status(base, agent=bad)
        with pytest.raises(ValueError):
            clear_cache(base, agent=bad)
    assert (base / "cache" / "a" / "x.jsonl").is_file()
    assert (base / "maps" / "m.json").is_file()


def test_cache_default_base_follows_agentplay_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base = tmp_path / "env-store"
    _populated_cache(base)
    monkeypatch.setenv("AGENTPLAY_HOME", str(base))
    assert cache_status()["cacheRoot"] == str(base / "cache")
    clear_cache(agent="a")
    assert not (base / "cache" / "a").exists()


def test_cache_never_follows_symlink_or_junction(tmp_path: Path) -> None:
    base = tmp_path / "store"
    _populated_cache(base)
    sentinel = tmp_path / "external-sentinel"
    sentinel.mkdir()
    (sentinel / "keep.txt").write_bytes(b"do-not-delete-me")

    # A symlink/junction directly as an agent cache entry.
    kind = _make_link(sentinel, base / "cache" / "linked")
    st = cache_status(base)
    assert "linked" not in st["agents"]
    res = clear_cache(base)
    assert (sentinel / "keep.txt").read_bytes() == b"do-not-delete-me"
    assert (base / "maps" / "m.json").is_file()
    assert not os.path.lexists(base / "cache" / "linked")
    assert "linked" in res["cleared"]

    # A symlink/junction nested inside an agent cache dir must not be traversed or followed.
    link_path = base / "cache" / "a" / "inner-link"
    _make_link(sentinel, link_path)
    a_status = cache_status(base, agent="a")["agents"]["a"]
    assert a_status == {"files": 2, "bytes": 8}, (kind, a_status)
    clear_cache(base, agent="a")
    assert (sentinel / "keep.txt").is_file()


def test_clear_cache_only_touches_cache_root_children(tmp_path: Path) -> None:
    # Plain-directory boundary guarantee, independent of symlink privilege.
    base = tmp_path / "store"
    _populated_cache(base)
    (base / "other-dir").mkdir()
    (base / "other-dir" / "keep.json").write_text("{}", encoding="utf-8")
    clear_cache(base)
    assert (base / "other-dir" / "keep.json").is_file()
    assert (base / "maps" / "m.json").is_file()
    assert (base / "index.json").is_file() and (base / "account.json").is_file()


def test_allow_nan_false_on_canonical_index_and_server_json(tmp_path: Path) -> None:
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            _canonical({"v": bad})
        st = Store(tmp_path / f"s-{bad!r}")
        st.index["s"] = {"sessionId": "s", "costUsd": bad}
        with pytest.raises(ValueError):
            st.save_index()
        assert not st.index_path.exists() or "NaN" not in st.index_path.read_text()


def test_map_doc_with_non_finite_number_never_emits_invalid_json(tmp_path: Path) -> None:
    import http.client
    import threading

    st = Store(tmp_path)
    doc = {"session": {"id": "s1", "startedAt": "2026-01-01"}, "marker": "m"}
    st.put(doc, {"sessionId": "s1", "calls": 1})
    st.save_index()
    # Plant a raw NaN literal in the map file on disk (Python's json.loads accepts it).
    map_path = tmp_path / "maps" / f"{map_key('s1')}.json"
    raw = map_path.read_text(encoding="utf-8").replace('"marker":"m"', '"marker":NaN')
    assert "NaN" in raw
    map_path.write_text(raw, encoding="utf-8")

    srv = server_mod.serve(0, store=st)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
        conn.request("GET", "/api/map-doc?id=s1")
        r = conn.getresponse()
        body = r.read()
        conn.close()
        assert r.status == 500 and b"NaN" not in body
        assert json.loads(body)["code"] == "internal_error"
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=5)


def test_cold_load_deepcopy_count_merge_and_5000_rows_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    base = tmp_path / "big"
    base.mkdir()
    rows = {}
    for i in range(5000):
        sid = f"sess-{i:05d}"
        rows[sid] = {
            "sessionId": sid,
            "key": map_key(sid),
            "startedAt": f"2026-01-{i % 28 + 1:02d}T00:00:00Z",
            "calls": 1,
            "taskTitles": [f"task {i}"],
        }
    (base / "index.json").write_text(json.dumps({"version": 1, "sessions": rows}), encoding="utf-8")

    orig_deepcopy = copy.deepcopy
    calls = {"n": 0, "top_level": 0}

    def spy_deepcopy(obj: Any, memo: dict | None = None) -> Any:
        calls["n"] += 1
        if isinstance(obj, dict) and len(obj) == 5000:
            calls["top_level"] += 1
        return orig_deepcopy(obj, memo) if memo is not None else orig_deepcopy(obj)

    monkeypatch.setattr(store_mod.copy, "deepcopy", spy_deepcopy)
    t0 = time.perf_counter()
    st = Store(base)
    loaded = st.index
    t_load_ms = (time.perf_counter() - t0) * 1000
    assert len(loaded) == 5000
    assert calls["n"] <= 1 and calls["top_level"] <= 1, calls

    # External writer modifies another row + inserts a row; local writer updates its own row.
    other = Store(base)
    other.index["sess-00001"]["sessionTitle"] = "from-other"
    other.index["sess-external"] = {"sessionId": "sess-external", "key": map_key("sess-external")}
    other.save_index()

    st.index["sess-00000"]["sessionTitle"] = "from-local"
    t1 = time.perf_counter()
    st.save_index()
    t_save_ms = (time.perf_counter() - t1) * 1000
    assert t_load_ms < 10_000 and t_save_ms < 10_000
    print(f"\n5000-row cold index load: {t_load_ms:.1f} ms; save_index: {t_save_ms:.1f} ms")

    final = Store(base).index
    assert final["sess-00000"]["sessionTitle"] == "from-local"
    assert final["sess-00001"]["sessionTitle"] == "from-other"
    assert "sess-external" in final
    # Deepcopy spy restored before normal asserts that copy dicts.
    monkeypatch.setattr(store_mod.copy, "deepcopy", orig_deepcopy)


def test_three_way_merge_and_mismatched_rows_still_protected(tmp_path: Path) -> None:
    base = tmp_path / "merge"
    st = Store(base)
    st.put({"session": {"id": "a"}, "v": 1}, {"sessionId": "a", "sessionTitle": "base"})
    st.save_index()
    s1, s2 = Store(base), Store(base)
    _ = s1.index, s2.index
    s1.index["a"]["sessionTitle"] = "s1-title"
    s1.save_index()
    s2.index["b"] = {"sessionId": "b", "key": map_key("b")}
    s2.save_index()
    fresh = Store(base)
    assert fresh.index["a"]["sessionTitle"] == "s1-title" and "b" in fresh.index

    # Planted mismatched sessionId row is dropped and get() refuses it.
    raw = json.loads((base / "index.json").read_text(encoding="utf-8"))
    raw["sessions"]["evil"] = {"sessionId": "a", "key": map_key("a")}
    (base / "index.json").write_text(json.dumps(raw), encoding="utf-8")
    fresh2 = Store(base)
    assert fresh2.get("evil") is None and "evil" not in fresh2.index


def test_task_titles_budget_applied_on_persist(tmp_path: Path) -> None:
    base = tmp_path / "titles"
    st = Store(base)
    long_titles = [f"label-{i}-" + "x" * 500 for i in range(300)]
    long_titles[150] = None
    st.put({"session": {"id": "s1"}, "totals": {}}, {"sessionId": "s1", "taskTitles": long_titles})
    st.save_index()

    on_disk = json.loads((base / "index.json").read_text(encoding="utf-8"))["sessions"]["s1"]["taskTitles"]
    assert len(on_disk) == 200
    assert all(len(t) <= 200 for t in on_disk if isinstance(t, str))
    assert on_disk[0] == long_titles[0][:200]
    assert on_disk[150] is None
    # In-memory index also matches what was persisted.
    assert st.index["s1"]["taskTitles"] == on_disk

    st2 = Store(tmp_path / "titles2")
    normal = ["alpha", "beta", None]
    st2.put({"session": {"id": "s2"}}, {"sessionId": "s2", "taskTitles": normal})
    st2.save_index()
    assert Store(tmp_path / "titles2").index["s2"]["taskTitles"] == normal


def _doc_for(sid: str, tag: str) -> dict[str, Any]:
    return {"session": {"id": sid, "startedAt": "2026-01-01T00:00:00Z"}, "marker": tag}


def test_put_stale_source_mtime_guard_same_process_interleaving(tmp_path: Path) -> None:
    base = tmp_path / "stale"
    fast = Store(base)
    assert fast.put(_doc_for("s", "v200"), {"sessionId": "s", "sourceMtime": 200, "contentHash": "h200"}) is True
    fast.save_index()

    slow = Store(base)
    assert slow.put(_doc_for("s", "v100"), {"sessionId": "s", "sourceMtime": 100, "contentHash": "h100"}) is False
    slow.save_index()

    fresh = Store(base)
    assert fresh.get("s")["marker"] == "v200"
    assert fresh.index["s"]["sourceMtime"] == 200 and fresh.index["s"]["contentHash"] == "h200"

    # Equal mtime is idempotent-allowed; missing mtime never blocks.
    assert fresh.put(_doc_for("s", "v200b"), {"sessionId": "s", "sourceMtime": 200, "contentHash": "h200b"}) is True
    assert fresh.put(_doc_for("imp", "imported"), {"sessionId": "imp", "imported": "imp.json"}) is True

    # Normal chronological 200 -> 300 updates; explicit guard_stale=False is a force escape hatch.
    s2 = Store(base)
    assert s2.put(_doc_for("s", "v300"), {"sessionId": "s", "sourceMtime": 300, "contentHash": "h300"}) is True
    s2.save_index()
    assert s2.put(_doc_for("s", "v150-forced"), {"sessionId": "s", "sourceMtime": 150}, guard_stale=False) is True
    s2.save_index()
    assert Store(base).get("s")["marker"] == "v150-forced"


def test_put_stale_source_mtime_guard_cross_process_subprocess(tmp_path: Path) -> None:
    base = tmp_path / "proc"
    st = Store(base)
    st.put(_doc_for("s", "newer"), {"sessionId": "s", "sourceMtime": 500, "contentHash": "h500"})
    st.save_index()

    code = (
        "import sys\n"
        "from pathlib import Path\n"
        "from agentplay.store import Store\n"
        "st = Store(Path(sys.argv[1]))\n"
        "ok = st.put({'session': {'id': 's'}, 'marker': 'older'}, "
        "{'sessionId': 's', 'sourceMtime': 100, 'contentHash': 'h100'})\n"
        "st.save_index()\n"
        "sys.exit(0 if ok is False else 3)\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code, str(base)],
        capture_output=True,
        text=True,
        timeout=30,
        stdin=subprocess.DEVNULL,
    )
    assert proc.returncode == 0, proc.stderr
    fresh = Store(base)
    assert fresh.get("s")["marker"] == "newer" and fresh.index["s"]["sourceMtime"] == 500
