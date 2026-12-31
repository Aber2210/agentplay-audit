"""Find coding-agent sessions on this machine and build maps for them.

Supported agents and where each keeps its sessions by default:

=================  =====================================================  ===========
agent              default location                                       read as
=================  =====================================================  ===========
Claude Code        ``~/.claude/projects/**/*.jsonl`` (+ ``subagents/``)   file
Codex              ``~/.codex/sessions/**/*.jsonl``                       file
Copilot CLI        ``~/.copilot/session-state/**``                        file
Copilot VS Code    VS Code ``User/workspaceStorage/*/chatSessions``       file
Cursor             ``~/.cursor`` agent transcripts, ``chats/*/store.db``,  decoded
                   IDE ``state.vscdb``
OpenCode           ``~/.local/share/opencode/opencode.db``                decoded
Kiro               ``~/.kiro/sessions``                                   decoded
Antigravity        ``~/.gemini/antigravity*/brain/*/.system_generated/``  file
                   ``logs/transcript.jsonl``
Zed                Zed data dir ``conversations/`` + ``threads/`` (JSON)  file
WorkBuddy          ``~/.workbuddy/projects/**/*.jsonl`` (+ ``-ai``)       file
ZCode              ``~/.zcode/cli/rollout/model-io-*.jsonl``              file
Trae               Trae ``User/workspaceStorage/*/state.vscdb``           decoded
                   (``memento/icube-ai-agent-storage``)
Qoder              ``~/.qoder/projects/**/*.jsonl`` + IDE                 file
                   ``SharedClientCache/cli/projects/*.jsonl``
=================  =====================================================  ===========

"Decoded" agents keep sessions in a database; :mod:`agentplay.materialize`
turns each one into an NDJSON transcript under ``~/.agentplay/cache`` first.

Every location can be overridden with a comma-separated environment variable,
``AGENTPLAY_<AGENT>_HOMES`` (for example ``AGENTPLAY_CLAUDE_HOMES`` for a WSL
``/mnt/c/Users/<you>/.claude``).
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from collections import OrderedDict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from itertools import islice
from pathlib import Path
from typing import Any

from . import builder, materialize
from ._core.ingestion.coding_agent._sources._base import (
    MAX_SESSION_BYTES,
    NoParserError,
)
from ._util import captured

logger = logging.getLogger("agentplay.discover")

# Single table for the 13 agent home fields on ``Homes`` and their public agent labels.
_AGENT_HOME_FIELDS: tuple[tuple[str, str], ...] = (
    ("claude_code", "claude-code"),
    ("codex", "codex"),
    ("cursor", "cursor"),
    ("copilot", "copilot"),
    ("copilot_vscode", "copilot-vscode"),
    ("opencode", "opencode"),
    ("kiro", "kiro"),
    ("antigravity", "antigravity"),
    ("zed", "zed"),
    ("workbuddy", "workbuddy"),
    ("zcode", "zcode"),
    ("trae", "trae"),
    ("qoder", "qoder"),
)

# How each ``LocalSource`` *_homes kwarg is fed from ``Homes`` and/or the decoded cache:
# (LocalSource kwarg, agent label, Homes field to include (None = cache only), include decoded cache dirs).
_LS_HOME_SOURCES: tuple[tuple[str, str, str | None, bool], ...] = (
    ("claude_code_homes", "claude-code", "claude_code", False),
    ("codex_homes", "codex", "codex", False),
    ("opencode_homes", "opencode", None, True),
    ("cursor_store_homes", "cursor", "cursor", True),
    ("kiro_homes", "kiro", None, True),
    ("copilot_homes", "copilot", "copilot", False),
    ("copilot_vscode_homes", "copilot-vscode", "copilot_vscode", False),
    ("antigravity_homes", "antigravity", "antigravity", False),
    ("zed_homes", "zed", "zed", False),
    ("workbuddy_homes", "workbuddy", "workbuddy", False),
    ("zcode_homes", "zcode", "zcode", False),
    ("trae_homes", "trae", None, True),
    ("qoder_homes", "qoder", "qoder", False),
)


AGENTS = tuple(label for _, label in _AGENT_HOME_FIELDS)

# Transcripts above this size are skipped rather than parsed (a 20k-event map cap
# applies anyway; this keeps one pathological file from stalling a run).
MAX_SOURCE_BYTES = MAX_SESSION_BYTES


@dataclass(frozen=True)
class _MaterializeSpec:
    agent: str
    kind: materialize.AgentKind
    finder: str
    cache_subdirs: tuple[str, ...]
    homes_attr: str
    cursor_composer: bool = False


_MATERIALIZE_SPECS: tuple[_MaterializeSpec, ...] = (
    _MaterializeSpec(
        "opencode", materialize.AgentKind.OPENCODE, "find_opencode_candidates", ("opencode",), "opencode"
    ),
    _MaterializeSpec(
        "kiro", materialize.AgentKind.KIRO, "find_kiro_candidates", ("kiro",), "kiro"
    ),
    _MaterializeSpec(
        "cursor", materialize.AgentKind.CURSOR, "find_cursor_store_candidates",
        ("cursor-store", "cursor-composer"), "cursor", cursor_composer=True,
    ),
    _MaterializeSpec(
        "trae", materialize.AgentKind.TRAE, "find_trae_candidates", ("trae",), "trae"
    ),
)


def _homes_from_env(var: str, defaults: Iterable[str | Path]) -> list[Path]:
    raw = os.environ.get(var, "").strip()
    if raw:
        return [Path(os.path.expanduser(p.strip())) for p in raw.split(",") if p.strip()]
    return [Path(os.path.expanduser(str(d))) for d in defaults]


def claude_roots() -> list[Path]:
    """Claude Code home directories, resolved, whether or not they exist.

    The same source of truth as ``Homes.default().claude_code`` (the env override
    when set, else ``~/.claude``). The local server uses it to keep a session's
    indexed ``sourcePath`` inside an agent transcript root.
    """
    roots: list[Path] = []
    for path in _homes_from_env("AGENTPLAY_CLAUDE_HOMES", ["~/.claude"]):
        try:
            roots.append(path.expanduser().resolve())
        except OSError:
            roots.append(path.expanduser().absolute())
    return roots


def _vscode_user_dirs() -> list[Path]:
    home = Path.home()
    if sys.platform == "darwin":
        base = home / "Library" / "Application Support"
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    return [base / app / "User" for app in ("Code", "Code - Insiders", "VSCodium")]


def _opencode_data_dirs() -> list[Path]:
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return [base / "opencode"]


def _zed_data_dirs() -> list[Path]:
    """Zed's per-OS data dir (holds `conversations/` and `threads/`)."""
    home = Path.home()
    if sys.platform == "darwin":
        return [home / "Library" / "Application Support" / "Zed"]
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
        return [base / "Zed"]
    base = Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share")
    return [base / "zed"]


