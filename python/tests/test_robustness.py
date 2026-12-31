"""Malformed input and races that must degrade to a clean answer, never a crash."""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import socket
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from agentplay import builder, cli, discover, hook_detail, pipeline
from agentplay import prompt_images as pi
from agentplay import server as server_mod
from agentplay.server import serve
from agentplay.store import Store

# ---------------------------------------------------------------- prompt text


def _user(n: int, content: Any) -> str:
    rec = {"type": "user", "timestamp": f"2026-09-10T01:00:{n:02d}Z", "sessionId": "s",
           "message": {"role": "user", "content": content}}
    return json.dumps(rec) + "\n"


BAD_TEXT = [{"type": "text", "text": None}, {"type": "text", "text": 7}, {"type": "text"}]


def _transcript(tmp_path: Path) -> Path:
    f = tmp_path / "s.jsonl"
    f.write_text(
        _user(1, [{"type": "text", "text": "first"}, *BAD_TEXT])
        + _user(2, BAD_TEXT)
        + _user(3, "third")
    )
    return f


def test_user_turns_skip_non_string_text_blocks(tmp_path) -> None:
    with open(_transcript(tmp_path), encoding="utf-8") as fh:
        turns = builder.user_turns(fh)
    assert [text for _, _, text in turns] == ["first", "third"]


def test_claude_code_map_survives_non_string_text_blocks(tmp_path) -> None:
    doc = builder.build_claude_code_map(_transcript(tmp_path))
    assert sum(1 for e in doc["events"] if e["kind"] == "user") == 2


def test_local_task_titles_survive_non_string_text_blocks(tmp_path) -> None:
    c = discover.Candidate("s", "claude-code", str(_transcript(tmp_path)), 0.0)
    assert discover.local_task_titles(c) == ["first", "third"]


def test_first_prompt_title_ignores_non_string_text_blocks(tmp_path) -> None:
    f = tmp_path / "t.jsonl"
    f.write_text(_user(1, [*BAD_TEXT, {"type": "text", "text": "real prompt"}]))
    c = discover.Candidate("s", "claude-code", str(f), 0.0)
    assert discover.local_title(c) == "real prompt"


def test_first_prompt_title_ignores_compact_summary(tmp_path) -> None:
    f = tmp_path / "compact.jsonl"
    summary = {
        "type": "user",
        "timestamp": "2026-09-10T01:00:00Z",
        "sessionId": "s",
        "isCompactSummary": True,
        "message": {"role": "user", "content": "compacted summary, not a prompt"},
    }
    real = {
        "type": "user",
        "timestamp": "2026-09-10T01:00:01Z",
        "sessionId": "s",
        "message": {"role": "user", "content": "real prompt"},
    }
    f.write_text(json.dumps(summary) + "\n" + json.dumps(real) + "\n")
    c = discover.Candidate("s", "claude-code", str(f), 0.0)
    assert discover.local_title(c) == "real prompt"
    assert discover.local_task_titles(c) == ["real prompt"]


def test_claude_code_map_survives_scalar_content_and_bad_tool_fields(tmp_path) -> None:
    f = tmp_path / "bad.jsonl"
    assistant = {
        "type": "assistant",
        "timestamp": "2026-09-10T01:00:02Z",
        "sessionId": "s",
        "cwd": 123,
        "message": {
            "id": "m-bad",
            "model": "claude-opus-5",
            "role": "assistant",
            "content": [
                {"type": "tool_use", "id": "t1", "name": "Read", "input": "not-a-dict"},
                {"type": "tool_use", "id": "t2", "name": "Read", "input": {"file_path": 42}},
            ],
        },
    }
    scalar = {
        "type": "assistant",
        "timestamp": "2026-09-10T01:00:03Z",
        "sessionId": "s",
        "message": {"id": "m-scalar", "model": "claude-opus-5", "content": 5},
    }
    f.write_text(_user(1, "hi") + json.dumps(assistant) + "\n" + json.dumps(scalar) + "\n")
    doc = builder.build_claude_code_map(f)
    assert any(e.get("tool") == "Read" for e in doc["events"])


