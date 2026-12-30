"""Per-agent transcript head scanning and metadata extraction.

Reads only the leading bytes of a transcript to detect its agent shape and
extract cwd, branch, session id and counts. Kept separate from
``_local_support``'s index/manifest bookkeeping so per-agent format quirks have
one home.
"""

from __future__ import annotations

import io
import json
import re
from pathlib import Path

from agentplay._core.ingestion.coding_agent._sources.local.parsers import (
    AgentType,
    detect_agent,
)

# A Zed conversation document opens with `{"id": ..., "messages": [...]}`
# (pretty-printed), so both markers appear in the first few hundred bytes. Used
# only when a document is too large for the head read to hold all of it, as a
# shape check in place of a parse that cannot succeed.
_ZED_MESSAGES_RE = re.compile(rb'"messages"\s*:\s*\[')
_ZED_ROLE_RE = re.compile(rb'"role"\s*:\s*"(?:user|assistant)"')


def _looks_like_zed_conversation(head: bytes) -> bool:
    """True when a truncated head still carries Zed's conversation shape.

    Two loose substring hits were not enough: `{"messages": "not a list"}` with
    a `role` key anywhere passed and produced a phantom one-event session. The
    markers now pin the array opener and a user/assistant role.
    """
    return bool(_ZED_MESSAGES_RE.search(head)) and bool(_ZED_ROLE_RE.search(head))


def _zcode_session_id(jsonl_file: Path) -> str:
    """`model-io-sess_x.jsonl` and its `.slim` mirror both name `sess_x`.

    The mirror is `<full name>.slim.jsonl`, so a plain `Path.stem` leaves a
    `.jsonl.slim` tail and the two would index as different sessions.
    """
    name = jsonl_file.name
    if name.endswith(".slim.jsonl"):
        name = name[: -len(".slim.jsonl")]
    stem = name[: -len(".jsonl")] if name.endswith(".jsonl") else name
    if stem.startswith("model-io-"):
        stem = stem[len("model-io-") :]
    return f"local:{AgentType.ZCODE}:{stem}"


def _zcode_head_has_session(head: bytes) -> bool:
    """True when the first record that parses carries a top-level `sessionId`.

    A substring test is not enough: a fetched page quoted into a record puts
    the same bytes in the file and would index a phantom session. Fall back to
    the substring only when the line is too large to parse here (the head can
    cut a >16 MB record in half), where the permissive answer at least keeps a
    real session.
    """
    for raw in head.splitlines()[:20]:
        line = raw.strip()
        if not line.startswith(b"{"):
            continue
        try:
            doc = json.loads(line)
        except (ValueError, RecursionError):
            break
        if isinstance(doc, dict):
            sid = doc.get("sessionId")
            return isinstance(sid, str) and bool(sid)
    return b'"sessionId"' in head


def _agent_detected(buf: bytes) -> bool:
    """``_read_head`` stop predicate for callers that need an agent marker.

    Detection is the reason the head is being read at all, so it is also the
    only honest place to stop reading. A line count cannot know whether the
    identifying record has been seen yet.
    """
    return detect_agent(buf) is not None


# Record types that carry no conversation: Claude Code session metadata and the
# Cursor end-of-turn marker. A file made only of these has nothing to map.
_NON_CONVERSATION_TYPES = frozenset(
    {
        "agent-name",
        "ai-title",
        "attachment",
        "cost-state",
        "file-history-snapshot",
        "last-prompt",
        "mode",
        "permission-mode",
        "queue-operation",
        "summary",
        "system",
        "turn_ended",
    }
)


def _is_metadata_only(head: bytes) -> bool:
    """True when every record in ``head`` is a known non-conversation type.

    Deliberately narrow: an unknown ``type``, or a head with no parseable
    record at all, is not metadata-only, so real format drift still reaches the
    "agent detection failed" warning instead of being filed as empty.
    """
    parsed = False
    for line in head.split(b"\n"):
        try:
            rec = json.loads(line)
        except (ValueError, RecursionError):  # blank, truncated, or split mid-character
            continue
        if not isinstance(rec, dict):
            continue
        kind = rec.get("type")
        if not isinstance(kind, str) or kind not in _NON_CONVERSATION_TYPES:
            return False
        parsed = True
    return parsed


