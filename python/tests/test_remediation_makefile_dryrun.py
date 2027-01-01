"""Offline `make -n` style simulator for Makefile recipes (no make binary needed)."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VAR_RE = re.compile(r"\$\(([A-Za-z_][A-Za-z0-9_]*)\)")


def simulate_make(goals: list[str], os_name: str, overrides: dict[str, str] | None = None) -> list[str]:
    """Expand Makefile variables and target prerequisites like `make -n <goals>`.

    Supports the Makefile constructs used here: ifeq/else/endif on $(OS),
    `?=`/`=`/`:=` assignments, command-line overrides and recipe lines starting
    with a literal tab.
    """
    lines = (ROOT / "Makefile").read_text(encoding="utf-8").splitlines()
    cmd_overrides = dict(overrides or {})
    variables: dict[str, str] = {}
    recipes: dict[str, list[str]] = {}
    deps: dict[str, list[str]] = {}

    active_stack: list[bool] = []
    active = True
    current_targets: list[str] = []

    def expand(value: str) -> str:
        prev = None
        out = value
        for _ in range(20):
            if out == prev:
                break
            prev = out
            out = VAR_RE.sub(lambda m: variables.get(m.group(1), ""), out)
        return out

    for raw in lines:
        line = raw.rstrip("\r")
        if line.startswith("ifeq "):
            cond = line.strip() == "ifeq ($(OS),Windows_NT)" and os_name == "Windows_NT"
            active_stack.append(active)
            active = active and cond
            current_targets = []
            continue
        if line.startswith("else"):
            assert active_stack, "unmatched else"
            outer = active_stack[-1]
            active = outer and not active
            current_targets = []
            continue
        if line.startswith("endif"):
            assert active_stack, "unmatched endif"
            active = active_stack.pop()
            current_targets = []
            continue
        if not active or not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.startswith("\t"):
            assert current_targets, f"recipe without target: {line}"
            for t in current_targets:
                recipes[t].append(expand(line[1:]))
            continue
        if ":=" in line or "?=" in line or ("=" in line and ":" not in line.split("=", 1)[0]):
            m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*(:=|\?=|\?=|=)\s*(.*)$", line)
            assert m is not None, f"unrecognized assignment: {line}"
            name, op, val = m.groups()
            if name in cmd_overrides:
                variables[name] = cmd_overrides[name]
            elif op == "?=" and name in variables:
                pass
            else:
                variables[name] = expand(val) if op == ":=" else val
            current_targets = []
            continue
        if ":" in line:
            target_part, dep_part = line.split(":", 1)
            targets = target_part.strip().split()
            deps_list = dep_part.strip().split() if dep_part.strip() else []
            current_targets = targets
            for t in targets:
                deps.setdefault(t, []).extend(deps_list)
                recipes.setdefault(t, [])
            continue
        raise AssertionError(f"unparsed Makefile line: {line}")

    out_commands: list[str] = []
    visited: set[str] = set()

    def visit(target: str) -> None:
        if target in visited:
            return
        visited.add(target)
        for d in deps.get(target, []):
            visit(d)
        out_commands.extend(recipes.get(target, []))

    for g in goals:
        assert g in deps or g in recipes, f"unknown Makefile target {g}"
        visit(g)
    return [c for c in out_commands if c.strip()]


def test_make_dry_run_windows_and_posix_expand_cleanly() -> None:
    goals = ["setup", "test", "lint", "check", "context-check", "viewer", "run"]
    for os_name in ("Windows_NT", "Linux"):
        cmds = simulate_make(goals, os_name)
        assert cmds
        joined = "\n".join(cmds)
        assert "$(" not in joined, f"unexpanded variable in {cmds}"
        if os_name == "Windows_NT":
            assert any("python/.venv/Scripts/python.exe" in c for c in cmds)
        else:
            assert any("python/.venv/bin/python" in c for c in cmds)
        assert any("python[dev]" in c and "coverage[toml]>=7.18.0" in c for c in cmds), cmds
        assert any("corepack pnpm install --frozen-lockfile" in c for c in cmds)
        assert any("context_gate.py check --repo . --final" in c for c in cmds)
        assert any("corepack pnpm run build:bundled" in c for c in cmds)


def test_make_dry_run_pnpm_command_line_override() -> None:
    cmds = simulate_make(["setup", "viewer", "test-viewer"], "Linux", overrides={"PNPM": "pnpm"})
    joined = "\n".join(cmds)
    assert "corepack pnpm" not in joined
    assert "pnpm install --frozen-lockfile" in joined
    assert "pnpm run build:bundled" in joined
    assert "pnpm test" in joined