def test_rule_helpers_tolerate_non_string_and_non_dict_fields() -> None:
    from agentplay._builder_rules import classify, file_ops

    assert classify("Read", {"file_path": 123}, 456) == ("read", [], "read", None)
    assert classify("Bash", "not-a-dict", 456) == ("exec", [], "hit", "sh")
    assert file_ops("Read", {"file_path": 123}, 456) == {}
    assert file_ops("Bash", {"command": ["echo", "x"], "workdir": 123}, None) == {}


def test_store_survives_bad_source_mtime_and_mixed_sort_types(tmp_path) -> None:
    store = Store(tmp_path)
    store.put({"session": {"id": "s1"}}, {"sourceMtime": "not-a-number"})
    assert store.is_fresh("s1", 1.0) is False

    other = tmp_path / "mixed"
    other.mkdir()
    (other / "index.json").write_text(
        json.dumps({"version": 1, "sessions": {
            "a": {"startedAt": 123, "key": "a-0000000000"},
            "b": {"startedAt": "2026-01-01T00:00:00Z", "key": "b-0000000000"},
        }}),
        encoding="utf-8",
    )
    rows = Store(other).rows()
    assert [r.get("startedAt") for r in rows] == ["2026-01-01T00:00:00Z", 123]


def test_index_skips_a_file_that_disappears_during_the_walk(tmp_path, monkeypatch) -> None:
    from agentplay._core.ingestion.coding_agent._sources.local.source import LocalSource

    home = tmp_path / ".claude"
    slug = home / "projects" / "-repo"
    slug.mkdir(parents=True)
    (slug / "vanishing.jsonl").write_text('{"type":"user"}\n', encoding="utf-8")
    source = LocalSource(claude_code_homes=[home], codex_homes=[])

    def vanish(*_args, **_kwargs):
        raise FileNotFoundError("moved by the agent")

    monkeypatch.setattr(source, "_index_cc_file", vanish)
    assert source.discover_sessions() == []
    assert source.discovery_stats()["claude-code"]["skipped"] == {"empty_or_unreadable": 1}



# ---------------------------------------------------------------- store.index


def test_index_is_never_none_when_another_thread_invalidates_it(tmp_path, monkeypatch) -> None:
    st = Store(tmp_path)
    real = st._disk_stamp

    def invalidating() -> tuple[int, int] | None:
        st._index = None  # what `reload_if_changed` does from another thread
        return real()

    monkeypatch.setattr(st, "_disk_stamp", invalidating)
    for _ in range(50):
        st._index = None
        assert st.index == {}


def test_index_stamp_is_captured_before_reading_the_file(tmp_path, monkeypatch) -> None:
    """A concurrent writer must not have its new stamp mistaken for our loaded state."""
    (tmp_path / "index.json").write_text(
        json.dumps({"version": 1, "sessions": {"s1": {"startedAt": "2026-01-01T00:00:00Z"}}}),
        encoding="utf-8",
    )
    store = Store(tmp_path)
    calls: list[int] = []

    def fake_stamp() -> tuple[int, int]:
        calls.append(1)
        return (123, 456) if len(calls) == 1 else (999, 999)

    monkeypatch.setattr(store, "_disk_stamp", fake_stamp)
    assert "s1" in store.index
    assert calls == [1]
    assert store._index_stamp == (123, 456)


# ---------------------------------------------------------------- server


@pytest.fixture()
def httpd(tmp_path):
    server = serve(0, store=Store(tmp_path))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


def _request(server, method: str, headers: dict[str, str]) -> tuple[int, Any]:
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.putrequest(method, "/api/account" if method == "POST" else "/api/status", skip_host=True)
    for k, v in headers.items():
        conn.putheader(k, v)
    conn.putheader("Content-Length", "2")
    conn.endheaders(b"{}")
    resp = conn.getresponse()
    body = json.loads(resp.read())
    conn.close()
    return resp.status, body


@pytest.mark.parametrize("host", ["[::1", "[::1:80", "a]b", "localhost:99999", "localhost:abc"])
def test_malformed_host_is_403_json(httpd, host) -> None:
    for method in ("GET", "POST"):
        status, body = _request(httpd, method, {"Host": host})
        assert status == 403
        assert body["code"] == "forbidden"