def _cwd_from_codex_head(head: bytes) -> str | None:
    """The absolute `cwd` Codex records in its `session_meta` line.

    Codex stamps the working directory once, in the opening `session_meta`
    payload (unlike Claude Code, which repeats it on every record). This is
    machine-independent, so it stays correct for transcripts copied from
    another machine - and it's the key mapped to `owner/repo` via the
    manifest's `cwd_repos`, so without capturing it a Codex session can't
    resolve a repo.
    """
    # Scan every line `_read_head` returned, not a fixed count. `_read_head`
    # already bounds the work (it stops at ~64KB / 5MB), so a second cap here
    # would drop valid sessions: transcripts can open with many lines of
    # metadata (`ai-title`, `agent-name`, `permission-mode`,
    # `file-history-snapshot`, `cursor_usage_event`) before the first real
    # record, and a `cursor_usage_event` stream can be the only place billed
    # tokens live.
    for raw_line in head.split(b"\n"):
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            obj = json.loads(raw_line)
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
            # A byte-truncated head can split a multi-byte UTF-8 char.
            continue
        if not isinstance(obj, dict):
            continue
        if obj.get("type") == "session_meta":
            payload = obj.get("payload")
            if not isinstance(payload, dict):
                continue
            cwd = payload.get("cwd", "")
            return cwd.rstrip("/") if isinstance(cwd, str) and cwd else None
    return None


def _first_field_in_cc_head(head: bytes, key: str) -> str | None:
    """First non-empty string value for `key` among the head's session lines.

    Claude Code stamps `cwd` and `gitBranch` on (nearly) every record, so the
    first record carrying them is normally line 1 and this returns immediately.

    Scans every line the head holds rather than a fixed count. The head is
    already bounded by ``_read_head``'s ``max_bytes``, and a session whose first
    real record sits deep in the file has its ``cwd`` and ``gitBranch`` on that
    same record, so a line cap would return None for both and the session would
    have no repo attribution. A record carrying the field is the only thing
    worth stopping on; a line number never is.
    """
    for raw_line in head.split(b"\n"):
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            obj = json.loads(raw_line)
        except (json.JSONDecodeError, ValueError, RecursionError):
            continue
        if not isinstance(obj, dict):
            continue
        val = obj.get(key)
        if isinstance(val, str) and val:
            return val
    return None


def _cwd_from_cc_head(head: bytes) -> str | None:
    """The `cwd` Claude Code stamps on its session lines.

    Unlike the on-disk project slug, cwd is **machine-independent** — it
    stays correct when the transcript was copied from another
    developer's machine, where the slug's real path doesn't exist to walk.
    """
    return _first_field_in_cc_head(head, "cwd")


def _branch_metadata(data: bytes, agent: AgentType) -> tuple[str | None, list[str]]:
    """Read observed branch fields in transcript order, excluding subagents.

    No local git lookup: sessions may have run on another machine.
    Claude Code records changes per event, Codex in session_meta.git, and
    Copilot in its session context. Other formats without a branch stay empty.
    """
    latest = None
    branches: list[str] = []
    for line in io.BytesIO(data):
        # Cheap prefilter: only records that can carry a branch for this agent
        # pay for a full json.loads (large transcripts are mostly tool output).
        if agent == AgentType.CLAUDE_CODE and b"gitBranch" not in line:
            continue
        if agent == AgentType.CODEX and b"session_meta" not in line:
            continue
        if agent == AgentType.COPILOT and b"branch" not in line:
            continue
        try:
            obj = json.loads(line)
        except (ValueError, UnicodeDecodeError, RecursionError):
            continue
        if not isinstance(obj, dict) or obj.get("isSidechain") is True:
            continue
        branch = None
        if agent == AgentType.CLAUDE_CODE:
            branch = obj.get("gitBranch")
        elif agent == AgentType.CODEX and obj.get("type") == "session_meta":
            payload = obj.get("payload")
            git = payload.get("git") if isinstance(payload, dict) else None
            branch = git.get("branch") if isinstance(git, dict) else None
        elif (
            agent == AgentType.COPILOT
            and isinstance(obj.get("type"), str)
            and obj["type"] in ("session.start", "session.resume")
        ):
            payload = obj.get("data")
            context = payload.get("context") if isinstance(payload, dict) else None
            branch = context.get("branch") if isinstance(context, dict) else None
        if isinstance(branch, str) and branch.strip():
            latest = branch.strip()
            if latest != "HEAD" and latest not in branches:
                branches.append(latest)
    return latest, branches


