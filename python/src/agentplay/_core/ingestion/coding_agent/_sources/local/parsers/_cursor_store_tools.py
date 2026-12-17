"""Tool-call normalization, skill detection and tool spans for the Cursor store parser."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import datetime

from agentplay._core.code_authorship import extract_edit_evidence
from agentplay._core.ingestion.coding_agent._paths import basename as path_basename
from agentplay._core.ingestion.coding_agent._sources._jsonl_utils import (
    _SKILL_BODY_MAX_CHARS,
    SOURCE_KIND_SQLITE,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers._common import TRUNCATE
from agentplay._core.ingestion.coding_agent.produced import (
    creation_command_attributes,
    creation_output_attributes,
)
from agentplay._core.ingestion.coding_agent.skill_names import skill_name_from_skill_md_path
from agentplay._core.ingestion.coding_agent.spans import SpanData
from agentplay._core.ingestion.coding_agent.tool_taxonomy import aliases_for

# Raw -> canonical tool names live in the shared table (tool_taxonomy.py).
_TOOL_ALIASES: dict[str, str] = aliases_for("cursor")


def _skill_body_from_result(result: dict | None) -> str:
    """Best-effort SKILL.md body from a Read tool-result part; "" if unavailable.

    The part's own
    ``"result"`` value is a JSON-encoded string wrapping ``{"contents": "..."}``.
    Handle a plain dict too (some materializations may skip the string-encoding
    step) since either shape is plausible.

    A THIRD shape also occurs: ``"result"`` as a plain
    string that is the file's literal content, not JSON at all (e.g. the file
    starts with ``---`` frontmatter, which is invalid JSON). The caller only
    reaches this function after confirming the read targeted a SKILL.md file,
    so a string that fails to parse as JSON is the body itself, not garbage —
    treating it as empty would drop that whole shape. Never raises -
    a body is a nice-to-have; a parse failure here must not break the span.
    """
    if not isinstance(result, dict):
        return ""
    raw = result.get("result", "")
    if isinstance(raw, dict):
        contents = raw.get("contents")
        return contents if isinstance(contents, str) else ""
    if isinstance(raw, str) and raw:
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return raw
        if isinstance(parsed, dict):
            contents = parsed.get("contents")
            return contents if isinstance(contents, str) else ""
        return ""
    return ""


# Lives in `skill_names` so every caller derives names through the SAME
# function - two copies of this rule is exactly how two names for one skill
# come to differ. Kept as a module-local alias: this parser and its tests
# reference it by the private name, and the indirection costs nothing.
_skill_name_from_skill_md_path = skill_name_from_skill_md_path


def _skill_read_from_tool(
    tool_name: str, args: dict, result: dict | None
) -> tuple[str, str] | None:
    """Detect a Cursor skill invocation from an already-resolved Read call.

    Cursor has no dedicated ``Skill``/``activate_skill`` tool — that vocabulary
    is Claude Code's. Cursor's own skills system is invoked by the model
    reading the skill's SKILL.md file with a plain Read call, per Cursor's own
    injected instructions ("read the skill file at the provided absolute path
    using the Read tool"). Confirmed against this machine's real local Cursor
    IDE history — the tool name in that capture was
    ``read_file_v2``, already aliased to ``"Read"`` by ``_TOOL_ALIASES`` above.

    Matches on the file's basename only (case-insensitive) via
    `_skill_name_from_skill_md_path` — see that function for why a fixed root
    directory doesn't work here.

    Args:
        tool_name: the tool name AFTER `_TOOL_ALIASES` resolution (e.g. "Read",
            not "read_file_v2").
        args: the tool call's args, already passed through
            `_normalize_file_path_arg` (so `"file_path"` is present when
            resolvable).
        result: the matching tool-result part, or None if the call never
            completed.

    Returns:
        `(canonical_skill_name, body)` when this call read a SKILL.md file
        with a resolvable canonical name (`body` is `""` when the result
        carried no usable content, INCLUDING a failed read — see below);
        `None` when this isn't a skill read.
    """
    if tool_name != "Read":
        return None
    file_path = args.get("file_path")
    if not isinstance(file_path, str) or not file_path:
        return None
    if path_basename(file_path).lower() != "skill.md":
        return None
    canonical = _skill_name_from_skill_md_path(file_path)
    if canonical is None:
        return None
    # A failed read (file missing, permission denied, ...) still names the
    # attempted skill, but its "result" is an error string/blob, not file
    # content — post-, a non-JSON string is otherwise treated as the
    # literal body, so an unguarded call here would store the error message
    # as the skill's body. Same empty-body contract as a dangling call with
    # no result at all.
    if result is not None and _tool_result_is_error(result):
        return canonical, ""
    return canonical, _skill_body_from_result(result)


def _event_hash(event: dict | None) -> str | None:
    """Content-anchored identity for one raw NDJSON event.

    Cursor's cache file is REGENERATED on every materialization (the whole
    NDJSON is rewritten), so byte offsets are not stable between reads —
    unlike claude-code's append-only JSONL. A canonical-JSON hash of the
    event dict is the stable identity instead: the same message content
    hashes the same regardless of where the rewrite placed it. 16 hex chars
    of sha1 — collision space is per-session (tens to hundreds of events).
    """
    if not isinstance(event, dict):
        return None
    # The parser's own `_ent_*` stamps (the bubble id the synthesizer adds
    # as the row cursor) are not content - stripping them keeps every hash
    # identical to what the same message hashed to before the stamp existed.
    body = {k: v for k, v in event.items() if not (isinstance(k, str) and k.startswith("_ent_"))}
    try:
        canonical = json.dumps(body, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return None
    return hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:16]


def _build_tool_span(
    trace_id: str,
    turn_id: str,
    call: dict | None,
    result: dict | None,
    start: datetime,
    end: datetime,
    skill_counts: Counter[str],
    skill_bodies: dict[str, str],
    row_cursor: str | None = None,
) -> SpanData:
    """One tool-call/tool-result pair -> a tool span.

    Tool names are aliased to the canonical Claude/Codex vocabulary via
    `_TOOL_ALIASES`. Every other local parser here passes tool names
    through unaliased because their native names ARE canonical; Cursor's
    aren't, so this is the one parser that needs the table. Unknown names
    pass through unchanged.

    Args are also normalized here (see `_normalize_file_path_arg`) so the
    shared `file_paths.py` extractor — which only ever matches a
    `"file_path"` key, on purpose, to stay byte-identical for Claude/
    Codex/opencode — finds Cursor's file too. This keeps the Cursor-only
    quirk (its args key the touched file as `"path"`/`"paths"`) confined
    to this parser instead of widening the shared extractor.

    `skill_counts`/`skill_bodies` are mutated in place when this call turns
    out to be a Cursor skill invocation (see `_skill_read_from_tool`)
    — done here rather than at the call sites so the tool-name-alias + arg-
    normalization logic this needs stays in one place.
    """
    raw_name = (call or {}).get("toolName")
    raw_name = raw_name if isinstance(raw_name, str) and raw_name else "unknown"
    tool_name = _TOOL_ALIASES.get(raw_name, raw_name)
    args = (call or {}).get("args", {})
    if isinstance(args, dict):
        args = _normalize_file_path_arg(args)
        skill = _skill_read_from_tool(tool_name, args, result)
        if skill is not None:
            canonical, body = skill
            skill_counts[canonical] += 1
            # Capped the same as the Claude Code path (`_skill_body_after_marker`)
            # — a Read result can embed arbitrarily large file content otherwise.
            body = body[:_SKILL_BODY_MAX_CHARS] if body else body
            if body and len(body) > len(skill_bodies.get(canonical, "")):
                skill_bodies[canonical] = body
    input_value = args if isinstance(args, str) else json.dumps(args)

    output_value = ""
    is_error = False
    if result is not None:
        raw_result = result.get("result", "")
        output_value = raw_result if isinstance(raw_result, str) else json.dumps(raw_result)
        is_error = _tool_result_is_error(result)

    call_id = (call or {}).get("toolCallId") or f"{turn_id}:{start.isoformat()}"
    source_attrs: dict = {}
    native_call_id = (call or {}).get("toolCallId")
    if native_call_id:
        # Cursor's own toolCallId — content-anchored, survives the
        # cache rewrite (carried explicitly, same reasoning as claude-code's
        # source.tool_use_id).
        source_attrs["source.tool_call_id"] = str(native_call_id)
    content_hash = _event_hash(call) or _event_hash(result)
    if content_hash is not None:
        source_attrs["source.content_hash"] = content_hash
        source_attrs["source.kind"] = SOURCE_KIND_SQLITE
    if row_cursor:
        source_attrs["source.row_cursor"] = row_cursor
    # Native tool-call IDs repeat across IDE bubbles. The bubble identifies
    # the occurrence while the vendor ID above remains useful for correlation.
    occurrence_id = f"{call_id}:{row_cursor}" if row_cursor else call_id
    command_attrs = creation_command_attributes(input_value, tool_name)
    return SpanData(
        span_id=f"{trace_id}:tool:{occurrence_id}",
        trace_id=trace_id,
        parent_id=turn_id,
        name=tool_name,
        span_kind="CHAIN",
        status_code="UNSET" if result is None else ("ERROR" if is_error else "OK"),
        start_time=start,
        end_time=end,
        attributes={
            "tool.name": tool_name,
            "code.edit_evidence": extract_edit_evidence(
                "apply_patch" if raw_name == "ApplyPatch" else tool_name,
                input_value,
                successful=result is not None and not is_error,
            ),
            "input.value": input_value[:TRUNCATE],
            **command_attrs,
            **creation_output_attributes(
                output_value,
                command_attrs.get("pr.create.provider"),
                command_attrs.get("pr.create.repository"),
            ),
            "output.value": output_value[:TRUNCATE],
            **source_attrs,
        },
    )


def _normalize_file_path_arg(args: dict) -> dict:
    """Alias Cursor's `path`/`paths`/`targetFile`/`relativeWorkspacePath` arg
    keys to `file_path`.

    Cursor's Read/Edit/
    Grep/StrReplace key the touched file as `"path"`; ReadLints keys it as
    a `"paths"` list. IDE composer's `*_v2` tools use different keys entirely
    (`read_file_v2`/`edit_file_v2` calls never carry `"path"`/`"paths"`):
    `read_file_v2` (aliased to `"Read"`) carries `"targetFile"`
    (`"effectiveUri"` is also present but duplicates `"targetFile"`, so it is
    redundant to check separately) and `edit_file_v2` (aliased to `"Edit"`)
    carries `"relativeWorkspacePath"`. Without these, a
    `_TOOL_ALIASES`-resolved `"Read"`/`"Edit"` call never gets a `file_path`,
    which would break Cursor skill-name resolution AND every other
    `file_paths.py` consumer (read/edit/search counters, blind-edit-rate,
    file attribution) for the entire IDE composer surface. Every other local
    parser's native tool args already carry `"file_path"`, which is the only
    key `file_paths.py`'s shared extractor matches — so this is where
    Cursor's shape gets translated, not the shared module.

    Only fills `file_path` when it's absent, and never mutates/removes the
    original key — purely additive. Glob's `target_directory`/
    `targetDirectory` names a directory, not one file, so it's deliberately
    left unmapped rather than fabricating a `file_path` for it. Shell/`Bash`-
    style `"command"` strings are left untouched too — Cursor's shell calls
    get no `file_path`, matching how Claude's `Bash` calls are handled.

    `file_path` is PREPENDED, not appended: `_build_tool_span` serializes
    these args to JSON and truncates to `TRUNCATE` chars for the span's
    `input.value`, which `file_paths.py`'s regex then scans — a key added at
    the end can be sheared off by that truncation before it's ever read.
    This matters in practice for `edit_file_v2`, whose args carry the whole
    edit diff under `streamingContent`, easily past `TRUNCATE` on its own.

    Args:
        args: The tool-call's raw `args` dict (already confirmed a dict
            by the caller).

    Returns:
        `args` unchanged, or a shallow copy with `file_path` added.
    """
    if "file_path" in args:
        return args
    path = args.get("path")
    if isinstance(path, str) and path:
        return {"file_path": path, **args}
    paths = args.get("paths")
    if isinstance(paths, list) and paths and isinstance(paths[0], str) and paths[0]:
        return {"file_path": paths[0], **args}
    target_file = args.get("targetFile")
    if isinstance(target_file, str) and target_file:
        return {"file_path": target_file, **args}
    relative_workspace_path = args.get("relativeWorkspacePath")
    if isinstance(relative_workspace_path, str) and relative_workspace_path:
        return {"file_path": relative_workspace_path, **args}
    return args


def _tool_result_is_error(result: dict) -> bool:
    """Best-effort error detection on a tool-result part."""
    status = result.get("status") or result.get("state")
    if isinstance(status, str) and ("error" in status.lower() or "fail" in status.lower()):
        return True
    return result.get("success") is False or bool(result.get("error") or result.get("isError"))
