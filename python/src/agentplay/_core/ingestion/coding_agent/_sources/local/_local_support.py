"""Local filesystem source — walks ~/.claude / ~/.codex / Copilot dirs.

Indexes JSONL session files under per-agent homes, detects the agent
from the file head, and emits the universal `SpanData` shape via the
matching parser. Multi-agent by design — drop a Codex session next to
a Claude Code session in the same home and the index picks both up.
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from agentplay._core.ingestion.coding_agent._paths import to_posix
from agentplay._core.ingestion.coding_agent._sources._base import (
    MAX_SESSION_BYTES,
    OversizedSessionError,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers import (
    AgentType,
    detect_agent,
)

logger = logging.getLogger(__name__)


@dataclass(slots=True, frozen=True)
class ManifestIdentity:
    """The identity block from an optional identity stamp file under
    `<home>/_manifest/`. Used to detect transcripts that belong to more
    than one owner.

    Every field is optional because the stamp may carry only partial
    data; consumers degrade gracefully when a field is absent.
    """

    user_uuid: str | None
    org_uuid: str | None
    org_name: str | None
    email: str | None
    display_name: str | None
    github_username: str | None

    @classmethod
    def from_manifest_block(cls, block: dict | None) -> ManifestIdentity | None:
        """Parse the identity block. Empty / shape-wrong → None."""
        if not isinstance(block, dict):
            return None
        identity = cls(
            user_uuid=_str_or_none(block.get("user_uuid")),
            org_uuid=_str_or_none(block.get("org_uuid")),
            org_name=_str_or_none(block.get("org_name")),
            email=_str_or_none(block.get("email")),
            display_name=_str_or_none(block.get("name")),
            github_username=_str_or_none(block.get("github_username")),
        )
        # All-None means nothing to attribute to — treat as absent.
        if not any(
            (
                identity.user_uuid,
                identity.email,
                identity.github_username,
                identity.display_name,
            )
        ):
            return None
        return identity


def _rglob_homes(
    homes: list[Path], *patterns: str, subdir: str | None = None
):
    """Yield ``(home, path)`` for every file matching ``patterns`` under each home.

    Yields pattern by pattern per home (all ``pattern[0]`` files, then all
    ``pattern[1]`` files), keeping the order the hand-written walks produced.
    A missing home/root is skipped with the same debug note.
    """
    for home in homes:
        root = home / subdir if subdir else home
        if not root.is_dir():
            logger.debug("Skipping non-existent path: %s", root)
            continue
        for pattern in patterns:
            for path in root.rglob(pattern):
                yield home, path


def _index_put(
    index: dict[str, _FileRef],
    session_id: str,
    ref: _FileRef,
    newest: dict[str, datetime],
) -> None:
    """Insert ``ref`` under ``session_id``, keeping the richer file on a collision.

    One session legitimately appears under two copy prefixes. A copied transcript tree
    may include a hostname directory, and macOS renames a machine whenever
    the network changes (``Foo.local`` -> ``Foo.lan``, or a lowercase
    ``mac`` fallback), so the same transcript uuid lands under two hostnames and
    both get walked into this index.

    A plain ``index[session_id] = ref`` would let the home visited LAST win,
    and since the walker is fed ``sorted(...)``, the winner would be decided by
    hostname spelling. A stale copy could then beat a fresher, larger one, and
    because the stale copy's content hash never changes, every later scan would
    skip the session as "unchanged".

    Transcripts are append-only, so byte SIZE is the honest "more complete"
    signal; ``mtime`` only breaks a size tie, because a re-copy (redaction, a
    new hostname prefix) rewrites mtime without adding content.

    Args:
        index: The ``session_id -> _FileRef`` map being built; mutated in place.
        session_id: Namespaced id, e.g. ``local:claude-code:<uuid>``.
        ref: Candidate pointer for this session.
        newest: ``session_id -> newest mtime seen`` across ALL candidates.
            Recorded here, applied to the winner only after the whole walk by
            :func:`_carry_collision_mtimes`. It must NOT be folded into the
            winner during selection: with three copies, a smaller-but-newer
            loser would raise the incumbent's mtime, and the next equal-sized
            candidate would then be compared against that synthetic timestamp
            and could lose despite being genuinely fresher.

    Side effects:
        Logs a warning naming both paths whenever a collision is resolved, so a
        duplicated copy prefix is visible rather than silent.
    """
    incumbent = index.get(session_id)

    def _is_narrative(candidate: _FileRef) -> bool:
        return candidate.subformat == "agent_transcript"

    # Recency bookkeeping, decided BEFORE the winner is picked because the two
    # answers differ.
    #
    # `_carry_collision_mtimes` gives each winner the newest mtime seen across
    # its duplicates, which is right when the files are two copies of one thing
    # (a re-copy really is fresher). It is wrong for a Cursor narrative/store
    # pair: only the store cache is stamped with the session's real activity
    # time, so folding in a narrative's filesystem clock re-dates an old session
    # as current and drags the newest-seen timestamp forward.
    #
    # So a narrative contributes nothing once a store is present, and the first
    # store DISPLACES whatever narratives contributed. Between two stores the
    # normal max applies, which is what keeps the newer of two duplicate store
    # copies.
    previous = newest.get(session_id)
    if incumbent is not None and _is_narrative(ref) and not _is_narrative(incumbent):
        pass  # narrative alongside a store: contributes no recency
    elif previous is None or (
        not _is_narrative(ref) and incumbent is not None and _is_narrative(incumbent)
    ):
        # First ref, or the first store to arrive after narratives — displace.
        newest[session_id] = ref.mtime
    else:
        newest[session_id] = max(previous, ref.mtime)

    if incumbent is None:
        index[session_id] = ref
        return

    def _size(candidate: _FileRef) -> int:
        try:
            return candidate.path.stat().st_size
        except OSError:
            return -1

    new_size, old_size = _size(ref), _size(incumbent)

    # Format DOMINANCE outranks size, for the one case where the two files are
    # not two copies of the same thing.
    #
    # cursor-agent persists each session twice: the `agent-transcripts` narrative
    # (subformat "agent_transcript") and the store.db NDJSON (subformat None).
    # They share a session id, so they collide here. The store shape strictly
    # contains the narrative one — it adds tool RESULTS, billed tokens, the model
    # and real timestamps, all of which the narrative omits entirely. Size cannot
    # express that: a chatty narrative log is often the LARGER file, so the
    # size rule would keep the copy with no tool output and silently undo the
    # whole point of materializing the store (no commit SHAs, no produced edges,
    # no tokens). Prefer the store whenever both exist; the narrative still wins
    # uncontested when no store cache was materialized for that session.
    if _is_narrative(ref) != _is_narrative(incumbent):
        richer, poorer = (incumbent, ref) if _is_narrative(ref) else (ref, incumbent)
        index[session_id] = richer
        # Recency was already settled above, where a narrative contributes
        # nothing and the max between two stores is preserved. Re-pinning it here
        # would discard the newer of two duplicate store copies.
        logger.info(
            "session %s found as both a Cursor narrative and a store transcript; "
            "keeping the store copy (%s) over the narrative (%s) — the narrative "
            "carries no tool results, tokens or model",
            session_id,
            richer.path,
            poorer.path,
        )
        return

    if (new_size, ref.mtime) > (old_size, incumbent.mtime):
        winner, loser, winner_size, loser_size = ref, incumbent, new_size, old_size
        index[session_id] = ref
    else:
        winner, loser, winner_size, loser_size = incumbent, ref, old_size, new_size

    # Severity follows whether anything was actually at risk. A duplicate
    # prefix is overwhelmingly benign: nearly all overlaps are byte-identical
    # re-copies under a renamed host. Warning on every one of those, every run,
    # is noise that trains readers to skim past the ones that matter.
    # Diverging sizes mean a real shadow (a fresher copy was
    # being hidden), which is the only case worth a warning.
    if winner_size != loser_size:
        logger.warning(
            "session %s found under more than one path with DIFFERING sizes; "
            "keeping the larger copy (%d bytes at %s) over %d bytes at %s",
            session_id,
            winner_size,
            winner.path.name,
            loser_size,
            loser.path.name,
        )
    else:
        logger.debug(
            "session %s found under more than one path, identical size (%d bytes); keeping %s",
            session_id,
            winner_size,
            winner.path,
        )


def _carry_collision_mtimes(index: dict[str, _FileRef], newest: dict[str, datetime]) -> None:
    """Give each collided winner the newest mtime seen across its duplicates.

    Time-window filtering compares the ref's mtime, so a larger-but-older copy
    would be selected and then filtered out before parsing, discarding the
    richer bytes. Size decides WHICH FILE to read; recency decides WHETHER
    the session is inside the requested window, and the session was
    demonstrably touched at the latest of its copies' times.

    Applied after the walk rather than during it, so a loser's timestamp can
    never contaminate the comparison key a later candidate is judged against.

    Args:
        index: Finished ``session_id -> _FileRef`` map; winners mutated in place.
        newest: ``session_id -> newest mtime``, as recorded by :func:`_index_put`.
    """
    for session_id, ts in newest.items():
        ref = index.get(session_id)
        if ref is not None and ts > ref.mtime:
            ref.mtime = ts


def _read_head(
    path: Path,
    *,
    min_lines: int = 20,
    max_bytes: int = 5_000_000,
    stop_when: Callable[[bytes], bool] | None = None,
) -> bytes:
    """Return the head of a JSONL file for cheap metadata sniffing — agent
    detection, cwd, branch.

    Reads whole lines, not a fixed byte slab, so a giant opening record can't
    hide the identifying keys behind a mid-JSON truncation. Newer Claude Code
    builds front-load a multi-MB ``queue-operation`` line (the user's pasted
    context); a fixed 32KB read would cut it mid-object, ``json.loads`` would
    fail on every line, and ``detect_agent`` would return None for a valid
    session. Complete-line reads avoid that.

    ``min_lines`` alone is not a safe stopping rule for agent detection. A line
    budget assumes the identifying record sits near the top, and transcripts
    can open with dozens of metadata records (``queue-operation`` /
    ``file-history-snapshot`` / ``attachment``) before the first ``user`` line,
    so a 64KB chunk can satisfy a line budget well before the marker appears.
    Detection would then see no marker and skip the session. Callers that are
    looking for something specific should say so with ``stop_when`` rather
    than trusting a line count to be generous enough.

    Cost: with ``stop_when`` the read continues past ``min_lines`` until the
    predicate is satisfied or ``max_bytes`` is reached, so a file that never
    satisfies it costs one ``max_bytes`` read instead of one chunk. That is the
    deliberate trade: the alternative is silently discarding a valid session.

    Args:
        path: the JSONL transcript.
        min_lines: keep reading until the buffer holds this many complete lines.
        max_bytes: hard ceiling so a pathological single line can't run away.
        stop_when: optional predicate over the buffer so far. When supplied,
            reading continues past ``min_lines`` until it returns True. Checked
            only after ``min_lines`` is met, so the common case still stops at
            the first chunk.

    Returns:
        The head bytes (may hold fewer than ``min_lines`` lines for short files).
    """
    buf = bytearray()
    newline_count = 0
    # Bytes already offered to ``stop_when``, always on a line boundary. The
    # predicate sees each complete line exactly once: handing it the whole
    # accumulated buffer every chunk is O(n²) on a multi-MB JSONL, the same
    # quadratic trap the newline counter below avoids, one level up.
    scanned_to = 0
    # Absolute offset just past the newest complete line. Derived from each
    # chunk as it arrives: ``buf.rfind`` would rescan the whole accumulated
    # buffer whenever it holds no newline, which is exactly the multi-MB
    # single-line opener this function was written for — O(n²) again, by a
    # different route.
    line_end = 0
    satisfied = stop_when is None
    with open(path, "rb") as fh:
        # Count newlines incrementally per chunk — rescanning the whole buffer
        # each iteration (buf.count) is O(n²) on a multi-MB
        # single-line opener.
        while len(buf) < max_bytes:
            if newline_count >= min_lines and satisfied:
                break
            chunk = fh.read(65536)
            if not chunk:
                break
            newline_count += chunk.count(b"\n")
            chunk_start = len(buf)
            buf += chunk
            last_nl = chunk.rfind(b"\n")
            if last_nl != -1:
                line_end = chunk_start + last_nl + 1
            if not satisfied and line_end > scanned_to:
                # Only whole lines: a record split across the chunk boundary is
                # left for the next pass rather than parsed half-formed.
                if stop_when(bytes(buf[scanned_to:line_end])):
                    satisfied = True
                scanned_to = line_end
    return bytes(buf)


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


def _ref_cache_key(ref: _FileRef) -> str:
    """Identity of the bytes a cached span tree was parsed from."""
    return f"{ref.path}\x00{ref.mtime.isoformat()}"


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


def _str_or_none(v: object) -> str | None:
    if isinstance(v, str):
        s = v.strip()
        return s or None
    return None


def _manifest_files(home: Path) -> list[Path]:
    """`<home>/_manifest/*.json`, oldest → newest.

    Ordered by filename - manifests are named with a UTC timestamp
    (`20260702T101500Z.json`), so lexicographic order IS chronological
    order and survives mtime-mangling copies.
    """
    manifest_dir = home / "_manifest"
    if not manifest_dir.is_dir():
        return []
    try:
        return sorted(p for p in manifest_dir.iterdir() if p.is_file() and p.suffix == ".json")
    except OSError:
        return []


def _newest_manifest_body(home: Path) -> dict | None:
    """Parse the newest `<home>/_manifest/*.json`; None if absent/unreadable.

    Only the identity stamp is read from manifests; the newer identity wins.
    """
    files = _manifest_files(home)
    if not files:
        return None
    newest = files[-1]
    try:
        body = json.loads(newest.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        logger.warning("manifest %s unreadable; scan falls back to other signals", newest.name)
        return None
    return body if isinstance(body, dict) else None


def _load_manifest_identity(home: Path) -> ManifestIdentity | None:
    """Verified user/org identity from the newest manifest's identity block.

    Missing dir / unreadable JSON / absent block → None (callers treat the
    home as having no identity).
    """
    body = _newest_manifest_body(home)
    if body is None:
        return None
    return ManifestIdentity.from_manifest_block(body.get("entelligence"))


def _project_from_cc_slug(slug: str) -> str | None:
    """Reconstruct the project name from a Claude Code project slug.

    Claude Code names its project directories `-<path-with-slashes-as-dashes>`.
    Directory names can themselves contain dashes (`my-cool-app`) so a
    straight split loses information; we walk the real filesystem to
    find the actual split points.

    Worktree sub-paths (`--claude-worktrees-*`) are stripped first.
    """
    base = slug.split("--")[0] if "--" in slug else slug

    resolved = _resolve_slug_path(base)
    if resolved:
        return resolved.name

    # Fallback: the last dash-separated component of the slug.
    parts = base.strip("-").split("-")
    last = parts[-1] if parts else None
    return last or None


def _resolve_slug_path(slug: str) -> Path | None:
    """Walk the filesystem to reconstruct the real path from a slug.

    Claude Code slugs replace both `/` and `.` with `-`. At each level
    we try the longest matching directory name first, testing both
    dash-literal and dot-substituted variants so `my-site-io` resolves
    to `my-site.io` when that's what exists on disk.
    """
    remaining = slug.lstrip("-")
    current = Path("/")

    while remaining:
        parts = remaining.split("-")
        matched = False
        for length in range(len(parts), 0, -1):
            candidate_name = "-".join(parts[:length])
            for name in _slug_name_variants(candidate_name):
                candidate_path = current / name
                if candidate_path.is_dir():
                    current = candidate_path
                    remaining = "-".join(parts[length:])
                    matched = True
                    break
            if matched:
                break
        if not matched:
            break

    return current if str(current) != "/" else None


def _slug_name_variants(name: str) -> list[str]:
    """Candidate directory names from a slug segment.

    Returns the literal name first, then the fully-dotted variant.
    Only the two extremes — generating every intermediate combination
    would blow up the search space.
    """
    variants = [name]
    dotted = name.replace("-", ".")
    if dotted != name:
        variants.append(dotted)
    return variants


#: Where a Codex home keeps rollouts. Codex MOVES a rollout, unchanged, from
#: `sessions/YYYY/MM/DD/` to a flat `archived_sessions/` when the developer
#: archives the thread. The file stem -- and so the session id -- is the same in
#: both, so reading the second folder cannot mint a second session.
CODEX_ROLLOUT_DIRS = ("sessions", "archived_sessions")


def codex_rollout_dirs(home: Path) -> list[Path]:
    """Return the rollout directories that exist under a Codex home.

    The single answer to "where are this home's Codex sessions", shared by
    every reader so none of them can overlook archived threads.

    Args:
        home: a candidate Codex home.

    Returns:
        The existing directories, `sessions/` first. EMPTY means this is not a
        Codex home: a home whose every thread is archived has no `sessions/`
        directory and is still a home.
    """
    return [home / name for name in CODEX_ROLLOUT_DIRS if (home / name).is_dir()]


#: Where Codex records the sessions it imported from another agent, one record
#: per import, each naming the Codex thread it created (`imported_thread_id`).
_CODEX_IMPORT_LEDGER = "external_agent_session_imports.json"
_UUID_LEN = 36


def _codex_imported_thread_ids(home: Path) -> frozenset[str]:
    """Return the thread ids Codex says it imported from another agent.

    Reads Codex's own ledger, so an import is identified by what Codex
    recorded, never guessed from a transcript's shape.

    Args:
        home: a Codex home (the directory holding `sessions/`).

    Returns:
        The imported thread ids. EMPTY when the ledger is absent, unreadable
        or not the expected shape, and malformed records are passed over: an
        empty set skips nothing, so every failure here fails open to
        capturing the rollout, never to dropping a session.
    """
    try:
        ledger = json.loads((home / _CODEX_IMPORT_LEDGER).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return frozenset()
    records = ledger.get("records") if isinstance(ledger, dict) else None
    if not isinstance(records, list):
        return frozenset()
    return frozenset(
        record["imported_thread_id"]
        for record in records
        if isinstance(record, dict) and isinstance(record.get("imported_thread_id"), str)
    )


def _codex_ran_a_turn(jsonl_file: Path) -> bool:
    """Return whether Codex ran a model turn of its own in this rollout.

    Codex writes a `turn_context` record for every turn it runs. A transcript
    it only imported has none; one the developer then continued in Codex does,
    and carries real Codex spend.

    Returns:
        True when a `turn_context` record is present -- and also when the file
        cannot be read, so an I/O fault can never be what drops a session.
    """
    # An import that was never continued is re-read in full on every index
    # build. Cache by (path, mtime, size) if a home ever holds enough imports
    # for that to matter.
    try:
        with jsonl_file.open("rb") as fh:
            for line in fh:
                if b'"turn_context"' not in line:
                    continue
                try:
                    record = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(record, dict) and record.get("type") == "turn_context":
                    return True
    except OSError:
        return True
    return False


def _codex_is_uncontinued_import(jsonl_file: Path, imported_thread_ids: frozenset[str]) -> bool:
    """Return whether a rollout is another agent's session that Codex only imported.

    The single statement of the rule, shared by every Codex discovery path
    so they cannot disagree about which rollouts are Codex sessions.

    Args:
        jsonl_file: the rollout; its stem ends in its thread id.
        imported_thread_ids: `_codex_imported_thread_ids` of the rollout's home.

    Returns:
        True only when BOTH hold: Codex's ledger names the thread, and Codex
        never ran a turn of its own in it. The ledger alone would drop an
        import the developer went on to continue in Codex, which carries
        real Codex spend.
    """
    return jsonl_file.stem[-_UUID_LEN:] in imported_thread_ids and not _codex_ran_a_turn(jsonl_file)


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
    for line in data.splitlines():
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
        elif agent == AgentType.COPILOT and obj.get("type") in {"session.start", "session.resume"}:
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


def _project_from_cwd(cwd: str) -> str | None:
    """Project name from the transcript's cwd.

    Normally the cwd's final path component (`…/api` → `api`).

    Claude Code git worktrees live at `<repo>/.claude/worktrees/<name>`,
    where the final component is a generated worktree name
    (`joyful-shimmying-crane`) — useless as a project label and a
    cost-attribution leak: every worktree session would become its own
    phantom project, splitting one repo's spend across many buckets. For
    those, the real project is the repo dir holding `.claude`, so we take
    the component just before `/.claude/worktrees/`.

    Normalized through `_paths.to_posix` first: this runs ahead of every
    parser (the parsers' own basename fallback only fires when this
    returns None), so a backslashed Windows cwd handled here as a raw
    string would surface the whole path as the project name — and the
    worktree marker would never match its backslashed form either.
    """
    path = to_posix(cwd)
    marker = "/.claude/worktrees/"
    if marker in path:
        path = path.split(marker, 1)[0]
    name = path.rsplit("/", 1)[-1]
    return name or None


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


def _claude_code_subagent_files(transcript: Path) -> list[Path]:
    """List child transcripts; missing directory is normal, read errors are not."""
    directory = transcript.with_suffix("") / "subagents"
    try:
        with os.scandir(directory) as entries:
            return sorted(Path(e.path) for e in entries if Path(e.name).match("agent-*.jsonl"))
    except FileNotFoundError:
        return []


def _with_claude_code_subagents(
    data: bytes, transcript: Path, *, related_parents: tuple[Path, ...] = ()
) -> bytes:
    """Read child files beside every duplicate parent, without losing unique calls.

    Any unreadable/oversized child fails this session, leaving the caller's replay
    pending. Exact lines repeated in another file are ignored; streaming fragments
    within a file retain their parser semantics. Parent offsets remain unchanged.
    """
    files = sorted(
        {
            child
            for parent in (transcript, *related_parents)
            for child in _claude_code_subagent_files(parent)
        }
    )
    parts = [data]
    seen: set[bytes] = set()
    total = len(data)
    for path in files:
        size = path.stat().st_size
        if total + size > MAX_SESSION_BYTES:
            raise OversizedSessionError(f"Subagent {path.name} exceeds the session byte cap")
        extra = path.read_bytes()
        if len(extra) > MAX_SESSION_BYTES:
            raise OversizedSessionError(f"Subagent {path.name} grew past the session byte cap")
        lines = extra.splitlines(keepends=True)
        unseen = [line for line in lines if line not in seen]
        seen.update(lines)
        extra = b"".join(unseen)
        if not extra:
            continue
        sep = b"" if parts[-1].endswith(b"\n") else b"\n"
        if total + len(extra) + len(sep) > MAX_SESSION_BYTES:
            raise OversizedSessionError(
                f"{transcript.name}: parent and children exceed the session byte cap"
            )
        parts.extend((sep, extra))
        total += len(extra) + len(sep)
    return b"".join(parts)


def _os_error_reason(exc: OSError) -> str:
    """The OS reason text ("Permission denied"), never the path it carries."""
    return getattr(exc, "strerror", None) or type(exc).__name__

def _safe_session_component(value: str) -> str:
    """A session id safe to embed in the `local:<agent>:<id>` key.

    Qoder's IDE ids contain dots (`task-<hex>.session.execution`) which the
    key contract tolerates, but path separators / whitespace do not belong.
    """
    cleaned = value.strip().replace("/", "_").replace("\\", "_")
    return cleaned or "unknown"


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


class _FileRef:
    """Internal pointer: session_id → file path + index-time metadata."""

    __slots__ = ("agent", "branch", "cwd", "home", "mtime", "path", "project_name", "subformat")

    def __init__(
        self,
        path: Path,
        agent: AgentType,
        mtime: datetime,
        project_name: str | None = None,
        cwd: str | None = None,
        branch: str | None = None,
        home: Path | None = None,
        subformat: str | None = None,
    ):
        self.path = path
        self.agent = agent
        self.mtime = mtime
        self.project_name = project_name
        # Sub-format discriminator within an agent that has more than one local
        # shape. Currently only Cursor: None = store.db NDJSON (`parse_cursor_store`),
        # "agent_transcript" = the `agent-transcripts/*.jsonl` narrative
        # (`parse_cursor_agent_transcript`). Lets the parse step pick the right
        # parser while both keep `agent == AgentType.CURSOR` (one agent label).
        self.subformat = subformat
        # Full working directory from the transcript (Claude Code). The
        # machine-independent ground truth for project_name, and the
        # anchor the repo resolver uses to tie a session to its own repo.
        self.cwd = cwd
        # Git branch the session ran on (Claude Code `gitBranch`).
        self.branch = branch
        # The home dir under which this file was discovered — used to
        # look up the manifest identity for that home.
        self.home = home