def _branch_from_cc_head(head: bytes) -> str | None:
    """Latest branch observed in the supplied head (full history loads on parse)."""
    return _branch_metadata(head, AgentType.CLAUDE_CODE)[0]


def _cwd_from_opencode_head(head: bytes) -> str | None:
    """The `cwd` opencode records on its assistant messages (`message.path.cwd`).

    Machine-independent (the session's working directory, not an on-disk slug),
    so it stays correct for transcripts copied from another machine - and it's what the repo
    resolver's manifest tier and Conductor-workspace detection key off. The
    opening record is a user message with no `path`, so scan a few lines to
    reach the first assistant message.
    """
    for raw_line in head.split(b"\n")[:30]:
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            obj = json.loads(raw_line)
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
            continue
        if not isinstance(obj, dict):
            continue
        message = obj.get("message")
        if isinstance(message, dict):
            path = message.get("path")
            cwd = path.get("cwd") if isinstance(path, dict) else None
            if isinstance(cwd, str) and cwd:
                return cwd.rstrip("/")
    return None


def _cwd_from_cursor_store_head(head: bytes) -> str | None:
    """The `cwd` Cursor's synthesized header line carries (line 1, `cursor_store_session`).

    Machine-independent (resolved from the store.db's workspace URI or the
    acp-sessions `meta.json` sidecar before materializing the header), same
    rationale as every other agent's cwd getter - it stays correct for
    transcripts copied from another machine.
    """
    for raw_line in head.split(b"\n")[:5]:
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            obj = json.loads(raw_line)
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
            continue
        if not isinstance(obj, dict):
            continue
        if obj.get("type") != "cursor_store_session":
            return None  # first real line isn't the header — nothing to find
        cwd = obj.get("cwd")
        return cwd.rstrip("/") if isinstance(cwd, str) and cwd else None
    return None


def _cursor_store_message_count(head: bytes) -> int:
    """Count real (non-header) message lines in a Cursor NDJSON head.

    The header (line 1) carries no conversation; `find_cursor_store_candidates`
    already refuses to materialize a session with zero messages, but a
    hand-edited file could still produce one - and `parse_cursor_store` would
    then yield an empty span list, which the pipeline treats as a
    FAILED session rather than a benign skip. Index time is where "nothing to
    index" can be told apart from "indexing broke", so callers use this to skip indexing such a file outright.
    """
    count = 0
    # Scan every line `_read_head` returned, not a fixed count. `_read_head`
    # already bounds the work (it stops at ~64KB / 5MB), so a second cap here
    # would drop valid sessions: transcripts can open with many lines of
    # metadata (`ai-title`, `agent-name`, `permission-mode`,
    # `file-history-snapshot`, `cursor_usage_event`) before the first real
    # record, and a `cursor_usage_event` stream can be the only place billed
    # tokens live.
    for i, raw_line in enumerate(head.split(b"\n")):
        if i == 0:
            continue  # header line
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            obj = json.loads(raw_line)
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
            continue
        if isinstance(obj, dict) and "role" in obj:
            count += 1
    return count


