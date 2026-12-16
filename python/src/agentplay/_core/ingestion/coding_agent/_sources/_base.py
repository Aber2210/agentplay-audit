"""Shared helpers for coding-agent source adapters.

Holds the session byte cap and its error type, plus the signal-blob helper
that pulls harness signals and tool distribution off a parsed span list.
Every source emits source-prefixed session ids (``local:{agent}:{file_stem}``)
so collisions across sources are impossible.
"""

from __future__ import annotations

import json

from agentplay._core.ingestion.coding_agent.metrics import session_tool_distribution
from agentplay._core.ingestion.coding_agent.spans import SpanData

# Hard backstop only: a transcript larger than this is rejected rather than
# parsed. It exists to catch pathological multi-GB transcripts that would
# exhaust memory, and is set high so a normal-but-heavy session never trips it.
MAX_SESSION_BYTES = 1024 * 1024 * 1024  # 1 GB


class OversizedSessionError(Exception):
    """A session's raw transcript exceeds ``MAX_SESSION_BYTES``.

    Raised by the local source while it reads a session (and any subagent
    transcripts merged into it) when the combined size passes the cap. The
    transcript is not parsed.
    """


def build_sidecar_signals(spans: list[SpanData]) -> dict:
    """Session-payload signal blobs derived from a session's spans.

    Pulls the parser-stashed ``harness.session_signals`` (slash commands, skills used,
    captured skill definitions, interrupts) off the root span and adds the
    per-tool distribution computed from the spans. These are opaque count
    blobs kept in the session payload rather than on per-session fields.

    ``skill_definitions`` must stay in the key list below: omitting it
    silently drops captured SKILL.md bodies for every source relying on
    this shared helper.
    """
    out: dict = {}
    root = next((s for s in spans if s.parent_id is None), None)
    if root is not None:
        raw = root.attributes.get("harness.session_signals")
        if raw:
            try:
                sig = json.loads(raw) if isinstance(raw, str) else raw
            except json.JSONDecodeError:
                sig = None
            if isinstance(sig, dict):
                for key in (
                    "slash_commands",
                    "slash_invocations",
                    "skills_used",
                    "skill_definitions",
                    "interrupts",
                ):
                    if sig.get(key):
                        out[key] = sig[key]
    tool_dist = session_tool_distribution(spans)
    if tool_dist:
        out["tool_distribution"] = tool_dist
    return out


__all__ = ["MAX_SESSION_BYTES", "OversizedSessionError", "build_sidecar_signals"]
