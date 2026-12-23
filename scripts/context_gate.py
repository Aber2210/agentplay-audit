#!/usr/bin/env python3
"""Mandatory context gate for the remediation ledger.

The ledger is the durable memory of a long-running task: the conversation is
only a cache. Every checkpoint must record a fresh review of the context
strategy, and the final gate refuses to pass while work is pending.

Commands:
    python scripts/context_gate.py check --repo .
    python scripts/context_gate.py check --repo . --final
    python scripts/context_gate.py checkpoint --repo . --title "..." \
        --strategy-review "..."

`checkpoint` updates docs/context/LEDGER.json, appends a checkpoint and
regenerates docs/context/LEDGER.md. Only the standard library is used, matching
the rest of the repository's scripts.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

LEDGER_JSON = Path("docs/context/LEDGER.json")
LEDGER_MD = Path("docs/context/LEDGER.md")
ALLOWED_STATUSES = {"pending", "in_progress", "done", "deferred", "blocked"}
TERMINAL_STATUSES = {"done", "deferred"}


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


def validate(data: dict[str, Any], repo: Path, *, final: bool = False) -> list[str]:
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
    else:
        for key in ("reviewed_at", "notes", "compaction_rule"):
            if not _nonempty_str(strategy_state.get(key)):
                errors.append(f"context_strategy.{key} must be a non-empty string")

    checkpoints = data.get("checkpoints")
    if not isinstance(checkpoints, list) or not checkpoints:
        errors.append("checkpoints must be a non-empty list")
        last_cp: dict[str, Any] | None = None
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
            and isinstance(strategy_state, dict)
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
    if not isinstance(tasks, list) or not tasks:
        errors.append("tasks must be a non-empty list")
    else:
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
            if status in {"deferred", "blocked"} and not _nonempty_str(task.get("notes")):
                errors.append(f"task {tid} is {status} but has no notes/reason")
            if final and status not in TERMINAL_STATUSES:
                errors.append(f"final gate: task {tid} is still {status}")
        if final:
            for task in tasks:
                if not isinstance(task, dict):
                    continue
                if task.get("status") == "deferred" and not _nonempty_str(task.get("notes")):
                    errors.append(f"final gate: deferred task {task.get('id')} has no reason")

    if not _nonempty_list(data.get("decisions")):
        errors.append("decisions must be a non-empty list")
    if not _nonempty_list(data.get("verification")):
        errors.append("verification must be a non-empty list")
    if "risks" in data and not isinstance(data["risks"], list):
        errors.append("risks must be a list")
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
        "| ID | 优先级 | 状态 | 任务 | 证据 | 验证 / 说明 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for task in data.get("tasks", []):
        if not isinstance(task, dict):
            continue
        proof = _items(task.get("evidence")) if task.get("status") == "done" else "-"
        verify = _items(task.get("verification")) if task.get("status") == "done" else _cell(task.get("notes", "-"))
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
            lines.append(
                f"### {cp.get('id', '')} · {cp.get('at', '')} · {cp.get('title', '')}\n\n"
                f"- 阶段：`{cp.get('stage', '')}`\n"
                f"- 上下文策略回顾：{cp.get('strategy_review', '')}\n"
            )
    return "\n".join(lines).rstrip() + "\n"


def write_ledger(repo: Path, data: dict[str, Any]) -> None:
    json_path = repo / LEDGER_JSON
    md_path = repo / LEDGER_MD
    json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(data), encoding="utf-8")


def cmd_check(repo: Path, final: bool) -> int:
    data = load_json(repo)
    errors = validate(data, repo, final=final)
    if errors:
        print("context_gate: FAIL", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return 1
    tasks = data["tasks"]
    counts = {status: sum(1 for t in tasks if t.get("status") == status) for status in sorted(ALLOWED_STATUSES)}
    print(
        "context_gate: PASS"
        + (" (final)" if final else "")
        + f" — stage={data['stage']}, tasks={len(tasks)}, {counts}"
    )
    return 0


def cmd_checkpoint(repo: Path, title: str, strategy_review: str, stage: str | None) -> int:
    data = load_json(repo)
    stamp = now_iso()
    if stage:
        data["stage"] = stage
    checkpoints = data.get("checkpoints")
    if not isinstance(checkpoints, list):
        checkpoints = []
        data["checkpoints"] = checkpoints
    cp_id = f"CP-{len(checkpoints):03d}"
    checkpoints.append(
        {
            "id": cp_id,
            "at": stamp,
            "stage": data.get("stage", ""),
            "title": title,
            "strategy_review": strategy_review,
        }
    )
    data["updated_at"] = stamp
    state = data.get("context_strategy")
    if not isinstance(state, dict):
        state = {}
        data["context_strategy"] = state
    state["reviewed_at"] = stamp
    data.setdefault("gate", {})["last_checkpoint"] = cp_id
    errors = validate(data, repo)
    if errors:
        print("context_gate: FAIL", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return 1
    write_ledger(repo, data)
    print(f"context_gate: checkpoint {cp_id} written — {title}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Validate/checkpoint the context ledger.")
    ap.add_argument("--repo", default=".", help="repository root (default: current directory)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    check = sub.add_parser("check", help="validate the ledger")
    check.add_argument("--repo", default=argparse.SUPPRESS, help="repository root")
    check.add_argument("--final", action="store_true", help="require all tasks to be done or deferred")
    cp = sub.add_parser("checkpoint", help="record a strategy review + checkpoint")
    cp.add_argument("--repo", default=argparse.SUPPRESS, help="repository root")
    cp.add_argument("--title", required=True, help="short checkpoint title")
    cp.add_argument("--strategy-review", required=True, help="why the context strategy still fits / what changed")
    cp.add_argument("--stage", help="update the current stage")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    repo = Path(args.repo).resolve()
    if args.cmd == "check":
        return cmd_check(repo, args.final)
    return cmd_checkpoint(repo, args.title, args.strategy_review, args.stage)


if __name__ == "__main__":
    sys.exit(main())
