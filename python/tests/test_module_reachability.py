"""Every shipped Python module must be reachable from a production entry point.

Dead modules shipped inside the package (historically ``session_pure``) drift
silently and only inflate maintenance and coverage cost. This guards the tree
against new unreferenced modules without needing an import of every module.
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
PKG = SRC / "agentplay"
PRODUCTION_ENTRIES = ("agentplay.cli", "agentplay.server", "agentplay.__main__")


def _module_name(path: Path) -> str:
    parts = list(path.relative_to(SRC).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _resolve_from(current: str, is_package: bool, module: str | None, level: int) -> str | None:
    if not level:
        return module
    package = current.split(".") if is_package else current.split(".")[:-1]
    keep = len(package) - (level - 1)
    if keep <= 0:
        return None
    target = package[:keep] + ([module] if module else [])
    return ".".join(target)


def _dependencies(path: Path, current: str, modules: set[str]) -> set[str]:
    is_package = path.name == "__init__.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    deps: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in modules:
                    deps.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            target = _resolve_from(current, is_package, node.module, node.level or 0)
            if not target:
                continue
            if target in modules:
                deps.add(target)
            for alias in node.names:
                candidate = f"{target}.{alias.name}"
                if candidate in modules:
                    deps.add(candidate)
    return deps


def test_every_shipped_module_is_reachable_from_production() -> None:
    files = {p: _module_name(p) for p in PKG.rglob("*.py")}
    modules = set(files.values())
    graph = {mod: _dependencies(path, mod, modules) for path, mod in files.items()}

    reached: set[str] = set()
    stack = [entry for entry in PRODUCTION_ENTRIES if entry in modules]
    while stack:
        mod = stack.pop()
        if mod in reached:
            continue
        reached.add(mod)
        stack.extend(graph.get(mod, ()))

    unreachable = sorted(
        name for path, name in files.items()
        if path.name != "__init__.py" and name not in reached
    )
    assert unreachable == [], f"modules not reachable from production entry points: {unreachable}"