@pytest.mark.parametrize("origin", ["http://[::1", "http://a]b", "http://localhost:99999"])
def test_malformed_origin_is_403_json(httpd, origin) -> None:
    for method in ("GET", "POST"):
        status, body = _request(httpd, method, {"Host": "localhost", "Origin": origin})
        assert status == 403
        assert body["code"] == "forbidden"


def test_local_host_with_a_valid_port_still_passes(httpd) -> None:
    status, _ = _request(httpd, "GET", {"Host": "localhost:7317"})
    assert status == 200


def _server_request(httpd, method: str, path: str, headers: dict[str, str], body: bytes | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=3)
    try:
        req_headers = {"Host": f"127.0.0.1:{httpd.server_address[1]}", **headers}
        if body is not None:
            req_headers["Content-Length"] = str(len(body))
        conn.request(method, path, body=body, headers=req_headers)
        resp = conn.getresponse()
        payload = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, payload
    finally:
        conn.close()


def test_cors_preflight_and_get_for_allowed_dev_origin(httpd, monkeypatch) -> None:
    origin = "http://localhost:5173"
    monkeypatch.setenv("AGENTPLAY_DEV_ORIGINS", origin)

    status, headers, _ = _server_request(
        httpd,
        "OPTIONS",
        "/api/account",
        {
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert status == 204
    assert headers["access-control-allow-origin"] == origin
    assert "POST" in headers["access-control-allow-methods"]
    assert "Content-Type" in headers["access-control-allow-headers"]
    assert "Origin" in headers["vary"]

    status, headers, _ = _server_request(
        httpd,
        "GET",
        "/api/status",
        {"Origin": origin, "Sec-Fetch-Site": "cross-site"},
    )
    assert status == 200
    assert headers["access-control-allow-origin"] == origin

    status, headers, _ = _server_request(
        httpd,
        "POST",
        "/api/account",
        {"Origin": origin, "Content-Type": "application/json"},
        b'{"action":"unknown"}',
    )
    assert status == 400
    assert headers["access-control-allow-origin"] == origin


def test_cors_is_not_echoed_for_an_untrusted_origin(httpd) -> None:
    status, headers, _ = _server_request(
        httpd,
        "OPTIONS",
        "/api/account",
        {"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
    )
    assert status == 403
    assert "access-control-allow-origin" not in headers


def test_chunked_trailer_drain_is_bounded(httpd) -> None:
    sock = socket.create_connection(("127.0.0.1", httpd.server_address[1]), timeout=3)
    try:
        sock.settimeout(1.5)
        sock.sendall(
            b"GET /api/status HTTP/1.1\r\n"
            b"Host: localhost\r\n"
            b"Transfer-Encoding: chunked\r\n\r\n"
            b"0\r\n"
            + b"X-Trailer: still-sending\r\n" * 200
        )
        data = sock.recv(4096)
        assert data.startswith(b"HTTP/1.")
    finally:
        sock.close()


_THEME = b"document.documentElement.dataset.theme = 'dark';"


@pytest.fixture()
def site(tmp_path, monkeypatch):
    """A server over a stand-in viewer bundle with one inline script, like the real index.html."""
    static = tmp_path / "viewer"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_bytes(b"<!doctype html><script>" + _THEME + b"</script><div id=root></div>")
    (static / "assets" / "app.js").write_text("console.log(1)")
    sibling = tmp_path / "viewer-private"  # shares the bundle dir's name as a prefix
    sibling.mkdir()
    (sibling / "secret.txt").write_text("SECRET")
    monkeypatch.setattr(server_mod, "viewer_root", lambda: static)
    server = serve(0, store=Store(tmp_path / "sm"))
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


def _get(server, path: str, headers: dict[str, str] | None = None, method: str = "GET"):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.request(method, path, headers=headers or {})
    resp = conn.getresponse()
    body = resp.read()
    conn.close()
    return resp.status, resp.headers, body


@pytest.mark.parametrize(("path", "method"), [
    ("/", "GET"), ("/assets/app.js", "GET"), ("/api/status", "GET"), ("/api/nope", "GET"),
    ("/api/status", "PUT"),  # http.server's own 501 page
])
def test_every_response_carries_the_security_headers(site, path, method) -> None:
    _, headers, _ = _get(site, path, method=method)
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["Referrer-Policy"] == "no-referrer"


def test_the_page_csp_allows_only_its_own_inline_script(site) -> None:
    status, headers, body = _get(site, "/")
    assert status == 200 and _THEME in body
    csp = headers["Content-Security-Policy"]
    for directive in ("default-src 'self'", "frame-ancestors 'none'", "base-uri 'none'", "object-src 'none'"):
        assert directive in csp
    digest = base64.b64encode(hashlib.sha256(_THEME).digest()).decode()
    assert f"script-src 'self' 'sha256-{digest}';" in csp
    assert "unsafe-eval" not in csp and "script-src 'self' 'unsafe-inline'" not in csp


def test_json_is_same_origin_only(site) -> None:
    _, headers, _ = _get(site, "/api/status")
    assert headers["Cross-Origin-Resource-Policy"] == "same-origin"
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]


@pytest.mark.parametrize(("site_header", "status"), [
    (None, 200), ("same-origin", 200), ("none", 200), ("same-site", 403), ("cross-site", 403),
])
def test_only_same_origin_fetches_read_the_api(site, site_header, status) -> None:
    headers = {"Sec-Fetch-Site": site_header} if site_header else {}
    assert _get(site, "/api/status", headers)[0] == status
    # A link from anywhere still opens the page itself.
    assert _get(site, "/", headers)[0] == 200


@pytest.mark.parametrize("payload", [b'{"o":1e999}', b'{"o":"x"}', b"[]", b"not json"])
def test_a_bad_cursor_is_400(site, payload) -> None:
    cursor = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    status, _, body = _get(site, f"/api/sessions?cursor={cursor}")
    assert status == 400 and json.loads(body)["code"] == "invalid_input"


def test_a_path_too_long_for_the_filesystem_gets_the_page(site) -> None:
    status, _, body = _get(site, "/" + "a" * 5000)
    assert status == 200 and _THEME in body


def test_static_files_stay_inside_the_bundle(site) -> None:
    status, _, body = _get(site, "/../viewer-private/secret.txt")
    assert status == 200 and b"SECRET" not in body and _THEME in body


def test_server_takes_a_burst_and_drops_a_stalled_client(site) -> None:
    assert site.request_queue_size == 128
    assert server_mod._Handler.timeout == 15
    site.RequestHandlerClass.timeout = 0.2
    stalled = socket.create_connection(("127.0.0.1", site.server_address[1]))
    stalled.sendall(b"GET /api/status HTTP/1.1\r\n")  # and never finishes
    stalled.settimeout(5)
    started = time.monotonic()
    assert stalled.recv(1024) == b""  # the server hung up
    assert time.monotonic() - started < 4
    stalled.close()


def test_store_never_reads_outside_maps(tmp_path) -> None:
    """Non-symlink traversal keys never escape maps/ (must run on every platform)."""
    st = Store(tmp_path)
    st.put({"session": {"id": "s1"}}, {"sessionId": "s1"})
    (tmp_path / "outside.json").write_text('{"leaked": true}')
    assert st.get("s1") == {"session": {"id": "s1"}}
    for key in ("../outside", "/etc/passwd", "a/../../outside-0123456789", None, 7):
        st.index["bad"] = {"sessionId": "bad", "key": key}
        assert st.get("bad") is None


def test_store_never_reads_symlink_outside_maps(tmp_path) -> None:
    """A well-formed index key pointing at a symlink out of maps/ is refused."""
    st = Store(tmp_path)
    st.put({"session": {"id": "s1"}}, {"sessionId": "s1"})
    (tmp_path / "outside.json").write_text('{"leaked": true}')
    link = st.maps_dir / "evil-0123456789.json"
    try:
        link.symlink_to(tmp_path / "outside.json")
    except (OSError, NotImplementedError) as exc:
        # Only symlink-specific assertions skip when Windows lacks symlink privilege.
        pytest.skip(f"symlinks unavailable on this host: {exc}")
    st.index["bad"] = {"sessionId": "bad", "key": "evil-0123456789"}
    assert st.get("bad") is None


# ---------------------------------------------------------------- transcript races


def _png_turn(tmp_path: Path) -> str:
    block = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}}
    f = tmp_path / "t.jsonl"
    f.write_text(_user(1, [{"type": "text", "text": "look"}, block]))
    return str(f)