def _antigravity_homes() -> list[Path]:
    """All Antigravity roots under `~/.gemini/` that exist (editor / CLI / IDE)."""
    gemini = Path.home() / ".gemini"
    return [gemini / name for name in ("antigravity", "antigravity-cli", "antigravity-ide")]


def _trae_data_dirs() -> list[Path]:
    """Trae's per-OS data dirs (China edition `Trae CN` included)."""
    home = Path.home()
    if sys.platform == "darwin":
        base = home / "Library" / "Application Support"
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    return [base / app for app in ("Trae", "Trae CN")]


def _qoder_homes() -> list[Path]:
    """Qoder homes: the CLI's `~/.qoder` plus the IDE's SharedClientCache."""
    home = Path.home()
    homes = [Path(os.environ.get("QODER_CONFIG_DIR") or home / ".qoder")]
    if sys.platform == "darwin":
        app_base = home / "Library" / "Application Support"
    elif sys.platform == "win32":
        app_base = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    else:
        app_base = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    homes.append(app_base / "Qoder" / "SharedClientCache" / "cli")
    return homes


@dataclass(frozen=True)
class Homes:
    """Resolved agent home directories (the raw agent stores, before decoding)."""

    claude_code: list[Path]
    codex: list[Path]
    cursor: list[Path]
    copilot: list[Path]
    copilot_vscode: list[Path]
    opencode: list[Path]
    kiro: list[Path]
    antigravity: list[Path]
    zed: list[Path]
    workbuddy: list[Path]
    zcode: list[Path]
    trae: list[Path]
    qoder: list[Path]

    @classmethod
    def default(cls) -> Homes:
        copilot_default = os.environ.get("COPILOT_HOME", "").strip() or "~/.copilot"
        return cls(
            claude_code=_homes_from_env("AGENTPLAY_CLAUDE_HOMES", ["~/.claude"]),
            codex=_homes_from_env("AGENTPLAY_CODEX_HOMES", ["~/.codex"]),
            cursor=_homes_from_env("AGENTPLAY_CURSOR_HOMES", ["~/.cursor"]),
            copilot=_homes_from_env("AGENTPLAY_COPILOT_HOMES", [copilot_default]),
            copilot_vscode=_homes_from_env("AGENTPLAY_COPILOT_VSCODE_HOMES", _vscode_user_dirs()),
            opencode=_homes_from_env("AGENTPLAY_OPENCODE_HOMES", _opencode_data_dirs()),
            kiro=_homes_from_env("AGENTPLAY_KIRO_HOMES", ["~/.kiro"]),
            antigravity=_homes_from_env("AGENTPLAY_ANTIGRAVITY_HOMES", _antigravity_homes()),
            zed=_homes_from_env("AGENTPLAY_ZED_HOMES", _zed_data_dirs()),
            workbuddy=_homes_from_env("AGENTPLAY_WORKBUDDY_HOMES", ["~/.workbuddy", "~/.workbuddy-ai"]),
            zcode=_homes_from_env("AGENTPLAY_ZCODE_HOMES", ["~/.zcode"]),
            trae=_homes_from_env("AGENTPLAY_TRAE_HOMES", _trae_data_dirs()),
            qoder=_homes_from_env("AGENTPLAY_QODER_HOMES", _qoder_homes()),
        )

    def present(self) -> dict[str, list[Path]]:
        """Only the homes that exist on this machine, by agent name."""
        out: dict[str, list[Path]] = {}
        for attr, agent in _AGENT_HOME_FIELDS:
            found = [p for p in getattr(self, attr) if p.is_dir()]
            if found:
                out[agent] = found
        return out


