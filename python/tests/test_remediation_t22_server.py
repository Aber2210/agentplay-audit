"""T22 server regressions: scan_state on /api/status, If-None-Match *, store-scoped cache key, on-demand reason codes."""

from __future__ import annotations

import http.client
import json
import threading
from pathlib import Path
from types import SimpleNamespace

from agentplay import cli
from agentplay.server import serve
from agentplay.store import Store


def _req(port: int, path: str, headers: dict | None = None) -> tuple[int, dict, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("GET", path, headers=headers or {})
        resp = conn.getresponse()
        h = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, h, resp.read()
    finally:
        conn.close()


def _running(server):
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return t


def _stop(server, t):
    server.shutdown()
    server.server_close()
    t.join(timeout=5)


def _doc(sid: str, tag: str) -> dict:
    return {
        "schema": "agentplay/v1",
        "session": {"id": sid, "agentTool": "claude-code", "startedAt": "2026-09-01T00:00:00Z", "pathMode": "relative"},
        "totals": {"calls": 1, "requests": 1, "subagents": 0, "errors": 0, "filesTouched": 0, "costUsd": 0.01, "tokens": 10, "userTurns": 1},
        "repos": [], "files": [], "agents": [], "tasks": [], "prs": [],
        "events": [], "marker": tag,
    }


def test_status_includes_scan_state_and_background_updates_it(tmp_path: Path, monkeypatch) -> None:
    srv = serve(port=0, store=Store(tmp_path / "s"))
    t = _running(srv)
    try:
        st, _, raw = _req(srv.server_address[1], "/api/status")
        body = json.loads(raw)
        assert st == 200 and body.get("build") is None
    finally:
        _stop(srv, t)

    scan_state = {"running": True, "found": 0, "built": 0, "failed": 0}
    srv2 = serve(port=0, store=Store(tmp_path / "s2"), scan_state=scan_state)
    t2 = _running(srv2)
    try:
        from agentplay import pipeline

        rep = pipeline.BuildReport(built=3, failed=0, skipped=1, found=4, seconds=0.1)
        monkeypatch.setattr(cli, "cmd_build", lambda args, quiet=False: rep)
        cli._background_scan(SimpleNamespace(), scan_state)
        assert scan_state["running"] is False and scan_state["built"] == 3 and scan_state["failed"] == 0
        st, _, raw = _req(srv2.server_address[1], "/api/status")
        assert st == 200 and json.loads(raw)["build"]["built"] == 3

        def boom(args, quiet=False):
            raise RuntimeError("scan boom")

        scan_state["running"] = True
        monkeypatch.setattr(cli, "cmd_build", boom)
        cli._background_scan(SimpleNamespace(), scan_state)
        assert scan_state["running"] is False and scan_state["error"] == "RuntimeError"
    finally:
        _stop(srv2, t2)


def test_map_doc_etag_star_and_cross_store_cache_safety(tmp_path: Path) -> None:
    st1 = Store(tmp_path / "a")
    st2 = Store(tmp_path / "b")
    # Pad tags to equal length so file sizes and timestamps can collide completely.
    d1 = _doc("shared-id", "modelA")
    d2 = _doc("shared-id", "modelB")
    assert len(json.dumps(d1)) == len(json.dumps(d2))
    st1.put(d1, {"sessionId": "shared-id", "contentHash": "same-hash", "sessionTitle": "T", "taskTitles": []})
    st2.put(d2, {"sessionId": "shared-id", "contentHash": "same-hash", "sessionTitle": "T", "taskTitles": []})
    import os
    p1 = st1.maps_dir / f"{st1.index['shared-id']['key']}.json"
    p2 = st2.maps_dir / f"{st2.index['shared-id']['key']}.json"
    ns = 1_700_000_000_000_000_000
    os.utime(p1, ns=(ns, ns))
    os.utime(p2, ns=(ns, ns))
    st1.save_index()
    st2.save_index()

    srvA = serve(port=0, store=st1)
    srvB = serve(port=0, store=st2)
    tA = _running(srvA)
    tB = _running(srvB)
    try:
        portA, portB = srvA.server_address[1], srvB.server_address[1]
        s1, h1, b1 = _req(portA, "/api/map-doc?id=shared-id")
        assert s1 == 200 and json.loads(b1)["marker"] == "modelA"
        s2, _, b2 = _req(portB, "/api/map-doc?id=shared-id")
        assert s2 == 200 and json.loads(b2)["marker"] == "modelB", "cross-store cache returned other store's map"

        s_star, _, b_star = _req(portA, "/api/map-doc?id=shared-id", {"If-None-Match": "*"})
        assert s_star == 304 and b_star == b""
        s_etag, _, _ = _req(portA, "/api/map-doc?id=shared-id", {"If-None-Match": h1["etag"]})
        assert s_etag == 304
        s_miss, _, b_miss = _req(portA, "/api/map-doc?id=shared-id", {"If-None-Match": '"other"'})
        assert s_miss == 200 and json.loads(b_miss)["marker"] == "modelA"
    finally:
        _stop(srvA, tA)
        _stop(srvB, tB)


def test_on_demand_404_keeps_uniform_non_enumerating_code(tmp_path: Path, monkeypatch) -> None:
    home_store = tmp_path / "store"
    st = Store(home_store)
    imp = _doc("imp-1", "x")
    st.put(imp, {"sessionId": "imp-1", "imported": "teammate.json", "agentTool": "claude-code", "sourcePath": str(tmp_path / "outside" / "imp.jsonl")})
    local_out = _doc("loc-out", "y")
    outside_file = tmp_path / "outside" / "loc.jsonl"
    outside_file.parent.mkdir(parents=True, exist_ok=True)
    outside_file.write_text("{}\n", encoding="utf-8")
    st.put(local_out, {"sessionId": "loc-out", "agentTool": "claude-code", "sourcePath": str(outside_file)})
    st.save_index()
    monkeypatch.setenv("AGENTPLAY_CLAUDE_HOMES", str(tmp_path / "allowed-homes"))

    srv = serve(port=0, store=st)
    t = _running(srv)
    try:
        port = srv.server_address[1]
        s1, _, b1 = _req(port, "/api/prompt-images?id=imp-1")
        assert s1 == 404 and json.loads(b1).get("code") == "not_found"
        s2, _, b2 = _req(port, "/api/prompt-images?id=loc-out")
        assert s2 == 404 and json.loads(b2).get("code") == "not_found"
    finally:
        _stop(srv, t)
