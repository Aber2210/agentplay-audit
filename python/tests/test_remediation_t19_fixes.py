"""T19 regression tests: exact incremental freshness, import/zod alignment, totals fill, export modes, package checks."""

from __future__ import annotations

import gzip
import http.client
import importlib.util
import json
import os
import re
import shutil
import subprocess
import threading
import zipfile
from pathlib import Path

import pytest

from agentplay import __version__, builder, cli, pipeline
from agentplay.server import serve
from agentplay.store import Store


def _write_codex_session(home: Path, sid: str, prompt: str, ts: str = "2026-09-01T00:00:01Z") -> Path:
    sess_dir = home / "sessions" / "2026" / "09" / "01"
    sess_dir.mkdir(parents=True, exist_ok=True)
    f = sess_dir / f"rollout-2026-09-01T00-00-01-{sid}.jsonl"
    rows = [
        {"type": "session_meta", "timestamp": ts, "payload": {"id": sid, "cwd": "/repo", "originator": "codex_cli_rs"}},
        {"type": "response_item", "timestamp": ts, "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": prompt}]}},
        {"type": "response_item", "timestamp": "2026-09-01T00:00:02Z", "payload": {"type": "function_call", "call_id": "c1", "name": "shell", "arguments": json.dumps({"command": ["pytest"]})}},
        {"type": "response_item", "timestamp": "2026-09-01T00:00:03Z", "payload": {"type": "function_call_output", "call_id": "c1", "output": "1 passed"}},
    ]
    f.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return f


def test_is_fresh_exact_mtime_and_build_revision(tmp_path: Path) -> None:
    st = Store(tmp_path)
    rev = builder.MAP_BUILD_REVISION
    st.put({"session": {"id": "sf", "pathMode": "relative"}}, {"sessionId": "sf", "sourceMtime": 1000.0, "builtWith": __version__, "buildRevision": rev, "pathMode": "relative"})
    assert st.is_fresh("sf", 1000.0, built_with=__version__, path_mode="relative", build_revision=rev) is True
    assert st.is_fresh("sf", 1000.3, built_with=__version__, path_mode="relative", build_revision=rev) is False
    assert st.is_fresh("sf", 999.7, built_with=__version__, path_mode="relative", build_revision=rev) is False
    assert st.is_fresh("sf", 1000.0, built_with=__version__, path_mode="relative", build_revision=rev + 1) is False
    # Legacy row without buildRevision migrates via one rebuild.
    st.index["sf"].pop("buildRevision")
    assert st.is_fresh("sf", 1000.0, built_with=__version__, path_mode="relative", build_revision=rev) is False


def test_incremental_build_rebuilds_small_mtime_append_and_revision_bump(tmp_path: Path, monkeypatch) -> None:
    home = tmp_path / "codex-home"
    f = _write_codex_session(home, "11111111-2222-4333-8444-555555555555", "first")
    monkeypatch.setenv("AGENTPLAY_CODEX_HOMES", str(home))
    monkeypatch.setenv("AGENTPLAY_HOME", str(tmp_path / "store"))
    monkeypatch.setenv("AGENTPLAY_NO_NETWORK", "1")

    rep1 = pipeline.build_all(agents={"codex"}, titles=False)
    assert rep1.built == 1 and rep1.failed == 0
    assert rep1.unchanged == 0

    # Same version and no file change: second run must be fresh (no float roundtrip loop).
    rep2 = pipeline.build_all(agents={"codex"}, titles=False)
    assert rep2.built == 0 and rep2.unchanged == 1

    # Append within old 0.5s mtime tolerance and advance mtime by exactly 0.3s.
    st_mtime = f.stat().st_mtime
    with f.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "response_item", "timestamp": "2026-09-01T00:00:04Z", "payload": {"type": "function_call", "call_id": "c2", "name": "shell", "arguments": json.dumps({"command": ["git status"]})}}) + "\n")
    os.utime(f, (st_mtime + 0.3, st_mtime + 0.3))

    rep3 = pipeline.build_all(agents={"codex"}, titles=False)
    assert rep3.built == 1 and rep3.unchanged == 0, f"0.3s mtime change must rebuild, got {rep3}"

    # Bump MAP_BUILD_REVISION without changing __version__: stale maps rebuild once.
    monkeypatch.setattr(builder, "MAP_BUILD_REVISION", builder.MAP_BUILD_REVISION + 1)
    rep4 = pipeline.build_all(agents={"codex"}, titles=False)
    assert rep4.built == 1 and rep4.unchanged == 0
    rep5 = pipeline.build_all(agents={"codex"}, titles=False)
    assert rep5.built == 0 and rep5.unchanged == 1