@pytest.mark.parametrize(
    ("exc", "status"), [(FileNotFoundError(), 410), (PermissionError(), 404)]
)
def test_prompt_images_scan_open_failure_after_stat(tmp_path, monkeypatch, exc, status) -> None:
    path = _png_turn(tmp_path)
    pi._scan.cache_clear()

    def boom(*_a, **_k):
        raise exc

    monkeypatch.setattr("builtins.open", boom)
    with pytest.raises(pi.Unavailable) as e:
        pi.list_images(path)
    assert e.value.status == status


@pytest.mark.parametrize(
    ("exc", "status"), [(FileNotFoundError(), 410), (PermissionError(), 404)]
)
def test_prompt_image_read_open_failure_after_scan(tmp_path, monkeypatch, exc, status) -> None:
    path = _png_turn(tmp_path)
    pi.list_images(path)  # warm the scan cache

    def boom(*_a, **_k):
        raise exc

    monkeypatch.setattr("builtins.open", boom)
    with pytest.raises(pi.Unavailable) as e:
        pi.read_image(path, 1, 0)
    assert e.value.status == status


def test_hook_detail_unreadable_transcript_is_404(tmp_path, monkeypatch) -> None:
    f = tmp_path / "t.jsonl"
    f.write_text("{}\n")
    hook_detail._scan.cache_clear()

    def boom(*_a, **_k):
        raise PermissionError

    monkeypatch.setattr("builtins.open", boom)
    with pytest.raises(hook_detail.Unavailable) as e:
        hook_detail.read_hook_detail(str(f), "u")
    assert e.value.status == 404


