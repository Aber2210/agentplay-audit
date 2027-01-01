#!/usr/bin/env python3
"""Online operations / release supply-chain audit (pure stdlib).

Designed to run inside GitHub Actions (`ops-audit.yml`) with network access:
- Probes official web URLs over HTTPS (default urllib SSL certificate verification).
- Queries PyPI's public JSON API for a package, downloads the latest wheel and
  checks SHA256 digest plus bundled viewer files inside the wheel.
- Queries GitHub's REST API for public repository facts, branch protection,
  rulesets and environment protection rules (uses AUDIT_GITHUB_TOKEN or
  GITHUB_TOKEN; 401/403 responses are reported as unverified, never guessed).

`--strict` exits 1 when objective failures are found. Without `--strict` it
exits 0 and reports everything in JSON, Markdown and $GITHUB_STEP_SUMMARY.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_URLS = [
    "https://entelligence.ai/",
    "https://entelligence.ai/research/self-improving-coding-agents",
]
MAX_WHEEL_BYTES = 50 * 1024 * 1024

FetchFn = Callable[[str, dict[str, str] | None], "HttpResponse"]


@dataclass
class HttpResponse:
    status: int
    body: bytes
    url: str


def default_fetch(url: str, headers: dict[str, str] | None = None) -> HttpResponse:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            status = getattr(resp, "status", 200)
            return HttpResponse(status=int(status), body=resp.read(), url=resp.geturl())
    except urllib.error.HTTPError as exc:
        body = exc.read()
        return HttpResponse(status=int(exc.code), body=body, url=url)


def check_url(fetch: FetchFn, url: str) -> dict[str, Any]:
    t0 = time.monotonic()
    try:
        resp = fetch(url, None)
    except Exception as exc:  # network/SSL errors: record without crashing audit
        return {
            "url": url,
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}"[:200],
            "elapsedMs": round((time.monotonic() - t0) * 1000),
        }
    ok = 200 <= resp.status < 400
    return {
        "url": url,
        "ok": ok,
        "status": resp.status,
        "finalUrl": resp.url,
        "elapsedMs": round((time.monotonic() - t0) * 1000),
    }


def check_pypi(fetch: FetchFn, package: str, expected_repo: str | None) -> dict[str, Any]:
    api_url = f"https://pypi.org/pypi/{package}/json"
    try:
        resp = fetch(api_url, None)
    except Exception as exc:
        return {"package": package, "ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
    if resp.status == 404:
        return {"package": package, "ok": False, "registered": False, "error": "package not found on PyPI"}
    if resp.status != 200:
        return {"package": package, "ok": False, "status": resp.status, "error": f"PyPI API HTTP {resp.status}"}

    try:
        data = json.loads(resp.body.decode("utf-8"))
        info = data.get("info") or {}
        version = str(info.get("version") or "")
        project_urls = info.get("project_urls") or {}
        links_blob = json.dumps({**project_urls, "home": info.get("home_page") or ""}).lower()
        repo_link_ok = expected_repo.lower() in links_blob if expected_repo else True

        wheel_entries = [u for u in data.get("urls", []) if str(u.get("filename", "")).endswith(".whl")]
        if not wheel_entries:
            return {"package": package, "ok": False, "registered": True, "version": version, "error": "no wheel on latest release"}
        wheel_meta = wheel_entries[0]
        wresp = fetch(wheel_meta["url"], None)
        if wresp.status != 200:
            return {"package": package, "ok": False, "registered": True, "version": version, "error": f"wheel download HTTP {wresp.status}"}
        raw = wresp.body
        if len(raw) > MAX_WHEEL_BYTES:
            return {"package": package, "ok": False, "registered": True, "version": version, "error": "wheel exceeds size guard"}
        sha = hashlib.sha256(raw).hexdigest()
        sha256_ok = sha == (wheel_meta.get("digests") or {}).get("sha256")
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            names = set(zf.namelist())
        has_index = "agentplay/viewer/index.html" in names
        has_lic = "agentplay/viewer/THIRD_PARTY_LICENSES.txt" in names
        js_count = sum(1 for n in names if n.startswith("agentplay/viewer/assets/") and n.endswith(".js"))
        viewer_ok = has_index and has_lic and js_count > 0
        ok = bool(sha256_ok and viewer_ok and repo_link_ok)
        out: dict[str, Any] = {
            "package": package,
            "ok": ok,
            "registered": True,
            "version": version,
            "author": info.get("author"),
            "wheelFilename": wheel_meta["filename"],
            "wheelBytes": len(raw),
            "wheelUrl": wheel_meta["url"],
            "sha256Ok": sha256_ok,
            "viewerIndex": has_index,
            "viewerLicenses": has_lic,
            "viewerJsCount": js_count,
            "projectRepoLinkOk": repo_link_ok,
        }
        if not ok:
            reasons = []
            if not sha256_ok:
                reasons.append("sha256 mismatch")
            if not viewer_ok:
                reasons.append("bundled viewer incomplete")
            if not repo_link_ok:
                reasons.append("project_urls missing expected repository")
            out["error"] = "; ".join(reasons)
        return out
    except Exception as exc:
        return {"package": package, "ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}


def check_github(fetch: FetchFn, repo: str, token: str | None) -> dict[str, Any]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "agentplay-ops-audit",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    def api(path: str) -> tuple[int, Any]:
        try:
            resp = fetch(f"https://api.github.com{path}", headers)
        except Exception as exc:
            return -1, str(type(exc).__name__)
        if resp.status == 200:
            try:
                return 200, json.loads(resp.body.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return -2, "invalid JSON"
        return resp.status, None

    out: dict[str, Any] = {"repo": repo, "apiReachable": False, "unverified": [], "facts": {}}
    st, data = api(f"/repos/{repo}")
    if st != 200 or not isinstance(data, dict):
        out["error"] = f"repo metadata API returned {st}"
        return out
    out["apiReachable"] = True
    default_branch = str(data.get("default_branch") or "main")
    lic = (data.get("license") or {}).get("spdx_id") if isinstance(data.get("license"), dict) else None
    out["facts"]["repository"] = {
        "private": data.get("private"),
        "visibility": data.get("visibility"),
        "hasIssues": data.get("has_issues"),
        "licenseSpdx": lic,
        "defaultBranch": default_branch,
    }

    st_bp, bp = api(f"/repos/{repo}/branches/{default_branch}/protection")
    if st_bp == 200 and isinstance(bp, dict):
        checks: list[str] = []
        rsc = bp.get("required_status_checks") or {}
        for c in rsc.get("contexts") or []:
            checks.append(str(c))
        for c in rsc.get("checks") or []:
            if isinstance(c, dict) and c.get("context"):
                checks.append(str(c["context"]))
        rev = bp.get("required_pull_request_reviews") or {}
        out["facts"]["branchProtection"] = {
            "status": "configured",
            "requiredApprovals": rev.get("required_approving_review_count"),
            "requiredCheckContexts": checks,
        }
    elif st_bp == 404:
        out["facts"]["branchProtection"] = {"status": "not_configured_classic_api"}
    else:
        out["unverified"].append(f"branch protection API HTTP {st_bp}")
        out["facts"]["branchProtection"] = {"status": "unverified", "httpStatus": st_bp}

    st_rs, rs = api(f"/repos/{repo}/rulesets")
    if st_rs == 200 and isinstance(rs, list):
        out["facts"]["rulesets"] = [
            {"name": r.get("name"), "target": r.get("target"), "enforcement": r.get("enforcement")}
            for r in rs if isinstance(r, dict)
        ]
    else:
        out["unverified"].append(f"rulesets API HTTP {st_rs}")
        out["facts"]["rulesets"] = {"status": "unverified", "httpStatus": st_rs}

    st_env, envs = api(f"/repos/{repo}/environments")
    if st_env == 200 and isinstance(envs, dict):
        env_list = []
        for e in envs.get("environments") or []:
            if not isinstance(e, dict):
                continue
            rules = []
            for r in e.get("protection_rules") or []:
                if isinstance(r, dict):
                    rules.append({
                        "type": r.get("type"),
                        "reviewers": len(r.get("reviewers") or []),
                    })
            env_list.append({"name": e.get("name"), "protectionRules": rules})
        out["facts"]["environments"] = env_list
    else:
        out["unverified"].append(f"environments API HTTP {st_env}")
        out["facts"]["environments"] = {"status": "unverified", "httpStatus": st_env}
    return out


def run_audit(
    fetch: FetchFn,
    repo: str,
    token: str | None = None,
    urls: list[str] | None = None,
    package: str = "agentplay",
    expected_pypi_repo: str | None = "Entelligence-AI/agentplay",
) -> dict[str, Any]:
    url_results = [check_url(fetch, u) for u in (urls or DEFAULT_URLS)]
    pypi_result = check_pypi(fetch, package, expected_pypi_repo)
    gh_result = check_github(fetch, repo, token)

    passed = sum(1 for r in url_results if r.get("ok")) + (1 if pypi_result.get("ok") else 0) + (1 if gh_result.get("apiReachable") else 0)
    failed = len(url_results) - sum(1 for r in url_results if r.get("ok")) + (0 if pypi_result.get("ok") else 1) + (0 if gh_result.get("apiReachable") else 1)
    failures: list[str] = []
    for r in url_results:
        if not r.get("ok"):
            failures.append(f"URL {r['url']}: {r.get('error') or r.get('status')}")
    if not pypi_result.get("ok"):
        failures.append(f"PyPI {package}: {pypi_result.get('error') or 'check failed'}")
    if not gh_result.get("apiReachable"):
        failures.append(f"GitHub repo API {repo}: {gh_result.get('error')}")
    unverified = list(gh_result.get("unverified") or [])
    ok = failed == 0
    return {
        "ok": ok,
        "summary": {"passed": passed, "failed": failed, "info": 1, "unverified": len(unverified)},
        "urls": url_results,
        "pypi": pypi_result,
        "github": gh_result,
        "failures": failures,
        "unverified": unverified,
    }


def render_markdown(rep: dict[str, Any]) -> str:
    s = rep["summary"]
    lines = [
        "# Online & repository operations audit",
        "",
        f"- Result: **{'PASS (all objective checks passed)' if rep['ok'] else 'FAIL (objective check failures)'}**",
        f"- Summary: passed={s['passed']}, failed={s['failed']}, unverified={s['unverified']}",
        "",
        "## Web URL probes (HTTPS + certificate chain verification)",
        "",
        "| URL | Status | Final URL | Time (ms) | Result |",
        "|---|---|---|---|---|",
    ]
    for u in rep["urls"]:
        lines.append(
            f"| `{u['url']}` | {u.get('status', '-')} | `{u.get('finalUrl', '-')}` | {u.get('elapsedMs', '-')} | {'PASS' if u['ok'] else 'FAIL'} |"
        )
    p = rep["pypi"]
    lines += [
        "",
        "## PyPI package & live wheel verification",
        "",
        f"- Package: `{p.get('package')}` — version `{p.get('version', '-')}` — author `{p.get('author', '-')}`",
        f"- Registered on PyPI: `{p.get('registered', False)}`",
        f"- SHA256 matches PyPI metadata: `{p.get('sha256Ok')}`; bundled `index.html`: `{p.get('viewerIndex')}`; licenses: `{p.get('viewerLicenses')}`; JS assets: `{p.get('viewerJsCount')}`",
        f"- Project URLs point to expected repository: `{p.get('projectRepoLinkOk')}`",
        "",
        "## GitHub repository facts & protection settings",
        "",
    ]
    gh = rep["github"]
    facts = gh.get("facts") or {}
    r = facts.get("repository")
    if r:
        lines += [
            f"- Repository `{gh['repo']}`: private=`{r.get('private')}`, visibility=`{r.get('visibility')}`, issues=`{r.get('hasIssues')}`, license=`{r.get('licenseSpdx')}`",
            "",
        ]
    lines.append(f"- Branch protection: `{json.dumps(facts.get('branchProtection'), ensure_ascii=False)}`")
    lines.append(f"- Rulesets: `{json.dumps(facts.get('rulesets'), ensure_ascii=False)}`")
    lines.append(f"- Environments: `{json.dumps(facts.get('environments'), ensure_ascii=False)}`")
    if rep["failures"]:
        lines += ["", "## Failures", ""] + [f"- {f}" for f in rep["failures"]]
    if rep["unverified"]:
        lines += ["", "## Unverified (token lacks read permission or API unavailable — not treated as pass/fail)", ""] + [
            f"- {u}" for u in rep["unverified"]
        ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None, fetch: FetchFn | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""), help="owner/name of GitHub repository to audit")
    ap.add_argument("--package", default="agentplay")
    ap.add_argument("--expected-pypi-repo", default="Entelligence-AI/agentplay")
    ap.add_argument("--url", action="append", default=[], help="extra URL to probe (default URLs always probed)")
    ap.add_argument("--json-out", type=Path)
    ap.add_argument("--markdown-out", type=Path)
    ap.add_argument("--strict", action="store_true", help="exit 1 when objective checks fail")
    args = ap.parse_args(argv)
    if not args.repo or "/" not in args.repo:
        print("ops_audit: --repo owner/name is required (or set GITHUB_REPOSITORY)", file=sys.stderr)
        return 2

    token = os.environ.get("AUDIT_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
    fetch_fn = fetch or default_fetch
    urls = list(DEFAULT_URLS) + list(args.url)
    report = run_audit(fetch_fn, args.repo, token=token, urls=urls, package=args.package, expected_pypi_repo=args.expected_pypi_repo)
    md = render_markdown(report)

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.markdown_out:
        args.markdown_out.parent.mkdir(parents=True, exist_ok=True)
        args.markdown_out.write_text(md, encoding="utf-8")
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path and fetch is None:
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write(md)
    print(json.dumps({"ok": report["ok"], **report["summary"]}, ensure_ascii=False))
    if args.strict and not report["ok"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
