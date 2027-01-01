"""Local filesystem source — walks ~/.claude / ~/.codex / Copilot dirs.

Indexes JSONL session files under per-agent homes, detects the agent
from the file head, and emits the universal `SpanData` shape via the
matching parser. Multi-agent by design — drop a Codex session next to
a Claude Code session in the same home and the index picks both up.
"""

from __future__ import annotations

import copy
import logging
import os
from collections import OrderedDict
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentplay._core.ingestion.coding_agent._sources._base import (
    MAX_SESSION_BYTES,
    NoParserError,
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
    _COPILOT_CWD_SCAN_MAX_BYTES as _COPILOT_CWD_SCAN_MAX_BYTES,
)
from ._head_scan import (
    _agent_detected,
    _is_metadata_only,
    _zcode_session_id,
)
from ._head_scan import (
    _copilot_cwd_present as _copilot_cwd_present,
)
from ._head_scan import (
    _copilot_has_conversation as _copilot_has_conversation,
)
from ._head_scan import (
    _copilot_session_key as _copilot_session_key,
)
from ._head_scan import (
    _copilot_session_start as _copilot_session_start,
)
from ._head_scan import (
    _copilot_vscode_json_prefix as _copilot_vscode_json_prefix,
)
from ._head_scan import (
    _copilot_vscode_json_session_id as _copilot_vscode_json_session_id,
)
from ._head_scan import (
    _copilot_vscode_jsonl_session_id as _copilot_vscode_jsonl_session_id,
)
from ._head_scan import (
    _cursor_store_message_count as _cursor_store_message_count,
)
from ._head_scan import (
    _cwd_from_cc_head as _cwd_from_cc_head,
)
from ._head_scan import (
    _cwd_from_codex_head as _cwd_from_codex_head,
)
from ._head_scan import (
    _cwd_from_copilot_head as _cwd_from_copilot_head,
)
from ._head_scan import (
    _cwd_from_cursor_store_head as _cwd_from_cursor_store_head,
)
from ._head_scan import (
    _cwd_from_kiro_head as _cwd_from_kiro_head,
)
from ._head_scan import (
    _cwd_from_opencode_head as _cwd_from_opencode_head,
)
from ._head_scan import (
    _cwd_from_qoder_sidecar as _cwd_from_qoder_sidecar,
)
from ._head_scan import (
    _cwd_from_trae_head as _cwd_from_trae_head,
)
from ._head_scan import (
    _cwd_from_workbuddy_head as _cwd_from_workbuddy_head,
)
from ._head_scan import (
    _has_cursor_store_header as _has_cursor_store_header,
)
from ._head_scan import (
    _kiro_event_count as _kiro_event_count,
)
from ._head_scan import (
    _looks_like_zed_conversation as _looks_like_zed_conversation,
)
from ._head_scan import (
    _qoder_shape_confirmed as _qoder_shape_confirmed,
)
from ._head_scan import (
    _qoder_sidecar as _qoder_sidecar,
)
from ._head_scan import (
    _zcode_head_has_session as _zcode_head_has_session,
)
from ._indexers import _LocalIndexersMixin
from ._local_support import (
    ManifestIdentity,
    _carry_collision_mtimes,
    _codex_imported_thread_ids,
    _FileRef,
    _index_put,
    _load_manifest_identity,
    _os_error_reason,
    _read_head,
    _ref_cache_key,
    _rglob_homes,
    _with_claude_code_subagents,
    codex_rollout_dirs,
)
from ._local_support import (
    _claude_code_subagent_files as _claude_code_subagent_files,
)
from ._local_support import (
    _codex_is_uncontinued_import as _codex_is_uncontinued_import,
)
from ._local_support import (
    _project_from_cc_slug as _project_from_cc_slug,
)
from ._local_support import (
    _project_from_cwd as _project_from_cwd,
)
from ._local_support import (
    _safe_session_component as _safe_session_component,
)

logger = logging.getLogger(__name__)


