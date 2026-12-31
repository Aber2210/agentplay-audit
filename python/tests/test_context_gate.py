"""Contract tests for the mandatory context ledger gate (scripts/context_gate.py)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "scripts" / "context_gate.py"
if not GATE_PATH.is_file():
    pytest.skip("scripts/context_gate.py is only in a repo checkout, not the sdist", allow_module_level=True)

spec = importlib.util.spec_from_file_location("context_gate", GATE_PATH)
assert spec is not None and spec.loader is not None
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


@pytest.fixture()
def fake_repo(tmp_path: Path) -> Path:
    (tmp_path / "docs" / "context").mkdir(parents=True)
    (tmp_path / "docs" / "context" / "STRATEGY.md").write_text("# strategy\n", encoding="utf-8")
    assert gate.cmd_init(tmp_path, force=False) == 0
    return tmp_path


def _load(fake_repo: Path) -> dict:
    return json.loads((fake_repo / gate.LEDGER_JSON).read_text(encoding="utf-8"))


def test_init_and_non_final_pass_but_final_fails_while_in_progress(fake_repo: Path) -> None:
    assert gate.cmd_check(fake_repo, final=False) == 0
    assert gate.cmd_check(fake_repo, final=True) == 1
    assert gate.cmd_init(fake_repo, force=False) == 2


def test_in_progress_requires_next_action_and_notes(fake_repo: Path) -> None:
    data = _load(fake_repo)
    data["tasks"][0]["next_action"] = ""
    (fake_repo / gate.LEDGER_JSON).write_text(json.dumps(data), encoding="utf-8")
    assert gate.cmd_check(fake_repo, final=False) == 1


def test_done_requires_evidence_and_verification_and_md_sync(fake_repo: Path) -> None:
    data = _load(fake_repo)
    data["tasks"][0]["status"] = "done"
    data["tasks"][0].pop("next_action", None)
    (fake_repo / gate.LEDGER_JSON).write_text(json.dumps(data), encoding="utf-8")
    # Hand-edited JSON without checkpoint fails either missing evidence or md sync
    assert gate.cmd_check(fake_repo, final=False) == 1

    data["tasks"][0]["evidence"] = ["file.py updated"]
    data["tasks"][0]["verification"] = ["pytest -> 1 passed"]
    data["next_action"] = ""
    (fake_repo / gate.LEDGER_JSON).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert gate.cmd_checkpoint(fake_repo, "finish boot", "strategy still valid", "done", "all work complete") == 0
    assert gate.cmd_check(fake_repo, final=True) == 0

    # Manual tamper of LEDGER.md is detected
    md = fake_repo / gate.LEDGER_MD
    md.write_text(md.read_text(encoding="utf-8") + "tampered\n", encoding="utf-8")
    assert gate.cmd_check(fake_repo, final=False) == 1
    # Checkpoint regenerates md from json
    assert gate.cmd_checkpoint(fake_repo, "restore md", "regenerate md from json", None, "no work") == 0
    assert gate.cmd_check(fake_repo, final=True) == 0


def test_deferred_needs_reason_and_trigger_for_final(fake_repo: Path) -> None:
    data = _load(fake_repo)
    data["tasks"][0]["status"] = "deferred"
    data["tasks"][0]["notes"] = "needs container"
    data["tasks"][0]["next_action"] = ""
    data["next_action"] = ""
    (fake_repo / gate.LEDGER_JSON).write_text(json.dumps(data), encoding="utf-8")
    assert gate.cmd_checkpoint(fake_repo, "defer", "deferring unsafe external check", None, "") == 1

    data = _load(fake_repo)
    data["tasks"][0]["next_action"] = "resume when privileged runner is available"
    data["next_action"] = "none (all tasks terminal)"
    (fake_repo / gate.LEDGER_JSON).write_text(json.dumps(data), encoding="utf-8")
    assert gate.cmd_checkpoint(fake_repo, "defer ok", "deferral documented with trigger", None, "none (all tasks terminal)") == 0
    assert gate.cmd_check(fake_repo, final=True) == 0
