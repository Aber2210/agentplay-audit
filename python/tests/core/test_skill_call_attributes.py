"""Tests for live skill_call_attributes stamped on Skill tool spans."""

from agentplay._core.ingestion.coding_agent.skill_names import (
    SKILL_CALL_NAME_ATTR,
    skill_call_attributes,
)


def test_skill_name_stamped_for_skill_and_activate_skill():
    assert skill_call_attributes("Skill", {"skill": "myplugin:deploy"}) == {SKILL_CALL_NAME_ATTR: "myplugin:deploy"}
    assert skill_call_attributes("activate_skill", {"skill": "loop"}) == {SKILL_CALL_NAME_ATTR: "loop"}


def test_command_fallback_and_whitespace_stripped():
    assert skill_call_attributes("Skill", {"command": " /security-review "}) == {SKILL_CALL_NAME_ATTR: "/security-review"}


def test_non_skill_tools_non_dict_inputs_and_empty_names_return_empty():
    assert skill_call_attributes("Read", {"skill": "loop"}) == {}
    assert skill_call_attributes("Skill", None) == {}
    assert skill_call_attributes("Skill", '{"skill": "loop"}') == {}
    assert skill_call_attributes("Skill", {"skill": "   "}) == {}
    assert skill_call_attributes("Skill", {"skill": 123}) == {}


def test_long_skill_name_capped_at_256_chars():
    out = skill_call_attributes("Skill", {"skill": "x" * 500})
    assert len(out[SKILL_CALL_NAME_ATTR]) == 256