# Home attribute names on LocalSource, in canonical order: single table driving
# optional-home init assignment, manifest identity loading and home-count logging
# (keep aligned with the explicit __init__ signature parameters).
# Layout notes for these homes:
# - opencode / cursor_store / kiro / trae hold decoded NDJSON materialized from DB stores,
#   walked by rglob rather than Claude's projects/<slug>/ layout;
# - copilot holds session-state/<id>/events.jsonl (id from header sessionId or parent dir);
# - copilot_vscode walks workspaceStorage chatSessions and globalStorage chatSessions (.jsonl/.json);
# - antigravity reads brain/<uuid>/.system_generated/logs/transcript.jsonl in place;
# - zed reads JSON documents under conversations/ and threads/;
# - workbuddy reads projects/<slug>/<session>.jsonl like Claude Code without subagent folding;
# - zcode reads cli/rollout/model-io-<session>.jsonl;
# - qoder reads *.jsonl over the whole home (CLI and IDE project trees).
_LOCAL_HOME_ATTRS: tuple[str, ...] = (
    "claude_code_homes",
    "codex_homes",
    "opencode_homes",
    "cursor_store_homes",
    "kiro_homes",
    "copilot_homes",
    "copilot_vscode_homes",
    "antigravity_homes",
    "zed_homes",
    "workbuddy_homes",
    "zcode_homes",
    "trae_homes",
    "qoder_homes",
)
_OPTIONAL_HOME_ATTRS: tuple[str, ...] = _LOCAL_HOME_ATTRS[2:]
_SPANS_CACHE_MAX = 32

