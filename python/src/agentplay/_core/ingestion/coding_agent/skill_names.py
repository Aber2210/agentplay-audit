"""Skill-loading tool call attributes.

A skill-loading tool call (``Skill`` / ``activate_skill``) stamps its raw invoked
name on ``skill.name`` so a consumer never has to re-parse a truncated
``input.value``.
"""

from __future__ import annotations

SKILL_TOOL_NAMES = frozenset({"skill", "activate_skill"})
SKILL_CALL_NAME_ATTR = "skill.name"


def skill_call_attributes(tool_name: str, tool_input: object) -> dict[str, str]:
    """Span attributes for a skill-loading tool call: its raw invoked name.

    Args:
        tool_name: The tool_use block's ``name`` (``Skill``, ``activate_skill``, …).
        tool_input: The tool_use block's ``input`` (a dict for Claude Code).

    Returns:
        ``{"skill.name": <raw name>}`` for a Skill call that names a skill,
        else ``{}``. The name is raw, exactly as invoked (capped at 256 chars).
    """
    if str(tool_name).strip().lower() not in SKILL_TOOL_NAMES or not isinstance(tool_input, dict):
        return {}
    raw = tool_input.get("skill") or tool_input.get("command")
    if not isinstance(raw, str) or not raw.strip():
        return {}
    return {SKILL_CALL_NAME_ATTR: raw.strip()[:256]}
