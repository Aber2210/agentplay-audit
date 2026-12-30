"""Shared parsing helpers for Claude Code JSONL transcripts.

The local ~/.claude file adapter and any other consumer of the Claude
Code JSONL format share these helpers: noise filtering, turn grouping and
message/source helpers.

The format is defined by Claude Code itself - keeping the helpers in one
place means a Claude Code format bump is a single edit.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import UTC, datetime

logger = logging.getLogger(__name__)

# Line types that are housekeeping, not conversation.
SKIP_TYPES = {"progress", "system", "file-history-snapshot", "queue-operation", "summary"}

# Regex helpers for slash-command markers in user messages.
_RE_COMMAND_NAME = re.compile(r"<command-name>([^<]+)</command-name>", re.IGNORECASE)
_RE_COMMAND_MESSAGE = re.compile(r"<command-message>([^<]+)</command-message>", re.IGNORECASE)


def parse_dt(value: str) -> datetime:
    """Parse an ISO-8601 timestamp (with `Z` shorthand) into an AWARE datetime.

    An offset-less value is read as UTC: every caller compares or maxes these
    against `Z`/offset timestamps from the same transcript, and Python refuses
    a naive/aware comparison — one bare timestamp would otherwise turn a
    whole session's capture into a TypeError.
    """
    value = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def safe_parse_dt(value: object) -> datetime | None:
    """:func:`parse_dt`, but never raises: None for a non-string or malformed value."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return parse_dt(value)
    except ValueError:
        return None


def safe_parse_dt_utc(value: object) -> datetime | None:
    """`safe_parse_dt` normalized to aware UTC via `astimezone(UTC)` (naive values read as UTC)."""
    dt = safe_parse_dt(value)
    return dt.astimezone(UTC) if dt is not None else None


def drop_untyped(container: dict, keys: tuple[str, ...], kind: type | tuple) -> None:
    """Delete the ``keys`` whose value is not a ``kind``, so ``.get`` defaults apply.

    ``.get(key, default)`` only covers an ABSENT key; a retyped value (``null``, a
    number where an id string belongs) would raise deep inside a parser. Removing
    it at the boundary makes it read as absent instead.
    """
    for key in keys:
        if key in container and not isinstance(container[key], kind):
            del container[key]