def _base_map() -> dict:
    return {
        "schema": "agentplay/v1",
        "session": {"id": "local:test:t19", "startedAt": "2026-09-01T00:00:00Z"},
        "totals": {"calls": 1, "requests": 0, "subagents": 0, "errors": 0, "filesTouched": 1, "costUsd": 0.0, "tokens": 0, "userTurns": 0},
        "repos": [{"id": "r0", "name": "acme", "remote": "https://github.com/acme/api"}],
        "files": [{"id": 0, "repo": "r0", "path": "src/a.py", "reads": 1, "edits": 0, "hits": 0}],
        "prs": [{"provider": "github", "repo": "acme/api", "number": 1, "url": "https://github.com/acme/api/pull/1", "seq": 0}],
        "events": [{"seq": 0, "t": 0, "kind": "read", "tool": "Read", "targets": [{"file": 0, "touch": "read"}]}],
    }


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["files"][0].update(id="notint"),
        lambda d: d["files"][0].update(id=1.5),
        lambda d: d["events"][0].update(t=-50),
        lambda d: d["events"][0].update(targets="not-an-array"),
        lambda d: d["events"][0].update(targets=None),
        lambda d: d["events"][0].update(targets=[{"touch": "explode"}]),
        lambda d: d["totals"].update(errorsBySource="corrupted"),
        lambda d: d["totals"].update(errorsBySource=None),
        lambda d: d["totals"].update(errorsByClass=None),
        lambda d: d.__setitem__("prs", [{"provider": "github", "number": 1, "url": 123, "seq": 0}]),
        lambda d: d["session"].update(skippedLines=-1),
        lambda d: d["session"].update(models=None),
        lambda d: d["session"].update(durationMs="fast"),
    ],
)
def test_import_rejects_shapes_viewer_zod_rejects(tmp_path: Path, monkeypatch, mutate) -> None:
    doc = _base_map()
    mutate(doc)
    assert cli._import_shape_problem(doc) is not None, f"shape problem not caught: {doc}"
    f = tmp_path / "bad.json"
    f.write_text(json.dumps(doc), encoding="utf-8")
    home = tmp_path / "home"
    monkeypatch.setenv("AGENTPLAY_HOME", str(home))
    assert cli.main(["import", str(f)]) == 1
    assert Store(home).get("local:test:t19") is None


def _zod_check(stored_json: Path) -> dict:
    zod_manifest = Path(__file__).resolve().parents[2] / "viewer" / "node_modules" / "zod" / "package.json"
    node_path = shutil.which("node")
    if os.environ.get("AGENTPLAY_REQUIRE_ZOD_TESTS") == "1":
        # Main viewer CI jobs install viewer deps before running pytest: never skip silently.
        assert node_path is not None, "AGENTPLAY_REQUIRE_ZOD_TESTS=1 but node not on PATH"
        assert zod_manifest.is_file(), "AGENTPLAY_REQUIRE_ZOD_TESTS=1 but viewer/node_modules/zod missing"
    elif node_path is None or not zod_manifest.is_file():
        pytest.skip("zod cross-check needs node and installed viewer dependencies (runs in viewer CI jobs)")
    mjs = stored_json.with_suffix(".zodcheck.mjs")
    mjs.write_text(
        "import fs from 'node:fs';\nimport { pathToFileURL } from 'node:url';\n"
        "const { sessionMapSchema } = await import(pathToFileURL(process.argv[2]).href);\n"
        "const doc = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));\n"
        "const r = sessionMapSchema.safeParse(doc);\n"
        "console.log(JSON.stringify({ok: r.success, issues: r.success ? [] : r.error.issues.slice(0,3).map(i => i.path.join('.') + ':' + i.message)}));\n",
        encoding="utf-8",
    )
    p = subprocess.run(
        ["node", "--experimental-strip-types", str(mjs), str(Path(__file__).resolve().parents[2] / "viewer/src/core/schema.ts"), str(stored_json)],
        cwd=str(Path(__file__).resolve().parents[2] / "viewer"),
        stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout.strip().splitlines()[-1])


@pytest.mark.skipif(shutil.which("node") is None, reason="node required for cross-check")
def test_import_accepts_valid_and_minimal_totals_map_and_serves_it(tmp_path: Path, monkeypatch) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("AGENTPLAY_HOME", str(home))

    good = _base_map()
    f_ok = tmp_path / "good.json"
    f_ok.write_text(json.dumps(good), encoding="utf-8")
    assert cli.main(["import", str(f_ok)]) == 0

    minimal = {
        "schema": "agentplay/v1",
        "session": {"id": "local:test:dmin", "startedAt": "2026-09-01T00:00:00Z"},
        "totals": {},
        "events": [{"t": 0, "seq": 0, "kind": "read", "tool": "Read", "targets": [{"file": 0, "touch": "read"}]}],
        "files": [{"id": 0, "repo": "r0", "path": "a.py", "reads": 1, "edits": 0, "hits": 0}],
        "repos": [{"id": "r0", "name": "acme"}],
    }
    f_min = tmp_path / "min.json"
    f_min.write_text(json.dumps(minimal), encoding="utf-8")
    assert cli.main(["import", str(f_min)]) == 0

    st = Store(home)
    assert st.index["local:test:dmin"]["calls"] == 1, f"empty totals must derive calls from events, got {st.index['local:test:dmin']['calls']}"

    srv = serve(port=0, store=st)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
        conn.request("GET", "/api/sessions")
        resp = conn.getresponse()
        body = json.loads(resp.read())
        conn.close()
        assert resp.status == 200
        assert any(r.get("sessionId") == "local:test:dmin" for r in body.get("sessions", [])), "minimal map must appear in viewer sessions list"
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=5)

    # Cross-check both imported documents against real viewer zod.
    for sdir, sid, name in [(home, "local:test:t19", "z1.json"), (home, "local:test:dmin", "z2.json")]:
        doc = Store(sdir).get(sid)
        p = tmp_path / name
        p.write_text(json.dumps(doc), encoding="utf-8")
        zr = _zod_check(p)
        assert zr["ok"] is True, f"{sid} stored map rejected by viewer zod: {zr['issues']}"


