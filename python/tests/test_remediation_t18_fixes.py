"""Regression tests for T18: verb option-value redaction, real socket port binding, build exit code, browser fallback."""

from __future__ import annotations

import http.client
import json
import os
import socket
import threading
from pathlib import Path

import pytest

from agentplay import builder, cli, pipeline
from agentplay._builder_shell import _shell_verb
from agentplay.server import serve
from agentplay.store import Store


@pytest.mark.parametrize(
    ("cmd", "expected"),
    [
        ("git -C customersecret log", "git log"),
        ("git --git-dir privategitdir status", "git status"),
        ("kubectl -n prod-database get pods", "kubectl get"),
        ("kubectl --namespace prodns describe pod p1", "kubectl describe"),
        ("kubectl --context prodctx get pods", "kubectl get"),
        ("npm --prefix mysecretpkg install", "npm install"),
        ("npm -g install typescript", "npm install"),
        ("pnpm --dir myprojsecret test", "pnpm test"),
        ("gh -R secretrepo pr list", "gh pr"),
        ("gh --repo secretrepo issue list", "gh issue"),
        ("docker --context prodctx ps", "docker ps"),
        ("docker -H tcp://127.0.0.1:2375 ps", "docker ps"),
        ("uv --directory myprojsecret run pytest", "uv run"),
        ("aws --region us-east-1 s3 ls", "aws s3"),
        ("make -C mysecretdir test", "make test"),
        ("cargo --target-dir targetsecret build", "cargo build"),
        ("go -C goprojsecret test ./...", "go test"),
        # Unknown value-taking long option in between: never leak its value as subcommand.
        ("docker --futurevalopt topsecretvalue ps", "docker"),
        # Positive controls: ordinary commands keep their documented verb.
        ("git log --oneline", "git log"),
        ("git --no-pager log", "git log"),
        ("gh pr view 142", "gh pr"),
        ("npm run build", "npm run"),
        ("npm test", "npm test"),
        ("kubectl get pods -n kube-system", "kubectl get"),
        ("docker ps", "docker ps"),
        ("pytest -q", "pytest"),
    ],
)
def test_shell_verb_never_includes_option_values(cmd: str, expected: str) -> None:
    assert _shell_verb(cmd) == expected


def test_built_maps_do_not_leak_flag_values_across_path_modes(tmp_path: Path) -> None:
    secret_words = ["customersecret", "proddatabase", "mysecretpkg", "prodctx", "secretrepo"]
    lines = [
        json.dumps(
            {
                "type": "user",
                "uuid": "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
                "sessionId": "s-verb",
                "timestamp": "2026-09-01T00:00:00Z",
                "message": {"role": "user", "content": "run checks"},
            }
        )
    ]
    cmds = [
        "git -C customersecret log",
        "kubectl -n proddatabase get pods",
        "npm --prefix mysecretpkg install",
        "docker --context prodctx ps",
        "gh -R secretrepo pr list",
    ]
    for i, c in enumerate(cmds):
        uid = f"bbbbbbbb-1111-4111-8111-00000000000{i}"
        lines.append(
            json.dumps(
                {
                    "type": "assistant",
                    "uuid": uid,
                    "sessionId": "s-verb",
                    "timestamp": f"2026-09-01T00:00:{i + 1:02d}Z",
                    "message": {
                        "id": f"m{i}",
                        "model": "claude-sonnet-4-5",
                        "role": "assistant",
                        "content": [{"type": "tool_use", "id": f"t{i}", "name": "Bash", "input": {"command": c}}],
                        "usage": {"input_tokens": 5, "output_tokens": 2},
                    },
                }
            )
        )
        lines.append(
            json.dumps(
                {
                    "type": "user",
                    "uuid": f"cccccccc-1111-4111-8111-00000000000{i}",
                    "sessionId": "s-verb",
                    "timestamp": f"2026-09-01T00:00:{i + 1:02d}Z",
                    "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"t{i}", "content": "ok"}]},
                }
            )
        )
    f = tmp_path / "s-verb.jsonl"
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    for mode, kwargs in [
        ("relative", {}),
        ("dirs_only", {}),
        ("hashed", {"hmac_key": b"k" * 32}),
    ]:
        doc = builder.build_claude_code_map(f, path_mode=mode, **kwargs)
        verbs = [e["verb"] for e in doc["events"] if "verb" in e]
        assert verbs, f"expected verb-bearing events in {mode} mode"
        for w in secret_words:
            assert all(w not in v for v in verbs), f"{w} leaked into verb list {verbs} in {mode}"
        # Non-path option values must not appear anywhere in the serialized map.
        ser = json.dumps(doc, ensure_ascii=False)
        for w in ("proddatabase", "mysecretpkg", "prodctx", "secretrepo"):
            assert w not in ser, f"{w} leaked somewhere in {mode} map JSON"


