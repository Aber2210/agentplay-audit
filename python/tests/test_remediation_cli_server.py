"""Regression tests for CLI/server/account/prompt_images boundary hardening (T04)."""

from __future__ import annotations

import errno
import json
import threading
import time
from pathlib import Path

import jsonschema
import pytest

from agentplay import account, cli
from agentplay.store import Store, map_key

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "schema" / "agentplay-v1.schema.json"


def _base_map(sid: str = "local:claude-code:t04-base") -> dict:
    return {
        "schema": "agentplay/v1",
        "session": {
            "id": sid, "startedAt": "2026-09-01T00:00:00Z", "durationMs": 1000,
            "agentTool": "claude-code", "models": ["m"], "pathMode": "relative",
        },
        "totals": {
            "calls": 1, "requests": 1, "subagents": 0, "errors": 0,
            "filesTouched": 0, "costUsd": 0.01, "tokens": 10, "userTurns": 1,
        },
        "events": [{"seq": 0, "t": 0, "kind": "read", "agent": "main"}],
        "repos": [], "prs": [], "files": [],
    }


def test_minimal_totals_additive_map_imports_and_passes_schema(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("AGENTPLAY_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("AGENTPLAY_NO_NETWORK", "1")
    doc = _base_map()
    doc["totals"] = {}
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.validate(doc, schema)
    p = tmp_path / "min.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    assert cli.main(["import", str(p)]) == 0
    st = Store()
    assert doc["session"]["id"] in st.index
    loaded = st.get(doc["session"]["id"])
    assert loaded is not None


@pytest.mark.parametrize("bad_events", [[None], ["hello"], [{"seq": 0, "t": 0}]])
def test_malformed_events_items_rejected_without_orphan(tmp_path, monkeypatch, capsys, bad_events) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("AGENTPLAY_HOME", str(home))
    monkeypatch.setenv("AGENTPLAY_NO_NETWORK", "1")
    doc = _base_map()
    doc["events"] = bad_events
    p = tmp_path / "bad_ev.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    assert cli.main(["import", str(p)]) == 1
    err = capsys.readouterr().err
    assert "Traceback" not in err
    assert not (home / "index.json").exists() or doc["session"]["id"] not in json.loads(
        (home / "index.json").read_text(encoding="utf-8")
    ).get("sessions", {})


def test_truncated_gzip_reports_clean_error_and_saves_prior_good(tmp_path, monkeypatch, capsys) -> None:
    import gzip

    home = tmp_path / "home"
    monkeypatch.setenv("AGENTPLAY_HOME", str(home))
    monkeypatch.setenv("AGENTPLAY_NO_NETWORK", "1")
    good_doc = _base_map("local:claude-code:good1")
    good_p = tmp_path / "good.json"
    good_p.write_text(json.dumps(good_doc), encoding="utf-8")
    gz = gzip.compress(json.dumps(_base_map("local:claude-code:badgz")).encode("utf-8"))
    bad_p = tmp_path / "trunc.json.gz"
    bad_p.write_bytes(gz[: len(gz) // 2])

    assert cli.main(["import", str(good_p), str(bad_p)]) == 1
    cap = capsys.readouterr()
    assert "Traceback" not in cap.err
    # good1 must have its index row saved despite badgz failing later
    st = Store()
    assert good_doc["session"]["id"] in st.index

    # Lone surrogate in second file must not crash past save either
    bad_sur = _base_map("local:claude-code:good1")
    bad_sur["extra"] = "lone:\ud800"
    sur_p = tmp_path / "sur.json"
    sur_p.write_text(json.dumps(bad_sur), encoding="utf-8")
    assert cli.main(["import", str(good_p), str(sur_p)]) == 1
    assert "Traceback" not in capsys.readouterr().err


@pytest.mark.parametrize("val", ["999999999d", "1000000d", "999999999999999999999d", "abc"])
def test_bad_since_exits_2_without_traceback(val: str, capsys) -> None:
    with pytest.raises(SystemExit) as exc:
        cli._since(val)
    assert exc.value.code == 2
    assert "Traceback" not in capsys.readouterr().err


@pytest.mark.parametrize("port", ["99999", "-1", "70000", "abc"])
def test_bad_port_exits_2(port: str) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.parser().parse_args(["view", "--port", port])
    assert exc.value.code == 2


@pytest.mark.parametrize(
    ("fail_errno", "req_port", "expect_fallback"),
    [
        (errno.EADDRINUSE, 54321, True),
        (errno.EADDRINUSE, 0, False),
        (errno.EACCES, 54321, False),
    ],
)
def test_serve_only_falls_back_on_addr_in_use(tmp_path, monkeypatch, fail_errno, req_port, expect_fallback) -> None:
    from agentplay import server as srv_mod

    calls: list[int] = []

    class FakeServer:
        def __init__(self, addr, _handler):
            _host, port = addr
            calls.append(port)
            if port == req_port:
                raise OSError(fail_errno, "simulated bind error")
            self.server_address = (_host, 49152)

    monkeypatch.setattr(srv_mod, "_Server", FakeServer)
    if expect_fallback:
        srv = srv_mod.serve(port=req_port, store=Store(tmp_path))
        assert srv.server_address[1] == 49152
        assert calls == [req_port, 0]
    else:
        with pytest.raises(OSError):
            srv_mod.serve(port=req_port, store=Store(tmp_path))
        assert calls == [req_port]


def test_list_survives_non_numeric_fields(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("AGENTPLAY_HOME", str(tmp_path / "home"))
    st = Store()
    st.put(
        {"session": {"id": "s1", "startedAt": "2026-01-01"}, "totals": {}, "events": []},
        {"sessionId": "s1", "key": "badkey", "costUsd": "bad", "durationMs": "bad", "calls": "x", "startedAt": 123},
    )
    st.save_index()
    assert cli.main(["list"]) == 0
    assert "Traceback" not in capsys.readouterr().err


def test_reindex_write_failure_returns_1_cleanly(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("AGENTPLAY_HOME", str(tmp_path / "home"))
    st = Store()
    st.put({"session": {"id": "S1", "startedAt": "2026-01-01"}}, {"sessionId": "S1"})
    st.save_index()
    import agentplay.store as smod

    real = smod._atomic_write

    def fail_index(path, data):
        if Path(path).name == "index.json":
            raise OSError(5, "Input/output error")
        return real(path, data)

    monkeypatch.setattr(smod, "_atomic_write", fail_index)
    assert cli.main(["reindex"]) == 1
    cap = capsys.readouterr()
    assert "Traceback" not in cap.err
    assert "Reindexed" not in cap.out


def test_account_disconnect_saves_local_before_remote(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("AGENTPLAY_HOME", str(tmp_path / "home"))
    account._save({"status": "signed_up", "email": "user@example.com", "installId": "abc", "at": "t"})
    seen_local: list[str] = []

    def fake_send(event, email, iid):
        seen_local.append(str(account.load().get("status")))

    monkeypatch.setattr(account, "send", fake_send)
    monkeypatch.delenv("AGENTPLAY_NO_NETWORK", raising=False)
    monkeypatch.delenv("DO_NOT_TRACK", raising=False)
    st = account.disconnect()
    assert st["status"] == "skipped"
    assert seen_local == ["skipped"]


def test_account_send_enforces_total_deadline(monkeypatch) -> None:
    import http.server as hs

    class SlowDrip(hs.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Connection", "close")
            self.end_headers()
            for _ in range(20):
                try:
                    self.wfile.write(b" ")
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.15)

    httpd = hs.ThreadingHTTPServer(("127.0.0.1", 0), SlowDrip)
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    monkeypatch.setattr(account, "TIMEOUT_S", 1)
    monkeypatch.setenv("AGENTPLAY_SIGNUP_URL", f"http://127.0.0.1:{httpd.server_address[1]}/exec")
    monkeypatch.delenv("AGENTPLAY_NO_NETWORK", raising=False)
    monkeypatch.delenv("DO_NOT_TRACK", raising=False)
    t0 = time.monotonic()
    try:
        with pytest.raises(OSError):
            account.send("signup", "user@example.com", "iid")
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert time.monotonic() - t0 < 2.5


def test_map_doc_server_cache_avoids_repeat_disk_reads(tmp_path, monkeypatch) -> None:
    import http.client

    from agentplay import server as srv_mod
    from agentplay.store import Store

    store = Store(tmp_path)
    store.put(
        _base_map("s-cache"),
        {"sessionId": "s-cache", "calls": 1, "role": "root", "key": map_key("s-cache"), "contentHash": "h1"},
    )
    store.save_index()
    srv = srv_mod.serve(port=0, store=store)
    try:
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        calls = {"get": 0}
        orig_get = store.get

        def counting_get(sid):
            calls["get"] += 1
            return orig_get(sid)

        monkeypatch.setattr(store, "get", counting_get)
        headers = {"Host": f"127.0.0.1:{port}", "Origin": f"http://127.0.0.1:{port}"}
        for _ in range(4):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request("GET", "/api/map-doc?id=s-cache", headers=headers)
            r = c.getresponse()
            assert r.status == 200
            r.read()
            c.close()
        assert calls["get"] == 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_map_doc_sends_etag_and_no_store(tmp_path) -> None:
    import http.client

    from agentplay import server as srv_mod

    store = Store(tmp_path)
    store.put(_base_map("s-etag"), {"sessionId": "s-etag", "calls": 1, "role": "root", "contentHash": "hc"})
    store.save_index()
    srv = srv_mod.serve(port=0, store=store)
    try:
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        headers = {"Host": f"127.0.0.1:{port}", "Origin": f"http://127.0.0.1:{port}"}
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        c.request("GET", "/api/map-doc?id=s-etag", headers=headers)
        r = c.getresponse()
        body = r.read()
        etag = r.getheader("ETag")
        assert r.status == 200 and body and etag
        assert r.getheader("Cache-Control") == "no-store"
        c.request("GET", "/api/map-doc?id=s-etag", headers={**headers, "If-None-Match": etag})
        r2 = c.getresponse()
        assert r2.status == 304 and r2.read() == b""
        c.close()
    finally:
        srv.shutdown()
        srv.server_close()


def test_prompt_image_line_rewrite_with_different_uuid_is_404(tmp_path) -> None:
    import base64
    import os
    import struct
    import zlib

    from agentplay import prompt_images as pi

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)) + chunk(
        b"IDAT", zlib.compress(b"\x00\x00\x00\x00")
    ) + chunk(b"IEND", b"")
    b64 = base64.b64encode(png).decode()
    line1 = json.dumps({
        "type": "user", "uuid": "u-first", "timestamp": "2026-09-10T01:00:00Z",
        "message": {"role": "user", "content": [{"type": "text", "text": "look"}, {
            "type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64},
        }]},
    }) + "\n"
    f = tmp_path / "t.jsonl"
    f.write_text(line1, encoding="utf-8")
    assert pi.list_images(str(f))[0]["turn"] == 1
    # Rewrite the line keeping its exact byte length and mtime, but a different uuid.
    line2 = line1.replace("u-first", "u-other")
    assert len(line2.encode()) == len(line1.encode())
    st = f.stat()
    f.write_text(line2, encoding="utf-8")
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns))
    with pytest.raises(pi.Unavailable) as err:
        pi.read_image(str(f), 1, 0)
    assert err.value.status == 404
