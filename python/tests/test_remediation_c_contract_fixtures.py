"""Cross-layer contract fixtures: real parsers -> span bridge -> JSON Schema -> zod snapshot.

``contract_fixtures/`` is intentionally separate from ``fixtures/`` (which is
walked wholesale by ``core/test_fixtures.py``). Snapshot regeneration after an
intentional builder change (run from repo root):

    python -c "import sys; sys.path.insert(0, 'python/tests'); import test_remediation_c_contract_fixtures as m; m.regenerate_snapshot()"
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from agentplay import builder, cli
from agentplay._core.ingestion.coding_agent._sources.local.parsers.claude_code import parse_claude_code
from agentplay._core.ingestion.coding_agent._sources.local.parsers.codex import parse_codex
from agentplay._core.ingestion.coding_agent._sources.local.parsers.cursor_agent_transcript import (
    parse_cursor_agent_transcript,
)

ROOT = Path(__file__).resolve().parents[2]
CONTRACT_DIR = Path(__file__).resolve().parent / "contract_fixtures"
MANIFEST_PATH = CONTRACT_DIR / "manifest.json"
SNAPSHOT_PATH = CONTRACT_DIR / "zod_contract_inputs.json"
SCHEMA_PATH = ROOT / "schema" / "agentplay-v1.schema.json"

REQUIRED_AGENTS = ("claude-code", "codex", "cursor")
PARSERS = {
    "claude-code": parse_claude_code,
    "codex": parse_codex,
    "cursor": parse_cursor_agent_transcript,
}


def load_manifest() -> dict[str, Any]:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def _schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def build_case_doc(case: dict[str, Any]) -> dict[str, Any]:
    """Run the production parser for this case and build an agentplay/v1 map."""
    raw = (CONTRACT_DIR / case["path"]).read_bytes()
    parser = PARSERS[case["agentTool"]]
    trace_id = f"contract:{case['name']}"
    _, spans = parser(raw, trace_id=trace_id, user_id="contract-test", project_name="demo-app")
    assert spans, f"{case['name']}: parser returned no spans"
    return builder.build_map_from_spans(
        spans,
        session_id=f"local:{case['agentTool']}:{case['name']}",
        agent_tool=case["agentTool"],
        cli_version=case.get("sourceCliVersion", ""),
        started_at_hint=1789056000.0,
    )


def snapshot_entries() -> list[dict[str, Any]]:
    manifest = load_manifest()
    out = []
    for case in manifest["cases"]:
        out.append({
            "name": case["name"],
            "agentTool": case["agentTool"],
            "minEvents": case["expected"]["minEvents"],
            "minCalls": case["expected"]["minCalls"],
            "doc": build_case_doc(case),
        })
    return out


def regenerate_snapshot() -> Path:
    """Write zod_contract_inputs.json from the current parser + builder code."""
    payload = json.dumps(snapshot_entries(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    SNAPSHOT_PATH.write_text(payload, encoding="utf-8", newline="\n")
    return SNAPSHOT_PATH


def test_manifest_covers_supported_agents_and_has_no_orphans() -> None:
    manifest = load_manifest()
    assert manifest["manifestVersion"] == 1
    cases = manifest["cases"]
    assert isinstance(cases, list) and cases

    for agent in REQUIRED_AGENTS:
        own = [c for c in cases if c["agentTool"] == agent]
        assert len(own) >= 2, f"{agent} needs at least 2 contract fixture cases"

    seen_paths = set()
    seen_names = set()
    for case in cases:
        for field in ("name", "agentTool", "path", "synthetic", "format", "sourceCliVersion", "featuresCovered", "expected"):
            assert field in case, f"case missing {field}: {case}"
        assert isinstance(case["synthetic"], bool)  # True for synthetic, False for user-sanitized real transcripts
        assert case["format"] == "jsonl"
        assert isinstance(case["featuresCovered"], list) and case["featuresCovered"]
        exp = case["expected"]
        assert exp["agentTool"] == case["agentTool"]
        assert isinstance(exp["minEvents"], int) and exp["minEvents"] > 0
        assert isinstance(exp["minCalls"], int) and exp["minCalls"] > 0

        rel = Path(case["path"])
        assert rel.parts[0] == case["agentTool"], f"path must live under {case['agentTool']}/: {rel}"
        full = CONTRACT_DIR / rel
        assert full.is_file(), f"missing fixture file {full}"
        assert case["path"] not in seen_paths
        assert case["name"] not in seen_names
        seen_paths.add(case["path"])
        seen_names.add(case["name"])

        # Every fixture line must itself be valid JSON (no corrupt committed data).
        for line in full.read_text(encoding="utf-8").splitlines():
            if line.strip():
                assert isinstance(json.loads(line), dict)

    actual_data = {
        p.relative_to(CONTRACT_DIR).as_posix()
        for p in CONTRACT_DIR.rglob("*")
        if p.is_file() and p.suffix in {".jsonl", ".json"} and p not in (MANIFEST_PATH, SNAPSHOT_PATH)
    }
    assert actual_data == seen_paths, f"unregistered or missing fixtures: {actual_data ^ seen_paths}"


@pytest.mark.parametrize("case", load_manifest()["cases"], ids=lambda c: c["name"])
def test_case_parses_builds_and_validates_against_json_schema(case: dict[str, Any]) -> None:
    doc = build_case_doc(case)
    jsonschema.Draft202012Validator(_schema()).validate(doc)
    # Also exercise the strict import shape validator used by `agentplay import`.
    assert cli._import_shape_problem(doc) is None

    exp = case["expected"]
    assert doc["session"]["agentTool"] == exp["agentTool"]
    assert isinstance(doc["session"]["id"], str) and doc["session"]["id"]
    assert len(doc["events"]) >= exp["minEvents"]
    assert doc["totals"]["calls"] >= exp["minCalls"]
    assert doc["totals"]["calls"] > 0


def test_zod_snapshot_matches_live_builder_and_passes_schema() -> None:
    assert SNAPSHOT_PATH.is_file(), "zod_contract_inputs.json missing; run regenerate_snapshot()"
    stored = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    live = snapshot_entries()

    assert isinstance(stored, list)
    assert len(stored) == len(load_manifest()["cases"])
    assert {entry["name"] for entry in stored} == {entry["name"] for entry in live}

    validator = jsonschema.Draft202012Validator(_schema())
    by_name = {entry["name"]: entry for entry in live}
    for entry in stored:
        assert "name" in entry and "doc" in entry
        validator.validate(entry["doc"])
        assert entry["doc"]["session"]["agentTool"] == by_name[entry["name"]]["doc"]["session"]["agentTool"]
        assert entry["doc"]["session"]["id"] == by_name[entry["name"]]["doc"]["session"]["id"]

    # Pin the snapshot to current builder output so Vitest never tests a stale map.
    # After an intentional builder change, run regenerate_snapshot() (see module docstring).
    assert stored == live, "zod_contract_inputs.json drifted from builder; call regenerate_snapshot()"
