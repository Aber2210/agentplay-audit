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


def test_ci_workflow_has_pr_nonfinal_and_push_final_steps() -> None:
    text = CI_YML.read_text(encoding="utf-8")
    pr_step = (
        "      - name: Context ledger consistency check (PR)\n"
        "        if: github.event_name == 'pull_request'\n"
    )
    push_step = (
        "      - name: Context ledger final gate (push/main)\n"
        "        if: github.event_name != 'pull_request'\n"
    )
    assert text.count(pr_step) == 2
    assert text.count(push_step) == 2
    assert "        run: python3 scripts/context_gate.py check --repo .\n" in text
    assert "        run: python scripts/context_gate.py check --repo .\n" in text
    assert "        run: python3 scripts/context_gate.py check --repo . --final\n" in text
    assert "        run: python scripts/context_gate.py check --repo . --final\n" in text
    # The old unconditional ledger gate step must be gone.
    assert "- name: Context ledger gate\n" not in text

    # Every non-final run line sits directly under a PR-conditioned `if`.
    lines = text.splitlines()
    for idx, line in enumerate(lines):
        if line.strip() in {
            "run: python3 scripts/context_gate.py check --repo .",
            "run: python scripts/context_gate.py check --repo .",
        }:
            assert "if: github.event_name == 'pull_request'" in [ln.strip() for ln in lines[idx - 2:idx]]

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