def _cwd_from_kiro_head(head: bytes) -> str | None:
    """The workspace root Kiro's synthesized header carries (`workspacePaths[0]`).

    Machine-independent (Kiro records the real path the developer had open in
    the IDE), so it survives copying - same rationale as every other agent's
    cwd getter.
    """
    for raw_line in head.split(b"\n")[:5]:
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            obj = json.loads(raw_line)
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
            continue
        if not isinstance(obj, dict):
            continue
        if obj.get("type") != "kiro_session":
            return None  # first real line isn't the header — nothing to find
        paths = obj.get("workspacePaths")
        if isinstance(paths, list) and paths and isinstance(paths[0], str) and paths[0]:
            return paths[0].rstrip("/")
        return None
    return None


def _kiro_event_count(head: bytes) -> int:
    """Count real (non-header) event lines in a Kiro NDJSON head.

    The header (line 1) carries no conversation. `find_kiro_candidates`
    already refuses to materialize a session with no `turn_end`, but a
    hand-edited file could still produce an event-less one — and `parse_kiro`
    would then yield an empty span list, which the pipeline
    treats as a FAILED session rather than a benign skip. Same guard, and same
    reasoning, as `_cursor_store_message_count`.
    """
    count = 0
    # Scan every line `_read_head` returned, not a fixed count. `_read_head`
    # already bounds the work (it stops at ~64KB / 5MB), so a second cap here
    # would drop valid sessions: transcripts can open with many lines of
    # metadata (`ai-title`, `agent-name`, `permission-mode`,
    # `file-history-snapshot`, `cursor_usage_event`) before the first real
    # record, and a `cursor_usage_event` stream can be the only place billed
    # tokens live.
    for i, raw_line in enumerate(head.split(b"\n")):
        if i == 0:
            continue  # header line
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            obj = json.loads(raw_line)
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
            continue
        if isinstance(obj, dict) and isinstance(obj.get("payload"), dict):
            count += 1
    return count


def _copilot_session_start(head: bytes) -> dict | None:
    """The ``data`` payload of the head's ``session.start`` event, if any."""
    for raw_line in head.split(b"\n"):
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            obj = json.loads(raw_line)
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
            continue
        if not isinstance(obj, dict):
            continue
        if obj.get("type") == "session.start":
            payload = obj.get("data")
            return payload if isinstance(payload, dict) else None
    return None


def _copilot_session_key(start: dict | None, jsonl_file: Path) -> str:
    """The session id segment for a Copilot transcript.

    Every current-layout file is literally named ``events.jsonl``, so the stem
    would collide every session onto one id. Prefer the header's own
    ``sessionId`` (the UUID ``copilot --resume`` takes); fall back to the
    per-session directory name for the current layout and to the stem for the
    legacy flat layout.
    """
    if start is not None:
        sid = start.get("sessionId")
        if isinstance(sid, str) and sid.strip():
            return sid.strip()
    if jsonl_file.stem == "events":
        return jsonl_file.parent.name
    return jsonl_file.stem


def _cwd_from_copilot_head(head: bytes, start: dict | None) -> str | None:
    """cwd from the ``session.start`` context, else the folder-trust notice.

    Legacy builds wrote no ``context`` on ``session.start``; their only cwd hint
    is the ``session.info`` line "Folder <path> has been added to trusted
    folders." (the same fallback the parser uses).
    """
    if start is not None:
        ctx = start.get("context")
        if isinstance(ctx, dict):
            cwd = ctx.get("cwd")
            if isinstance(cwd, str) and cwd:
                return cwd.rstrip("/")
    for raw_line in head.split(b"\n"):
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            obj = json.loads(raw_line)
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
            continue
        if not isinstance(obj, dict) or obj.get("type") != "session.info":
            continue
        payload = obj.get("data")
        if not isinstance(payload, dict) or payload.get("infoType") != "folder_trust":
            continue
        message = payload.get("message")
        if not isinstance(message, str):
            continue
        marker = "Folder "
        at = message.find(marker)
        if at == -1:
            continue
        rest = message[at + len(marker) :]
        end = rest.find(" has been")
        path = (rest if end == -1 else rest[:end]).strip()
        if path:
            return path.rstrip("/")
    return None