def materialize_all(homes: Homes, agents: set[str]) -> dict[str, int]:
    """Decode database-backed agents into the local NDJSON cache.

    Args:
        homes: resolved agent homes.
        agents: agent names to include.

    Returns:
        Sessions decoded per agent. Failures are logged and counted as zero:
        one unreadable store never stops the run.
    """
    counts: dict[str, int] = {}
    jobs: list[tuple[str, Any]] = []
    for spec in _MATERIALIZE_SPECS:
        if spec.agent not in agents:
            continue
        for h in getattr(homes, spec.homes_attr):
            if h.is_dir():
                jobs.append((
                    spec.agent,
                    lambda spec=spec, h=h: getattr(materialize, spec.finder)(
                        materialize.HomeSpec(kind=spec.kind, path=h)
                    ),
                ))
        if spec.cursor_composer:
            for db in _cursor_composer_dbs(homes):
                jobs.append((
                    "cursor",
                    lambda db=db: materialize.find_cursor_composer_candidates(state_db=db),
                ))
    for agent, job in jobs:
        n = 0
        try:
            for _ in job():
                n += 1
        except Exception as exc:  # decoding is best-effort per store
            logger.warning("could not decode %s sessions: %s", agent, exc)
        counts[agent] = counts.get(agent, 0) + n
    return counts


def _cursor_composer_dbs(homes: Homes) -> list[Path]:
    """Composer ``state.vscdb`` paths honoring explicit ``AGENTPLAY_CURSOR_HOMES``.

    With ``AGENTPLAY_CURSOR_HOMES`` set, only databases inside those homes (or the
    paths themselves when pointing at a ``.vscdb``) are used; the machine's global
    default database is never resolved or appended. Without the override, only
    the default global database is used.
    """
    if os.environ.get("AGENTPLAY_CURSOR_HOMES", "").strip():
        found: list[Path] = []
        for h in homes.cursor:
            candidates = (
                [h]
                if h.name.lower().endswith(".vscdb")
                else [h / "state.vscdb", h / "User" / "globalStorage" / "state.vscdb"]
            )
            for db in candidates:
                if db not in found and db.is_file():
                    found.append(db)
        return found
    default_db = materialize.default_state_db_path()
    return [default_db] if default_db.is_file() else []


def _cache_dirs(agent: str) -> list[Path]:
    root = materialize.cache_root()
    for spec in _MATERIALIZE_SPECS:
        if spec.agent == agent:
            return [
                p
                for sub in spec.cache_subdirs
                for p in (root / sub).glob("*")
                if p.is_dir()
            ]
    return []


