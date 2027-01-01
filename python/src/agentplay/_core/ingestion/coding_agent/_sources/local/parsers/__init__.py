"""Per-agent transcript parsers.

`detect_agent(data)` reads the head lines of a JSONL file and
returns the agent type by sniffing for marker lines:

- Claude Code: `type=user|assistant` + `sessionId` field.
- Codex: `session_meta` line with `originator` starting `codex`.
- Copilot: `session.start` line with `producer="copilot-agent"` (the CLI's own
  `~/.copilot/session-state/<id>/events.jsonl`, read in place).
- Copilot in VS Code (Chat/agent mode): a `.jsonl` file's first line is the
  `kind=0` snapshot envelope with a `requests` key. The sibling `.json`
  (single pretty-printed document, no self-contained line) isn't detected
  here at all -- `LocalSource._index_copilot_vscode_file` checks that shape
  directly.
- Cursor: synthesized header line with `type="cursor_store_session"`.
- Kiro: synthesized header line with `type="kiro_session"`.
- opencode: materialized records carrying a `message` object and a `parts` list.
- Trae: synthesized header line with `type="trae_session"`.
- ZCode: `model_io` request/response records (`~/.zcode/cli/rollout/`).
- Antigravity: step records with `step_index` + `source=USER_EXPLICIT|MODEL|SYSTEM`.
- WorkBuddy: `type="message"` with a top-level `role` (Responses-style records).
- Qoder: `type="message"` with a nested `message` object, or bare
  `role` + `parts` records without a `message` key.
- Zed: one pretty-printed JSON document per conversation — no single
  self-contained line, so `LocalSource._index_zed_file` checks that shape
  directly (same division of labour as Copilot-in-VS-Code `.json`).

Each parser exposes `parse_X(data, trace_id, user_id=None,
project_name=None) -> (TraceData, [SpanData])`. They all emit the
same span shape — a root Session span plus per-turn Turn spans plus
per-tool tool spans - so downstream code doesn't branch on agent.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "AgentType",
    "detect_agent",
    "parse_antigravity",
    "parse_claude_code",
    "parse_codex",
    "parse_copilot",
    "parse_copilot_vscode",
    "parse_cursor_agent_transcript",
    "parse_cursor_store",
    "parse_kiro",
    "parse_opencode",
    "parse_qoder",
    "parse_trae",
    "parse_workbuddy",
    "parse_zcode",
    "parse_zed",
]


def __getattr__(name: str) -> Any:
    """Lazily resolve re-exported parsers so submodule imports never loop through this facade."""
    if name in {"parse_antigravity"}:
        from .antigravity import parse_antigravity
        return {"parse_antigravity": parse_antigravity}[name]
    if name in {"AgentType", "detect_agent"}:
        from .base import AgentType, detect_agent
        return {"AgentType": AgentType, "detect_agent": detect_agent}[name]
    if name in {"parse_claude_code"}:
        from .claude_code import parse_claude_code
        return {"parse_claude_code": parse_claude_code}[name]
    if name in {"parse_codex"}:
        from .codex import parse_codex
        return {"parse_codex": parse_codex}[name]
    if name in {"parse_copilot"}:
        from .copilot import parse_copilot
        return {"parse_copilot": parse_copilot}[name]
    if name in {"parse_copilot_vscode"}:
        from .copilot_vscode import parse_copilot_vscode
        return {"parse_copilot_vscode": parse_copilot_vscode}[name]
    if name in {"parse_cursor_agent_transcript"}:
        from .cursor_agent_transcript import parse_cursor_agent_transcript
        return {"parse_cursor_agent_transcript": parse_cursor_agent_transcript}[name]
    if name in {"parse_cursor_store"}:
        from .cursor_store import parse_cursor_store
        return {"parse_cursor_store": parse_cursor_store}[name]
    if name in {"parse_kiro"}:
        from .kiro import parse_kiro
        return {"parse_kiro": parse_kiro}[name]
    if name in {"parse_opencode"}:
        from .opencode import parse_opencode
        return {"parse_opencode": parse_opencode}[name]
    if name in {"parse_qoder"}:
        from .qoder import parse_qoder
        return {"parse_qoder": parse_qoder}[name]
    if name in {"parse_trae"}:
        from .trae import parse_trae
        return {"parse_trae": parse_trae}[name]
    if name in {"parse_workbuddy"}:
        from .workbuddy import parse_workbuddy
        return {"parse_workbuddy": parse_workbuddy}[name]
    if name in {"parse_zcode"}:
        from .zcode import parse_zcode
        return {"parse_zcode": parse_zcode}[name]
    if name in {"parse_zed"}:
        from .zed import parse_zed
        return {"parse_zed": parse_zed}[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
