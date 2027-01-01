"""Permanent guards that tests and ops audits run via GitHub Actions, SHA-pinned."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"


def test_all_workflow_action_uses_are_pinned_to_full_commit_sha() -> None:
    files = sorted(WORKFLOWS.glob("*.yml"))
    assert len(files) >= 3
    total_uses = 0
    for f in files:
        for lineno, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            s = line.strip()
            if s.startswith("- "):
                s = s[2:].strip()
            if not s.startswith("uses:"):
                continue
            total_uses += 1
            m = re.match(r"^uses:\s+([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)@([0-9a-f]{40})(?:\s+#.*)?$", s)
            assert m is not None, f"unpinned action in {f.name}:{lineno}: {s}"
    assert total_uses >= 20


def test_ci_triggers_everywhere_and_runs_extended_packaging_and_browser_checks() -> None:
    text = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    on_block = text.split("\nconcurrency:", 1)[0]
    assert "  push:\n" in on_block and "branches:" not in on_block
    assert "  pull_request:\n" in on_block and "  workflow_dispatch:\n" in on_block

    # GNU make dry-run on Ubuntu runner.
    assert "make -n setup viewer test check context-check" in text
    # Every CI build job builds wheel/sdist and smokes an isolated wheel install.
    assert text.count("name: Build distributions and smoke installed wheel") == 2  # Windows + macOS
    assert text.count("uv build") >= 3
    assert text.count("--smoke-installed") == 3  # Ubuntu + Windows + macOS
    # Sdist -> wheel parity check on every Ubuntu CI run (not just release tags).
    assert "Rebuild wheel from sdist and compare viewer files" in text
    # Extended real-browser suite runs in CI and release checks after smoke E2E.
    assert "node e2e/extended.mjs" in text
    assert text.index("node e2e/extended.mjs") > text.index("run: pnpm run e2e")
    # Real Chromium E2E (helpers + smoke + extended) runs on all three desktop OSes, never skipped.
    assert "runs-on: macos-15-intel" in text
    assert text.count("playwright-core install") == 3
    assert text.count("REQUIRE_E2E_BROWSER: '1'") == 3
    assert text.count("run: pnpm run e2e") == 3
    assert text.count("node e2e/extended.mjs") == 3


def test_ops_audit_workflow_and_scripts_exist_and_are_wired() -> None:
    ops = (WORKFLOWS / "ops-audit.yml").read_text(encoding="utf-8")
    assert "  workflow_dispatch:\n" in ops and "  schedule:\n" in ops
    ops_on = ops.split("\nconcurrency:", 1)[0]
    assert "  push:\n" in ops_on and "branches:" not in ops_on
    assert 'github.event_name }}" != "workflow_dispatch"' in ops
    assert "ARGS+=(--strict)" in ops
    assert "scripts/ops_audit.py" in ops
    assert "--smoke-installed" in ops
    assert "GITHUB_STEP_SUMMARY" in ops
    assert "actions/upload-artifact@" in ops

    rel = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
    assert "node e2e/extended.mjs" in rel
    assert "context_gate.py check --repo . --final" in rel

    for rel_path in ("scripts/ops_audit.py", "scripts/build_browser_fixtures.py", "viewer/e2e/extended.mjs"):
        assert (ROOT / rel_path).is_file(), rel_path