def local_source(homes: Homes, agents: set[str]) -> Any:
    """The shared multi-agent parser over every present home plus the decoded cache."""
    from ._core.ingestion.coding_agent._sources.local.source import LocalSource

    def pick(agent: str, raw: list[Path]) -> list[Path]:
        if agent not in agents:
            return []
        return [p for p in raw if p.is_dir()]

    kwargs: dict[str, list[Path]] = {}
    for kwarg, label, raw_attr, use_cache in _LS_HOME_SOURCES:
        raw = (getattr(homes, raw_attr) if raw_attr is not None else []) + (_cache_dirs(label) if use_cache else [])
        kwargs[kwarg] = pick(label, raw)
    return LocalSource(**kwargs)


@dataclass
class Candidate:
    """One session found on disk."""

    session_id: str
    agent: str
    path: str
    mtime: float


def _agent_name(raw: Any) -> str:
    name = str(getattr(raw, "value", raw) or "")
    return {"claude_code": "claude-code", "copilot_vscode": "copilot-vscode"}.get(name, name)


def candidates(source: Any, *, since: datetime | None = None) -> list[Candidate]:
    """Every session the parser can see, newest first.

    Args:
        source: a ``LocalSource`` from :func:`local_source`.
        since: only sessions whose transcript changed at or after this time.
    """
    out: list[Candidate] = []
    floor = since.timestamp() if since else None
    for ref in source.iter_session_refs():
        with captured():
            mtime = ref.mtime.timestamp() if isinstance(ref.mtime, datetime) else float(ref.mtime or 0)
            if floor is not None and mtime < floor:
                continue
            out.append(Candidate(ref.session_id, _agent_name(ref.agent), str(ref.path), mtime))
    out.sort(key=lambda c: c.mtime, reverse=True)
    return out


def source_bytes(c: Candidate) -> int:
    """On-disk size of a session's transcript plus Claude Code subagent files."""
    total = 0
    with captured():
        p = Path(c.path)
        if p.is_file():
            total += p.stat().st_size
            sub = p.with_suffix("") / "subagents"
            if sub.is_dir():
                total += sum(f.stat().st_size for f in sub.glob("agent-*.jsonl"))
    return total


class SkipSession(Exception):
    """A session that cannot or should not be mapped (too large, empty)."""


def build_map(c: Candidate, source: Any, *, path_mode: str = "relative",
              hmac_key: bytes | None = None, version: str = "",
              repo_resolver: Any | None = None) -> dict[str, Any]:
    """Build the ``agentplay/v1`` document for one candidate.

    Claude Code is read straight from its JSONL (the only way to see subagent
    tool calls and per-request tokens). Every other agent goes through the
    shared parser's spans. ``repo_resolver`` is an optional shared
    ``RepoResolver`` so ``build_all`` resolves each repo once across sessions.

    Raises:
        SkipSession: the transcript is too large, has no parser, or has no spans.
    """
    if source_bytes(c) > MAX_SOURCE_BYTES:
        logger.warning(
            "skipping oversized session %s: over %d MiB build size limit",
            c.session_id,
            MAX_SOURCE_BYTES // (1024 * 1024),
        )
        raise SkipSession("too_large")
    if c.agent == "claude-code" and c.path.endswith(".jsonl"):
        pass_info: dict[str, Any] = {}
        doc = builder.build_claude_code_map(
            Path(c.path),
            path_mode=path_mode,
            hmac_key=hmac_key,
            cli_version=version,
            resolver=repo_resolver,
            _pass_info=pass_info,
        )
        if pass_info.get("complete"):
            _cache_claude_titles(
                c.path, _claude_records_titles(pass_info.get("head_records") or [])
            )
        return doc
    try:
        spans = source.get_spans_by_session(c.session_id)
    except NoParserError as exc:
        raise SkipSession("no_parser") from exc
    if not spans:
        raise SkipSession("no_spans")
    return builder.build_map_from_spans(
        spans,
        session_id=c.session_id,
        agent_tool=c.agent or "unknown",
        path_mode=path_mode,
        hmac_key=hmac_key,
        cli_version=version,
        resolver=repo_resolver,
        started_at_hint=c.mtime or None,
    )


# --------------------------------------------------------------------- titles
_TITLE_MAX = 90
# Task labels sit in a narrow sidebar column, so they get less room than a title.
_TASK_TITLE_MAX = 60

