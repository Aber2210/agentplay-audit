"""Guard that pyproject [project.optional-dependencies].dev stays in sync with uv.lock."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

PYTHON_DIR = Path(__file__).resolve().parents[1]
REQ_RE = re.compile(r"^([A-Za-z0-9_.-]+)(?:\[([^\]]+)\])?(.*)$")


def _load_toml(path: Path) -> dict:
    with path.open("rb") as fh:
        return tomllib.load(fh)


def test_dev_extra_and_uv_lock_are_synchronized() -> None:
    pyproject = _load_toml(PYTHON_DIR / "pyproject.toml")
    lock = _load_toml(PYTHON_DIR / "uv.lock")

    dev_reqs = pyproject["project"]["optional-dependencies"]["dev"]
    assert "coverage[toml]>=7.18.0" in dev_reqs
    assert "coverage[toml]>=7.18.0" in pyproject["dependency-groups"]["dev"]

    agent_pkgs = [p for p in lock["package"] if p.get("name") == "agentplay"]
    assert len(agent_pkgs) == 1
    ap = agent_pkgs[0]

    lock_dev = ap["optional-dependencies"]["dev"]
    # pyproject entries are requirement strings; lock optional-dependencies entries carry
    # name (+ extras when present), while requires-dist carries marker + specifier.
    lock_dev_pairs = {(item["name"], tuple(sorted(item.get("extras", [])))) for item in lock_dev}
    expected_pairs = set()
    for req in dev_reqs:
        m = REQ_RE.match(req.strip())
        assert m, f"unparseable requirement: {req}"
        name, extras, _ = m.groups()
        extras_tuple = tuple(sorted(e.strip() for e in extras.split(",") if e.strip())) if extras else ()
        expected_pairs.add((name, extras_tuple))
    assert lock_dev_pairs == expected_pairs

    req_dist_dev = [
        r for r in ap["metadata"]["requires-dist"]
        if r.get("marker") == "extra == 'dev'"
    ]
    assert len(req_dist_dev) == len(dev_reqs)
    by_name = {r["name"]: r for r in req_dist_dev}
    cov = by_name["coverage"]
    assert cov.get("extras") == ["toml"]
    assert cov.get("specifier") == ">=7.18.0"
    assert by_name["jsonschema"]["specifier"] == ">=4"
    assert by_name["pytest"]["specifier"] == ">=8"
    assert by_name["ruff"]["specifier"] == ">=0.6"

    # coverage is present in both dependency-groups.dev and the optional extra.
    group_dev = ap["dev-dependencies"]["dev"]
    assert any(item["name"] == "coverage" for item in group_dev)
    cov_pkgs = [p for p in lock["package"] if p.get("name") == "coverage"]
    assert len(cov_pkgs) == 1 and cov_pkgs[0]["version"] == "7.18.0"