def _branch_from_copilot_head(start: dict | None) -> str | None:
    """Git branch from the ``session.start`` context, when Copilot recorded one."""
    if start is None:
        return None
    ctx = start.get("context")
    if not isinstance(ctx, dict):
        return None
    branch = ctx.get("branch")
    return branch if isinstance(branch, str) and branch else None


# Bound for the second, cwd-hunting head read on a Copilot log whose first head
# carried no cwd. Legacy builds wrote the folder-trust notice as a separate
# `session.info` record, so it can sit past the detection-sized head; 1 MiB
# covers any realistic preamble while keeping a cwd-less legacy file (a folder
# already trusted earlier emits no notice at all) from costing a 5 MB read.
_COPILOT_CWD_SCAN_MAX_BYTES = 1_000_000


def _copilot_cwd_present(buf: bytes) -> bool:
    """`_read_head` stop predicate: a cwd-bearing Copilot RECORD has been read.

    Record-aware on purpose: a bare substring test on ``"cwd"`` would also fire
    on a tool call whose arguments happen to carry a ``cwd`` key and stop the
    scan before the later folder-trust notice. `_read_head` hands the predicate
    complete lines, so parsing them here is exact, and the same two getters
    the indexer uses decide what counts.
    """
    return _cwd_from_copilot_head(buf, _copilot_session_start(buf)) is not None


def _copilot_has_conversation(head: bytes) -> bool:
    """True when the head holds a prompt or an assistant reply.

    Same guard, same reasoning as ``_cursor_store_message_count`` /
    ``_kiro_event_count``: a metadata-only file would yield an
    empty span list, which the pipeline treats as a FAILED session
    rather than a benign skip. Scans every line ``_read_head`` returned.
    """
    for raw_line in head.split(b"\n"):
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            obj = json.loads(raw_line)
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
            continue
        if isinstance(obj, dict) and obj.get("type") in ("user.message", "assistant.message"):
            return True
    return False


def _copilot_vscode_jsonl_session_id(head: bytes) -> str | None:
    """``sessionId`` from a Copilot-VS-Code ``.jsonl``'s first line (the
    kind=0 snapshot). Cheap and stable: a replay may later rewrite
    which requests exist, never the id the session was created under."""
    first_line = head.split(b"\n", 1)[0].strip()
    try:
        obj = json.loads(first_line)
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
        return None
    if not isinstance(obj, dict) or obj.get("kind") != 0:
        return None
    snapshot = obj.get("v")
    session_id = snapshot.get("sessionId") if isinstance(snapshot, dict) else None
    return session_id if isinstance(session_id, str) and session_id else None


def _copilot_vscode_json_session_id(head: bytes) -> tuple[str | None, bool]:
    """``(sessionId, has_requests)`` from a Copilot-VS-Code ``.json`` single
    document.

    Confirms the shape directly (``requests`` present) rather than through
    ``detect_agent`` -- a pretty-printed document has no single
    self-contained JSON line for that line-oriented scanner to match. A
    byte-capped ``head`` on a huge file fails ``json.loads`` cleanly (the
    document is no longer valid JSON once truncated mid-object), which reads
    as "not this format" here rather than a crash -- same safe-failure shape
    ``detect_agent`` itself relies on for a malformed line.

    ``has_requests`` lets the caller skip a genuinely empty "empty window"
    document (``requests: []``) without a second full-document parse.
    """
    try:
        obj = json.loads(head)
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
        return None, False
    if not isinstance(obj, dict) or "requests" not in obj:
        return None, False
    session_id = obj.get("sessionId")
    session_id = session_id if isinstance(session_id, str) and session_id else None
    requests = obj.get("requests")
    return session_id, isinstance(requests, list) and len(requests) > 0