# ---------------------------------------------------------------- cli -v


def _report(**kw: Any) -> pipeline.BuildReport:
    base = {"found": 1, "built": 0, "unchanged": 0, "skipped": 0, "failed": 1, "seconds": 0.0,
            "errors": ["s1: boom"]}
    return pipeline.BuildReport(**{**base, **kw})


@pytest.mark.parametrize("argv", [["-v", "build"], ["build", "-v"], ["build", "--verbose"]])
def test_verbose_is_accepted_before_or_after_the_subcommand(monkeypatch, capsys, argv) -> None:
    monkeypatch.setattr(cli.pipeline, "build_all", lambda **_kw: _report())
    monkeypatch.setattr(cli, "_configure_logging", lambda verbose: None)
    assert cli.main(argv) == 1  # failed build reports non-zero; -v controls error detail text
    assert "s1: boom" in capsys.readouterr().out


def test_failures_are_hidden_without_verbose(monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli.pipeline, "build_all", lambda **_kw: _report())
    monkeypatch.setattr(cli, "_configure_logging", lambda verbose: None)
    assert cli.main(["build"]) == 1
    captured = capsys.readouterr()
    # Error details stay out of the human stdout summary, but a bounded stderr
    # digest points the user at them (and at -v).
    assert "s1: boom" not in captured.out
    assert "s1: boom" in captured.err
    assert "-v" in captured.err


def test_build_non_verbose_stderr_shows_first_three_errors_only(monkeypatch, capsys) -> None:
    errors = [f"s{i}: failure MARKER-{i}" for i in range(4)]
    errors[3] = "s3: failure FOURTH-UNIQUE-MARKER"
    rep = _report(found=4, failed=4, errors=errors)
    monkeypatch.setattr(cli.pipeline, "build_all", lambda **_kw: rep)
    monkeypatch.setattr(cli, "_configure_logging", lambda verbose: None)
    assert cli.main(["build"]) == 1
    captured = capsys.readouterr()
    for i in range(3):
        assert f"MARKER-{i}" in captured.err
    assert "FOURTH-UNIQUE-MARKER" not in captured.err
    assert "1 more" in captured.err or "4 total" in captured.err
    assert "-v" in captured.err
    assert "FOURTH-UNIQUE-MARKER" not in captured.out and "MARKER-0" not in captured.out
    assert "4 failed" in captured.out


