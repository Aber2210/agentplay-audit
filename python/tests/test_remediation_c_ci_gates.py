"""P2-10 context-ledger gate split: PR runs non-final check; push/main + make check keep --final."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CI_YML = ROOT / ".github" / "workflows" / "ci.yml"
MAKEFILE = ROOT / "Makefile"
CONTEXT_GATE = ROOT / "scripts" / "context_gate.py"


def test_ci_workflow_has_pr_nonfinal_and_main_push_final_steps() -> None:
    text = CI_YML.read_text(encoding="utf-8")
    assert text.count("- name: Context ledger consistency check (PR)\n") == 2
    assert text.count("if: github.event_name == 'pull_request'\n") == 2
    assert text.count("- name: Context ledger final gate (main push)\n") == 2
    assert text.count("if: github.event_name == 'push' && github.ref == 'refs/heads/main'\n") == 2
    assert text.count("- name: Context ledger consistency check (non-main ref)\n") == 2
    assert text.count("if: github.event_name != 'pull_request' && github.ref != 'refs/heads/main'\n") == 2
    assert "- name: Context ledger gate\n" not in text

    # Only main push runs --final; every non-final run sits under PR or non-main if.
    lines = text.splitlines()
    non_final_ifs = {
        "if: github.event_name == 'pull_request'",
        "if: github.event_name != 'pull_request' && github.ref != 'refs/heads/main'",
    }
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not stripped.startswith("run: ") or "context_gate.py check" not in stripped:
            continue
        window = {ln.strip() for ln in lines[max(0, idx - 3):idx]}
        if "--final" in stripped:
            assert "if: github.event_name == 'push' && github.ref == 'refs/heads/main'" in window
        else:
            assert window & non_final_ifs

    # Non-main branch pushes and manual workflow_dispatch must be able to trigger CI.
    on_block = text.split("\nconcurrency:", 1)[0]
    assert "  push:\n" in on_block
    assert "branches: [main]" not in on_block
    assert "  workflow_dispatch:\n" in on_block

    # Other T23 CI jobs remain intact.
    assert "\n  macos:\n" in text
    assert "\n  python-versions:\n" in text

def test_makefile_check_still_runs_final_gate() -> None:
    text = MAKEFILE.read_text(encoding="utf-8")
    check_block = text.split("\ncheck:", 1)[1].split("\ncontext-check:", 1)[0]
    assert "scripts/context_gate.py check --repo . --final" in check_block
    context_block = text.split("\ncontext-check:", 1)[1]
    body = context_block.splitlines()[1:4]
    assert any("context_gate.py check --repo ." in ln and "--final" not in ln for ln in body)


def _run_gate(tmp_repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "PYTHONHOME"}}
    env["AGENTPLAY_NO_NETWORK"] = "1"
    return subprocess.run(
        [sys.executable, str(tmp_repo / "scripts" / "context_gate.py"), *args, "--repo", str(tmp_repo)],
        cwd=str(tmp_repo),
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def _checkpoint(tmp_repo: Path, title: str) -> subprocess.CompletedProcess[str]:
    return _run_gate(
        tmp_repo, "checkpoint", "--title", title, "--strategy-review", "gate semantics verification"
    )


def test_gate_commands_semantics_on_temp_ledger_copy(tmp_path) -> None:
    tmp_repo = tmp_path / "repo"
    (tmp_repo / "scripts").mkdir(parents=True)
    shutil.copy2(CONTEXT_GATE, tmp_repo / "scripts" / "context_gate.py")
    shutil.copytree(ROOT / "docs" / "context", tmp_repo / "docs" / "context")

    ledger_path = tmp_repo / "docs" / "context" / "LEDGER.json"
    original = json.loads(ledger_path.read_text(encoding="utf-8"))

    # 1. All terminal ledger: both PR (non-final) and push/main (--final) pass.
    all_done = json.loads(json.dumps(original))
    for task in all_done["tasks"]:
        task["status"] = "done"
        task["evidence"] = task.get("evidence") or ["synthetic gate test evidence"]
        task["verification"] = task.get("verification") or ["synthetic gate test command"]
    ledger_path.write_text(json.dumps(all_done, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    cp = _checkpoint(tmp_repo, "all done baseline")
    assert cp.returncode == 0, cp.stderr + cp.stdout
    assert _run_gate(tmp_repo, "check").returncode == 0
    final_ok = _run_gate(tmp_repo, "check", "--final")
    assert final_ok.returncode == 0, final_ok.stderr

    # 2. One in_progress task with notes + next_action: PR non-final passes, --final fails.
    in_prog = json.loads(json.dumps(all_done))
    target = in_prog["tasks"][0]
    target["status"] = "in_progress"
    target["notes"] = "implementation in progress during maintainer batch"
    target["next_action"] = "complete remaining checks and record evidence"
    in_prog["next_action"] = "finish in-progress batch tasks before running --final"
    ledger_path.write_text(json.dumps(in_prog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    cp2 = _checkpoint(tmp_repo, "one task in progress")
    assert cp2.returncode == 0, cp2.stderr + cp2.stdout

    pr_check = _run_gate(tmp_repo, "check")
    assert pr_check.returncode == 0, pr_check.stderr + pr_check.stdout
    final_check = _run_gate(tmp_repo, "check", "--final")
    assert final_check.returncode == 1
    assert "final gate" in final_check.stderr

    # 3. PR non-final check still enforces LEDGER.md sync with LEDGER.json.
    md_path = tmp_repo / "docs" / "context" / "LEDGER.md"
    md_path.write_text(md_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    out_of_sync = _run_gate(tmp_repo, "check")
    assert out_of_sync.returncode == 1
    assert "out of sync" in out_of_sync.stderr
