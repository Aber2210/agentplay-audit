"""Server protocol JSON errors, 405 method matrix, keyset cursors, map batch limit, CORP/PNA."""

from __future__ import annotations

import base64
import http.client
import json
import socket
import struct
import threading
import urllib.parse
import urllib.request
import zlib
from pathlib import Path
from typing import Any

import pytest

from agentplay.server import serve
from agentplay.store import Store, map_key


def _start(store: Store, monkeypatch: pytest.MonkeyPatch | None = None) -> tuple[Any, int]:
    httpd = serve(0, store=store)
    t = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    return httpd, httpd.server_address[1]


def _stop(httpd: Any) -> None:
    httpd.shutdown()
    httpd.server_close()


def _req(
    port: int, method: str, path: str, headers: dict[str, str] | None = None, body: bytes | None = None
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        hdrs = {"Host": f"127.0.0.1:{port}", **(headers or {})}
        if method in ("POST", "PUT", "PATCH", "DELETE") and body is None:
            body = b"{}"
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=body, headers=hdrs)
        r = conn.getresponse()
        return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
    finally:
        conn.close()


def _raw(port: int, payload: bytes) -> bytes:
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    try:
        sock.sendall(payload)
        chunks = []
        while True:
            piece = sock.recv(4096)
            if not piece:
                break
            chunks.append(piece)
        return b"".join(chunks)
    finally:
        sock.close()


def _parse_json_error_bytes(raw: bytes, expected_status: int | None) -> dict:
    if raw.startswith(b"HTTP/"):
        head, sep, body = raw.partition(b"\r\n\r\n")
        assert sep, f"expected HTTP header/body separator in {raw[:120]!r}"
        status_line = head.split(b"\r\n")[0]
        if expected_status is not None:
            assert f" {expected_status} ".encode() in status_line, status_line
        assert b"application/json" in head.lower() and b"<html" not in body.lower()
    else:
        # HTTP/0.9 fallback for version-less bad request lines in some CPython
        # releases (request_version == 'HTTP/0.9' emits body-only responses).
        body = raw
        assert b"<html" not in body.lower()
    parsed = json.loads(body)
    assert parsed["success"] is False and isinstance(parsed["code"], str) and parsed["error"]
    return parsed