def as_count(value: object) -> int:
    """``value`` as a token count: 0 when absent, null, negative, or not numeric."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return 0
    try:
        return max(int(value), 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def as_dict(value: object) -> dict:
    """``value`` when it is a dict, else ``{}`` -- for fields a newer schema may retype."""
    return value if isinstance(value, dict) else {}


def extract_user_content(message: dict) -> str:
    """Pull the text out of a user message — handles str / list-of-blocks."""
    if not isinstance(message, dict):
        return ""
    content = message.get("content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        texts = []
        for block in content:
            if isinstance(block, dict):
                if block.get("type") == "text":
                    texts.append(block.get("text", ""))
            elif isinstance(block, str):
                texts.append(block)
        return "\n".join(texts)
    return str(content)


def extract_tool_results(message: dict) -> dict[str, dict]:
    """Pull `tool_use_id -> tool_result_block` from a user message."""
    if not isinstance(message, dict):
        return {}
    content = message.get("content", [])
    if not isinstance(content, list):
        return {}
    results = {}
    for block in content:
        if isinstance(block, dict) and block.get("type") == "tool_result":
            tool_use_id = block.get("tool_use_id", "")
            if tool_use_id:
                results[tool_use_id] = block
    return results


# Reserved key stamped onto every parsed line dict by `parse_lines`: the byte
# offset of the line's START within the normalized stream. Leading
# underscore keeps it visually distinct from real transcript keys; nothing in
# any known agent transcript format uses this name. Consumers that
# hash or re-serialize a line dict must exclude it.
SOURCE_OFFSET_KEY = "_ent_offset"
# A content hash of the raw record, stamped beside the offset so every
# parser's spans carry the same anchor block.
SOURCE_HASH_KEY = "_ent_hash"
# The addressable row/document key of a record from a REWRITTEN source (a
# vscdb composer bubble id, an opencode message id) - the resume anchor where
# a byte offset cannot be one. Stamped by the producer that knows the key
# (the Cursor synthesizer, opencode's own record id), carried as
# `source.row_cursor`, and - like every stamp key - excluded from the content
# hash, so adding it never re-identifies a turn already stored under its hash.
SOURCE_ROW_CURSOR_KEY = "_ent_row_cursor"
_STAMP_KEYS = frozenset({SOURCE_OFFSET_KEY, SOURCE_HASH_KEY, SOURCE_ROW_CURSOR_KEY})

SOURCE_KIND_JSONL = "jsonl"
SOURCE_KIND_SQLITE = "sqlite"
SOURCE_KIND_JSON_DOC = "json_doc"


def record_hash(record: object) -> str | None:
    """Content-anchored identity of one raw record.

    16 hex chars of sha1 over the canonical JSON of the record with the
    parser's own stamps removed — identical regardless of where a rewrite
    placed the line. None when the record cannot be serialised.
    """
    if not isinstance(record, dict):
        return None
    try:
        body = {k: v for k, v in record.items() if k not in _STAMP_KEYS}
        canonical = json.dumps(body, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return None
    return hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:16]


def _has_usable_type(obj: object) -> bool:
    """A decoded line is a record only when it is a dict whose ``type`` (if any) is a string.

    Every parser keys on ``type`` (set membership, dict dispatch); a list or dict
    there is unhashable and would abort the whole session.
    """
    return isinstance(obj, dict) and isinstance(obj.get("type", ""), str)


def _drop_bad_timestamp(obj: dict) -> None:
    """Remove a non-ISO ``timestamp`` so downstream time math treats it as absent.

    The rest of the record is still readable, so it is kept rather than skipped.
    """
    if "timestamp" in obj and safe_parse_dt(obj["timestamp"]) is None:
        del obj["timestamp"]


def _normalize_jsonl_bytes(data: bytes) -> bytes:
    """Replace invalid UTF-8 for stable anchors; valid bytes pass through uncopied."""
    try:
        data.decode("utf-8")
        return data
    except UnicodeDecodeError:
        return data.decode("utf-8", errors="replace").encode("utf-8")


def _iter_stamped_records(data: bytes, *, skip_claude_noise: bool = False):
    """Shared JSONL loop: decode, guard, stamp anchors, drop bad timestamps.

    ``skip_claude_noise`` adds the Claude Code noise filter used by
    :func:`parse_lines` (``SKIP_TYPES`` and snapshot records); those lines are
    ignored without counting toward the unreadable-line debug total.
    """
    data = _normalize_jsonl_bytes(data)
    offset = 0
    skipped = 0
    for raw_line in data.split(b"\n"):
        line_start = offset
        offset += len(raw_line) + 1
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            obj = json.loads(raw_line)
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
            skipped += 1
            continue
        if not _has_usable_type(obj):
            skipped += 1
            continue
        if skip_claude_noise:
            if obj.get("type", "") in SKIP_TYPES:
                continue
            if "snapshot" in obj and "messageId" in obj:
                continue
        obj[SOURCE_HASH_KEY] = record_hash(obj)
        obj[SOURCE_OFFSET_KEY] = line_start
        _drop_bad_timestamp(obj)
        yield obj
    if skipped:
        logger.debug("skipped %d unreadable JSONL line(s)", skipped)


def parse_jsonl_records(data: bytes) -> list[dict]:
    """Every dict line of a JSONL document, each stamped with its source anchors.

    The generic sibling of :func:`parse_lines` (which additionally applies
    claude-code's noise filter): no type is skipped, every kept dict carries
    :data:`SOURCE_OFFSET_KEY` (byte offset of its line's start in the
    normalized stream, stable across re-parses of an append-only file) and
    :data:`SOURCE_HASH_KEY` (see :func:`record_hash`). Used by the parsers of
    every append-only JSONL agent (codex, kiro, opencode, cursor-agent
    transcripts) so all of them carry the same anchor block.
    """
    return list(_iter_stamped_records(data))


def source_attrs(
    record: object, *, kind: str = SOURCE_KIND_JSONL, row_cursor: str | None = None
) -> dict:
    """The span attributes of the source-cursor block for one originating record.

    ``source.kind`` always; ``source.byte_offset`` and ``source.content_hash``
    when the record carries the stamps (:func:`parse_jsonl_records`), the
    hash computed on the fly for an unstamped record so a parser that builds
    its own records still anchors them; ``source.row_cursor`` when the caller
    passes one or the record carries :data:`SOURCE_ROW_CURSOR_KEY`
    (rewritten sources whose records have an addressable key).
    Pure.
    """
    attrs: dict = {"source.kind": kind}
    if isinstance(row_cursor, str) and row_cursor:
        attrs["source.row_cursor"] = row_cursor
    if not isinstance(record, dict):
        return attrs
    offset = record.get(SOURCE_OFFSET_KEY)
    if offset is not None:
        attrs["source.byte_offset"] = offset
    content_hash = record.get(SOURCE_HASH_KEY) or record_hash(record)
    if content_hash is not None:
        attrs["source.content_hash"] = content_hash
    stamped = record.get(SOURCE_ROW_CURSOR_KEY)
    if "source.row_cursor" not in attrs and isinstance(stamped, str) and stamped:
        attrs["source.row_cursor"] = stamped
    return attrs


def parse_lines(data: bytes) -> list[dict]:
    """Parse JSONL bytes into dicts, skipping non-conversation lines.

    Each kept dict is stamped with :data:`SOURCE_OFFSET_KEY` — the byte
    offset of its line's start (a transcript-anchored identity, stable
    across re-parses of an append-only file because earlier bytes never move). Offsets are measured over the
    NORMALIZED stream (post `errors="replace"` re-encode below), not the
    raw file bytes — the two differ only when the file held invalid UTF-8,
    and stability across re-parses (which all run the same normalization)
    is the property that matters, not agreement with `stat().st_size`.
    """
    return list(_iter_stamped_records(data, skip_claude_noise=True))


def _is_image_source_line(msg: dict, text: str | None = None) -> bool:
    """Image-source reference lines aren't real user turns."""
    if text is None:
        text = extract_user_content(msg)
    return text.startswith("[Image source:") or text.startswith("[Image: source:")