def _copilot_vscode_json_prefix(head: bytes) -> tuple[str | None, bool]:
    """Best-effort ``(sessionId, has_requests)`` for a large pretty-printed ``.json``.

    ``_read_head`` caps its read at 5 MB, which is smaller than a long chat
    session's JSON document. If the prefix still carries the ``requests`` array
    marker we can index the session (and use the filename stem when the
    ``sessionId`` key sits past the cap), instead of silently reporting it as
    some other agent's file.
    """
    stripped = head.lstrip()
    if not stripped.startswith(b"{"):
        return None, False
    if not re.search(rb'"requests"\s*:\s*\[', head):
        return None, False
    match = re.search(rb'"sessionId"\s*:\s*"([^"\\]{1,200})"', head)
    if match is None:
        return None, True
    try:
        session_id = match.group(1).decode("utf-8")
    except UnicodeDecodeError:
        session_id = None
    return session_id or None, True


def _has_cursor_store_header(head: bytes) -> bool:
    """True if the head carries a ``cursor_store_session`` line (the store.db shape).

    Distinguishes Cursor's two local JSONL shapes — both detect as
    ``AgentType.CURSOR`` — so the index can route the store.db NDJSON to
    ``parse_cursor_store`` and the header-less ``agent-transcripts`` narrative to
    ``parse_cursor_agent_transcript``.
    """
    for raw in head.split(b"\n"):
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
            continue
        if isinstance(obj, dict) and obj.get("type") == "cursor_store_session":
            return True
    return False


def _safe_json_loads(raw: bytes | str) -> object | None:
    """``json.loads`` that cannot abort an index walk.

    A deeply nested document raises ``RecursionError`` (not ``ValueError``), and
    a transcript is untrusted input: one such file used to end the whole scan
    with a traceback.
    """
    try:
        return json.loads(raw)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None


def _cwd_from_workbuddy_head(head: bytes) -> str:
    """The first `cwd` any WorkBuddy record in the head carries."""
    for line in head.split(b"\n"):
        line = line.strip()
        if not line:
            continue
        rec = _safe_json_loads(line)
        if isinstance(rec, dict) and isinstance(rec.get("cwd"), str) and rec["cwd"]:
            return rec["cwd"]
    return ""


def _cwd_from_trae_head(head: bytes) -> str:
    """The synthesized Trae header's `workspacePath`, or ""."""
    for line in head.split(b"\n"):
        line = line.strip()
        if not line:
            continue
        rec = _safe_json_loads(line)
        if isinstance(rec, dict) and rec.get("type") == "trae_session":
            path = rec.get("workspacePath")
            if isinstance(path, str) and path:
                return path.rstrip("/")
            return ""
    return ""


def _qoder_sidecar(jsonl_file: Path) -> Path:
    """The `-session.json` metadata file Qoder writes beside every transcript."""
    stem = jsonl_file.stem
    if stem.endswith(".session.execution"):
        stem = stem[: -len(".session.execution")]
    return jsonl_file.with_name(f"{stem}-session.json")


def _qoder_shape_confirmed(head: bytes) -> bool:
    """True when the head holds at least one Qoder-looking message record.

    Used only when `detect_agent` returned None for a file that HAS a Qoder
    sidecar — a tolerant re-check that accepts shapes the strict detector
    deliberately rejects (e.g. a `role` outside user/assistant on line 1).
    """
    for line in head.split(b"\n"):
        line = line.strip()
        if not line:
            continue
        rec = _safe_json_loads(line)
        if not isinstance(rec, dict):
            continue
        message = rec.get("message")
        if isinstance(message, dict) and isinstance(message.get("role"), str):
            return True
        if isinstance(rec.get("role"), str) and isinstance(rec.get("parts"), list):
            return True
    return False


def _cwd_from_qoder_sidecar(jsonl_file: Path) -> str | None:
    """`working_dir` (or `cwd`) from the `-session.json` sidecar; None if absent."""
    sidecar = _qoder_sidecar(jsonl_file)
    try:
        raw = sidecar.read_bytes()
    except OSError:
        return None
    body = _safe_json_loads(raw)
    if not isinstance(body, dict):
        return None
    for key in ("working_dir", "cwd", "workspace_dir"):
        value = body.get(key)
        if isinstance(value, str) and value:
            return value.rstrip("/")
    return None