def test_protocol_layer_send_error_outputs_json_not_html(tmp_path: Path) -> None:
    httpd, port = _start(Store(tmp_path / "sm"))
    try:
        # Version-less garbage line: CPython differs between HTTP/0.9 body-only and
        # an HTTP status line; both are valid as long as body is JSON, never HTML.
        bad_line = _raw(port, b"NOT-A-VALID-HTTP-LINE\r\n\r\n")
        _parse_json_error_bytes(bad_line, expected_status=None)

        # Versioned malformed requests always produce an HTTP status line + JSON.
        _parse_json_error_bytes(_raw(port, b"GET /api/status HTTP/9.9\r\nHost: localhost\r\n\r\n"), 505)
        _parse_json_error_bytes(
            _raw(port, f"BREW /api/status HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode()),
            501,
        )
        _parse_json_error_bytes(
            _raw(port, b"GET /api/status HTTP/1.1\r\nHost: localhost\r\nX-Big: " + b"a" * 70000 + b"\r\n\r\n"),
            431,
        )
    finally:
        _stop(httpd)

@pytest.mark.parametrize(
    ("method", "path", "expect_status"),
    [
        ("POST", "/api/status", 405),
        ("PUT", "/api/status", 405),
        ("PATCH", "/api/status", 405),
        ("DELETE", "/api/status", 405),
        ("TRACE", "/api/status", 405),
        ("POST", "/api/sessions", 405),
        ("DELETE", "/api/map", 405),
        ("PUT", "/api/map-doc", 405),
        ("POST", "/api/prompt-images", 405),
        ("PATCH", "/api/prompt-image", 405),
        ("DELETE", "/api/hook-detail", 405),
        ("PUT", "/api/account", 405),
        ("DELETE", "/api/account", 405),
        ("TRACE", "/api/account", 405),
        ("GET", "/api/nope", 404),
        ("POST", "/api/nope", 404),
        ("PUT", "/api/nope", 404),
    ],
)
def test_method_matrix_specific_statuses(tmp_path: Path, method: str, path: str, expect_status: int) -> None:
    httpd, port = _start(Store(tmp_path / "sm"))
    try:
        st, headers, body = _req(port, method, path)
        assert st == expect_status, (method, path, st, body)
        assert "application/json" in headers["content-type"]
        assert b"<html" not in body.lower()
        data = json.loads(body)
        assert data["success"] is False and isinstance(data["code"], str) and data["code"]
        if st == 405:
            assert "allow" in headers and "GET" in headers["allow"]
    finally:
        _stop(httpd)


def test_full_http_method_matrix_never_sends_html_or_html_501(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTPLAY_DEV_ORIGINS", "http://localhost:5173")
    httpd, port = _start(Store(tmp_path / "sm"))
    methods = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE"]
    paths = ["/api/status", "/api/sessions", "/api/map", "/api/map-doc", "/api/account", "/api/nope", "/"]
    try:
        for path in paths:
            for method in methods:
                st, headers, body = _req(
                    port, method, path, headers={"Origin": "http://localhost:5173", "Content-Type": "application/json"}
                )
                if path == "/" and method in ("GET", "HEAD") and st == 200:
                    continue  # The bundled viewer's real static HTML page is expected here.
                assert b"<html" not in body.lower(), (method, path, st, body[:120])
                assert "text/html" not in headers.get("content-type", "").lower()
                if method == "HEAD" or st in (204, 304):
                    assert body == b""
                if st >= 400 and body:
                    data = json.loads(body)
                    assert isinstance(data.get("code"), str) and data["code"]
                if method == "OPTIONS" and st == 204:
                    assert headers["access-control-allow-origin"] == "http://localhost:5173"
        st, headers, body = _req(port, "HEAD", "/api/status")
        assert st == 200 and body == b"" and int(headers["content-length"]) > 0
        st, headers, _ = _req(port, "POST", "/api/status")
        assert st == 405 and headers["allow"] == "GET, HEAD, OPTIONS"
    finally:
        _stop(httpd)


def test_pna_preflight_header_rules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    origin = "http://localhost:5173"
    monkeypatch.setenv("AGENTPLAY_DEV_ORIGINS", origin)
    httpd, port = _start(Store(tmp_path / "sm"))
    try:
        st, h, _ = _req(port, "OPTIONS", "/api/account", {
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Private-Network": "true",
        })
        assert st == 204 and h.get("access-control-allow-private-network") == "true"

        st, h, _ = _req(port, "OPTIONS", "/api/account", {
            "Origin": origin, "Access-Control-Request-Method": "POST",
        })
        assert st == 204 and "access-control-allow-private-network" not in h
        st, h, _ = _req(port, "OPTIONS", "/api/account", {
            "Origin": origin, "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Private-Network": "false",
        })
        assert st == 204 and "access-control-allow-private-network" not in h

        st, h, _ = _req(port, "OPTIONS", "/api/account", {
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Private-Network": "true",
        })
        assert st == 403 and "access-control-allow-private-network" not in h
    finally:
        _stop(httpd)


def test_shed_load_503_uses_string_overloaded_code(tmp_path: Path) -> None:
    httpd, port = _start(Store(tmp_path / "sm"))
    try:
        for _ in range(httpd.MAX_CONNECTIONS):
            assert httpd._slots.acquire(blocking=False)
        try:
            # Repeat many shed connections against one server: closing a socket
            # before the peer finishes reading causes intermittent RST/10053 on
            # Windows, which a single request barely catches.
            for _ in range(20):
                st, h, body = _req(port, "GET", "/api/status")
                assert st == 503 and "application/json" in h["content-type"]
                data = json.loads(body)
                assert data["success"] is False and isinstance(data["code"], str) and data["code"] == "overloaded"
        finally:
            for _ in range(httpd.MAX_CONNECTIONS):
                httpd._slots.release()
    finally:
        _stop(httpd)


def _map_rows_store(base: Path, rows: dict[str, dict[str, Any]]) -> Store:
    st = Store(base)
    for sid, row in rows.items():
        st.index[sid] = {"sessionId": sid, "key": map_key(sid), "calls": 1, **row}
    return st


def test_map_batch_limit_over_20_is_400(tmp_path: Path) -> None:
    httpd, port = _start(Store(tmp_path / "sm"))
    try:
        q20 = "&".join(f"session_id=s{i}" for i in range(20))
        st, _, body = _req(port, "GET", f"/api/map?{q20}")
        assert st == 200 and len(json.loads(body)["maps"]) == 20

        q21 = q20 + "&session_id=s20"
        st, _, body = _req(port, "GET", f"/api/map?{q21}")
        assert st == 400 and json.loads(body)["code"] == "invalid_input"
        assert "20" in json.loads(body)["error"]

        st, _, _ = _req(port, "GET", "/api/map")
        assert st == 400
    finally:
        _stop(httpd)


def _doc(sid: str, marker: str) -> dict[str, Any]:
    return {"session": {"id": sid, "startedAt": "2026-01-01T00:00:00Z", "pathMode": "relative"},
            "totals": {"calls": 1}, "tasks": [], "marker": marker}


def test_map_doc_cache_lives_on_server_instance_not_shared_handler_class(tmp_path: Path) -> None:
    st1 = Store(tmp_path / "a")
    st2 = Store(tmp_path / "b")
    for i in range(40):
        sid = f"s{i:02d}" if i else "shared"
        st1.put(_doc(sid, f"from-A-{i}"), {"sessionId": sid, "contentHash": f"hA{i}"})
        st2.put(_doc(sid, f"from-B-{i}"), {"sessionId": sid, "contentHash": f"hA{i}"})
    st1.save_index()
    st2.save_index()

    httpd1 = serve(0, store=st1)
    httpd2 = serve(0, store=st2)
    # Force both servers to share the exact same RequestHandlerClass, with each
    # instance resolving its own store from its server object.
    base_cls = httpd1.RequestHandlerClass

    class SharedHandler(base_cls):
        def setup(self) -> None:
            super().setup()
            self.store = self.server._bound_store

    httpd1._bound_store = st1
    httpd2._bound_store = st2
    httpd1.RequestHandlerClass = SharedHandler
    httpd2.RequestHandlerClass = SharedHandler

    t1 = threading.Thread(target=httpd1.serve_forever, daemon=True)
    t2 = threading.Thread(target=httpd2.serve_forever, daemon=True)
    t1.start()
    t2.start()
    p1, p2 = httpd1.server_address[1], httpd2.server_address[1]
    try:
        st, h1, b1 = _req(p1, "GET", "/api/map-doc?id=shared")
        st2_, _, b2 = _req(p2, "GET", "/api/map-doc?id=shared")
        assert st == 200 and json.loads(b1)["marker"] == "from-A-0"
        assert st2_ == 200 and json.loads(b2)["marker"] == "from-B-0"
        assert "_map_doc_cache" not in SharedHandler.__dict__
        assert httpd1._map_doc_cache is not httpd2._map_doc_cache

        # ETag, If-None-Match: * and 304 policy.
        st3, h3, b3 = _req(p1, "GET", "/api/map-doc?id=shared", {"If-None-Match": h1["etag"]})
        assert st3 == 304 and b3 == b"" and h3["cache-control"] == "no-store"
        st4, h4, b4 = _req(p1, "GET", "/api/map-doc?id=shared", {"If-None-Match": "*"})
        assert st4 == 304 and b4 == b"" and h4["cache-control"] == "no-store"

        # Populate >32 distinct entries: LRU stays bounded and evicts the oldest.
        for i in range(1, 40):
            _req(p1, "GET", f"/api/map-doc?id=s{i:02d}")
        assert len(httpd1._map_doc_cache) == 32
        assert len(httpd2._map_doc_cache) == 1
    finally:
        _stop(httpd1)
        _stop(httpd2)
        t1.join(timeout=5)
        t2.join(timeout=5)


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _b64obj(obj: Any) -> str:
    return _b64url(json.dumps(obj).encode())


def test_keyset_pagination_ties_and_concurrent_insert(tmp_path: Path) -> None:
    base = tmp_path / "pg"
    rows: dict[str, dict[str, Any]] = {}
    for i in range(5):
        rows[f"tie-{i}"] = {"startedAt": "2026-09-10T01:00:00Z", "sessionDate": "2026-09-10"}
    for i in range(4):
        rows[f"new-{i}"] = {"startedAt": f"2026-09-11T0{i}:00:00Z", "sessionDate": "2026-09-11"}
        rows[f"old-{i}"] = {"startedAt": f"2026-09-09T0{i}:00:00Z", "sessionDate": "2026-09-09"}
    rows["no-start"] = {"startedAt": None, "sessionDate": ""}
    expected_all = set(rows)
    st = _map_rows_store(base, rows)
    st.save_index()

    httpd, port = _start(st)
    try:
        seen: list[str] = []
        cursor: str | None = None
        pages = 0
        while True:
            url = "/api/sessions?pageSize=2" + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else "")
            code, _, raw = _req(port, "GET", url)
            assert code == 200, raw
            data = json.loads(raw)
            seen.extend(s["sessionId"] for s in data["sessions"])
            pages += 1
            if not data["hasMore"]:
                assert data["nextCursor"] is None
                break
            cursor = data["nextCursor"]
            decoded = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
            assert decoded["v"] == 2 and isinstance(decoded["k"], list)
            assert pages < 30
        assert len(seen) == len(set(seen)) == len(expected_all)
        assert set(seen) == expected_all

        # Page 1, then insert a brand-new newer session on disk behind the server's back.
        _, _, raw = _req(port, "GET", "/api/sessions?pageSize=3")
        first = json.loads(raw)
        page1_ids = [s["sessionId"] for s in first["sessions"]]
        ordered_items = sorted(
            ({"sessionId": k, **v} for k, v in rows.items()),
            key=lambda item: (str(item.get("startedAt") or ""), item["sessionId"]),
            reverse=True,
        )
        orig_remaining = [s for s in ordered_items if s["sessionId"] not in page1_ids]

        ext = Store(base)
        ext.index["brand-new-top"] = {"sessionId": "brand-new-top", "key": map_key("brand-new-top"),
                                      "calls": 1, "startedAt": "2027-01-01T00:00:00Z", "sessionDate": "2027-01-01"}
        ext.save_index()

        after_ids: list[str] = []
        cursor = first["nextCursor"]
        while True:
            code, _, raw = _req(port, "GET", f"/api/sessions?pageSize=3&cursor={urllib.parse.quote(cursor)}")
            assert code == 200
            data = json.loads(raw)
            after_ids.extend(s["sessionId"] for s in data["sessions"])
            if not data["hasMore"]:
                break
            cursor = data["nextCursor"]
        assert len(after_ids) == len(set(after_ids))
        assert set(after_ids) == {r["sessionId"] for r in orig_remaining}
        assert "brand-new-top" not in after_ids
    finally:
        _stop(httpd)


@pytest.mark.parametrize("raw_json", [
    '{"o": true}',
    '{"o": false}',
    '{"o": 1.5}',
    '{"o": 1.0}',
    '{"o": -1}',
    '{"o": "2"}',
    '{"o": 1e999}',
    '{"o": null}',
    '{"v": 2, "k": [123, "s"]}',
    '{"v": 2, "k": ["t", 7]}',
    '{"v": 2, "k": ["only-one"]}',
    '{"v": 2, "k": ["t", ""]}',
    '{"v": 2, "k": ["t", "s"], "o": 1}',
    '{"v": 2, "k": "abc"}',
    '[]',
    'null',
    '"str"',
    'not json',
])
def test_invalid_keyset_and_legacy_cursors_return_400(tmp_path: Path, raw_json: str) -> None:
    st = _map_rows_store(tmp_path / "sm", {"a": {"startedAt": "2026-01-01T00:00:00Z"}})
    httpd, port = _start(st)
    try:
        cur = _b64url(raw_json.encode())
        st_code, _, body = _req(port, "GET", f"/api/sessions?cursor={urllib.parse.quote(cur)}")
        assert st_code == 400, (raw_json, st_code, body)
        data = json.loads(body)
        assert data["success"] is False and isinstance(data["code"], str) and data["code"]
    finally:
        _stop(httpd)


def test_bad_base64_cursor_400_and_legacy_int_offset_compat(tmp_path: Path) -> None:
    rows = {f"s{i}": {"startedAt": f"2026-01-0{i + 1}T00:00:00Z"} for i in range(5)}
    st = _map_rows_store(tmp_path / "sm", rows)
    httpd, port = _start(st)
    try:
        for bad in ("not-base64!!!", "%%%", _b64url(b"\xff\xfe")):
            code, _, body = _req(port, "GET", f"/api/sessions?cursor={urllib.parse.quote(bad)}")
            assert code == 400 and isinstance(json.loads(body)["code"], str)

        code, _, body = _req(port, "GET", "/api/sessions?cursor=")
        assert code == 200 and len(json.loads(body)["sessions"]) == 5

        code, _, body = _req(port, "GET", f"/api/sessions?cursor={_b64obj({'o': 2})}&pageSize=2")
        assert code == 200
        data = json.loads(body)
        # Full order is s4, s3, s2, s1, s0: offset 2 starts at s2.
        assert [s["sessionId"] for s in data["sessions"]] == ["s2", "s1"]
        assert data["hasMore"] is True and data["nextCursor"]
    finally:
        _stop(httpd)


def _png(rgb: tuple[int, int, int]) -> bytes:
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00" + bytes(rgb))) + chunk(b"IEND", b""))


_PNG = _png((12, 34, 56))


@pytest.fixture()
def image_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    claude_home = tmp_path / "claude-home"
    monkeypatch.setenv("AGENTPLAY_CLAUDE_HOMES", str(claude_home))
    monkeypatch.setenv("AGENTPLAY_DEV_ORIGINS", "http://localhost:5173")
    proj = claude_home / "projects" / "-work-app"
    proj.mkdir(parents=True)
    sid_stem = "cccccccc-0000-0000-0000-00000000000c"
    transcript = proj / f"{sid_stem}.jsonl"
    b64 = base64.b64encode(_PNG).decode()
    rec = {
        "type": "user", "timestamp": "2026-09-10T01:00:00Z", "sessionId": sid_stem,
        "message": {"role": "user", "content": [
            {"type": "text", "text": "[Image #1] look"},
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64}},
        ]},
    }
    transcript.write_text(json.dumps(rec) + "\n", encoding="utf-8")
    st = Store(tmp_path / "store")
    st.index["sid-img"] = {
        "sessionId": "sid-img", "key": map_key("sid-img"), "calls": 1, "agentTool": "claude-code",
        "sourcePath": str(transcript), "startedAt": "2026-09-10T01:00:00Z",
    }
    st.save_index()
    httpd, port = _start(st)
    try:
        yield port, "/api/prompt-image?id=sid-img&turn=1&i=0"
    finally:
        _stop(httpd)


