"""Local filesystem source — walks ~/.claude / ~/.codex / Copilot dirs.

Indexes JSONL session files under per-agent homes, detects the agent
from the file head, and emits the universal `SpanData` shape via the
matching parser. Multi-agent by design — drop a Codex session next to
a Claude Code session in the same home and the index picks both up.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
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


def _ref_cache_key(ref: _FileRef) -> str:
    """Identity of the bytes a cached span tree was parsed from."""
    return f"{ref.path}\x00{ref.mtime.isoformat()}"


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
    pending. Exact lines repeated in another file are ignored; lines repeated
    within the same child file retain their parser semantics, and parent offsets
    remain unchanged. Deduplication stores fixed 16-byte blake2b line digests
    rather than full raw line byte strings, and appends into one bytearray to
    avoid holding a list of raw line bytes plus duplicate full-buffer joins.
    """
    files = sorted(
        {
            child
            for parent in (transcript, *related_parents)
            for child in _claude_code_subagent_files(parent)
        }
    )
    out = bytearray(data)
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
        digests = [hashlib.blake2b(line, digest_size=16).digest() for line in lines]
        unseen = [line for line, dg in zip(lines, digests, strict=True) if dg not in seen]
        seen.update(digests)
        if not unseen:
            continue
        extra_new = b"".join(unseen)
        sep = b"" if out.endswith(b"\n") else b"\n"
        if total + len(extra_new) + len(sep) > MAX_SESSION_BYTES:
            raise OversizedSessionError(
                f"{transcript.name}: parent and children exceed the session byte cap"
            )
        out.extend(sep)
        out.extend(extra_new)
        total += len(extra_new) + len(sep)
    return bytes(out)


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


class _FileRef:
    """Internal pointer: session_id → file path + index-time metadata."""

    __slots__ = ("agent", "cwd", "home", "mtime", "path", "project_name", "subformat")

    def __init__(
        self,
        path: Path,
        agent: AgentType,
        mtime: datetime,
        project_name: str | None = None,
        cwd: str | None = None,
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
        # The home dir under which this file was discovered — used to
        # look up the manifest identity for that home.
        self.home = home
