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

from agentplay._core.ingestion.coding_agent._sources.local.parsers.antigravity import (
    parse_antigravity,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers.base import (
    AgentType,
    detect_agent,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers.claude_code import parse_claude_code
from agentplay._core.ingestion.coding_agent._sources.local.parsers.codex import parse_codex
from agentplay._core.ingestion.coding_agent._sources.local.parsers.copilot import parse_copilot
from agentplay._core.ingestion.coding_agent._sources.local.parsers.copilot_vscode import (
    parse_copilot_vscode,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers.cursor_agent_transcript import (
    parse_cursor_agent_transcript,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers.cursor_store import (
    parse_cursor_store,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers.kiro import parse_kiro
from agentplay._core.ingestion.coding_agent._sources.local.parsers.opencode import parse_opencode
from agentplay._core.ingestion.coding_agent._sources.local.parsers.qoder import parse_qoder
from agentplay._core.ingestion.coding_agent._sources.local.parsers.trae import parse_trae
from agentplay._core.ingestion.coding_agent._sources.local.parsers.workbuddy import parse_workbuddy
from agentplay._core.ingestion.coding_agent._sources.local.parsers.zcode import parse_zcode
from agentplay._core.ingestion.coding_agent._sources.local.parsers.zed import parse_zed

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