# Blocks the harness wraps around a turn. They often *prefix* a real prompt, so
# dropping the whole turn on sight of a leading "<" throws the prompt away with
# them: a worktree `<system-reminder>` would hide "set up the staging deploy
# script" entirely.
_HARNESS_TAGS = (
    "system-reminder", "task-notification", "ci-monitor-event",
    "local-command-caveat", "local-command-stdout", "local-command-stderr",
    "command-name", "command-message", "command-args",
    "user-prompt-submit-hook",
)
_HARNESS_BLOCK_RE = re.compile(
    r"<(" + "|".join(_HARNESS_TAGS) + r")\b[^>]*>.*?</\1>|<(" + "|".join(_HARNESS_TAGS) + r")\b[^>]*/?>",
    re.S | re.I,
)
# A whole turn the harness wrote on the user's behalf: no prompt in it at all.
_HARNESS_MARKER_RE = re.compile(r"^\[Request interrupted by user[^\]]*\]$", re.I)
# Attachment placeholders sit in front of real prose ("[Image #1] yesterday is ...").
_ATTACHMENT_RE = re.compile(r"^(?:\[(?:Image|Pasted text|Attachment)[^\]]*\]\s*)+", re.I)
# A harness may deliver the prompt inside a `<system-reminder>` envelope
# (identity, project layout, memory) whose closing tag can sit past the
# truncation point of a turn's `input.value`. The `<user_query>` block inside it
# is the prompt itself, so it is unwrapped before the "starts with <" rejection.
_USER_QUERY_RE = re.compile(r"<user_query>\s*(.*?)\s*</user_query>", re.S | re.I)


def _clean_title(text: str, limit: int = _TITLE_MAX) -> str | None:
    text = str(text)
    query = _USER_QUERY_RE.search(text)
    if query:
        text = query.group(1)
    text = _HARNESS_BLOCK_RE.sub(" ", text)
    text = " ".join(text.split())
    text = _ATTACHMENT_RE.sub("", text).strip()
    if not text or _HARNESS_MARKER_RE.match(text) or text.startswith("<") or text.startswith("Caveat:"):
        return None
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _workbuddy_turn_titles(path: str, limit: int = _TASK_TITLE_MAX) -> list[str | None] | None:
    """One label per user record, in order, read from the raw transcript.

    Positional like `local_task_titles`: `parse_workbuddy` opens exactly one turn
    per user record, so the two lists line up. `None` keeps a harness-only turn
    in place instead of shifting every later label by one.
    """
    from ._core.ingestion.coding_agent._sources.local.parsers.workbuddy import content_text

    titles: list[str | None] = []
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for i, line in enumerate(fh):
                if i > 4000:
                    break
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(rec, dict):
                    continue
                if rec.get("type") == "message" and rec.get("role") == "user":
                    titles.append(_clean_title(content_text(rec.get("content")), limit))
    except OSError:
        return None
    return titles or None


def _claude_head_titles(path: str) -> tuple[str | None, list[str | None] | None]:
    """Title and task labels for a Claude Code JSONL, in one pass over its head.

    Reads at most 4001 lines once: the title rules and the positional task
    labels share the parse instead of opening and decoding the file twice.
    """
    records: list[dict[str, Any]] = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in islice(fh, 4001):
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict):
                records.append(rec)
    return _claude_records_titles(records)


_CLAUDE_TITLE_CACHE_MAX = 64
# In-memory only, per-file-signature LRU of titles computed during build_map's
# single full pass so cold build_all never reopens the JSONL for titles.
_claude_title_cache: OrderedDict[
    str, tuple[tuple[int, int], tuple[str | None, list[str | None] | None]]
] = OrderedDict()


def _claude_records_titles(
    records: list[dict[str, Any]],
) -> tuple[str | None, list[str | None] | None]:
    title: str | None = None
    first_prompt: str | None = None
    turns: list[tuple[float, str]] = []
    for rec in records:
        kind = rec.get("type")
        if title is None and kind in ("ai-title", "summary"):
            t = _clean_title(rec.get("title") or rec.get("summary") or "")
            if t:
                title = t
        text = builder.user_turn_text(rec)
        if first_prompt is None and text is not None:
            first_prompt = _clean_title(text)
        if text is not None:
            turns.append((builder._parse_ts(rec.get("timestamp")) or 0.0, text))
    turns.sort(key=lambda t: t[0])
    task_titles = [_clean_title(text, _TASK_TITLE_MAX) for _, text in turns] or None
    return (title if title is not None else first_prompt), task_titles