def test_cross_origin_image_allowed_and_denied_matrix(image_server) -> None:
    port, path = image_server
    # Direct / origin-less non-cross-site: unchanged same-origin CORP.
    st, h, body = _req(port, "GET", path)
    assert st == 200 and body == _PNG and h["cross-origin-resource-policy"] == "same-origin"

    # Explicit allowed dev Origin (including cross-site fetch metadata).
    for extra in ({"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-origin"}):
        st, h, body = _req(port, "GET", path, {
            "Origin": "http://localhost:5173", "Sec-Fetch-Dest": "image", **extra,
        })
        assert st == 200 and body == _PNG
        assert h["cross-origin-resource-policy"] == "cross-origin"
        assert h["access-control-allow-origin"] == "http://localhost:5173"

    # Plain <img> from allowed dev origin: no Origin header, Referer origin allowed.
    st, h, body = _req(port, "GET", path, {
        "Referer": "http://localhost:5173/page.html", "Sec-Fetch-Dest": "image", "Sec-Fetch-Site": "cross-site",
    })
    assert st == 200 and body == _PNG and h["cross-origin-resource-policy"] == "cross-origin"
    assert "access-control-allow-origin" not in h

    # Same-origin viewer <img> (Referer on the server's own port) still loads.
    st, h, body = _req(port, "GET", path, {
        "Referer": f"http://127.0.0.1:{port}/", "Sec-Fetch-Dest": "image", "Sec-Fetch-Site": "same-origin",
    })
    assert st == 200 and body == _PNG

    # Non-allowed origins / unconfigured local ports are still refused with 403.
    denied_headers = [
        {"Origin": "https://evil.example", "Sec-Fetch-Dest": "image", "Sec-Fetch-Site": "cross-site"},
        {"Referer": "https://evil.example/page", "Sec-Fetch-Dest": "image", "Sec-Fetch-Site": "cross-site"},
        {"Referer": "http://localhost:8080/", "Sec-Fetch-Dest": "image", "Sec-Fetch-Site": "cross-site"},
        {"Referer": "http://127.0.0.1:1/", "Sec-Fetch-Dest": "image", "Sec-Fetch-Site": "same-site"},
        {"Sec-Fetch-Dest": "image", "Sec-Fetch-Site": "cross-site"},
    ]
    for hdrs in denied_headers:
        st, h, body = _req(port, "GET", path, hdrs)
        assert st == 403, (hdrs, st)
        assert json.loads(body)["code"] == "forbidden" and _PNG not in body

    # Metadata JSON endpoint stays closed to cross-site fetch from non-viewer origins.
    st, _, _ = _req(port, "GET", "/api/prompt-images?id=sid-img", {"Sec-Fetch-Site": "cross-site"})
    assert st == 403


def test_same_origin_cache_busting_headers_untouched(image_server) -> None:
    # Sanity: standard library fetch works for a local viewer.
    port, path = image_server
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}") as r:
        assert r.status == 200 and r.headers["Cross-Origin-Resource-Policy"] == "same-origin"


def test_serve_bind_never_performs_reverse_dns_lookup(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("AGENTPLAY_HOME", str(tmp_path))

    def _forbid(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("serve() must not perform reverse-DNS / FQDN lookups at bind time")

    monkeypatch.setattr(socket, "getfqdn", _forbid)
    monkeypatch.setattr(socket, "gethostbyaddr", _forbid)
    monkeypatch.setattr(socket, "gethostbyname_ex", _forbid)

    httpd = serve(0, store=Store(base=tmp_path))
    try:
        port = httpd.server_address[1]
        assert port > 0
        assert httpd.server_port == port
        assert httpd.server_name == "127.0.0.1"
        t = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        t.start()
        st, _, body = _req(port, "GET", "/api/status")
        assert st == 200 and json.loads(body)
        httpd.shutdown()
        t.join(timeout=5)
    finally:
        httpd.server_close()