def test_two_serve_instances_never_share_same_port(tmp_path: Path) -> None:
    st1 = Store(tmp_path / "s1")
    st2 = Store(tmp_path / "s2")
    srv1 = serve(port=0, store=st1)
    srv2 = None
    started: list = []
    threads: list[threading.Thread] = []
    try:
        p1 = srv1.server_address[1]
        srv2 = serve(port=p1, store=st2)
        p2 = srv2.server_address[1]
        for srv in (srv1, srv2):
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            threads.append(t)
            started.append(srv)
        assert p2 != p1, f"second server rebound identical port {p1}"
        for p in (p1, p2):
            conn = http.client.HTTPConnection("127.0.0.1", p, timeout=5)
            try:
                conn.request("GET", "/api/status")
                resp = conn.getresponse()
                assert resp.status == 200
                body = json.loads(resp.read())
                assert body.get("success") is True
            finally:
                conn.close()
    finally:
        for srv in started:
            srv.shutdown()
        for srv in (srv1, srv2):
            if srv is not None:
                srv.server_close()
        for t in threads:
            t.join(timeout=5)


def test_foreign_socket_without_reuse_forces_free_port(tmp_path: Path) -> None:
    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv = None
    try:
        blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        busy_port = blocker.getsockname()[1]
        srv = serve(port=busy_port, store=Store(tmp_path / "store"))
        assert srv.server_address[1] != busy_port
    finally:
        if srv is not None:
            srv.server_close()
        blocker.close()


@pytest.mark.skipif(os.name != "nt", reason="Windows EACCES port-in-use simulation")
def test_windows_10013_bind_conflict_falls_back_to_free_port(tmp_path: Path, monkeypatch) -> None:
    import agentplay.server as smod

    real_server = smod._Server
    calls = {"n": 0}

    def flaky_server(addr, handler):
        calls["n"] += 1
        if calls["n"] == 1:
            err = PermissionError(13, "Permission denied")
            err.winerror = 10013
            err.errno = 13
            raise err
        return real_server(addr, handler)

    monkeypatch.setattr(smod, "_Server", flaky_server)
    srv = serve(port=45678, store=Store(tmp_path / "s"))
    try:
        assert srv.server_address[1] != 45678
    finally:
        srv.server_close()


def test_non_port_oserror_still_surfaces(tmp_path: Path, monkeypatch) -> None:
    import agentplay.server as smod

    def denied(addr, handler):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(smod, "_Server", denied)
    with pytest.raises(PermissionError):
        serve(port=45678, store=Store(tmp_path / "s"))


def test_main_build_exit_code_reflects_failures(monkeypatch, capsys) -> None:
    monkeypatch.setattr(pipeline, "build_all", lambda *a, **kw: pipeline.BuildReport(built=2, failed=1, errors=["boom"]))
    rc = cli.main(["build", "--json", "--agents", "codex"])
    out = capsys.readouterr().out
    parsed = json.loads(out)
    assert parsed["failed"] == 1
    assert rc == 1

    monkeypatch.setattr(pipeline, "build_all", lambda *a, **kw: pipeline.BuildReport(built=2, failed=0, skipped=3))
    rc2 = cli.main(["build", "--json", "--agents", "codex"])
    capsys.readouterr()
    assert rc2 == 0, "normal filtered skips without build failures must still exit 0"


def test_browser_open_failure_prints_manual_and_ssh_hint(monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli.webbrowser, "open", lambda url: False)
    assert hasattr(cli, "_open_browser"), "expected helper _open_browser for browser launch fallback"
    cli._open_browser("http://127.0.0.1:7432/", 7432)
    err = capsys.readouterr().err
    assert "http://127.0.0.1:7432/" in err and "ssh -L" in err
