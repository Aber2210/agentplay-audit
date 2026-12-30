"""Local filesystem source — walks ~/.claude / ~/.codex / Copilot dirs.

Indexes JSONL session files under per-agent homes, detects the agent
from the file head, and emits the universal `SpanData` shape via the
matching parser. Multi-agent by design — drop a Codex session next to
a Claude Code session in the same home and the index picks both up.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentplay._core.ingestion.coding_agent._sources._base import (
    MAX_SESSION_BYTES,
    OversizedSessionError,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers import (
    AgentType,
    detect_agent,
    parse_antigravity,
    parse_claude_code,
    parse_codex,
    parse_copilot,
    parse_copilot_vscode,
    parse_cursor_agent_transcript,
    parse_cursor_store,
    parse_kiro,
    parse_opencode,
    parse_qoder,
    parse_trae,
    parse_workbuddy,
    parse_zcode,
    parse_zed,
)
from agentplay._core.ingestion.coding_agent.spans import DiscoveredSession, SpanData

from ._head_scan import (
    _COPILOT_CWD_SCAN_MAX_BYTES,
    _agent_detected,
    _branch_from_cc_head,
    _branch_from_copilot_head,
    _branch_metadata,
    _copilot_cwd_present,
    _copilot_has_conversation,
    _copilot_session_key,
    _copilot_session_start,
    _copilot_vscode_json_prefix,
    _copilot_vscode_json_session_id,
    _copilot_vscode_jsonl_session_id,
    _cursor_store_message_count,
    _cwd_from_cc_head,
    _cwd_from_codex_head,
    _cwd_from_copilot_head,
    _cwd_from_cursor_store_head,
    _cwd_from_kiro_head,
    _cwd_from_opencode_head,
    _cwd_from_qoder_sidecar,
    _cwd_from_trae_head,
    _cwd_from_workbuddy_head,
    _has_cursor_store_header,
    _is_metadata_only,
    _kiro_event_count,
    _looks_like_zed_conversation,
    _qoder_shape_confirmed,
    _qoder_sidecar,
    _zcode_head_has_session,
    _zcode_session_id,
)
from ._local_support import (
    ManifestIdentity,
    _carry_collision_mtimes,
    _claude_code_subagent_files,
    _codex_imported_thread_ids,
    _codex_is_uncontinued_import,
    _codex_ran_a_turn,  # noqa: F401
    _FileRef,
    _index_put,
    _load_manifest_identity,
    _os_error_reason,
    _project_from_cc_slug,
    _project_from_cwd,
    _read_head,
    _ref_cache_key,
    _rglob_homes,
    _safe_session_component,
    _with_claude_code_subagents,
    codex_rollout_dirs,
)

logger = logging.getLogger(__name__)


class LocalSource:
    """Read JSONL session files from local Claude Code / Codex homes.

    Per-home index pattern:
      Claude Code: `<home>/projects/<slug>/**/*.jsonl`
      Codex:       `<home>/sessions/**/*.jsonl`

      Copilot:     `<home>/session-state/<session-id>/events.jsonl`
                   (legacy `<home>/session-state/<session-id>.jsonl`)

    Sub-agent sessions (Claude Code's `isSidechain=true` files —
    prompt suggestions, compactions, etc.) are skipped to avoid
    polluting the index with non-conversation traces.
    """

    source_name = "local"

    def __init__(
        self,
        claude_code_homes: list[Path],
        codex_homes: list[Path],
        opencode_homes: list[Path] | None = None,
        cursor_store_homes: list[Path] | None = None,
        kiro_homes: list[Path] | None = None,
        copilot_homes: list[Path] | None = None,
        copilot_vscode_homes: list[Path] | None = None,
        antigravity_homes: list[Path] | None = None,
        zed_homes: list[Path] | None = None,
        workbuddy_homes: list[Path] | None = None,
        zcode_homes: list[Path] | None = None,
        trae_homes: list[Path] | None = None,
        qoder_homes: list[Path] | None = None,
    ) -> None:
        self.claude_code_homes = claude_code_homes
        self.codex_homes = codex_homes
        # opencode has no per-session file - each SQLite
        # session is materialized to NDJSON under a home labelled `opencode`, laid out
        # `<home>/<project_id>/<session_id>.jsonl` (no `projects/`/`sessions/`
        # wrapper), so it gets its own rglob walk + indexer below.
        self.opencode_homes = opencode_homes or []
        # Cursor CLI/agent sessions have no per-session JSONL either — the
        # materializer decodes each `store.db` into an NDJSON
        # transcript per session, laid out flat as `<home>/<session_id>.jsonl`
        # (no `projects/`/`sessions/` wrapper, no per-project subdir like
        # opencode). Same rglob-the-whole-home treatment.
        self.cursor_store_homes = cursor_store_homes or []
        # Kiro sessions are a DIRECTORY per session, so the materializer merges
        # each one (session.json + messages.jsonl + sub-executions/*.jsonl) into
        # a single NDJSON transcript, laid out `<home>/<ws_hash>/<session_id>
        # .jsonl` — one subdir level, like opencode. Same rglob walk.
        self.kiro_homes = kiro_homes or []
        # Copilot CLI writes a real per-session JSONL itself, so no
        # materialization step: `<home>/session-state/<session-id>/events.jsonl`
        # (older builds: `<home>/session-state/<session-id>.jsonl`). Every file
        # is named `events.jsonl`, so the session id comes from the header's
        # `sessionId` (else the parent directory), never the file stem.
        self.copilot_homes = copilot_homes or []
        # Copilot in VS Code (Chat/agent mode) writes a `User` dir that
        # `_copilot_vscode_homes()` resolves per app/OS; chat sessions live
        # one or two levels under it (`workspaceStorage/*/chatSessions/` or
        # `globalStorage/emptyWindowChatSessions/`), so this also gets the
        # whole-home rglob treatment, over both `.jsonl` and `.json`.
        self.copilot_vscode_homes = copilot_vscode_homes or []
        # Antigravity (Google) writes one step transcript per conversation at
        # `<home>/brain/<uuid>/.system_generated/logs/transcript.jsonl` (the
        # untruncated `transcript_full.jsonl` sibling is preferred). Read in
        # place; the walk globs the fixed `brain/` shape.
        self.antigravity_homes = antigravity_homes or []
        # Zed persists one JSON DOCUMENT per agent-panel conversation under
        # `<data-dir>/conversations/` (and `threads/` on newer builds). Read
        # in place over both subdirs.
        self.zed_homes = zed_homes or []
        # WorkBuddy writes Claude-Code-shaped project homes:
        # `<home>/projects/<slug>/<session>.jsonl`, read in place like
        # Claude Code's own walk (minus the subagent folding).
        self.workbuddy_homes = workbuddy_homes or []
        # ZCode writes one model-io rollout per session at
        # `<home>/cli/rollout/model-io-<session>.jsonl`, read in place.
        self.zcode_homes = zcode_homes or []
        # Trae sessions are materialized from workspaceStorage state.vscdb
        # blobs into NDJSON at `<cache>/<home-label>/<ws>/<session>.jsonl` —
        # same rglob-the-cache treatment as Kiro.
        self.trae_homes = trae_homes or []
        # Qoder (CLI `~/.qoder/projects/**`, IDE
        # `<appdata>/Qoder/SharedClientCache/cli/projects/**`) writes one
        # JSONL per session, read in place over the whole home.
        self.qoder_homes = qoder_homes or []
        # Per-home identity stamp (`<home>/_manifest/*.json`). It carries a
        # user_uuid/email/github_username used to detect duplicated sessions
        # that belong to different owners. Missing manifest → empty dict.
        self._home_identities: dict[Path, ManifestIdentity] = {}
        for home in (
            *claude_code_homes,
            *codex_homes,
            *self.opencode_homes,
            *self.cursor_store_homes,
            *self.kiro_homes,
            *self.copilot_homes,
            *self.copilot_vscode_homes,
            *self.antigravity_homes,
            *self.zed_homes,
            *self.workbuddy_homes,
            *self.zcode_homes,
            *self.trae_homes,
            *self.qoder_homes,
        ):
            identity = _load_manifest_identity(home)
            if identity is not None:
                self._home_identities[home] = identity
                logger.info(
                    "manifest identity loaded home=%s user_uuid=%s email=%s github=%s",
                    home,
                    identity.user_uuid,
                    identity.email,
                    identity.github_username,
                )
        self._file_index: dict[str, _FileRef] | None = None
        # session_id -> (cache key, spans) for the last two parsed sessions, so
        # build/title/task-label passes share one parse. See get_spans_by_session.
        self._spans_cache: dict[str, tuple[tuple[str], list[SpanData]]] = {}
        self._branch_history: dict[str, tuple[str | None, list[str]]] = {}
        self._claude_code_families: dict[str, set[Path]] = {}
        self._slug_cache: dict[str, str | None] = {}
        # Per-agent file-discovery tally, filled in by
        # `_record_discovery` as `_build_index()` walks each home. Pure
        # aggregate integers, keyed by the home list being walked (e.g.
        # "claude-code"), not necessarily the file's own detected agent —
        # see `_record_discovery`'s docstring for why that distinction matters.
        self._discovery_stats: dict[str, dict[str, Any]] = {}

    def _record_discovery(self, walk_agent: str, outcome: str) -> None:
        """Tally one file's discovery outcome. Aggregate counts ONLY.

        `walk_agent` is the home list this file was found under (e.g.
        "claude-code"), not necessarily what `detect_agent` returned for
        it — a `"different_agent"` outcome means detection succeeded but
        for a different type sharing the same home directory, which is
        expected and not a capture problem.

        `outcome` is either `"indexed"` (became a real session) or a skip
        reason (`"different_agent"`, `"detection_failed"`, ...) — see each
        `_index_*_file` method for its own reasons.

        Never pass a file path, name, byte size, or any other per-file
        detail here or downstream of here: the whole point of this tally is
        that nothing more specific than an integer count ever leaves this
        method.
        """
        bucket = self._discovery_stats.setdefault(
            walk_agent, {"seen": 0, "indexed": 0, "skipped": {}}
        )
        bucket["seen"] += 1
        if outcome == "indexed":
            bucket["indexed"] += 1
        else:
            bucket["skipped"][outcome] = bucket["skipped"].get(outcome, 0) + 1

    def discovery_stats(self) -> dict[str, dict[str, Any]]:
        """Per-agent file-discovery counts from the last `_build_index()` call.

        ``{agent: {"seen": int, "indexed": int, "skipped": {reason: int}}}``
        — pure aggregate integers, never a file path, name, or byte size.
        Empty until `discover_sessions()` (which calls `_build_index()`) has
        run at least once.
        """
        return self._discovery_stats


    def _safe_index(self, agent: str, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Index one file; a file that vanishes/changes mid-walk is skipped, not fatal."""
        try:
            return fn(*args, **kwargs)
        except OSError:
            self._record_discovery(agent, "empty_or_unreadable")
            return None

    def _build_index(self) -> dict[str, _FileRef]:
        if self._file_index is not None:
            return self._file_index

        index: dict[str, _FileRef] = {}
        # Newest mtime per session across duplicate prefixes; applied to the
        # winners after the walk (see `_carry_collision_mtimes`).
        newest: dict[str, datetime] = {}

        for home in self.claude_code_homes:
            projects_dir = home / "projects"
            if not projects_dir.is_dir():
                logger.debug("Skipping non-existent path: %s", projects_dir)
                continue
            for jsonl_file in projects_dir.rglob("*.jsonl"):
                ref = self._safe_index("claude-code", self._index_cc_file, jsonl_file, projects_dir, home=home)
                if ref:
                    incumbent = index.get(ref[0])
                    if incumbent:
                        old_identity = self._home_identities.get(incumbent.home)
                        new_identity = self._home_identities.get(home)

                        def owner(identity):
                            if identity is None:
                                return None
                            org = identity.org_uuid if isinstance(identity.org_uuid, str) and identity.org_uuid else None
                            usr = (identity.user_uuid or identity.email)
                            usr = usr if isinstance(usr, str) and usr else None
                            return (org, usr) if (org or usr) else None

                        old_owner, new_owner = owner(old_identity), owner(new_identity)
                        # Only TWO present, non-empty identities that DISAGREE are a
                        # real owner conflict. A missing _manifest on one home means
                        # "no identity stamp", not a different owner; and even a real
                        # conflict skips only this duplicate copy (keep incumbent).
                        if old_owner is not None and new_owner is not None and old_owner != new_owner:
                            logger.warning(
                                "claude-code: skipping duplicate session %s from home %s due to conflicting owner identity",
                                ref[0],
                                home.name,
                            )
                            continue
                    self._claude_code_families.setdefault(ref[0], set()).add(jsonl_file)
                    _index_put(index, ref[0], ref[1], newest)

        for home in self.codex_homes:
            rollout_dirs = codex_rollout_dirs(home)
            if not rollout_dirs:
                logger.debug("Skipping non-existent path: %s", home / "sessions")
                continue
            imported_thread_ids = _codex_imported_thread_ids(home)
            for rollout_dir in rollout_dirs:
                for jsonl_file in rollout_dir.rglob("*.jsonl"):
                    ref = self._safe_index(
                        "codex",
                        self._index_codex_file,
                        jsonl_file,
                        home=home,
                        imported_thread_ids=imported_thread_ids,
                    )
                    if ref:
                        _index_put(index, ref[0], ref[1], newest)

        # opencode: materialized NDJSON lives at `<home>/<project_id>/*.jsonl`
        # (no fixed sub-dir like Claude's `projects/` or Codex's `sessions/`),
        # so walk the whole home. `detect_agent` content-sniffs each file, so a
        # stray non-opencode `.jsonl` here is skipped rather than mis-parsed.
        for home, jsonl_file in _rglob_homes(self.opencode_homes, "*.jsonl"):
            ref = self._safe_index("opencode", self._index_opencode_file, jsonl_file, home=home)
            if ref:
                _index_put(index, ref[0], ref[1], newest)

        # Cursor: materialized NDJSON lives flat at `<home>/<session_id>.jsonl`
        # (no per-project subdir even), so walk the whole home too.
        # `detect_agent` content-sniffs each file for the `cursor_store_session`
        # header, so a stray non-Cursor `.jsonl` here is skipped, not mis-parsed.
        for home, jsonl_file in _rglob_homes(self.cursor_store_homes, "*.jsonl"):
            ref = self._safe_index("cursor", self._index_cursor_store_file, jsonl_file, home=home)
            if ref:
                _index_put(index, ref[0], ref[1], newest)

        # Kiro: materialized NDJSON lives at `<home>/<ws_hash>/<session_id>.jsonl`.
        # `detect_agent` content-sniffs for the `kiro_session` header, so a stray
        # non-Kiro `.jsonl` here is skipped, not mis-parsed.
        for home, jsonl_file in _rglob_homes(self.kiro_homes, "*.jsonl"):
            ref = self._safe_index("kiro", self._index_kiro_file, jsonl_file, home=home)
            if ref:
                _index_put(index, ref[0], ref[1], newest)

        # Copilot: `<home>/session-state/<session-id>/events.jsonl` (legacy flat
        # `<session-id>.jsonl`). Walk the whole home so a copied tree that
        # kept only the `session-state/` subtree still indexes. `detect_agent`
        # sniffs for the `session.start` / `producer=copilot-agent` header, so
        # a stray non-Copilot `.jsonl` is skipped, not mis-parsed.
        for home, jsonl_file in _rglob_homes(self.copilot_homes, "*.jsonl"):
            ref = self._safe_index("copilot", self._index_copilot_file, jsonl_file, home=home)
            if ref:
                _index_put(index, ref[0], ref[1], newest)

        # Copilot in VS Code (Chat/agent mode): `<home>/workspaceStorage/<ws>/
        # chatSessions/<id>.jsonl` (snapshot+patch log) and `<home>/
        # globalStorage/emptyWindowChatSessions/<id>.json|.jsonl` (a `.json`
        # is the session's final state as one document; a `.jsonl` is the
        # same snapshot+patch shape as chatSessions'). Walk both extensions —
        # `_index_copilot_vscode_file` tells them apart and confirms the
        # match itself, so a stray non-matching file here is skipped, not
        # mis-parsed. When both a `.json` and a `.jsonl` exist for the same
        # session, they collide on the same `session_id` key and resolve
        # through the SAME size-first, mtime-only-as-tiebreak rule every
        # other agent's multi-file case already uses (`_index_put` -- byte
        # size is the "more complete" signal since transcripts are
        # append-only; mtime only breaks an exact size tie) -- no bespoke
        # "prefer jsonl" rule. In practice a `.jsonl` with any real
        # conversation is larger than an abandoned empty `.json`, so this
        # already resolves the common case correctly; it is not a
        # format-aware rule, just the existing one applied here too.
        for home, session_file in _rglob_homes(self.copilot_vscode_homes, "*.jsonl", "*.json"):
            ref = self._safe_index("copilot-vscode", self._index_copilot_vscode_file, session_file, home=home)
            if ref:
                _index_put(index, ref[0], ref[1], newest)

        # Antigravity: the walk globs the fixed brain shape rather than
        # rglob-ing everything, so `.metadata.json` / artifact siblings in the
        # conversation dir are never offered to detection at all.
        for home in self.antigravity_homes:
            if not home.is_dir():
                logger.debug("Skipping non-existent path: %s", home)
                continue
            try:
                transcripts = sorted(
                    p
                    for p in home.glob("brain/*/.system_generated/logs/transcript*.jsonl")
                    if p.is_file()
                )
            except OSError:
                transcripts = []
            for transcript_file in transcripts:
                ref = self._safe_index("antigravity", self._index_antigravity_file, transcript_file, home=home)
                if ref:
                    _index_put(index, ref[0], ref[1], newest)

        # Zed: one JSON document per conversation under `conversations/` (and
        # `threads/` on newer builds). Both suffix-`.json` only.
        for home in self.zed_homes:
            if not home.is_dir():
                logger.debug("Skipping non-existent path: %s", home)
                continue
            zed_files = [
                p
                for sub in ("conversations", "threads")
                if (home / sub).is_dir()
                for p in (home / sub).rglob("*.json")
                if p.is_file()
            ]
            for session_file in zed_files:
                ref = self._safe_index("zed", self._index_zed_file, session_file, home=home)
                if ref:
                    _index_put(index, ref[0], ref[1], newest)

        # WorkBuddy: `<home>/projects/<slug>/**/*.jsonl`, same shape as the
        # Claude Code walk. `detect_agent` content-sniffs each file, so a
        # stray non-WorkBuddy `.jsonl` here is skipped rather than mis-parsed.
        for home in self.workbuddy_homes:
            if not home.is_dir():
                logger.debug("Skipping non-existent path: %s", home)
                continue
            projects_dir = home / "projects"
            if not projects_dir.is_dir():
                logger.debug("Skipping non-existent path: %s", projects_dir)
                continue
            for jsonl_file in projects_dir.rglob("*.jsonl"):
                ref = self._safe_index("workbuddy", self._index_workbuddy_file, jsonl_file, home=home)
                if ref:
                    _index_put(index, ref[0], ref[1], newest)

        # ZCode: `<home>/cli/rollout/model-io-*.jsonl`. The `slim/` sibling
        # directory holds re-encoded copies named `<full name>.slim.jsonl`. A
        # slim copy is only a duplicate when the full rollout it mirrors is
        # still on disk; ZCode prunes the full files, and skipping the survivor
        # silently dropped every session whose full record was gone.
        for home in self.zcode_homes:
            if not home.is_dir():
                logger.debug("Skipping non-existent path: %s", home)
                continue
            rollout_dir = home / "cli" / "rollout"
            if not rollout_dir.is_dir():
                logger.debug("Skipping non-existent path: %s", rollout_dir)
                continue
            # Two passes, in this order, because "is there a full rollout?" is
            # not a question about the file's size: a truncated or corrupt
            # full file shadows a perfectly good slim mirror and the session
            # disappears. Index the full ones first, then let a slim through
            # only when its session is still missing.
            full_files: list[Path] = []
            slim_files: list[Path] = []
            for jsonl_file in rollout_dir.rglob("model-io-*.jsonl"):
                if jsonl_file.name.endswith(".slim.jsonl"):
                    slim_files.append(jsonl_file)
                else:
                    full_files.append(jsonl_file)
            for jsonl_file in full_files:
                ref = self._safe_index("zcode", self._index_zcode_file, jsonl_file, home=home)
                if ref:
                    _index_put(index, ref[0], ref[1], newest)
            for jsonl_file in slim_files:
                try:
                    is_dup = _zcode_session_id(jsonl_file) in index
                except OSError:
                    self._record_discovery("zcode", "empty_or_unreadable")
                    continue
                if is_dup:
                    self._record_discovery("zcode", "slim_duplicate")
                    continue
                ref = self._safe_index("zcode", self._index_zcode_file, jsonl_file, home=home)
                if ref:
                    _index_put(index, ref[0], ref[1], newest)

        # Trae: materialized NDJSON at `<cache>/<home-label>/<ws>/<sid>.jsonl`.
        # `detect_agent` content-sniffs for the `trae_session` header, so a
        # stray non-Trae `.jsonl` here is skipped, not mis-parsed.
        for home, jsonl_file in _rglob_homes(self.trae_homes, "*.jsonl"):
            ref = self._safe_index("trae", self._index_trae_file, jsonl_file, home=home)
            if ref:
                _index_put(index, ref[0], ref[1], newest)

        # Qoder: one JSONL per session under the whole home (CLI homes nest it
        # under `projects/<project>/`; the IDE writes a flat
        # `SharedClientCache/cli/projects/` dir). Both layouts are covered by
        # one whole-home walk; `detect_agent` sniffs the message shape and a
        # `-session.json` sidecar confirms flat-dir files detection alone
        # can't vouch for.
        for home, jsonl_file in _rglob_homes(self.qoder_homes, "*.jsonl"):
            ref = self._safe_index("qoder", self._index_qoder_file, jsonl_file, home=home)
            if ref:
                _index_put(index, ref[0], ref[1], newest)

        _carry_collision_mtimes(index, newest)
        self._file_index = index
        logger.info(
            "Indexed %d local JSONL files from %d homes",
            len(index),
            len(self.claude_code_homes)
            + len(self.codex_homes)
            + len(self.opencode_homes)
            + len(self.cursor_store_homes)
            + len(self.kiro_homes)
            + len(self.copilot_homes)
            + len(self.copilot_vscode_homes)
            + len(self.antigravity_homes)
            + len(self.zed_homes)
            + len(self.workbuddy_homes)
            + len(self.zcode_homes)
            + len(self.trae_homes)
            + len(self.qoder_homes),
        )
        return index

    def _index_cc_file(
        self,
        jsonl_file: Path,
        projects_dir: Path,
        *,
        home: Path,
    ) -> tuple[str, _FileRef] | None:
        """Index one Claude Code JSONL file (or skip if sub-agent / wrong agent)."""
        if not jsonl_file.is_file():
            # A directory or broken symlink `rglob` matched by pattern —
            # never a real transcript, so never tallied at all (counting it as
            # "empty_or_unreadable" would report a phantom file).
            return None
        size = jsonl_file.stat().st_size
        if size == 0:
            self._record_discovery("claude-code", "empty_or_unreadable")
            return None
        # `<slug>/<session>/subagents/agent-*.jsonl` are component pieces of
        # the parent session, not sessions of their own — `get_spans_by_session`
        # folds them into the parent (`_with_claude_code_subagents`), so
        # indexing one here would also stand it up as a standalone session and
        # count its turns, tools and spend twice.
        #
        # Checked before the head is read, so a subagent file never reaches
        # detection (and its warning). It is a PATH check because the content
        # check below is not sufficient on its own: it reads the first parseable line, and newer
        # Claude Code builds front-load `queue-operation` / `last-prompt` /
        # `ai-title` records that carry no `isSidechain` flag at all, so the
        # loop breaks on one of those and admits the file. Observed in real
        # transcript sets: ids shaped `local:claude-code:agent-<hex>`,
        # every one of them a subagent transcript admitted this way. The Cursor
        # indexer makes exactly this exclusion already. Check the parts BELOW
        # `projects_dir` only: a configured home (or any ancestor of it) could itself be named
        # `subagents`, which must not drop real sessions.
        try:
            relative_parts = jsonl_file.relative_to(projects_dir).parts
        except (ValueError, RecursionError):
            relative_parts = ()
        if "subagents" in relative_parts:
            self._record_discovery("claude-code", "subagent_component")
            return None

        try:
            head = _read_head(jsonl_file, stop_when=_agent_detected)
        except OSError:
            self._record_discovery("claude-code", "empty_or_unreadable")
            return None

        agent = detect_agent(head)
        if agent is None:
            # Only a head that is the whole file can prove there is no conversation;
            # a capped head may stop before the first message.
            if len(head) >= size and _is_metadata_only(head):
                logger.debug("no conversation in %s (%d bytes); session skipped", jsonl_file, size)
                self._record_discovery("claude-code", "no_conversation")
                return None
            # A .jsonl no agent shape claims is skipped, but loudly, so format
            # drift surfaces in logs instead of as quietly-missing data.
            logger.warning(
                "agent detection failed for %s (%d bytes); session skipped",
                jsonl_file.name,
                size,
            )
            self._record_discovery("claude-code", "detection_failed")
            return None
        if agent != AgentType.CLAUDE_CODE:
            # A *different* agent's file in this home is fine (multi-agent
            # homes are by design) — the matching indexer picks it up.
            self._record_discovery("claude-code", "different_agent")
            return None

        # Sub-agent sessions also carry isSidechain=true; skip them — they're
        # not developer-initiated work. Retained for the older layout, which
        # wrote a sidechain as a sibling transcript with no `subagents/` parent.
        for line in head.split(b"\n"):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except (json.JSONDecodeError, ValueError, RecursionError):
                continue
            if not isinstance(rec, dict):
                continue
            if rec.get("isSidechain") is True:
                self._record_discovery("claude-code", "subagent_component")
                return None
            break

        stem = jsonl_file.stem
        session_id = f"local:{agent}:{stem}"
        mtime = datetime.fromtimestamp(jsonl_file.stat().st_mtime, tz=UTC)
        # Time-window filtering reads this clock, and a subagent file can
        # be newer than the parent (parent killed mid-subagent, so no
        # tool_result line ever advanced it) -- the session's activity clock
        # is the newest write across the whole family.
        for sub in _claude_code_subagent_files(jsonl_file):
            try:
                mtime = max(mtime, datetime.fromtimestamp(sub.stat().st_mtime, tz=UTC))
            except OSError:
                continue

        # Project name: prefer the transcript's own `cwd` — it's
        # machine-independent, so it stays correct for transcripts
        # copied from another machine. Fall back to reconstructing the on-disk slug only
        # when cwd is absent; that walk needs the real path to exist
        # locally, so it's unreliable for someone else's transcripts
        # (e.g. `-Users-ada-work-my-cool-app` → `Users`).
        cwd = _cwd_from_cc_head(head)
        project_name = _project_from_cwd(cwd) if cwd else None
        if project_name is None:
            try:
                rel = jsonl_file.relative_to(projects_dir)
                slug = rel.parts[0]
            except (ValueError, IndexError):
                slug = jsonl_file.parent.name
            if slug not in self._slug_cache:
                self._slug_cache[slug] = _project_from_cc_slug(slug)
            project_name = self._slug_cache[slug]

        self._record_discovery("claude-code", "indexed")
        return session_id, _FileRef(
            path=jsonl_file,
            agent=agent,
            mtime=mtime,
            project_name=project_name,
            cwd=cwd,
            branch=_branch_from_cc_head(head),
            home=home,
        )

    def _index_codex_file(
        self,
        jsonl_file: Path,
        *,
        home: Path,
        imported_thread_ids: frozenset[str] = frozenset(),
    ) -> tuple[str, _FileRef] | None:
        """Index one Codex JSONL file.

        Args:
            jsonl_file: the rollout to index.
            home: the Codex home it was found under.
            imported_thread_ids: `_codex_imported_thread_ids(home)`, read once
                per home by the caller. A rollout named for one of these that
                Codex never ran a turn in is another agent's session, already
                captured under that agent, and is skipped.
        """
        if not jsonl_file.is_file():
            # See _index_cc_file's identical guard: a directory/broken symlink
            # is never tallied, only a genuinely empty real file is.
            return None
        size = jsonl_file.stat().st_size
        if size == 0:
            self._record_discovery("codex", "empty_or_unreadable")
            return None
        try:
            head = _read_head(jsonl_file, stop_when=_agent_detected)
        except OSError:
            self._record_discovery("codex", "empty_or_unreadable")
            return None

        agent = detect_agent(head)
        if agent is None:
            logger.warning(
                "agent detection failed for %s (%d bytes); session skipped",
                jsonl_file.name,
                size,
            )
            self._record_discovery("codex", "detection_failed")
            return None
        if agent != AgentType.CODEX:
            self._record_discovery("codex", "different_agent")
            return None

        if _codex_is_uncontinued_import(jsonl_file, imported_thread_ids):
            self._record_discovery("codex", "imported_not_continued")
            return None
        stem = jsonl_file.stem
        session_id = f"local:{agent}:{stem}"
        mtime = datetime.fromtimestamp(jsonl_file.stat().st_mtime, tz=UTC)

        cwd = _cwd_from_codex_head(head)
        project_name = _project_from_cwd(cwd) if cwd else None

        self._record_discovery("codex", "indexed")
        return session_id, _FileRef(
            path=jsonl_file,
            agent=agent,
            mtime=mtime,
            project_name=project_name,
            cwd=cwd,
            home=home,
        )

    def _index_opencode_file(
        self,
        jsonl_file: Path,
        *,
        home: Path,
    ) -> tuple[str, _FileRef] | None:
        """Index one materialized opencode NDJSON transcript."""
        if not jsonl_file.is_file():
            # See _index_cc_file's identical guard: a directory/broken symlink
            # is never tallied, only a genuinely empty real file is.
            return None
        size = jsonl_file.stat().st_size
        if size == 0:
            self._record_discovery("opencode", "empty_or_unreadable")
            return None
        try:
            head = _read_head(jsonl_file, stop_when=_agent_detected)
        except OSError:
            self._record_discovery("opencode", "empty_or_unreadable")
            return None

        agent = detect_agent(head)
        if agent is None:
            logger.warning(
                "agent detection failed for %s (%d bytes); session skipped",
                jsonl_file.name,
                size,
            )
            self._record_discovery("opencode", "detection_failed")
            return None
        if agent != AgentType.OPENCODE:
            # A different agent's file under an opencode home (or a stray
            # `.jsonl`) — skip; the matching indexer, if any, owns it.
            self._record_discovery("opencode", "different_agent")
            return None

        stem = jsonl_file.stem
        session_id = f"local:{agent}:{stem}"
        mtime = datetime.fromtimestamp(jsonl_file.stat().st_mtime, tz=UTC)

        # cwd (from the assistant message's `path.cwd`) is machine-independent,
        # so it survives copying - it drives project_name, the repo resolver's
        # manifest tier, and Conductor-workspace detection.
        cwd = _cwd_from_opencode_head(head)
        project_name = _project_from_cwd(cwd) if cwd else None

        self._record_discovery("opencode", "indexed")
        return session_id, _FileRef(
            path=jsonl_file,
            agent=agent,
            mtime=mtime,
            project_name=project_name,
            cwd=cwd,
            home=home,
        )

    def _index_kiro_file(
        self,
        jsonl_file: Path,
        *,
        home: Path,
    ) -> tuple[str, _FileRef] | None:
        """Index one materialized Kiro NDJSON transcript."""
        if not jsonl_file.is_file():
            # See _index_cc_file's identical guard: a directory/broken symlink
            # is never tallied, only a genuinely empty real file is.
            return None
        size = jsonl_file.stat().st_size
        if size == 0:
            self._record_discovery("kiro", "empty_or_unreadable")
            return None
        try:
            head = _read_head(jsonl_file, stop_when=_agent_detected)
        except OSError:
            self._record_discovery("kiro", "empty_or_unreadable")
            return None

        agent = detect_agent(head)
        if agent is None:
            logger.warning(
                "agent detection failed for %s (%d bytes); session skipped",
                jsonl_file.name,
                size,
            )
            self._record_discovery("kiro", "detection_failed")
            return None
        if agent != AgentType.KIRO:
            # A different agent's file under a Kiro home (or a stray `.jsonl`)
            # — skip; the matching indexer, if any, owns it.
            self._record_discovery("kiro", "different_agent")
            return None

        if _kiro_event_count(head) == 0:
            logger.debug("kiro: %s has zero events; session skipped", jsonl_file)
            self._record_discovery("kiro", "empty_events")
            return None

        stem = jsonl_file.stem
        session_id = f"local:{agent}:{stem}"
        mtime = datetime.fromtimestamp(jsonl_file.stat().st_mtime, tz=UTC)

        # cwd comes from the header's `workspacePaths[0]` — machine-independent,
        # so it survives copying and drives project_name + the repo resolver's
        # manifest tier, same as every other agent.
        cwd = _cwd_from_kiro_head(head)
        project_name = _project_from_cwd(cwd) if cwd else None

        self._record_discovery("kiro", "indexed")
        return session_id, _FileRef(
            path=jsonl_file,
            agent=agent,
            mtime=mtime,
            project_name=project_name,
            cwd=cwd,
            home=home,
        )

    def _index_copilot_file(
        self,
        jsonl_file: Path,
        *,
        home: Path,
    ) -> tuple[str, _FileRef] | None:
        """Index one Copilot CLI ``events.jsonl`` (or legacy flat) transcript."""
        if not jsonl_file.is_file():
            # See _index_cc_file's identical guard: a directory/broken symlink
            # is never tallied, only a genuinely empty real file is.
            return None
        size = jsonl_file.stat().st_size
        if size == 0:
            self._record_discovery("copilot", "empty_or_unreadable")
            return None
        try:
            head = _read_head(jsonl_file, stop_when=_agent_detected)
        except OSError:
            self._record_discovery("copilot", "empty_or_unreadable")
            return None

        agent = detect_agent(head)
        if agent is None:
            logger.warning(
                "agent detection failed for %s (%d bytes); session skipped",
                jsonl_file.name,
                size,
            )
            self._record_discovery("copilot", "detection_failed")
            return None
        if agent != AgentType.COPILOT:
            # A different agent's file under a Copilot home (or a stray `.jsonl`)
            # is skipped; the matching indexer, if any, owns it.
            self._record_discovery("copilot", "different_agent")
            return None

        start = _copilot_session_start(head)
        # Copilot creates the session directory (and often the event log with
        # just `session.start` + a model-change line) the moment the binary
        # starts, so a large share of on-disk sessions never held a prompt.
        # Skip those when the head IS the whole file; a file longer than the
        # head is indexed regardless, since its conversation sits further down.
        if not _copilot_has_conversation(head) and len(head) >= jsonl_file.stat().st_size:
            logger.debug("copilot: %s has no conversation events; session skipped", jsonl_file)
            self._record_discovery("copilot", "no_conversation")
            return None

        session_id = f"local:{agent}:{_copilot_session_key(start, jsonl_file)}"
        mtime = datetime.fromtimestamp(jsonl_file.stat().st_mtime, tz=UTC)

        # cwd / branch come from the `session.start` context (machine-independent:
        # Copilot records the real directory the developer ran it in), with the
        # legacy folder-trust notice as the fallback for builds that wrote no
        # context. Drives project_name + the repo resolver, as for every agent.
        cwd = _cwd_from_copilot_head(head, start)
        if cwd is None:
            # The detection-sized head stops as soon as `session.start` is seen,
            # and a legacy log records its cwd on a LATER `session.info`
            # folder-trust line. Re-read, bounded, until a cwd-bearing record
            # shows up so long legacy transcripts keep their repo attribution.
            try:
                longer = _read_head(
                    jsonl_file,
                    max_bytes=_COPILOT_CWD_SCAN_MAX_BYTES,
                    stop_when=_copilot_cwd_present,
                )
            except OSError:
                longer = head
            cwd = _cwd_from_copilot_head(longer, start)
        project_name = _project_from_cwd(cwd) if cwd else None

        self._record_discovery("copilot", "indexed")
        return session_id, _FileRef(
            path=jsonl_file,
            agent=agent,
            mtime=mtime,
            project_name=project_name,
            cwd=cwd,
            branch=_branch_from_copilot_head(start),
            home=home,
        )

    def _index_copilot_vscode_file(
        self,
        session_file: Path,
        *,
        home: Path,
    ) -> tuple[str, _FileRef] | None:
        """Index one Copilot-in-VS-Code chat session (``.jsonl`` snapshot+patch
        log, or a ``.json`` single document).

        Cheap head-only peek for the stable ``sessionId`` — the full
        snapshot+patch replay (``parse_copilot_vscode``) is deferred
        to actual parse time, same division of labour as every other indexer
        here. ``detect_agent`` only covers the ``.jsonl`` shape (see its
        docstring); the ``.json`` shape is confirmed directly, since a
        pretty-printed document has no single self-contained JSON line for
        that line-oriented scanner to match.
        """
        if not session_file.is_file():
            return None
        size = session_file.stat().st_size
        if size == 0:
            self._record_discovery("copilot-vscode", "empty_or_unreadable")
            return None
        try:
            if session_file.suffix == ".jsonl":
                # Only the FIRST line matters (the kind=0 snapshot); the
                # default head is always enough for that regardless of the
                # rest of the file's length.
                head = _read_head(session_file)
            else:
                # .json is one whole document -- `_read_head`'s DEFAULT
                # behaviour (no `stop_when`) stops as soon as 20 lines have
                # accumulated, which truncates a pretty-printed document mid-
                # object for any session past a few requests. Forcing
                # `stop_when` false disables that early stop, so this reads to
                # EOF (the common case) or the same 5MB cap every other
                # agent's head-read already uses, not a silently truncated
                # blob `json.loads` would then always fail on.
                head = _read_head(session_file, stop_when=lambda _buf: False)
        except OSError:
            self._record_discovery("copilot-vscode", "empty_or_unreadable")
            return None

        if session_file.suffix == ".jsonl":
            agent = detect_agent(head)
            if agent is None:
                self._record_discovery("copilot-vscode", "detection_failed")
                return None
            if agent != AgentType.COPILOT_VSCODE:
                # A different agent's `.jsonl` under a shared VS Code home
                # (or a stray file) is skipped; the matching indexer, if
                # any, owns it.
                self._record_discovery("copilot-vscode", "different_agent")
                return None
            raw_session_id = _copilot_vscode_jsonl_session_id(head)
        else:
            # .json: not JSONL at all -- read and confirm the whole document
            # shape directly rather than forcing it through detect_agent. A
            # `requests: []` document is a genuinely empty "empty window"
            # session that was abandoned before any real message -- unlike an
            # empty `.jsonl` (which may just be mid-conversation, patches
            # still to come), this is FINAL state, so skip it here rather
            # than indexing something the parser will always emit zero spans
            # for and the pipeline then records as a failed session.
            raw_session_id, has_requests = _copilot_vscode_json_session_id(head)
            if len(head) < size:
                # Over the 5 MB head cap: confirm the shape from the prefix and
                # fall back to the filename stem when sessionId sits past the cap.
                prefix_id, prefix_requests = _copilot_vscode_json_prefix(head)
                if raw_session_id is None and prefix_requests:
                    raw_session_id = prefix_id or session_file.stem
                    has_requests = True
            if raw_session_id is None:
                self._record_discovery("copilot-vscode", "different_agent")
                return None
            if not has_requests:
                self._record_discovery("copilot-vscode", "no_conversation")
                return None
            agent = AgentType.COPILOT_VSCODE

        if not raw_session_id:
            self._record_discovery("copilot-vscode", "detection_failed")
            return None
        # Namespaced like every other local indexer (`local:<agent>:<id>`) --
        # a bare sessionId would collide across agents and break the
        # session-id contract.
        session_id = f"local:{agent}:{raw_session_id}"

        mtime = datetime.fromtimestamp(session_file.stat().st_mtime, tz=UTC)
        self._record_discovery("copilot-vscode", "indexed")
        return session_id, _FileRef(
            path=session_file,
            agent=agent,
            mtime=mtime,
            # No cwd/repo resolution yet (the documented known gap: VS
            # Code stores the workspace path in a sibling workspace.json this
            # indexer doesn't read) -- project_name/cwd/branch stay None,
            # same as any other agent's session with no resolvable repo.
            home=home,
        )

    def _index_cursor_store_file(
        self,
        jsonl_file: Path,
        *,
        home: Path,
    ) -> tuple[str, _FileRef] | None:
        """Index one materialized Cursor CLI/agent NDJSON transcript."""
        if not jsonl_file.is_file():
            # See _index_cc_file's identical guard: a directory/broken symlink
            # is never tallied, only a genuinely empty real file is.
            return None
        size = jsonl_file.stat().st_size
        if size == 0:
            self._record_discovery("cursor", "empty_or_unreadable")
            return None
        # `agent-transcripts/<uuid>/subagents/*.jsonl` are component pieces of
        # the parent session, not standalone sessions — indexing them as their
        # own session would inflate session/turn/tool metrics. Skip them; the parent
        # `<uuid>/<uuid>.jsonl` transcript still indexes normally. Check the
        # HOME-RELATIVE parts only: a configured Cursor home (or any ancestor)
        # could itself be named `subagents`, which must not drop real sessions.
        if "subagents" in jsonl_file.relative_to(home).parts:
            self._record_discovery("cursor", "subagent_component")
            return None
        try:
            head = _read_head(jsonl_file, stop_when=_agent_detected)
        except OSError:
            self._record_discovery("cursor", "empty_or_unreadable")
            return None

        agent = detect_agent(head)
        if agent is None:
            # Only a head that is the whole file can prove there is no conversation;
            # a capped head may stop before the first message.
            if len(head) >= size and _is_metadata_only(head):
                logger.debug("no conversation in %s (%d bytes); session skipped", jsonl_file, size)
                self._record_discovery("cursor", "no_conversation")
                return None
            logger.warning(
                "agent detection failed for %s (%d bytes); session skipped",
                jsonl_file.name,
                size,
            )
            self._record_discovery("cursor", "detection_failed")
            return None
        if agent != AgentType.CURSOR:
            # A different agent's file under a Cursor home (or a stray
            # `.jsonl`) — skip; the matching indexer, if any, owns it.
            self._record_discovery("cursor", "different_agent")
            return None

        stem = jsonl_file.stem
        session_id = f"local:{agent}:{stem}"
        mtime = datetime.fromtimestamp(jsonl_file.stat().st_mtime, tz=UTC)

        # Cursor has two local JSONL shapes under the same home + `cursor` label.
        # The store.db-derived NDJSON opens with a `cursor_store_session` header;
        # the `agent-transcripts/*.jsonl` narrative has none. Route each to its
        # parser via the `subformat` discriminator (both stay `AgentType.CURSOR`).
        if not _has_cursor_store_header(head):
            # Agent-transcript: no header, no cwd/tokens/timestamps in the source.
            # Derive project_name from the `projects/<slug>/agent-transcripts/…`
            # path slug (same decoder Claude Code uses for its `projects/<slug>`).
            slug: str | None = None
            parts = jsonl_file.parts
            if "agent-transcripts" in parts:
                # Use the INNERMOST `agent-transcripts` component — a configured
                # Cursor home path could itself contain an earlier one, and
                # `parts.index` would then pick the wrong (outer) slug.
                idx = len(parts) - 1 - parts[::-1].index("agent-transcripts")
                if idx >= 1:
                    slug = parts[idx - 1]
            project_name = None
            if slug:
                if slug not in self._slug_cache:
                    self._slug_cache[slug] = _project_from_cc_slug(slug)
                project_name = self._slug_cache[slug]
            self._record_discovery("cursor", "indexed")
            return session_id, _FileRef(
                path=jsonl_file,
                agent=agent,
                mtime=mtime,
                project_name=project_name,
                home=home,
                subformat="agent_transcript",
            )

        # A store.db session with zero messages after the header has nothing to
        # index - `find_cursor_store_candidates` already refuses to
        # materialize these, but skip defensively rather than let
        # `parse_cursor_store` yield an empty span list (which the pipeline
        # would count as a FAILED session, not a skip).
        if _cursor_store_message_count(head) == 0:
            logger.debug("cursor_store: %s has zero messages; session skipped", jsonl_file)
            self._record_discovery("cursor", "empty_store_session")
            return None

        # cwd (from the header's `cwd` field) is machine-independent, so it
        # survives copying - it drives project_name and the repo resolver's
        # manifest tier, same as every other agent's cwd.
        cwd = _cwd_from_cursor_store_head(head)
        project_name = _project_from_cwd(cwd) if cwd else None

        self._record_discovery("cursor", "indexed")
        return session_id, _FileRef(
            path=jsonl_file,
            agent=agent,
            mtime=mtime,
            project_name=project_name,
            cwd=cwd,
            home=home,
        )

    def _index_antigravity_file(
        self,
        transcript_file: Path,
        *,
        home: Path,
    ) -> tuple[str, _FileRef] | None:
        """Index one Antigravity step transcript (read in place).

        ``transcript.jsonl`` is the truncated preview log; its sibling
        ``transcript_full.jsonl`` carries the unclipped content. When both
        exist only the full variant is indexed — same session, richer bytes —
        so one conversation never becomes two sessions.
        """
        name = transcript_file.name
        if name == "transcript.jsonl" and transcript_file.with_name("transcript_full.jsonl").is_file():
            self._record_discovery("antigravity", "superseded_by_full")
            return None
        size = transcript_file.stat().st_size
        if size == 0:
            self._record_discovery("antigravity", "empty_or_unreadable")
            return None
        try:
            head = _read_head(transcript_file, stop_when=_agent_detected)
        except OSError:
            self._record_discovery("antigravity", "empty_or_unreadable")
            return None
        agent = detect_agent(head)
        if agent is None or agent != AgentType.ANTIGRAVITY:
            self._record_discovery("antigravity", "detection_failed" if agent is None else "different_agent")
            return None

        # The session id is the brain/conversation directory (a UUID) — the
        # same id `agy --conversation` takes, stable across both log variants.
        # Path: brain/<uuid>/.system_generated/logs/transcript.jsonl →
        # parents[2] is <uuid>.
        session_uuid = transcript_file.parents[2].name
        session_id = f"local:{agent}:{_safe_session_component(session_uuid)}"
        mtime = datetime.fromtimestamp(transcript_file.stat().st_mtime, tz=UTC)

        self._record_discovery("antigravity", "indexed")
        return session_id, _FileRef(
            path=transcript_file,
            agent=agent,
            mtime=mtime,
            # The transcript records no workspace (documented gap); the IDE's
            # conversation_metadata.json cache is not read.
            home=home,
        )

    def _index_zed_file(
        self,
        session_file: Path,
        *,
        home: Path,
    ) -> tuple[str, _FileRef] | None:
        """Index one Zed conversation JSON document (read in place).

        Zed's conversation file is one pretty-printed JSON document — no
        single self-contained line — so, like Copilot-in-VS-Code `.json`, the
        shape is confirmed DIRECTLY instead of via ``detect_agent``.
        """
        if not session_file.is_file():
            return None
        size = session_file.stat().st_size
        if size == 0:
            self._record_discovery("zed", "empty_or_unreadable")
            return None
        try:
            # A whole document: disable the 20-line early stop so
            # `json.loads` never sees a mid-object truncation.
            head = _read_head(session_file, stop_when=lambda _buf: False)
        except OSError:
            self._record_discovery("zed", "empty_or_unreadable")
            return None
        partial = False
        try:
            doc = json.loads(head.decode("utf-8", errors="replace"))
        except (ValueError, RecursionError):
            # Over the head cap the read is a PREFIX of the document, so a
            # parse failure says nothing about the file. A Zed conversation is
            # still recognizable from the markers in that prefix; rejecting it
            # would silently drop every long conversation (a session with a
            # few pasted logs passes 5 MB easily) and report it as another
            # agent's file, which sends the user looking in the wrong place.
            if len(head) < size and _looks_like_zed_conversation(head):
                doc = None
                partial = True
            else:
                self._record_discovery("zed", "different_agent")
                return None
        if not partial:
            if not isinstance(doc, dict) or not isinstance(doc.get("messages"), list):
                self._record_discovery("zed", "different_agent")
                return None
            if not any(
                isinstance(m, dict) and m.get("role") in ("user", "assistant") for m in doc["messages"]
            ):
                self._record_discovery("zed", "no_conversation")
                return None

        stem = session_file.stem
        session_id = f"local:{AgentType.ZED}:{_safe_session_component(stem)}"
        mtime = datetime.fromtimestamp(session_file.stat().st_mtime, tz=UTC)

        self._record_discovery("zed", "indexed")
        return session_id, _FileRef(
            path=session_file,
            agent=AgentType.ZED,
            mtime=mtime,
            # Zed conversation files record no workspace (documented gap).
            home=home,
        )

    def _index_workbuddy_file(
        self,
        jsonl_file: Path,
        *,
        home: Path,
    ) -> tuple[str, _FileRef] | None:
        """Index one WorkBuddy session JSONL (read in place)."""
        if not jsonl_file.is_file():
            return None
        size = jsonl_file.stat().st_size
        if size == 0:
            self._record_discovery("workbuddy", "empty_or_unreadable")
            return None
        if "subagents" in jsonl_file.relative_to(home).parts:
            self._record_discovery("workbuddy", "subagent_component")
            return None
        try:
            head = _read_head(jsonl_file, stop_when=_agent_detected)
        except OSError:
            self._record_discovery("workbuddy", "empty_or_unreadable")
            return None
        agent = detect_agent(head)
        if agent is None:
            logger.warning(
                "agent detection failed for %s (%d bytes); session skipped",
                jsonl_file.name,
                size,
            )
            self._record_discovery("workbuddy", "detection_failed")
            return None
        if agent != AgentType.WORKBUDDY:
            self._record_discovery("workbuddy", "different_agent")
            return None

        stem = jsonl_file.stem
        session_id = f"local:{agent}:{stem}"
        mtime = datetime.fromtimestamp(jsonl_file.stat().st_mtime, tz=UTC)

        # Records carry `cwd` per line (machine-independent) — read it from
        # the head, falling back to nothing (the parser re-reads it anyway).
        cwd = _cwd_from_workbuddy_head(head)
        project_name = _project_from_cwd(cwd) if cwd else None

        self._record_discovery("workbuddy", "indexed")
        return session_id, _FileRef(
            path=jsonl_file,
            agent=agent,
            mtime=mtime,
            project_name=project_name,
            cwd=cwd or None,
            home=home,
        )

    def _index_zcode_file(
        self,
        jsonl_file: Path,
        *,
        home: Path,
    ) -> tuple[str, _FileRef] | None:
        """Index one ZCode model-io rollout (read in place)."""
        if not jsonl_file.is_file():
            return None
        size = jsonl_file.stat().st_size
        if size == 0:
            self._record_discovery("zcode", "empty_or_unreadable")
            return None
        try:
            # A model_io record carries the full request (system prompt, tool
            # schemas), so ONE line can pass 5 MB; at the default cap detection
            # saw a truncated line and dropped an otherwise valid session.
            head = _read_head(jsonl_file, stop_when=_agent_detected, max_bytes=16_000_000)
        except OSError:
            self._record_discovery("zcode", "empty_or_unreadable")
            return None
        agent = detect_agent(head)
        if agent is None:
            self._record_discovery("zcode", "detection_failed")
            return None
        if agent != AgentType.ZCODE:
            self._record_discovery("zcode", "different_agent")
            return None
        if not _zcode_head_has_session(head):
            # A helper/web-fetch rollout with no session id: not a session, and
            # its "title" would be whatever page it fetched.
            self._record_discovery("zcode", "no_conversation")
            return None

        # `model-io-sess_<id>.jsonl` -> `sess_<id>`; subagent rollouts
        # (`model-io-sess_subagent_<id>`) keep their own id and index as
        # their own sessions. The slim mirror
        # (`model-io-sess_<id>.jsonl.slim.jsonl`) must map to the same id.
        session_id = _zcode_session_id(jsonl_file)
        mtime = datetime.fromtimestamp(jsonl_file.stat().st_mtime, tz=UTC)

        self._record_discovery("zcode", "indexed")
        return session_id, _FileRef(
            path=jsonl_file,
            agent=agent,
            mtime=mtime,
            # model-io records carry no cwd (documented gap).
            home=home,
        )

    def _index_trae_file(
        self,
        jsonl_file: Path,
        *,
        home: Path,
    ) -> tuple[str, _FileRef] | None:
        """Index one materialized Trae NDJSON transcript."""
        if not jsonl_file.is_file():
            return None
        size = jsonl_file.stat().st_size
        if size == 0:
            self._record_discovery("trae", "empty_or_unreadable")
            return None
        try:
            head = _read_head(jsonl_file, stop_when=_agent_detected)
        except OSError:
            self._record_discovery("trae", "empty_or_unreadable")
            return None
        agent = detect_agent(head)
        if agent is None:
            logger.warning(
                "agent detection failed for %s (%d bytes); session skipped",
                jsonl_file.name,
                size,
            )
            self._record_discovery("trae", "detection_failed")
            return None
        if agent != AgentType.TRAE:
            self._record_discovery("trae", "different_agent")
            return None

        stem = jsonl_file.stem
        session_id = f"local:{agent}:{stem}"
        mtime = datetime.fromtimestamp(jsonl_file.stat().st_mtime, tz=UTC)

        # cwd comes from the header's `workspacePath` (stamped by the
        # materializer from workspace.json) — machine-independent.
        cwd = _cwd_from_trae_head(head)
        project_name = _project_from_cwd(cwd) if cwd else None

        self._record_discovery("trae", "indexed")
        return session_id, _FileRef(
            path=jsonl_file,
            agent=agent,
            mtime=mtime,
            project_name=project_name,
            cwd=cwd or None,
            home=home,
        )

    def _index_qoder_file(
        self,
        jsonl_file: Path,
        *,
        home: Path,
    ) -> tuple[str, _FileRef] | None:
        """Index one Qoder session JSONL (read in place).

        Qoder's transcript shape is message records without a distinctive
        header, so files whose detection is inconclusive are confirmed by a
        sibling `-session.json` sidecar (`{"id", "title", "working_dir"}`) —
        the sidecar's existence is Qoder-specific (Qoder CLI/IDE write it
        beside every transcript).
        """
        if not jsonl_file.is_file():
            return None
        size = jsonl_file.stat().st_size
        if size == 0:
            self._record_discovery("qoder", "empty_or_unreadable")
            return None
        try:
            head = _read_head(jsonl_file, stop_when=_agent_detected)
        except OSError:
            self._record_discovery("qoder", "empty_or_unreadable")
            return None
        agent = detect_agent(head)
        if agent is None:
            if not _qoder_sidecar(jsonl_file).is_file():
                self._record_discovery("qoder", "detection_failed")
                return None
            if not _qoder_shape_confirmed(head):
                self._record_discovery("qoder", "detection_failed")
                return None
            agent = AgentType.QODER
        if agent != AgentType.QODER:
            self._record_discovery("qoder", "different_agent")
            return None

        stem = jsonl_file.stem
        # IDE rollouts are named `task-<hex>.session.execution` — strip the
        # fixed suffix so the sidecar's id and the stem agree.
        if stem.endswith(".session.execution"):
            stem = stem[: -len(".session.execution")]
        session_id = f"local:{agent}:{_safe_session_component(stem)}"
        mtime = datetime.fromtimestamp(jsonl_file.stat().st_mtime, tz=UTC)
        try:
            sidecar_mtime = _qoder_sidecar(jsonl_file).stat().st_mtime
            mtime = max(mtime, datetime.fromtimestamp(sidecar_mtime, tz=UTC))
        except OSError:
            pass

        cwd = _cwd_from_qoder_sidecar(jsonl_file)
        project_name = _project_from_cwd(cwd) if cwd else None

        self._record_discovery("qoder", "indexed")
        return session_id, _FileRef(
            path=jsonl_file,
            agent=agent,
            mtime=mtime,
            project_name=project_name,
            cwd=cwd,
            home=home,
        )

    def discover_sessions(
        self,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> list[DiscoveredSession]:
        index = self._build_index()
        results = []

        for session_id, ref in index.items():
            # Metadata can arrive after a completed transcript checkpoint.
            # Snapshot validation still happens against the exact parsed bytes.
            try:
                sidecar_time = datetime.fromtimestamp(
                    ref.path.with_suffix(".metadata.json").stat().st_mtime, tz=UTC
                )
            except OSError:
                # One inaccessible optional sidecar must not block discovery
                # of the other sessions. Reading selected sessions still
                # validates metadata and reports access failures for retry.
                pass
            else:
                ref.mtime = max(ref.mtime, sidecar_time)
            if start_time and ref.mtime < start_time:
                continue
            if end_time and ref.mtime > end_time:
                continue

            # Rough span-count estimate: ~500 bytes per line.
            file_size = ref.path.stat().st_size
            estimated_spans = max(file_size // 500, 1)

            results.append(
                DiscoveredSession(
                    session_id=session_id,
                    span_count=estimated_spans,
                    last_span_time=ref.mtime,
                    start_time=ref.mtime,
                    end_time=ref.mtime,
                )
            )

        results.sort(key=lambda s: s.start_time, reverse=True)
        return results

    def get_spans_by_session(self, session_id: str) -> list[SpanData]:
        """Spans for one session, memoized (up to 2 hot sessions) for this build pass.

        The pipeline typically calls this once per non-Claude session for the map
        (titles and task labels share ``local_titles``), and repeat callers or a
        resumed pass can hit the same session again; parsing a 13 MB transcript
        twice is what the 2-entry cache avoids. Every return value is a deep copy
        of the cached spans so callers that mutate a span's attributes (or reorder
        the list) cannot corrupt later callers' view of the session.
        """
        index = self._build_index()
        ref = index.get(session_id)
        if not ref:
            logger.debug("Session not found in index: %s", session_id)
            return []
        key = (_ref_cache_key(ref),)
        cached = self._spans_cache.get(session_id)
        if cached is not None and cached[0] == key:
            return copy.deepcopy(cached[1])
        spans = self._parse_spans(session_id)
        if spans:
            if len(self._spans_cache) >= 2:
                self._spans_cache.clear()
            self._spans_cache[session_id] = (key, spans)
            return copy.deepcopy(spans)
        return spans

    @staticmethod
    def _preflight_transcript_size(path: Path) -> None:
        """Refuse a transcript larger than ``MAX_SESSION_BYTES`` BEFORE reading bytes."""
        size = path.stat().st_size
        if size > MAX_SESSION_BYTES:
            raise OversizedSessionError(
                f"{path.name}: {size // (1024 * 1024)} MB "
                f"exceeds {MAX_SESSION_BYTES // (1024 * 1024)} MB cap"
            )

    def _parse_spans(self, session_id: str) -> list[SpanData]:
        index = self._build_index()
        ref = index.get(session_id)
        if not ref:
            logger.debug("Session not found in index: %s", session_id)
            return []

        try:
            self._preflight_transcript_size(ref.path)
            data = ref.path.read_bytes()
        except FileNotFoundError:
            # The file moved after the index was built -- typically a Codex
            # rollout archived from sessions/YYYY/MM/DD/ to archived_sessions/
            # mid-run. Both locations are indexed, so rebuild the index once
            # and re-resolve the session. Still missing = moved or deleted: an
            # expected race, not an error (no traceback, nothing captured).
            self._file_index = None
            # Report the rebuilt walk only, not both walks added together.
            self._discovery_stats = {}
            ref = self._build_index().get(session_id)
            try:
                if ref is None:
                    raise FileNotFoundError(session_id)
                self._preflight_transcript_size(ref.path)
                data = ref.path.read_bytes()
            except FileNotFoundError:
                logger.info("Session file moved or deleted: %s", session_id)
                return []
            except OSError as exc:
                logger.warning(
                    "Failed to read session file (%s); session skipped",
                    _os_error_reason(exc),
                    exc_info=logger.isEnabledFor(logging.DEBUG),
                )
                return []
        except OSError as exc:
            logger.warning(
                "Failed to read session file (%s); session skipped",
                _os_error_reason(exc),
                exc_info=logger.isEnabledFor(logging.DEBUG),
            )
            return []

        # Verify against the exact parent bytes being parsed, before appending
        # subagents. A partially written transcript/metadata pair must remain retryable rather
        # than applying a new repository to an older transcript (or vice versa).
        try:
            metadata = json.loads(ref.path.with_suffix(".metadata.json").read_bytes())
        except FileNotFoundError:
            metadata = None
        else:
            if not isinstance(metadata, dict) or (
                metadata.get("repo_name") is not None and not isinstance(metadata["repo_name"], str)
            ):
                raise ValueError("Invalid repository metadata sidecar; retry")
        if isinstance(metadata, dict) and "transcript_sha256" in metadata:
            if metadata["transcript_sha256"] != hashlib.sha256(data).hexdigest():
                raise ValueError("Transcript and repository metadata snapshot mismatch; retry")

        self._branch_history[session_id] = _branch_metadata(data, ref.agent)

        if ref.agent == AgentType.CLAUDE_CODE:
            data = _with_claude_code_subagents(
                data,
                ref.path,
                related_parents=tuple(self._claude_code_families.get(session_id, ())),
            )

        # Bail before parsing a pathologically large transcript: parsing it
        # can exhaust memory. Callers get OversizedSessionError instead.
        if len(data) > MAX_SESSION_BYTES:
            raise OversizedSessionError(
                f"{ref.path.name}: {len(data) // (1024 * 1024)} MB "
                f"exceeds {MAX_SESSION_BYTES // (1024 * 1024)} MB cap"
            )

        # The OS user running the scan: the operator is the developer.
        user_id = os.environ.get("USER") or Path.home().name

        parsers = {
            AgentType.CLAUDE_CODE: parse_claude_code,
            AgentType.CODEX: parse_codex,
            AgentType.COPILOT: parse_copilot,
            AgentType.COPILOT_VSCODE: parse_copilot_vscode,
            AgentType.OPENCODE: parse_opencode,
            AgentType.CURSOR: parse_cursor_store,
            AgentType.KIRO: parse_kiro,
            AgentType.ANTIGRAVITY: parse_antigravity,
            AgentType.ZED: parse_zed,
            AgentType.WORKBUDDY: parse_workbuddy,
            AgentType.ZCODE: parse_zcode,
            AgentType.TRAE: parse_trae,
            AgentType.QODER: parse_qoder,
        }

        # Cursor's `agent-transcripts` narrative shares the `cursor` agent label
        # but needs its own parser (no header/tokens/timestamps).
        if ref.subformat == "agent_transcript":
            parser = parse_cursor_agent_transcript
        else:
            parser = parsers.get(ref.agent)
        if not parser:
            logger.debug("No parser for agent type: %s", ref.agent)
            return []

        _, spans = parser(
            data=data,
            trace_id=session_id,
            user_id=user_id,
            project_name=ref.project_name,
        )
        branch, branches = self._branch_history[session_id]
        root = next((span for span in spans if span.parent_id is None), None)
        if root is not None:
            root.attributes.update({"git.branch": branch, "git.branches": branches})
            # A cloud-run session stores selected-repository metadata in a sidecar
            # beside the unmodified transcript, whose remote cwd may be absent.
            repo = metadata.get("repo_name") if isinstance(metadata, dict) else None
            if isinstance(repo, str):
                root.attributes["harness.repo_name"] = repo
            if isinstance(metadata, dict) and "transcript_sha256" in metadata:
                cloud_ids = metadata.get("claude_cloud_session_ids")
                if (
                    ref.agent == AgentType.CLAUDE_CODE
                    and isinstance(cloud_ids, list)
                    and len(cloud_ids) <= 100
                    and all(isinstance(value, str) and re.fullmatch(r"session_[A-Za-z0-9]{1,128}", value) for value in cloud_ids)
                ):
                    root.attributes["harness.claude_cloud_session_ids"] = sorted(set(cloud_ids))
        return spans

    def get_agent_type(self, session_id: str) -> str | None:
        """Return the agent that produced this session ('claude-code', 'codex', ...)."""
        index = self._build_index()
        ref = index.get(session_id)
        return ref.agent if ref else None


    def get_cwd(self, session_id: str) -> str | None:
        """Return the transcript's working directory, if captured at indexing.

        The machine-independent project anchor (Claude Code). Used by the
        repo resolver to tie a session to its own repo. None for sources
        that don't record a cwd in the head (e.g. Codex today).
        """
        index = self._build_index()
        ref = index.get(session_id)
        return ref.cwd if ref else None


__all__ = ["LocalSource", "ManifestIdentity"]