def test_build_non_verbose_stderr_hint_without_overflow(monkeypatch, capsys) -> None:
    rep = _report(failed=2, errors=["s1: E1", "s2: E2"])
    monkeypatch.setattr(cli.pipeline, "build_all", lambda **_kw: rep)
    monkeypatch.setattr(cli, "_configure_logging", lambda verbose: None)
    assert cli.main(["build"]) == 1
    captured = capsys.readouterr()
    assert "E1" in captured.err and "E2" in captured.err
    assert "more failure" not in captured.err
    assert "-v" in captured.err


def test_build_verbose_prints_all_errors_to_stdout(monkeypatch, capsys) -> None:
    errors = [f"err-detail-{i}" for i in range(4)]
    rep = _report(failed=4, errors=errors)
    monkeypatch.setattr(cli.pipeline, "build_all", lambda **_kw: rep)
    monkeypatch.setattr(cli, "_configure_logging", lambda verbose: None)
    assert cli.main(["build", "-v"]) == 1
    captured = capsys.readouterr()
    for e in errors:
        assert e in captured.out
    assert "!" not in captured.err


def test_build_json_stdout_stays_pure_json_with_stderr_digest(monkeypatch, capsys) -> None:
    errors = [f"json-error-{i}" for i in range(4)]
    rep = _report(found=4, failed=4, errors=errors)
    monkeypatch.setattr(cli.pipeline, "build_all", lambda **_kw: rep)
    monkeypatch.setattr(cli, "_configure_logging", lambda verbose: None)
    assert cli.main(["build", "--json"]) == 1
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["failed"] == 4 and data["errors"] == errors
    assert "json-error-0" in captured.err and "json-error-3" not in captured.err


def test_static_assets_cache_immutable_and_html_revalidates(tmp_path, monkeypatch) -> None:
    import agentplay.server as srv

    root = tmp_path / "viewer"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("<html><script>1</script></html>", encoding="utf-8")
    (root / "assets" / "a.js").write_text("console.log(1)", encoding="utf-8")
    monkeypatch.setattr(srv, "viewer_root", lambda: root)
    server = srv.serve(0, store=Store(tmp_path / "store"))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
        try:
            conn.request("GET", "/assets/a.js")
            r = conn.getresponse()
            body = r.read()
            etag = r.getheader("ETag")
            assert r.status == 200 and body == b"console.log(1)"
            assert "immutable" in (r.getheader("Cache-Control") or "") and etag

            conn.request("GET", "/assets/a.js", headers={"If-None-Match": etag})
            r = conn.getresponse()
            r.read()
            assert r.status == 304 and r.getheader("ETag") == etag

            conn.request("GET", "/")
            r = conn.getresponse()
            r.read()
            assert r.status == 200
            assert "no-cache" in (r.getheader("Cache-Control") or "")
            assert r.getheader("ETag")
        finally:
            conn.close()
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------- store concurrency


def test_save_index_merges_rows_written_by_another_store(tmp_path) -> None:
    base = tmp_path / "store"
    a, b = Store(base), Store(base)
    assert a.index == {} and b.index == {}  # both loaded before either save
    a.put({"session": {"id": "s-a"}}, {"sessionId": "s-a"})
    a.save_index()
    b.put({"session": {"id": "s-b"}}, {"sessionId": "s-b"})
    b.save_index()
    assert set(Store(base).index) == {"s-a", "s-b"}


def test_concurrent_saves_from_separate_stores_keep_every_row(tmp_path) -> None:
    base = tmp_path / "store"
    n = 8
    stores = [Store(base) for _ in range(n)]
    for st in stores:
        assert st.index == {}
    for i, st in enumerate(stores):
        st.put({"session": {"id": f"s-{i}"}}, {"sessionId": f"s-{i}"})
    barrier = threading.Barrier(n)
    errors: list[BaseException] = []

    def save(st: Store) -> None:
        try:
            barrier.wait(timeout=5)
            st.save_index()
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=save, args=(st,)) for st in stores]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    assert not errors
    assert set(Store(base).index) == {f"s-{i}" for i in range(n)}


def test_lazy_index_load_is_safe_under_concurrent_threads(tmp_path) -> None:
    base = tmp_path / "store"
    seed = Store(base)
    seed.put({"session": {"id": "s1"}}, {"sessionId": "s1"})
    seed.save_index()
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            for _ in range(25):
                st = Store(base)
                st._index = None  # force the lazy load path repeatedly
                assert "s1" in st.index
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    assert not errors
