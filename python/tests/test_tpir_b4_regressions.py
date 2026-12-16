"""Regression for round-08 / N-15.

What actually happened: a client that sent a request body to a *rejected* endpoint
(the 403 paths return before any read, and GET never reads a body at all) would
sometimes lose the response entirely:

    ConnectionAbortedError: [WinError 10053]   (client, reading the status line)

Measured before the fix, one loop against a live server: failed at request 36 of 400
(fast loop) and at round 159 of 300 (one server per round). After the fix: 600 and
220 rounds respectively, zero failures. The reproduction harness lives outside the
suite, because a timing race is not something a unit test should sleep on.

The invariant the fix introduces, and the one these tests pin: by the time a request
is dispatched, its body has been read off the socket. The third test guards the other
direction -- the drain must hand the bytes to the endpoint, not swallow them.
"""

from __future__ import annotations

import socket
from typing import Any

from agentplay import server as server_mod


class _Probe(server_mod._Handler):
    """Handle exactly one request: no accept loop, and no socket teardown."""

    def handle(self) -> None:
        return

    def finish(self) -> None:
        return


def _fake_server(tmp_path) -> Any:
    class Fake:
        server_address = ("127.0.0.1", 7317)
        store = None
        static = None

    Fake.store = server_mod.Store(tmp_path)
    return Fake()


def _handle(raw: bytes, tmp_path) -> tuple[Any, bytes]:
    srv_sock, cli_sock = socket.socketpair()
    try:
        cli_sock.sendall(raw)
        handler = _Probe(srv_sock, ("127.0.0.1", 12345), _fake_server(tmp_path))
        handler.handle_one_request()
        return handler, b""
    finally:
        srv_sock.close()
        cli_sock.close()


def _request(method: str, path: str, *, origin: str | None, body: bytes = b"",
             content_type: str | None = None) -> bytes:
    head = [f"{method} {path} HTTP/1.0", "Host: localhost"]
    if origin is not None:
        head.append(f"Origin: {origin}")
    if content_type is not None:
        head.append(f"Content-Type: {content_type}")
    if body:
        head.append(f"Content-Length: {len(body)}")
    return ("\r\n".join(head) + "\r\n\r\n").encode() + body


def test_a_rejected_request_has_its_body_read_before_dispatch(tmp_path):
    """GET never reads a body and the 403 path returns before any read: the socket
    must not be closed with those bytes still unread."""
    handler, _ = _handle(_request("GET", "/api/status", origin="http://a]b", body=b"{}"), tmp_path)
    assert handler._body == b"{}", "the request body was left unread (RST risk on close)"


def test_a_rejected_post_has_its_body_read_before_the_origin_check(tmp_path):
    """POST reads its body only after the origin check, so a 403 used to skip the read."""
    handler, _ = _handle(_request("POST", "/api/account", origin="http://a]b", body=b'{"a":1}'), tmp_path)
    assert handler._body == b'{"a":1}'


def test_an_accepted_post_still_sees_its_body(tmp_path, monkeypatch):
    """End to end: the drain must hand the payload to the endpoint, not swallow it.

    A real server here, not the socket probe: this path is deterministic, so a
    roundtrip is the honest way to ask "did the endpoint get the bytes".
    """
    import http.client
    import json
    import threading

    from agentplay.server import serve
    from agentplay.store import Store

    home = tmp_path / "sm"
    monkeypatch.setenv("AGENTPLAY_HOME", str(home))
    srv = serve(0, store=Store(home))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        payload = json.dumps({"action": "skip"}).encode()
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request("POST", "/api/account", body=payload,
                         headers={"Origin": f"http://127.0.0.1:{port}",
                                  "Content-Type": "application/json"})
            resp = conn.getresponse()
            body = json.loads(resp.read())
        finally:
            conn.close()
    finally:
        srv.shutdown()
        srv.server_close()

    assert resp.status == 200, (resp.status, body)
    assert body.get("success") is True, body


def test_a_body_that_never_arrives_does_not_stall_the_handler(tmp_path, monkeypatch):
    """N-19, found by edge-probing this very fix: a client that declares 100 bytes and
    sends 10 used to get no response at all for 15 s (the handler timeout), holding a
    connection slot the whole time. The pre-read must be bounded instead.
    """
    import socket
    import threading
    import time

    from agentplay.server import serve
    from agentplay.store import Store

    home = tmp_path / "sm"
    monkeypatch.setenv("AGENTPLAY_HOME", str(home))
    srv = serve(0, store=Store(home))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    start = time.perf_counter()
    try:
        sock = socket.create_connection(("127.0.0.1", port), timeout=20)
        try:
            sock.sendall(
                b"POST /api/account HTTP/1.0\r\nHost: localhost\r\n"
                b"Origin: http://evil.example\r\nContent-Type: application/json\r\n"
                b"Content-Length: 100\r\n\r\n0123456789"
            )
            sock.settimeout(10)
            response = sock.recv(4096)
        finally:
            sock.close()
    finally:
        srv.shutdown()
        srv.server_close()
    elapsed = time.perf_counter() - start

    assert response, "the server never answered a truncated body"
    assert elapsed < 5, f"handler stalled for {elapsed:.1f}s on a truncated body"

def test_a_body_that_arrives_in_a_second_segment_still_gets_an_answer(tmp_path, monkeypatch):
    """The black-box guard the assertion set was missing (N-20).

    A real client sends the body in its own segment (`http.client.endheaders(body)`).
    When those bytes land after the server has finished the request, the stack answers
    with RST and the response is destroyed. Catching that needs a gap, not a bigger
    `_body`: with the pre-read limit set to MAX_BODY instead of 64 KiB, every attempt
    here loses its answer while the four `_body` assertions stay green.
    """
    import socket
    import threading
    import time

    from agentplay.server import serve
    from agentplay.store import Store

    home = tmp_path / "sm"
    monkeypatch.setenv("AGENTPLAY_HOME", str(home))
    srv = serve(0, store=Store(home))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    crlf = chr(13) + chr(10)

    lost = []
    # Two sizes on purpose: 2 bytes is the ordinary case, 5000 is above MAX_BODY.
    # A rejection path does not care how big the body is, so the drain must cover both;
    # tying the pre-read limit to MAX_BODY keeps 2 bytes working and quietly loses 5000.
    bodies = [b"{}", b"x" * 5000]
    try:
        for body in bodies:
            head = crlf.join([
                "GET /api/status HTTP/1.0",
                "Host: localhost",
                "Origin: http://a]b",
                f"Content-Length: {len(body)}",
                "", "",
            ]).encode()
            for _ in range(6):
                sock = socket.create_connection(("127.0.0.1", port), timeout=5)
                try:
                    sock.sendall(head)
                    time.sleep(0.02)      # the body arrives after the headers
                    sock.sendall(body)
                    sock.settimeout(3)
                    if not sock.recv(4096).startswith(b"HTTP/1."):
                        lost.append(f"empty@{len(body)}")
                except OSError as exc:
                    lost.append(f"{type(exc).__name__}@{len(body)}")
                finally:
                    sock.close()
    finally:
        srv.shutdown()
        srv.server_close()

    assert not lost, f"{len(lost)}/12 responses lost to a second-segment body: {lost}"