def _claude_title_cache_key(path: str) -> tuple[str, tuple[int, int]] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return os.path.normcase(os.path.abspath(path)), (st.st_mtime_ns, st.st_size)


def _cache_claude_titles(
    path: str, value: tuple[str | None, list[str | None] | None]
) -> None:
    key = _claude_title_cache_key(path)
    if key is None:
        return
    path_key, sig = key
    _claude_title_cache[path_key] = (sig, value)
    _claude_title_cache.move_to_end(path_key)
    while len(_claude_title_cache) > _CLAUDE_TITLE_CACHE_MAX:
        _claude_title_cache.popitem(last=False)


def _cached_claude_titles(
    path: str,
) -> tuple[str | None, list[str | None] | None] | None:
    key = _claude_title_cache_key(path)
    if key is None:
        return None
    path_key, sig = key
    entry = _claude_title_cache.get(path_key)
    if entry is None or entry[0] != sig:
        return None
    _claude_title_cache.move_to_end(path_key)
    return entry[1]


def local_titles(c: Candidate, source: Any | None = None) -> tuple[str | None, list[str | None] | None]:
    """``(title, task_titles)`` for one session, reading its transcript once.

    Shows one code path for both values so a new session pays for a single
    head scan (Claude Code / WorkBuddy) or a single cached span lookup, instead
    of separate `local_title` and `local_task_titles` passes. Titles live only
    in the local index and never enter a map document.
    """
    with captured():
        if c.agent == "claude-code" and c.path.endswith(".jsonl"):
            cached = _cached_claude_titles(c.path)
            return cached if cached is not None else _claude_head_titles(c.path)
        if c.agent == "workbuddy" and c.path.endswith(".jsonl"):
            # Read the raw message: the turn's `input.value` is truncated before
            # the `<user_query>` block that carries the prompt.
            tasks = _workbuddy_turn_titles(c.path)
            title = next((t for t in tasks if t), None) if tasks else None
            if title:
                return title, tasks
            return _title_from_spans(c, source), tasks
        if source is None:
            return None, None
        # Single pass over one span lookup: the title is the first Turn prompt that
        # cleans down to text, while tasks keep one slot per Turn with a non-empty
        # raw `input.value` (matching `build_map_from_spans`'s `if prompt` user rule).
        title = None
        labels: list[str | None] = []
        try:
            spans = source.get_spans_by_session(c.session_id)
        except NoParserError:
            return None, None
        for s in spans:
            if not str(getattr(s, "name", "")).startswith("Turn "):
                continue
            raw_p = s.attributes.get("input.value")
            if title is None:
                t = _clean_title(raw_p or "")
                if t:
                    title = t
            if raw_p:
                labels.append(_clean_title(str(raw_p), _TASK_TITLE_MAX))
        return title, (labels or None)


def _title_from_spans(c: Candidate, source: Any | None) -> str | None:
    """First clean Turn prompt from the source's spans (None without a source)."""
    if source is None:
        return None
    try:
        spans = source.get_spans_by_session(c.session_id)
    except NoParserError:
        return None
    for s in spans:
        if str(getattr(s, "name", "")).startswith("Turn "):
            t = _clean_title(s.attributes.get("input.value") or "")
            if t:
                return t
    return None


def local_title(c: Candidate, source: Any | None = None) -> str | None:
    """Convenience wrapper (not used by agentplay's internal pipeline).

    A human title for the local session list: Claude Code's own ``ai-title`` /
    ``summary`` record when present, else the first real user prompt.

    Titles live only in the local index on this machine. They are never written
    into a map document, which stays free of prompt text by contract.
    """
    return local_titles(c, source)[0]


def local_task_titles(c: Candidate, source: Any | None = None) -> list[str | None] | None:
    """Convenience wrapper (not used by agentplay's internal pipeline).

    One short label per user turn, for the task list, in turn order.

    The list is positional: a task is labelled by its ``firstTurn``, which counts
    the ``user`` events the builder emitted. So this walks records with the
    builder's own predicate (:func:`builder.user_turn_text`) and appends one
    entry per *emitted* turn — never for an interruption or a harness-only
    record, each of which would otherwise shift every later label by one. An
    entry may still be ``None`` when the prompt cleans down to nothing; that
    leaves the task unlabelled without moving its neighbours.
    """
    return local_titles(c, source)[1]