def _is_meta_message(msg: dict, text: str | None = None) -> bool:
    """Claude Code's own system markers + slash-command wrappers.

    These records are harness envelopes rather than developer-authored
    prompts, so turn grouping filters them out before opening a turn.
    """
    text = extract_user_content(msg) if text is None else text
    text = text.strip()
    if not text:
        return True
    head = text[:200]
    if head.startswith("[Request interrupted by user"):
        return True
    if head.startswith("<task-notification>"):
        return True
    if head.startswith("<local-command-caveat>") or head.startswith("<local-command-stdout>"):
        return True
    if "being continued from a previous conversation" in head:
        return True
    if head.lower().startswith("base directory for this skill:"):
        return True
    if head.startswith("<command-name>/compact"):
        return True
    if head.startswith("<command-name>") or head.startswith("<command-message>"):
        stripped = _RE_COMMAND_NAME.sub("", text)
        stripped = _RE_COMMAND_MESSAGE.sub("", stripped)
        stripped = re.sub(r"<command-args>[^<]*</command-args>", "", stripped)
        stripped = stripped.strip()
        if not stripped or len(stripped) < 30:
            return True
    return False


def group_into_turns(lines: list[dict]) -> list[dict]:
    """Group conversation lines into turns (user → assistant exchanges).

    Each turn dict has:
      user                       — the user message line (or None)
      assistants                 — list of assistant message lines
      tool_results               — {tool_use_id: tool_result_block}
      tool_result_timestamps     — {tool_use_id: timestamp}
    """
    turns: list[dict] = []
    current_turn: dict | None = None

    for line in lines:
        line_type = line.get("type", "")

        if line_type == "user":
            msg = line.get("message", {})
            tool_results = extract_tool_results(msg)

            if tool_results and current_turn:
                current_turn["tool_results"].update(tool_results)
                ts = line.get("timestamp", "")
                for tid in tool_results:
                    current_turn["tool_result_timestamps"][tid] = ts
            elif _is_image_source_line(msg) and current_turn:
                pass
            elif _is_meta_message(msg):
                pass
            else:
                if current_turn:
                    turns.append(current_turn)
                current_turn = {
                    "user": line,
                    "assistants": [],
                    "tool_results": {},
                    "tool_result_timestamps": {},
                }

        elif line_type == "assistant":
            if current_turn is None:
                current_turn = {
                    "user": None,
                    "assistants": [],
                    "tool_results": {},
                    "tool_result_timestamps": {},
                }
            current_turn["assistants"].append(line)

    if current_turn:
        turns.append(current_turn)

    return turns


__all__ = [
    "SOURCE_OFFSET_KEY",
    "extract_tool_results",
    "extract_user_content",
    "group_into_turns",
    "parse_dt",
    "parse_lines",
]
