#!/usr/bin/env python3
"""Mandatory context gate for the durable remediation ledger.

The conversation is only a cache; disk files in ``docs/context/`` are the
recoverable memory. Every node (batch finished, important decision, before
context compaction or a large tool-call burst) must review the context strategy
and run ``checkpoint``; ``check`` / ``check --final`` refuse incomplete or
inconsistent ledgers.

Commands:
    python scripts/context_gate.py init --repo . [--force]
    python scripts/context_gate.py check --repo . [--final]
    python scripts/context_gate.py checkpoint --repo . --title "..." \
        --strategy-review "..." [--stage "..."] [--next-action "..."]

Standard library only, compatible with Python 3.11+.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

LEDGER_JSON = Path("docs/context/LEDGER.json")
LEDGER_MD = Path("docs/context/LEDGER.md")
STRATEGY_PATH = "docs/context/STRATEGY.md"
ALLOWED_STATUSES = {"pending", "in_progress", "done", "deferred", "blocked"}
TERMINAL_STATUSES = {"done", "deferred"}
FINAL_ALLOWED = {"done", "deferred"}


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def load_json(repo: Path) -> dict[str, Any]:
    path = repo / LEDGER_JSON
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"context_gate: missing {path}") from None
    except ValueError as exc:
        raise SystemExit(f"context_gate: {path} is not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise SystemExit(f"context_gate: {path} must hold a JSON object")
    return data


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _nonempty_list(value: Any) -> bool:
    return isinstance(value, list) and bool(value)


def _git_head(repo: Path) -> str:
    try:
        p = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            check=False,
            cwd=str(repo),
            capture_output=True,
            encoding="utf-8",
            timeout=5,
        )
        if p.returncode == 0 and p.stdout.strip():
            return p.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return "unknown"


def _task_status_counts(tasks: list[Any]) -> dict[str, int]:
    return {s: sum(1 for t in tasks if isinstance(t, dict) and t.get("status") == s) for s in sorted(ALLOWED_STATUSES)}


def validate(
    data: dict[str, Any],
    repo: Path,
    *,
    final: bool = False,
    check_md_sync: bool = True,
) -> list[str]:
    errors: list[str] = []
    for key in ("version", "updated_at", "stage", "strategy"):
        if key not in data:
            errors.append(f"missing top-level field: {key}")
    if data.get("version") != 1:
        errors.append("version must be 1")
    for key in ("updated_at", "stage", "strategy"):
        if key in data and not _nonempty_str(data.get(key)):
            errors.append(f"{key} must be a non-empty string")

    strategy = data.get("strategy")
    if isinstance(strategy, str) and strategy and not (repo / strategy).is_file():
        errors.append(f"strategy file does not exist: {strategy}")

    strategy_state = data.get("context_strategy")
    if not isinstance(strategy_state, dict):
        errors.append("context_strategy must be an object")
        strategy_state = {}

    checkpoints = data.get("checkpoints")
    last_cp: dict[str, Any] | None = None
    if not isinstance(checkpoints, list) or not checkpoints:
        errors.append("checkpoints must be a non-empty list")
    else:
        last_cp = checkpoints[-1]
        seen_ids: set[str] = set()
        for index, cp in enumerate(checkpoints):
            if not isinstance(cp, dict):
                errors.append(f"checkpoints[{index}] must be an object")
                continue
            cid = cp.get("id")
            if not _nonempty_str(cid):
                errors.append(f"checkpoints[{index}].id must be a non-empty string")
            elif cid in seen_ids:
                errors.append(f"duplicate checkpoint id: {cid}")
            else:
                seen_ids.add(cid)
            for key in ("at", "stage", "title", "strategy_review"):
                if not _nonempty_str(cp.get(key)):
                    errors.append(f"checkpoints[{index}].{key} must be a non-empty string")
        if (
            isinstance(last_cp, dict)
            and strategy_state.get("reviewed_at") != last_cp.get("at")
        ):
            errors.append(
                "context_strategy.reviewed_at must equal the latest checkpoint timestamp; "
                "run `context_gate.py checkpoint` after reviewing the strategy"
            )

    gate = data.get("gate")
    if not isinstance(gate, dict):
        errors.append("gate must be an object")
    elif last_cp is not None and gate.get("last_checkpoint") != last_cp.get("id"):
        errors.append("gate.last_checkpoint must equal the latest checkpoint id")

    tasks = data.get("tasks")
    has_nonterminal = True
    if not isinstance(tasks, list) or not tasks:
        errors.append("tasks must be a non-empty list")
    else:
        has_nonterminal = any(
            isinstance(t, dict) and t.get("status") not in FINAL_ALLOWED for t in tasks
        )
        ids: set[str] = set()
        for index, task in enumerate(tasks):
            if not isinstance(task, dict):
                errors.append(f"tasks[{index}] must be an object")
                continue
            tid = task.get("id")
            if not _nonempty_str(tid):
                errors.append(f"tasks[{index}].id must be a non-empty string")
            elif tid in ids:
                errors.append(f"duplicate task id: {tid}")
            else:
                ids.add(tid)
            if not _nonempty_str(task.get("title")):
                errors.append(f"tasks[{index}].title must be a non-empty string")
            status = task.get("status")
            if status not in ALLOWED_STATUSES:
                errors.append(f"tasks[{index}].status is invalid: {status!r}")
                continue
            if status == "done":
                if not _nonempty_list(task.get("evidence")):
                    errors.append(f"task {tid} is done but has no evidence")
                if not _nonempty_list(task.get("verification")):
                    errors.append(f"task {tid} is done but has no verification")
                for field in ("evidence", "verification"):
                    for item in task.get(field, []) if isinstance(task.get(field), list) else []:
                        if not _nonempty_str(item):
                            errors.append(f"task {tid}.{field} contains an empty item")
            if status == "in_progress":
                if not _nonempty_str(task.get("notes")):
                    errors.append(f"in_progress task {tid} must record current progress in notes")
                if not _nonempty_str(task.get("next_action")):
                    errors.append(f"in_progress task {tid} must carry an explicit next_action")
            if status in {"deferred", "blocked"} and not _nonempty_str(task.get("notes")):
                errors.append(f"task {tid} is {status} but has no notes/reason")
            if status == "deferred" and not _nonempty_str(task.get("next_action")):
                errors.append(f"deferred task {tid} must record its resume trigger in next_action")
            if final and status not in FINAL_ALLOWED:
                errors.append(f"final gate: task {tid} is still {status}")

    if has_nonterminal and not _nonempty_str(data.get("next_action")):
        errors.append("non-terminal ledger must carry a non-empty top-level next_action for compaction recovery")

    decisions = data.get("decisions")
    if not _nonempty_list(decisions):
        errors.append("decisions must be a non-empty list")
    else:
        for i, item in enumerate(decisions):
            if isinstance(item, dict) and (not _nonempty_str(item.get("decision")) or not _nonempty_str(item.get("rationale"))):
                errors.append(f"decisions[{i}] must carry non-empty decision and rationale")

    verification = data.get("verification")
    if not _nonempty_list(verification):
        errors.append("verification must be a non-empty list")
    if "risks" in data and not isinstance(data["risks"], list):
        errors.append("risks must be a list")

    if check_md_sync:
        md_path = repo / LEDGER_MD
        if not md_path.is_file():
            errors.append(f"missing generated ledger {LEDGER_MD}; run `context_gate.py checkpoint`")
        else:
            expected = render_markdown(data)
            try:
                actual = md_path.read_text(encoding="utf-8")
            except OSError as exc:
                errors.append(f"cannot read {LEDGER_MD}: {exc}")
            else:
                if actual != expected:
                    errors.append(f"{LEDGER_MD} is out of sync with {LEDGER_JSON}; run `context_gate.py checkpoint`")
    return errors


def _cell(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text.replace("|", "\\|").replace("\n", "<br>")


def _items(values: Any) -> str:
    if not isinstance(values, list) or not values:
        return "-"
    return "<br>".join(f"- {_cell(v)}" for v in values)


def render_markdown(data: dict[str, Any]) -> str:
    lines: list[str] = [
        "# 整治台账（由 scripts/context_gate.py 生成，请勿手工编辑）",
        "",
        f"- 更新时间：`{data.get('updated_at', '')}`",
        f"- 当前阶段：`{data.get('stage', '')}`",
        f"- 上下文策略文件：`{data.get('strategy', '')}`",
        f"- 最新 checkpoint：`{(data.get('gate') or {}).get('last_checkpoint', '')}`",
        f"- 全局下一步：`{data.get('next_action', '')}`",
        "",
        "## 上下文策略回顾",
        "",
    ]
    state = data.get("context_strategy") or {}
    lines += [
        f"- 上次回顾时间：`{state.get('reviewed_at', '')}`",
        f"- 策略结论：{state.get('notes', '')}",
        f"- 压缩纪律：{state.get('compaction_rule', '')}",
        "",
        "## 任务台账",
        "",
        "| ID | 优先级 | 状态 | 任务 | 证据 | 验证 / 说明 / 下一步 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for task in data.get("tasks", []):
        if not isinstance(task, dict):
            continue
        if task.get("status") == "done":
            proof = _items(task.get("evidence"))
            verify = _items(task.get("verification"))
        else:
            proof = _cell(task.get("notes", "-"))
            parts = []
            if _nonempty_str(task.get("next_action")):
                parts.append(f"下一步：{task.get('next_action')}")
            parts.append(f"说明：{task.get('notes', '-')}")
            verify = _cell("；".join(parts))
        lines.append(
            "| "
            + " | ".join(
                [
                    _cell(task.get("id", "")),
                    _cell(task.get("priority", "")),
                    _cell(task.get("status", "")),
                    _cell(task.get("title", "")),
                    proof,
                    verify,
                ]
            )
            + " |"
        )

    lines += ["", "## 关键决策", ""]
    for decision in data.get("decisions", []):
        if isinstance(decision, dict):
            lines.append(
                f"- `{decision.get('id', '')}` ({decision.get('at', '')}) "
                f"**{decision.get('decision', '')}** — {decision.get('rationale', '')}"
            )
        else:
            lines.append(f"- {decision}")

    lines += ["", "## 风险与待确认", ""]
    risks = data.get("risks") or []
    if not risks:
        lines.append("- 无")
    for risk in risks:
        if isinstance(risk, dict):
            lines.append(
                f"- `{risk.get('id', '')}` [{risk.get('status', 'open')}] "
                f"{risk.get('risk', '')} — 缓解：{risk.get('mitigation', '')}"
            )
        else:
            lines.append(f"- {risk}")

    lines += ["", "## 验证记录", ""]
    for entry in data.get("verification", []):
        if isinstance(entry, dict):
            lines.append(
                f"- {entry.get('at', '')} `{entry.get('command', '')}` → {entry.get('result', '')}"
            )
        else:
            lines.append(f"- {entry}")

    lines += ["", "## Checkpoint 历史", ""]
    for cp in data.get("checkpoints", []):
        if isinstance(cp, dict):
            head = f" · git `{cp.get('git_head')[:12]}`" if _nonempty_str(cp.get("git_head")) else ""
            lines.append(
                f"### {cp.get('id', '')} · {cp.get('at', '')} · {cp.get('title', '')}\n\n"
                f"- 阶段：`{cp.get('stage', '')}`{head}\n"
                f"- 上下文策略回顾：{cp.get('strategy_review', '')}\n"
            )
    return "\n".join(lines).rstrip() + "\n"


def write_ledger(repo: Path, data: dict[str, Any]) -> None:
    json_path = repo / LEDGER_JSON
    md_path = repo / LEDGER_MD
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    md_path.write_text(render_markdown(data), encoding="utf-8", newline="\n")


def _report_errors(errors: list[str]) -> None:
    print("context_gate: FAIL", file=sys.stderr)
    for error in errors:
        print(f"  - {error}", file=sys.stderr)


def cmd_check(repo: Path, final: bool) -> int:
    data = load_json(repo)
    errors = validate(data, repo, final=final)
    if errors:
        _report_errors(errors)
        return 1
    tasks = data["tasks"]
    print(
        "context_gate: PASS"
        + (" (final)" if final else "")
        + f" — stage={data['stage']}, tasks={len(tasks)}, {_task_status_counts(tasks)}"
    )
    return 0


def _next_cp_id(checkpoints: list[Any]) -> str:
    nums = []
    for cp in checkpoints:
        if isinstance(cp, dict):
            cid = str(cp.get("id", ""))
            if cid.startswith("CP-") and cid[3:].isdigit():
                nums.append(int(cid[3:]))
    return f"CP-{(max(nums) + 1 if nums else 0):03d}"


def cmd_checkpoint(
    repo: Path,
    title: str,
    strategy_review: str,
    stage: str | None,
    next_action: str | None,
) -> int:
    data = load_json(repo)
    stamp = now_iso()
    if stage:
        data["stage"] = stage
    if next_action is not None and next_action.strip():
        data["next_action"] = next_action.strip()
    checkpoints = data.get("checkpoints")
    if not isinstance(checkpoints, list):
        checkpoints = []
        data["checkpoints"] = checkpoints
    cp_id = _next_cp_id(checkpoints)
    checkpoints.append(
        {
            "id": cp_id,
            "at": stamp,
            "stage": data.get("stage", ""),
            "title": title,
            "strategy_review": strategy_review,
            "git_head": _git_head(repo),
            "next_action": data.get("next_action", ""),
        }
    )
    data["updated_at"] = stamp
    state = data.get("context_strategy")
    if not isinstance(state, dict):
        state = {}
        data["context_strategy"] = state
    state["reviewed_at"] = stamp
    state.setdefault("notes", "对话只是缓存；关键判断、证据、下一步必须先落盘到 LEDGER.json。")
    state.setdefault("compaction_rule", "每个节点或临近上下文压缩前必须回顾策略、更新台账并执行 checkpoint + check。")
    data.setdefault("gate", {})["last_checkpoint"] = cp_id

    errors = validate(data, repo, check_md_sync=False)
    if errors:
        _report_errors(errors)
        return 1
    write_ledger(repo, data)
    errors_after = validate(data, repo, final=False, check_md_sync=True)
    if errors_after:
        _report_errors(errors_after)
        return 1
    print(f"context_gate: checkpoint {cp_id} written — {title}")
    return cmd_check(repo, final=False)


def cmd_init(repo: Path, force: bool) -> int:
    json_path = repo / LEDGER_JSON
    if json_path.exists() and not force:
        print(f"context_gate: {json_path} already exists (pass --force to overwrite; old files backed up under .remediation-work/)", file=sys.stderr)
        return 2
    if json_path.exists():
        backup_dir = repo / ".remediation-work"
        backup_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d%H%M%S")
        (backup_dir / f"LEDGER.backup-{ts}.json").write_bytes(json_path.read_bytes())

    stamp = now_iso()
    data: dict[str, Any] = {
        "version": 1,
        "updated_at": stamp,
        "stage": "init",
        "strategy": STRATEGY_PATH,
        "next_action": "填写 LEDGER.json 的任务、决策、风险后执行 checkpoint 并推进首个任务",
        "context_strategy": {
            "reviewed_at": stamp,
            "notes": "初始建立：磁盘台账为唯一任务状态来源，对话仅作缓存。",
            "compaction_rule": "每个节点完成、重要决策落地、开始下一批前或预计上下文压缩前，必须回顾策略并运行 checkpoint + check。",
        },
        "gate": {"last_checkpoint": "CP-000"},
        "tasks": [
            {
                "id": "T00",
                "title": "初始化台账与门禁",
                "priority": "P0",
                "status": "in_progress",
                "notes": "已生成初始台账骨架",
                "next_action": "写入正式任务列表并 checkpoint",
            }
        ],
        "decisions": [
            {
                "id": "D-001",
                "at": stamp,
                "decision": "采用磁盘台账 + 强制脚本门禁实现无限上下文，对话只作缓存。",
                "rationale": "用户要求每个节点或临近压缩时回顾策略、更新台账并设为必须遵从的门禁。",
            }
        ],
        "risks": [],
        "verification": [
            {
                "at": stamp,
                "command": "context_gate.py init",
                "result": "ledger skeleton created",
            }
        ],
        "checkpoints": [
            {
                "id": "CP-000",
                "at": stamp,
                "stage": "init",
                "title": "initial ledger",
                "strategy_review": "初始策略已建立，采用磁盘 JSON 为唯一事实来源与脚本门禁校验。",
                "git_head": _git_head(repo),
                "next_action": "写入正式任务列表并 checkpoint",
            }
        ],
    }
    write_ledger(repo, data)
    return cmd_check(repo, final=False)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Validate/checkpoint the durable context ledger.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="initialize a new ledger (refuses overwrite without --force)")
    p_init.add_argument("--repo", default=".", help="repository root")
    p_init.add_argument("--force", action="store_true", help="overwrite existing ledger (backs up under .remediation-work/)")

    p_check = sub.add_parser("check", help="validate the ledger and JSON/Markdown sync")
    p_check.add_argument("--repo", default=".", help="repository root")
    p_check.add_argument("--final", action="store_true", help="require every task to be done or deferred")

    p_cp = sub.add_parser("checkpoint", help="record a strategy review checkpoint and regenerate LEDGER.md")
    p_cp.add_argument("--repo", default=".", help="repository root")
    p_cp.add_argument("--title", required=True, help="short checkpoint title")
    p_cp.add_argument("--strategy-review", required=True, help="why the context strategy still fits / what changed")
    p_cp.add_argument("--stage", help="update the current stage")
    p_cp.add_argument("--next-action", help="explicit next action for recovery after compaction")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    repo = Path(args.repo).resolve()
    if args.cmd == "init":
        return cmd_init(repo, args.force)
    if args.cmd == "check":
        return cmd_check(repo, args.final)
    return cmd_checkpoint(repo, args.title, args.strategy_review, args.stage, args.next_action)


if __name__ == "__main__":
    sys.exit(main())