# AgentType -> parser function; kept module-level so registration tests and tools
# can verify complete dispatch coverage (see test_ls_home/parser guards).
_PARSER_BY_AGENT = {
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


def _iter_home_walk_files(
    home: Path,
    kind: str,
    patterns: tuple[str, ...],
    subdir: str | None,
) -> Iterator[Path]:
    """Yield files for non-special table walk kinds (`rglob`, `antigravity`, `zed`)."""
    if kind == "rglob":
        for _home, path in _rglob_homes([home], *patterns, subdir=subdir):
            yield path
    elif kind == "antigravity":
        if not home.is_dir():
            logger.debug("Skipping non-existent path: %s", home)
            return
        try:
            transcripts = sorted(
                p
                for p in home.glob("brain/*/.system_generated/logs/transcript*.jsonl")
                if p.is_file()
            )
        except OSError:
            transcripts = []
        yield from transcripts
    elif kind == "zed":
        if not home.is_dir():
            logger.debug("Skipping non-existent path: %s", home)
            return
        yield from (
            p
            for sub in ("conversations", "threads")
            if (home / sub).is_dir()
            for p in (home / sub).rglob("*.json")
            if p.is_file()
        )


@dataclass(frozen=True, slots=True)
class SessionRef:
    """Read-only public snapshot of one indexed session's source file.

    Returned by :meth:`LocalSource.iter_session_refs` so callers that need
    ``path`` / ``agent`` / ``mtime`` never reach into private ``_build_index()``
    or internal ``_FileRef`` objects.
    """

    session_id: str
    agent: Any
    path: Path
    mtime: Any


class LocalSource(_LocalIndexersMixin):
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
        init_args = locals().copy()
        for attr in _OPTIONAL_HOME_ATTRS:
            setattr(self, attr, init_args[attr] or [])
        # Per-home identity stamp (`<home>/_manifest/*.json`). It carries a
        # user_uuid/email/github_username used to detect duplicated sessions
        # that belong to different owners. Missing manifest → empty dict.
        self._home_identities: dict[Path, ManifestIdentity] = {}
        for home in [h for attr in _LOCAL_HOME_ATTRS for h in getattr(self, attr)]:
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
        # session_id -> (cache key, spans) LRU of the last _SPANS_CACHE_MAX sessions.
        # Keys include live file mtime/size so an edited file never serves stale spans.
        self._spans_cache: OrderedDict[str, tuple[tuple[Any, ...], list[SpanData]]] = OrderedDict()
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

        # Declarative walk table in canonical agent order:
        # (label, homes, method_name, kind, patterns, subdir). Special walks keep their
        # dedicated branches below; `self.<attr>` homes stay explicit for AST/grep guards.
        walks = (
            ("claude-code", self.claude_code_homes, "_index_cc_file", "claude", (), None),
            ("codex", self.codex_homes, "_index_codex_file", "codex", (), None),
            ("opencode", self.opencode_homes, "_index_opencode_file", "rglob", ("*.jsonl",), None),
            ("cursor", self.cursor_store_homes, "_index_cursor_store_file", "rglob", ("*.jsonl",), None),
            ("kiro", self.kiro_homes, "_index_kiro_file", "rglob", ("*.jsonl",), None),
            ("copilot", self.copilot_homes, "_index_copilot_file", "rglob", ("*.jsonl",), None),
            (
                "copilot-vscode",
                self.copilot_vscode_homes,
                "_index_copilot_vscode_file",
                "rglob",
                ("*.jsonl", "*.json"),
                None,
            ),
            ("antigravity", self.antigravity_homes, "_index_antigravity_file", "antigravity", (), None),
            ("zed", self.zed_homes, "_index_zed_file", "zed", (), None),
            ("workbuddy", self.workbuddy_homes, "_index_workbuddy_file", "rglob", ("*.jsonl",), "projects"),
            ("zcode", self.zcode_homes, "_index_zcode_file", "zcode", (), None),
            ("trae", self.trae_homes, "_index_trae_file", "rglob", ("*.jsonl",), None),
            ("qoder", self.qoder_homes, "_index_qoder_file", "rglob", ("*.jsonl",), None),
        )

        for label, homes, method_name, kind, patterns, subdir in walks:
            if kind == "claude":
                for home in homes:
                    projects_dir = home / "projects"
                    if not projects_dir.is_dir():
                        logger.debug("Skipping non-existent path: %s", projects_dir)
                        continue
                    for jsonl_file in projects_dir.rglob("*.jsonl"):
                        ref = self._safe_index(
                            label, getattr(self, method_name), jsonl_file, projects_dir, home=home
                        )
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
                continue

            if kind == "codex":
                for home in homes:
                    rollout_dirs = codex_rollout_dirs(home)
                    if not rollout_dirs:
                        logger.debug("Skipping non-existent path: %s", home / "sessions")
                        continue
                    imported_thread_ids = _codex_imported_thread_ids(home)
                    for rollout_dir in rollout_dirs:
                        for jsonl_file in rollout_dir.rglob("*.jsonl"):
                            ref = self._safe_index(
                                label,
                                getattr(self, method_name),
                                jsonl_file,
                                home=home,
                                imported_thread_ids=imported_thread_ids,
                            )
                            if ref:
                                _index_put(index, ref[0], ref[1], newest)
                continue

            if kind == "zcode":
                # ZCode: index full rollouts first, then slim mirrors only if session still missing.
                for home in homes:
                    if not home.is_dir():
                        logger.debug("Skipping non-existent path: %s", home)
                        continue
                    rollout_dir = home / "cli" / "rollout"
                    if not rollout_dir.is_dir():
                        logger.debug("Skipping non-existent path: %s", rollout_dir)
                        continue
                    full_files: list[Path] = []
                    slim_files: list[Path] = []
                    for jsonl_file in rollout_dir.rglob("model-io-*.jsonl"):
                        if jsonl_file.name.endswith(".slim.jsonl"):
                            slim_files.append(jsonl_file)
                        else:
                            full_files.append(jsonl_file)
                    for jsonl_file in full_files:
                        ref = self._safe_index(label, getattr(self, method_name), jsonl_file, home=home)
                        if ref:
                            _index_put(index, ref[0], ref[1], newest)
                    for jsonl_file in slim_files:
                        try:
                            is_dup = _zcode_session_id(jsonl_file) in index
                        except OSError:
                            self._record_discovery(label, "empty_or_unreadable")
                            continue
                        if is_dup:
                            self._record_discovery(label, "slim_duplicate")
                            continue
                        ref = self._safe_index(label, getattr(self, method_name), jsonl_file, home=home)
                        if ref:
                            _index_put(index, ref[0], ref[1], newest)
                continue

            for home in homes:
                for session_file in _iter_home_walk_files(home, kind, patterns, subdir):
                    ref = self._safe_index(label, getattr(self, method_name), session_file, home=home)
                    if ref:
                        _index_put(index, ref[0], ref[1], newest)

        _carry_collision_mtimes(index, newest)
        self._file_index = index
        logger.info(
            "Indexed %d local JSONL files from %d homes",
            len(index),
            sum(len(getattr(self, attr)) for attr in _LOCAL_HOME_ATTRS),
        )
        return index

    def _head_and_size(
        self,
        label: str,
        path: Path,
        *,
        stop_when: Callable[[bytes], bool] | None = _agent_detected,
        max_bytes: int | None = None,
        before_head: Callable[[], str | None] | None = None,
    ) -> tuple[bytes, int] | None:
        """Shared stat / size-0 / pre-head gate / bounded head-read skeleton.

        Returns ``(head, size)`` on success. On failure records the discovery
        reason and returns ``None``: a non-file (directory/broken symlink) is
        skipped silently, while stat/size-0/head-read ``OSError`` all tally
        ``empty_or_unreadable``. ``before_head`` (subagent/superseded path checks)
        runs after the size check and before ``_read_head`` so excluded paths are
        never read. ``size`` is captured before reading, so a file that vanishes
        mid-read still logs its original size.
        """
        if not path.is_file():
            return None
        try:
            size = path.stat().st_size
        except OSError:
            self._record_discovery(label, "empty_or_unreadable")
            return None
        if size == 0:
            self._record_discovery(label, "empty_or_unreadable")
            return None
        if before_head is not None:
            reason = before_head()
            if reason is not None:
                self._record_discovery(label, reason)
                return None
        try:
            if max_bytes is not None:
                head = _read_head(path, stop_when=stop_when, max_bytes=max_bytes)
            else:
                head = _read_head(path, stop_when=stop_when)
        except OSError:
            self._record_discovery(label, "empty_or_unreadable")
            return None
        return head, size

    def _detect_expected_agent(
        self,
        label: str,
        path: Path,
        head: bytes,
        size: int,
        expected: AgentType,
        *,
        metadata_only_check: bool = False,
        warn_on_unknown: bool = True,
        fallback: Callable[[], AgentType | None] | None = None,
    ) -> AgentType | None:
        """Run ``detect_agent`` and tally unknown / other-agent outcomes consistently.

        Returns ``expected`` when matched. Unknown heads are optionally given a
        ``fallback`` confirmation (Qoder sidecar), then checked for whole-file
        metadata-only (``no_conversation``) or recorded as ``detection_failed``
        (warning gated by ``warn_on_unknown``). Non-matching known agents tally
        ``different_agent``.
        """
        agent = detect_agent(head)
        if agent is None and fallback is not None:
            agent = fallback()
        if agent is None:
            if metadata_only_check and len(head) >= size and _is_metadata_only(head):
                logger.debug("no conversation in %s (%d bytes); session skipped", path, size)
                self._record_discovery(label, "no_conversation")
                return None
            if warn_on_unknown:
                logger.warning(
                    "agent detection failed for %s (%d bytes); session skipped",
                    path.name,
                    size,
                )
            self._record_discovery(label, "detection_failed")
            return None
        if agent != expected:
            self._record_discovery(label, "different_agent")
            return None
        return agent



























    def discover_sessions(
        self,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> list[DiscoveredSession]:
        index = self._build_index()
        results = []

        for session_id, ref in index.items():
            # An optional sidecar arriving later can bump the discovery mtime.
            try:
                sidecar_time = datetime.fromtimestamp(
                    ref.path.with_suffix(".metadata.json").stat().st_mtime, tz=UTC
                )
            except OSError:
                # One inaccessible optional sidecar must not block discovery
                # of the other sessions.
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
        """Spans for one session, memoized in a bounded LRU of up to 32 sessions.

        Every return value is a deep copy of the cached spans so callers that
        mutate a span's attributes (or reorder the list) cannot corrupt later
        callers' view of the session. The cache key includes the file's live
        ``mtime_ns`` and size in addition to the indexed path/mtime, so editing
        the transcript invalidates the entry even before a re-index.
        """
        index = self._build_index()
        ref = index.get(session_id)
        if not ref:
            logger.debug("Session not found in index: %s", session_id)
            return []
        try:
            st = ref.path.stat()
            sig: tuple[int, int] = (st.st_mtime_ns, st.st_size)
        except OSError:
            sig = (0, 0)
        key: tuple[Any, ...] = (_ref_cache_key(ref), *sig)
        cached = self._spans_cache.get(session_id)
        if cached is not None and cached[0] == key:
            self._spans_cache.move_to_end(session_id)
            return copy.deepcopy(cached[1])
        spans = self._parse_spans(session_id)
        if spans:
            self._spans_cache[session_id] = (key, spans)
            self._spans_cache.move_to_end(session_id)
            while len(self._spans_cache) > _SPANS_CACHE_MAX:
                self._spans_cache.popitem(last=False)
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

        # Cursor's `agent-transcripts` narrative shares the `cursor` agent label
        # but needs its own parser (no header/tokens/timestamps).
        if ref.subformat == "agent_transcript":
            parser = parse_cursor_agent_transcript
        else:
            parser = _PARSER_BY_AGENT.get(ref.agent)
        if not parser:
            logger.warning("No parser registered for agent type %s (session %s)", ref.agent, session_id)
            raise NoParserError(f"{ref.agent} ({session_id})")

        _, spans = parser(
            data=data,
            trace_id=session_id,
            user_id=user_id,
            project_name=ref.project_name,
        )
        return spans

    def iter_session_refs(self) -> Iterator[SessionRef]:
        """Yield an immutable snapshot list of every indexed session as a public ``SessionRef``.

        Public read-only alternative to calling ``_build_index()`` and reading
        internal ``_FileRef`` fields (``path`` / ``agent`` / ``mtime``).
        """
        refs = [
            SessionRef(session_id=sid, agent=ref.agent, path=ref.path, mtime=ref.mtime)
            for sid, ref in self._build_index().items()
        ]
        return iter(refs)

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
