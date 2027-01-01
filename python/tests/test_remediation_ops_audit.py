"""Offline unit tests for scripts/ops_audit.py using injected mock fetch."""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import sys
import zipfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ops_audit.py"
spec = importlib.util.spec_from_file_location("ops_audit", SCRIPT)
assert spec is not None and spec.loader is not None
ops = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = ops
spec.loader.exec_module(ops)


def make_wheel(include_viewer: bool = True) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("agentplay/__init__.py", "")
        if include_viewer:
            z.writestr("agentplay/viewer/index.html", "<html></html>")
            z.writestr("agentplay/viewer/THIRD_PARTY_LICENSES.txt", "MIT")
            z.writestr("agentplay/viewer/assets/index.js", "console.log(1)")
    return buf.getvalue()


def build_fake_fetch(
    pypi_status: int = 200,
    wheel_ok_sha: bool = True,
    wheel_has_viewer: bool = True,
    url_status: int = 200,
    gh_bp_status: int = 200,
    gh_rules_status: int = 200,
) -> ops.FetchFn:
    wheel_bytes = make_wheel(wheel_has_viewer)
    sha = hashlib.sha256(wheel_bytes).hexdigest()
    if not wheel_ok_sha:
        sha = "0" * 64
    pypi_doc = {
        "info": {
            "version": "9.9.9",
            "author": "Test Author",
            "home_page": "https://github.com/Entelligence-AI/agentplay",
            "project_urls": {"Source": "https://github.com/Entelligence-AI/agentplay"},
        },
        "urls": [
            {
                "filename": "agentplay-9.9.9-py3-none-any.whl",
                "url": "https://files.pythonhosted.org/packages/fake/agentplay.whl",
                "digests": {"sha256": sha},
            }
        ],
    }
    repo_doc = {
        "private": False,
        "visibility": "public",
        "has_issues": True,
        "license": {"spdx_id": "Apache-2.0"},
        "default_branch": "main",
    }

    def fake_fetch(url: str, headers: dict | None = None) -> ops.HttpResponse:
        if url.startswith("https://pypi.org/pypi/"):
            body = json.dumps(pypi_doc).encode() if pypi_status == 200 else b'{"message":"Not Found"}'
            return ops.HttpResponse(pypi_status, body, url)
        if url.startswith("https://files.pythonhosted.org/"):
            return ops.HttpResponse(200, wheel_bytes, url)
        if url.startswith("https://api.github.com/repos/example/repo/environments"):
            body = {
                "environments": [
                    {"name": "pypi", "protection_rules": [{"type": "required_reviewers", "reviewers": [{"login": "x"}]}]}
                ]
            }
            return ops.HttpResponse(200, json.dumps(body).encode(), url)
        if url.startswith("https://api.github.com/repos/example/repo/rulesets"):
            body = [{"name": "release tags", "target": "tag", "enforcement": "active"}]
            return ops.HttpResponse(gh_rules_status, json.dumps(body).encode() if gh_rules_status == 200 else b"{}", url)
        if "/branches/main/protection" in url:
            body = {"required_status_checks": {"contexts": ["ci"]}, "required_pull_request_reviews": {"required_approving_review_count": 1}}
            return ops.HttpResponse(gh_bp_status, json.dumps(body).encode() if gh_bp_status == 200 else b'{"message":"Not Found"}', url)
        if url.startswith("https://api.github.com/repos/example/repo"):
            return ops.HttpResponse(200, json.dumps(repo_doc).encode(), url)
        if url.startswith("https://entelligence.ai"):
            return ops.HttpResponse(url_status, b"<html></html>", url)
        raise AssertionError(f"unexpected URL in offline test: {url}")

    return fake_fetch


def test_all_objective_checks_pass_and_markdown_rendered(tmp_path: Path) -> None:
    fetch = build_fake_fetch()
    rep = ops.run_audit(fetch, "example/repo")
    assert rep["ok"] is True
    assert rep["summary"]["failed"] == 0
    assert rep["summary"]["unverified"] == 0
    assert rep["pypi"]["version"] == "9.9.9"
    assert rep["pypi"]["sha256Ok"] is True and rep["pypi"]["viewerIndex"] is True
    assert rep["github"]["facts"]["branchProtection"]["status"] == "configured"
    assert rep["github"]["facts"]["environments"][0]["protectionRules"][0]["reviewers"] == 1

    md_path = tmp_path / "summary.md"
    js_path = tmp_path / "report.json"
    rc = ops.main(
        ["--repo", "example/repo", "--strict", "--markdown-out", str(md_path), "--json-out", str(js_path)],
        fetch=fetch,
    )
    assert rc == 0
    assert json.loads(js_path.read_text(encoding="utf-8"))["ok"] is True
    md = md_path.read_text(encoding="utf-8")
    assert "9.9.9" in md and "PyPI" in md and "PASS" in md


def test_objective_failures_detected_and_strict_exit_code(tmp_path: Path) -> None:
    fetch = build_fake_fetch(pypi_status=404, url_status=500)
    rep = ops.run_audit(fetch, "example/repo")
    assert rep["ok"] is False
    assert rep["summary"]["failed"] == 3
    assert len(rep["failures"]) == 3

    # Non-strict audit reports failures without failing process; strict exits 1.
    assert ops.main(["--repo", "example/repo"], fetch=fetch) == 0
    assert ops.main(["--repo", "example/repo", "--strict"], fetch=fetch) == 1


def test_sha_mismatch_missing_viewer_and_wrong_repo_link_detected() -> None:
    for fetch in (
        build_fake_fetch(wheel_ok_sha=False),
        build_fake_fetch(wheel_has_viewer=False),
    ):
        rep = ops.run_audit(fetch, "example/repo")
        assert rep["ok"] is False and rep["pypi"]["ok"] is False

    fake = build_fake_fetch()
    real_fetch = fake

    def wrong_repo(url: str, headers: dict | None = None) -> ops.HttpResponse:
        resp = real_fetch(url, headers)
        if url.startswith("https://pypi.org/pypi/"):
            doc = json.loads(resp.body.decode())
            doc["info"]["project_urls"] = {"Source": "https://example.org/unrelated"}
            doc["info"]["home_page"] = ""
            return ops.HttpResponse(200, json.dumps(doc).encode(), url)
        return resp

    rep = ops.run_audit(wrong_repo, "example/repo")
    assert rep["pypi"]["projectRepoLinkOk"] is False and rep["ok"] is False


def test_github_403_is_unverified_not_pass_or_fail() -> None:
    fetch = build_fake_fetch(gh_bp_status=403, gh_rules_status=403)
    rep = ops.run_audit(fetch, "example/repo")
    assert rep["ok"] is True
    assert rep["summary"]["unverified"] == 2
    assert rep["github"]["facts"]["branchProtection"]["status"] == "unverified"
    assert rep["github"]["facts"]["rulesets"]["status"] == "unverified"
    md = ops.render_markdown(rep)
    assert "Unverified" in md and "token lacks read permission" in md