def test_export_path_mode_and_strip_remote_do_not_touch_store(tmp_path: Path, monkeypatch) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("AGENTPLAY_HOME", str(home))
    monkeypatch.setenv("AGENTPLAY_HMAC_KEY", "private-share-key-123")
    st = Store(home)
    doc = _base_map()
    doc["session"]["id"] = "local:test:exp1"
    doc["session"]["pathMode"] = "relative"
    st.put(doc, builder.summary(doc) | {"sessionId": "local:test:exp1"})
    st.save_index()

    out = tmp_path / "export-hashed.json.gz"
    assert cli.main(["export", "local:test:exp1", "--path-mode", "hashed", "--strip-remote", "-o", str(out)]) == 0
    exported = json.loads(gzip.decompress(out.read_bytes()).decode("utf-8"))
    assert exported["session"]["pathMode"] == "hashed"
    path = exported["files"][0]["path"]
    assert path != "src/a.py"
    segs = path.split("/")
    assert all(re.fullmatch(r"[0-9a-f]{10}", s) for s in segs), f"expected HMAC segments: {path}"
    assert "remote" not in exported["repos"][0]
    # Schema validity still holds and zod accepts.
    assert _zod_check(_write_tmp(tmp_path, exported))["ok"] is True

    # Local store copy is untouched.
    st2 = Store(home)
    orig = st2.get("local:test:exp1")
    assert orig["files"][0]["path"] == "src/a.py"
    assert orig["session"]["pathMode"] == "relative"
    assert orig["repos"][0]["remote"] == "https://github.com/acme/api"

    out2 = tmp_path / "export-dirs.json"
    assert cli.main(["export", "local:test:exp1", "--path-mode", "dirs_only", "-o", str(out2)]) == 0
    d2 = json.loads(out2.read_text(encoding="utf-8"))
    assert d2["session"]["pathMode"] == "dirs_only"
    assert d2["files"][0]["path"].startswith("src/•")


def _write_tmp(tmp_path: Path, doc: dict) -> Path:
    p = tmp_path / f"check-{len(list(tmp_path.glob('check-*.json')))}.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    return p


def _load_verify_script():
    script = Path(__file__).resolve().parents[2] / "scripts" / "verify_package_bundle.py"
    assert script.is_file(), "scripts/verify_package_bundle.py not found"
    spec = importlib.util.spec_from_file_location("verify_package_bundle", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_package_bundle_checks_detect_missing_viewer(tmp_path: Path) -> None:
    mod = _load_verify_script()
    vdir = tmp_path / "viewer"
    vdir.mkdir()
    assert mod.check_bundled_viewer(vdir), "missing index.html must be flagged"
    (vdir / "index.html").write_text("<html></html>", encoding="utf-8")
    assert mod.check_bundled_viewer(vdir), "missing THIRD_PARTY_LICENSES.txt must be flagged"
    (vdir / "THIRD_PARTY_LICENSES.txt").write_text("licenses", encoding="utf-8")
    (vdir / "assets").mkdir()
    (vdir / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    assert mod.check_bundled_viewer(vdir) == []

    # Wheel zip verification
    bad_whl = tmp_path / "bad.whl"
    with zipfile.ZipFile(bad_whl, "w") as zf:
        zf.writestr("agentplay/__init__.py", "")
    assert mod.verify_wheel(bad_whl), "wheel without viewer must fail"
    good_whl = tmp_path / "good.whl"
    with zipfile.ZipFile(good_whl, "w") as zf:
        zf.writestr("agentplay/__init__.py", "")
        zf.writestr("agentplay/viewer/index.html", "<html></html>")
        zf.writestr("agentplay/viewer/THIRD_PARTY_LICENSES.txt", "lic")
        zf.writestr("agentplay/viewer/assets/app.js", "1")
    assert mod.verify_wheel(good_whl) == []
