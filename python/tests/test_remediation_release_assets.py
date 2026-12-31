"""Repository release assets: tag-driven release.yml, dependabot.yml, version sync."""
from __future__ import annotations

import ast
import json
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _embedded_python_blocks(workflow_text: str) -> list[str]:
    lines = workflow_text.splitlines()
    blocks: list[str] = []
    i = 0
    while i < len(lines):
        if "<<'PY'" in lines[i]:
            body: list[str] = []
            i += 1
            while i < len(lines) and lines[i].strip() != "PY":
                body.append(lines[i])
                i += 1
            base = min(len(line) - len(line.lstrip(" ")) for line in body if line.strip())
            blocks.append("\n".join(line[base:] for line in body))
        i += 1
    return blocks


def test_release_workflow_present_and_covers_bundle_and_smoke() -> None:
    wf = ROOT / ".github" / "workflows" / "release.yml"
    assert wf.is_file()
    text = wf.read_text(encoding="utf-8")
    assert "name: release" in text
    assert "'v*'" in text
    for required in (
        "build:bundled",
        "diff -r viewer/dist python/src/agentplay/viewer",
        "verify_package_bundle.py --check-bundled",
        "verify_package_bundle.py --wheel dist/*.whl --sdist dist/*.tar.gz",
        "uv build --wheel",
        "verify_package_bundle.py --wheel \"$RUNNER_TEMP\"/sdist-wheel/*.whl",
        "--smoke-installed",
        "name: dist",
        "environment: pypi",
        "id-token: write",
        "uv publish --trusted-publishing automatic",
        "context_gate.py check --repo . --final",
    ):
        assert required in text, f"release.yml missing {required}"
    # Browser install must precede helper tests that require a browser and E2E smoke.
    assert text.index("name: Install E2E browser") < text.index("name: Viewer E2E helper unit tests")
    assert text.index("name: Install E2E browser") < text.index("name: E2E smoke (real browser)")
    # Bundle build must happen before uv build.
    assert text.index("name: Build wheel and sdist and check contents") > text.index("name: Verify bundled viewer parity")
    # Embedded Python blocks must parse cleanly without executing anything.
    blocks = _embedded_python_blocks(text)
    assert len(blocks) == 2
    for b in blocks:
        ast.parse(b)


def test_dependabot_config_covers_three_ecosystems() -> None:
    cfg = ROOT / ".github" / "dependabot.yml"
    assert cfg.is_file()
    text = cfg.read_text(encoding="utf-8")
    assert "version: 2" in text
    for eco, directory in (("pip", "/python"), ("npm", "/viewer"), ("github-actions", "/")):
        assert f"package-ecosystem: {eco}" in text
        assert f"directory: {directory}" in text
    assert text.count("interval: weekly") == 3


def test_all_package_versions_stay_in_sync() -> None:
    pyproject = tomllib.loads((ROOT / "python" / "pyproject.toml").read_text(encoding="utf-8"))
    py_version = pyproject["project"]["version"]
    init_text = (ROOT / "python" / "src" / "agentplay" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', init_text, re.M)
    assert m is not None
    lock = tomllib.loads((ROOT / "python" / "uv.lock").read_text(encoding="utf-8"))
    lock_version = next(p["version"] for p in lock["package"] if p["name"] == "agentplay")
    viewer_version = json.loads((ROOT / "viewer" / "package.json").read_text(encoding="utf-8"))["version"]
    assert py_version == m.group(1) == lock_version == viewer_version
