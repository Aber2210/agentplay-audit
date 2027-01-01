"""T28 guards: module import DAG, layering boundaries, indexer split and map hash goldens."""

from __future__ import annotations

import ast
import importlib.util
import inspect
import sys
from pathlib import Path
from typing import Any

from agentplay import _map_document, builder, store

PKG_ROOT = Path(__file__).resolve().parents[1] / "src" / "agentplay"


def _module_name(path: Path) -> str:
    rel = path.relative_to(PKG_ROOT)
    if path.name == "__init__.py":
        parts = list(rel.parts[:-1])
    else:
        parts = list(rel.parts[:-1]) + [path.stem]
    return ".".join(["agentplay", *parts])


def _pkg_of(mod: str, is_init: bool) -> str:
    return mod if is_init else mod.rsplit(".", 1)[0]


def _is_type_checking_test(test: ast.AST) -> bool:
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def _collect_import_edges() -> dict[str, set[str]]:
    mod_files: dict[str, tuple[Path, bool]] = {}
    for path in sorted(PKG_ROOT.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        mod_files[_module_name(path)] = (path, path.name == "__init__.py")
    known = set(mod_files)
    edges: dict[str, set[str]] = {m: set() for m in known}

    def add_import_target(target: str, out: set[str]) -> None:
        if target in known:
            out.add(target)
            return
        parts = target.split(".")
        for i in range(len(parts) - 1, 0, -1):
            prefix = ".".join(parts[:i])
            if prefix in known:
                out.add(prefix)
                return

    def resolve_from_base(node: ast.ImportFrom, mod: str, is_init: bool) -> str:
        if node.level == 0:
            return node.module or ""
        base = _pkg_of(mod, is_init)
        for _ in range(node.level - 1):
            base = base.rsplit(".", 1)[0] if "." in base else ""
        if node.module:
            base = f"{base}.{node.module}" if base else node.module
        return base

    def scan_stmts(stmts: list[ast.stmt], mod: str, is_init: bool, out: set[str]) -> None:
        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if isinstance(stmt, ast.If):
                if _is_type_checking_test(stmt.test):
                    scan_stmts(stmt.orelse, mod, is_init, out)
                else:
                    scan_stmts(stmt.body, mod, is_init, out)
                    scan_stmts(stmt.orelse, mod, is_init, out)
                continue
            if isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    add_import_target(alias.name, out)
                continue
            if isinstance(stmt, ast.ImportFrom):
                base = resolve_from_base(stmt, mod, is_init)
                for alias in stmt.names:
                    candidate = f"{base}.{alias.name}" if base else alias.name
                    if candidate in known:
                        out.add(candidate)
                    elif base in known:
                        out.add(base)
                continue
            for attr in ("body", "orelse", "finalbody"):
                sub = getattr(stmt, attr, None)
                if isinstance(sub, list):
                    scan_stmts(sub, mod, is_init, out)
            handlers = getattr(stmt, "handlers", None)
            if handlers:
                for handler in handlers:
                    scan_stmts(handler.body, mod, is_init, out)

    for mod, (path, is_init) in mod_files.items():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        scan_stmts(tree.body, mod, is_init, edges[mod])
        # Implicit parent package __init__ loading edges for every target.
        for target in list(edges[mod]):
            parts = target.split(".")
            for i in range(1, len(parts)):
                pkg = ".".join(parts[:i])
                if pkg in known:
                    edges[mod].add(pkg)

    return edges


def _tarjan_sccs(edges: dict[str, set[str]]) -> list[list[str]]:
    index_of: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    counter = [0]
    comps: list[list[str]] = []

    def visit(v: str) -> None:
        index_of[v] = counter[0]
        lowlink[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on_stack.add(v)
        for w in sorted(edges[v]):
            if w not in index_of:
                visit(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], index_of[w])
        if lowlink[v] == index_of[v]:
            comp = []
            while True:
                w = stack.pop()
                on_stack.discard(w)
                comp.append(w)
                if w == v:
                    break
            comps.append(comp)

    for node in sorted(edges):
        if node not in index_of:
            visit(node)
    return comps


def test_agentplay_module_import_graph_has_no_scc() -> None:
    edges = _collect_import_edges()
    assert len(edges) > 60, "expected full agentplay package module inventory"
    self_loops = sorted(m for m in edges if m in edges[m])
    assert self_loops == [], f"self-import loops found: {self_loops}"
    comps = _tarjan_sccs(edges)
    big = [sorted(c) for c in comps if len(c) > 1]
    assert not big, f"cyclic import SCCs found: {big}"


def test_store_no_longer_imports_builder_and_account_uses_public_atomic_write() -> None:
    store_tree = ast.parse((PKG_ROOT / "store.py").read_text(encoding="utf-8"))
    for node in ast.walk(store_tree):
        if isinstance(node, ast.ImportFrom):
            assert "builder" not in (node.module or ""), "store imports builder module"
            for alias in node.names:
                assert alias.name != "builder", "store imports builder symbol/module"
        elif isinstance(node, ast.Import):
            for alias in node.names:
                assert "builder" not in alias.name.split("."), f"store imports {alias.name}"

    account_tree = ast.parse((PKG_ROOT / "account.py").read_text(encoding="utf-8"))
    for node in ast.walk(account_tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                assert alias.name != "_atomic_write", "account imports private _atomic_write"
        elif isinstance(node, ast.Import):
            for alias in node.names:
                assert "_atomic_write" not in alias.name

    from agentplay.builder import canonical_bytes, content_hash, summary

    assert canonical_bytes is _map_document.canonical_bytes
    assert content_hash is _map_document.content_hash
    assert summary is _map_document.summary
    assert store.content_hash is _map_document.content_hash
    assert store.summary is _map_document.summary
    assert store.atomic_write is store._atomic_write and callable(store.atomic_write)

    # PEP 562 facade re-exports still resolve their public names.
    import agentplay.materialize as mat
    from agentplay.materialize import AgentKind, find_opencode_candidates
    from agentplay.materialize import __all__ as mat_all

    for name in mat_all:
        assert getattr(mat, name) is not None
    assert AgentKind is not None and find_opencode_candidates is not None

    from agentplay._core.ingestion.coding_agent._sources.local import parsers

    for name in parsers.__all__:
        assert getattr(parsers, name) is not None


INDEX_METHOD_NAMES = [
    "_index_cc_file",
    "_index_codex_file",
    "_index_opencode_file",
    "_index_kiro_file",
    "_index_copilot_file",
    "_index_copilot_vscode_file",
    "_index_cursor_store_file",
    "_index_antigravity_file",
    "_index_zed_file",
    "_index_workbuddy_file",
    "_index_zcode_file",
    "_index_trae_file",
    "_index_qoder_file",
]

PUBLIC_PARAM_NAMES: dict[str, list[str]] = {
    "__init__": [
        "self",
        "claude_code_homes",
        "codex_homes",
        "opencode_homes",
        "cursor_store_homes",
        "kiro_homes",
        "copilot_homes",
        "copilot_vscode_homes",
        "antigravity_homes",
        "zed_homes",
        "workbuddy_homes",
        "zcode_homes",
        "trae_homes",
        "qoder_homes",
    ],
    "discovery_stats": ["self"],
    "discover_sessions": ["self", "start_time", "end_time"],
    "get_spans_by_session": ["self", "session_id"],
    "iter_session_refs": ["self"],
    "get_agent_type": ["self", "session_id"],
    "get_cwd": ["self", "session_id"],
}

INDEXER_PARAM_NAMES: dict[str, list[str]] = {
    "_index_cc_file": ["self", "jsonl_file", "projects_dir", "home"],
    "_index_codex_file": ["self", "jsonl_file", "home", "imported_thread_ids"],
    "_index_opencode_file": ["self", "jsonl_file", "home"],
    "_index_kiro_file": ["self", "jsonl_file", "home"],
    "_index_copilot_file": ["self", "jsonl_file", "home"],
    "_index_copilot_vscode_file": ["self", "session_file", "home"],
    "_index_cursor_store_file": ["self", "jsonl_file", "home"],
    "_index_antigravity_file": ["self", "transcript_file", "home"],
    "_index_zed_file": ["self", "session_file", "home"],
    "_index_workbuddy_file": ["self", "jsonl_file", "home"],
    "_index_zcode_file": ["self", "jsonl_file", "home"],
    "_index_trae_file": ["self", "jsonl_file", "home"],
    "_index_qoder_file": ["self", "jsonl_file", "home"],
}


def test_local_source_indexer_methods_and_public_signatures_preserved(tmp_path: Path) -> None:
    from agentplay._core.ingestion.coding_agent._sources.local._indexers import _LocalIndexersMixin
    from agentplay._core.ingestion.coding_agent._sources.local.source import LocalSource

    for name in INDEX_METHOD_NAMES:
        method = getattr(LocalSource, name, None)
        assert callable(method), f"missing {name} on LocalSource"
        assert name in _LocalIndexersMixin.__dict__, f"{name} not provided by mixin"
        assert name not in LocalSource.__dict__, f"{name} still defined directly in LocalSource"
        assert list(inspect.signature(method).parameters) == INDEXER_PARAM_NAMES[name]

    for name, expected_params in PUBLIC_PARAM_NAMES.items():
        assert list(inspect.signature(getattr(LocalSource, name)).parameters) == expected_params

    ls = LocalSource(claude_code_homes=[], codex_homes=[])
    assert callable(ls._index_zcode_file)
    assert ls._index_zcode_file(tmp_path / "missing.jsonl", home=tmp_path) is None

    # End-to-end discovery over a tiny Claude Code home exercises the rglob table + mixin method.
    home = tmp_path / "home"
    project_dir = home / "projects" / "-repo"
    project_dir.mkdir(parents=True)
    rec = {
        "type": "user",
        "sessionId": "s1",
        "cwd": "/repo",
        "timestamp": "2026-03-01T10:00:00Z",
        "message": {"role": "user", "content": "hi"},
    }
    import json

    (project_dir / "s1.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
    ls2 = LocalSource(claude_code_homes=[home], codex_homes=[])
    sessions = ls2.discover_sessions()
    assert [s.session_id for s in sessions] == ["local:claude-code:s1"]
    assert ls2.discovery_stats()["claude-code"]["indexed"] == 1


def test_public_map_hash_goldens_untouched(tmp_path: Path) -> None:
    baseline_path = Path(__file__).resolve().parent / "test_map_contenthash_baseline.py"
    spec = importlib.util.spec_from_file_location("_t28_golden_baseline", baseline_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        samples: dict[str, dict[str, Any]] = module._build_samples(tmp_path)
        actual = {key: builder.content_hash(doc) for key, doc in samples.items()}
    finally:
        sys.modules.pop(spec.name, None)
    assert len(module.EXPECTED_HASHES) == 14
    assert actual == module.EXPECTED_HASHES
