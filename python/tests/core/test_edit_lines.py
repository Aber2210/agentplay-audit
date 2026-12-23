"""Unit tests for `ingestion/coding_agent/edit_lines.py` — AI lines of code.

Two properties matter and are pinned here: an `Edit` in context charges only
the lines it actually changed (not the whole surrounding block), and a payload
that cannot be counted stays unmeasured (None) rather than reporting 0.
"""

from __future__ import annotations

import json

import pytest

from agentplay._core.ingestion.coding_agent.edit_lines import (
    count_patch_lines,
    edit_line_counts,
)

# ── per-call counting ───────────────────────────────────────────────


def test_edit_charges_only_the_changed_line() -> None:
    """A one-line change inside a block is 1 added / 1 removed, not 3 each.

    This is the whole reason the module runs a real diff instead of measuring
    both strings — charging the surrounding context would inflate every session
    that edits in place.
    """
    counts = edit_line_counts(
        "Edit",
        json.dumps(
            {
                "file_path": "/a/b.py",
                "old_string": "def f():\n    return 1\n",
                "new_string": "def f():\n    return 2\n",
            }
        ),
    )
    assert counts == (1, 1)


def test_pure_insertion_removes_nothing() -> None:
    counts = edit_line_counts(
        "Edit",
        json.dumps({"old_string": "a\nb\n", "new_string": "a\nNEW\nb\n"}),
    )
    assert counts == (1, 0)


def test_write_counts_whole_body_as_added() -> None:
    """`Write` carries no prior text, so its body is all additions."""
    counts = edit_line_counts("Write", json.dumps({"content": "one\ntwo\nthree"}))
    assert counts == (3, 0)


def test_trailing_newline_does_not_invent_a_line() -> None:
    assert edit_line_counts("Write", json.dumps({"content": "only\n"})) == (1, 0)


def test_multiedit_sums_its_edits() -> None:
    counts = edit_line_counts(
        "MultiEdit",
        json.dumps(
            {
                "file_path": "/a/b.py",
                "edits": [
                    {"old_string": "x\n", "new_string": "y\n"},
                    {"old_string": "", "new_string": "added\n"},
                ],
            }
        ),
    )
    assert counts == (2, 1)


def test_unhashable_tool_name_returns_none_not_typeerror() -> None:
    """`tool.name` is a span attribute, so a malformed transcript can put a list
    or dict there. `in` on an unhashable raises TypeError; one malformed tool
    must not abort counting.
    """
    assert edit_line_counts(["Edit"], '{"new_string": "x"}') is None
    assert edit_line_counts({"tool": "Edit"}, '{"new_string": "x"}') is None
    assert edit_line_counts(None, '{"new_string": "x"}') is None


def test_uncountable_inputs_are_none_not_zero() -> None:
    """Unknown must never collapse to a confident 0."""
    assert edit_line_counts("Bash", json.dumps({"command": "sed -i s/a/b/ f.py"})) is None
    assert edit_line_counts("Read", json.dumps({"file_path": "/a/b.py"})) is None
    assert edit_line_counts("Edit", "not json at all") is None
    assert edit_line_counts("Edit", json.dumps({"file_path": "/a/b.py"})) is None
    assert edit_line_counts("Edit", "") is None
    assert edit_line_counts("Edit", None) is None


# ── codex apply_patch ───────────────────────────────────────────────


def test_count_patch_lines_counts_hunk_content_only() -> None:
    body = (
        "*** Begin Patch\n"
        "*** Update File: a.py\n"
        "@@ -1,3 +1,3 @@\n"
        " context\n"
        "-old line\n"
        "+new line\n"
        "+extra line\n"
        "*** End Patch\n"
    )
    assert count_patch_lines(body) == (2, 1)


def test_count_patch_lines_counts_double_prefixed_content() -> None:
    """apply_patch has no `+++` / `---` file markers to skip.

    A source line beginning `++` is encoded `+++`, so treating those as unified-
    diff markers silently undercounted every such added line.
    """
    body = "*** Update File: a.cpp\n+++i;\n+plain\n---j;\n"
    assert count_patch_lines(body) == (2, 1)


def test_stamped_counts_survive_truncation() -> None:
    """The whole point of stamping at parse time.

    Codex apply_patch spans are often cut
    mid-string by the parser's 2,000-char cap, so `json.loads` fails. The stamp
    sits in the retained prefix and is read by regex instead.
    """
    truncated = (
        '{"file_path": "a.py", "lines_added": 42, "lines_removed": 7, '
        '"patch": "*** Begin Patch\\n+one\\n+tw'
    )
    with pytest.raises(json.JSONDecodeError):
        json.loads(truncated)
    assert edit_line_counts("Edit", truncated) == (42, 7)


def test_stamped_counts_win_over_the_payload_body() -> None:
    """A stamp was computed before truncation, so it is the better source."""
    stamped = (
        '{"file_path": "a.py", "lines_added": 99, "lines_removed": 1, '
        '"patch": "*** Begin Patch\\n+only-one-line\\n*** End Patch\\n"}'
    )
    assert edit_line_counts("Edit", stamped) == (99, 1)


def test_unstamped_patch_payload_is_still_unmeasured() -> None:
    """An older parser emitted no stamp and no old_string / new_string."""
    complete = json.dumps({"file_path": "a.py", "patch": "*** Begin Patch\n+x\n"})
    assert edit_line_counts("Edit", complete) is None

