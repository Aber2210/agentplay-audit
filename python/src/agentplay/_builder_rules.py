"""Shared pure rule helpers for the session-map builders.

This module holds tool/input classification (``classify``), shell command verb/path
helpers, VCS/PR intents, ``file_ops``, model/error label rules and ``RepoResolver``
used by ``builder.py`` and ``_builder_claude.py`` (the JSONL transcript readers).
It does not read transcript files itself. The redaction contract it implements
(``path_mode``, path buckets, safe labels) is specified in ``docs/format.md``.
"""
from __future__ import annotations

import configparser
import json
import logging
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ._builder_shell import (
    _CD_RE,
    _is_remote_path,
    _is_verify,
    _isabs,
    _shell_paths,
    _shell_verb,
)
from ._util import cli_positional_args

logger = logging.getLogger(__name__)

SCHEMA = "agentplay/v1"
LEGACY_SCHEMA = "entelligence.session-map/v1"  # accepted by readers; same document shape
MAX_EVENTS = 20_000  # hard cap per map; beyond it the map is truncated and flagged
ROLE_READ_MAX_BYTES = 64 * 1024 * 1024
PATH_MODES = ("relative", "dirs_only", "hashed")

EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch"}
SEARCH_TOOLS = {"Grep", "Glob", "LS", "view_image"}
SHELL_TOOLS = {"Bash", "exec_command", "shell", "local_shell", "run_terminal_cmd"}
SUBAGENT_TOOLS = {"Agent", "Task", "spawn_agent"}
WEB_TOOLS = {"WebFetch", "WebSearch", "web_search"}

_SEARCH_VERBS = {"grep", "rg", "find", "ls", "tree", "fd", "ag"}
_READ_VERBS = {"cat", "sed", "head", "tail", "less", "wc", "jq", "nl", "bat"}


# ---------------------------------------------------------------- helpers
def _parse_ts(value: Any) -> float | None:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        # Transcript timestamps without an offset follow UTC, never machine-local TZ.
        dt = dt.replace(tzinfo=UTC)
    return dt.timestamp()


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def estimate_cost_usd(
    model: str | None,
    fresh: int,
    cache_write: int,
    cache_read: int,
    output: int,
    *,
    single_request: bool = True,
) -> float | None:
    """Advisory per-request cost from the bundled rate card; ``None`` when unpriced.

    Standard multipliers when a card has no cache keys:
    read 0.1x input, write 1.25x input.

    Args:
        single_request: False when the token counts sum several requests (a
            turn aggregate). The long-context tier is a per-request property,
            so an aggregate is priced at base rates.
    """
    if not model:
        return None
    try:
        from agentplay._core.pricing import MODEL_RATES, normalize_model_key
    except Exception:  # pragma: no cover - module always present in a build
        logger.debug("pricing rates unavailable", exc_info=True)
        return None
    rates = MODEL_RATES.get(normalize_model_key(model))
    if not rates:
        return None
    inp, out = float(rates["input"]), float(rates["output"])
    cr = float(rates.get("cache_read", inp * 0.1))
    cw = float(rates.get("cache_write", inp * 1.25))
    # Per-request rule: a request
    # whose cache-inclusive input crosses the card's threshold is billed at the
    # long-context tier for the WHOLE request (gpt-6-astra, gpt-6-luna).
    threshold = rates.get("long_context_threshold")
    if single_request and threshold is not None and fresh + cache_write + cache_read > threshold:
        in_mult = float(rates["long_context_input_multiplier"])
        inp, cr, cw = inp * in_mult, cr * in_mult, cw * in_mult
        out *= float(rates["long_context_output_multiplier"])
    return round((fresh * inp + cache_write * cw + cache_read * cr + output * out) / 1e6, 6)


def _cost_from_events(model: str | None, events: list[dict[str, Any]]) -> float | None:
    """Sum of per-request advisory costs from a turn's ``llm.cost_events``.

    ``None`` when any request is unpriced or malformed, so the caller falls
    back to the aggregate estimate instead of reporting a partial sum.
    """
    total = 0.0
    for e in events:
        if not isinstance(e, dict):
            return None
        cost = estimate_cost_usd(
            e.get("model") or model,
            int(e.get("input_tokens") or 0),
            int(e.get("cache_write_5m_tokens") or 0) + int(e.get("cache_write_1h_tokens") or 0),
            int(e.get("cache_read_tokens") or 0),
            int(e.get("output_tokens") or 0),
        )
        if cost is None:
            return None
        total += cost
    return round(total, 6)


class RepoResolver:
    """Maps absolute paths to ``(repo_root, repo_name, remote_slug)`` without spawning git.

    Reads ``.git`` (directory or worktree pointer file) and the ``origin`` url
    from the git config directly; results are cached per directory.
    """

    def __init__(self) -> None:
        self._cache: dict[str, tuple[str, str, str] | None] = {}

    def resolve(self, path: str) -> tuple[str, str, str] | None:
        if _is_remote_path(path):
            # `Path.is_dir()` on `\\host\share` opens an SMB connection.
            return None
        p = Path(path)
        d = p if p.is_dir() else p.parent
        seen: list[str] = []
        result: tuple[str, str, str] | None = None
        while True:
            key = str(d)
            if key in self._cache:
                result = self._cache[key]
                break
            seen.append(key)
            git = d / ".git"
            if git.exists():
                result = (key, *self._remote(d, git))
                break
            if d.parent == d:
                break
            d = d.parent
        for k in seen:
            self._cache[k] = result
        return result

    @staticmethod
    def _remote(root: Path, git: Path) -> tuple[str, str]:
        config_path = None
        try:
            if git.is_dir():
                config_path = git / "config"
            else:  # worktree / submodule: "gitdir: <path>"
                text = git.read_text(encoding="utf-8", errors="replace").strip()
                if text.startswith("gitdir:"):
                    gitdir = Path(text.split(":", 1)[1].strip())
                    if _is_remote_path(str(gitdir)):
                        # `gitdir: \\host\share` would make `common.exists()` a network call.
                        return root.name, ""
                    if not gitdir.is_absolute():
                        gitdir = (root / gitdir).resolve()
                    common = gitdir / "commondir"
                    raw = (
                        common.read_text(encoding="utf-8", errors="replace").strip()
                        if common.exists()
                        else ""
                    )
                    if raw and _is_remote_path(raw):
                        # A `commondir` naming a share would turn the `config`
                        # read below into a network call: `.git` is writable by
                        # whoever owns the checkout.
                        base = gitdir
                    else:
                        base = (gitdir / raw).resolve() if raw else gitdir
                    config_path = base / "config"
            url = ""
            if config_path and config_path.exists():
                cp = configparser.ConfigParser(strict=False, interpolation=None)
                cp.read(config_path, encoding="utf-8")
                url = cp.get('remote "origin"', "url", fallback="") or ""
        except Exception:
            logger.debug("git remote config read failed", exc_info=True)
            url = ""
        url = url.strip()
        if _is_local_remote(url):
            # A clone of a local path: the url is the owner's filesystem layout (and
            # username), not a repository identity. Recorded with no remote.
            return root.name, ""
        if url:
            slug = _remote_repo_slug(url)
            name = slug.rstrip("/").rsplit("/", 1)[-1] or root.name
            # A `.git/config` is attacker-writable, and both values are shared in
            # a map; keep only repo-shaped text.
            return _safe_label(name, 120) or root.name, _safe_label(slug, 120)
        return _safe_label(root.name, 120) or root.name, _safe_label(root.name, 120)


_SCHEME_REMOTE_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://(?:[^@/]*@)?[^/]+/(.*)$", re.S)
_SCP_REMOTE_RE = re.compile(r"^(?:[^@/:]+@)?[^/:]+:(.+)$", re.S)


def _remote_repo_slug(url: str) -> str:
    """Repo path of a remote URL without scheme, host, ssh/scp user or password.

    Handles ``https://user:token@host/org/repo.git`` and ``ssh://git@host/org/repo``
    (userinfo dropped with host), scp ``git@host:org/repo.git`` (scp user dropped),
    and bare ``host/org/repo``. Never returns credentials or scp usernames.
    """
    s = url.strip()
    m = _SCHEME_REMOTE_RE.match(s)
    if m:
        path = m.group(1)
    else:
        m2 = _SCP_REMOTE_RE.match(s)
        path = m2.group(1) if m2 else re.sub(r"^[^/]*\.[^/]*/", "", s)
    path = re.sub(r"\.git$", "", path.strip())
    return path.strip("/")


def _is_local_remote(url: str) -> bool:
    """True for a remote url that is a filesystem path, not a hosted repository."""
    return url.startswith(("/", "~", ".", "\\", "file:")) or bool(re.match(r"[A-Za-z]:[\\/]", url))



# DOS device names: `os.path.relpath` treats a trailing one as a mount point
# (`\\.\nul`) and raises ValueError, which used to abort the whole session.
_WIN_DEVICE_NAMES = frozenset(
    {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
)


def _ends_in_device_name(path: str) -> bool:
    """True when the last path component is a reserved DOS device name.

    Windows-only: ``aux.py`` or ``nul.txt`` is an ordinary file on POSIX, and
    rejecting them there would silently drop real repo files from the map.
    """
    if os.name != "nt":
        return False
    leaf = path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    return leaf.split(".", 1)[0].lower() in _WIN_DEVICE_NAMES


_IDENT_RE = re.compile(r"[A-Za-z0-9_.:/@+\-]+")


def _safe_label(value: object, limit: int) -> str:
    """A transcript-supplied identifier, or "" when it is not shaped like one.

    `tool`, `model` and friends end up in a map the user is expected to be able
    to share. A poisoned transcript can put arbitrary prose (including its own
    prompt text) in those fields, so anything that does not look like an
    identifier is dropped rather than copied through.
    """
    text = str(value or "").strip()
    if not text or len(text) > limit or not _IDENT_RE.fullmatch(text):
        return ""
    return text


_COMPACTION_TRIGGERS = frozenset({"auto", "manual"})
# Fixed enum values of Anthropic stop reasons (plus OpenAI-style stop/length tokens);
# never pass arbitrary stop_reason text through.
_STOP_REASONS = frozenset(
    {
        "end_turn",
        "max_tokens",
        "stop_sequence",
        "tool_use",
        "pause_turn",
        "refusal",
        "stop",
        "length",
        "content_filter",
    }
)
_UUID_LABEL_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_VCS_ACTION_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,39}")

GH_VALUE_OPTS = frozenset({"-R", "--repo", "--hostname"})
GIT_VALUE_OPTS = frozenset(
    {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"}
)


def clean_compaction_trigger(value: object) -> str | None:
    text = value.strip() if isinstance(value, str) else ""
    return text if text in _COMPACTION_TRIGGERS else None


def clean_stop_reason(value: object) -> str | None:
    text = value.strip() if isinstance(value, str) else ""
    return text if text in _STOP_REASONS else None


def clean_uuid_label(value: object) -> str | None:
    text = value.strip() if isinstance(value, str) else ""
    return text if _UUID_LABEL_RE.fullmatch(text) else None


def clean_vcs_action(value: object) -> str | None:
    text = value if isinstance(value, str) else ""
    if text and _VCS_ACTION_RE.fullmatch(text) and _safe_label(text, 40) == text:
        return text
    return None


def _outside_bucket(path: str) -> str:
    home = str(Path.home())
    if (
        path.startswith("/tmp")
        or path.startswith("/private/tmp")
        or path.startswith("/var/folders")
    ):
        return "/tmp (scratch)"
    if "/.claude/" in path or path.endswith("/.claude"):
        m = re.search(r"/\.claude/(skills/[^/]+|projects|plans|agents|commands|memory)", path)
        return "~/.claude/" + (
            m.group(1).split("/")[0] + ("/" + m.group(1).split("/")[1] if "/" in m.group(1) else "")
            if m
            else "…"
        )
    for folder in ("Documents", "Downloads", "Desktop"):
        if path.startswith(f"{home}/{folder}"):
            return f"~/{folder}"
    if path.startswith(home):
        return "~ (home)"
    return "outside-repo"



def classify(
    tool: str, inp: dict[str, Any], cwd: str | None
) -> tuple[str, list[str], str | None, str | None]:
    """``(kind, abs_paths, touch, verb)`` for one tool call."""
    if not isinstance(inp, dict):
        inp = {}
    if not isinstance(cwd, str):
        cwd = None

    def _abs(p: Any) -> str:
        if not isinstance(p, str) or not p:
            return ""
        return p if _isabs(p) or not cwd else os.path.join(cwd, p)

    if tool == "Read":
        p = inp.get("file_path") or inp.get("path") or ""
        p = p if isinstance(p, str) else ""
        return "read", [_abs(p)] if p else [], "read", None
    if tool in EDIT_TOOLS:
        patch = inp.get("input") or inp.get("patch") or ""
        # Some producers alias apply_patch to `Edit` and prefix `file_path` in a JSON
        # wrapper: a patch body with file headers still names every touched file.
        has_patch_headers = isinstance(patch, str) and bool(
            re.search(r"^\*\*\* (?:Update|Add|Delete) File: .+$", patch, re.M)
        )
        if isinstance(patch, str) and patch and (tool == "apply_patch" or has_patch_headers):
            paths = list(
                dict.fromkeys(
                    x.strip() for x in re.findall(r"^\*\*\* (?:Update|Add|Delete) File: (.+)$", patch, re.M) if x.strip()
                )
            )
            if paths:
                return "edit", [_abs(x) for x in paths][:8], "edit", None
        p = inp.get("file_path") or inp.get("notebook_path") or ""
        p = p if isinstance(p, str) else ""
        return "edit", [_abs(p)] if p else [], "edit", None
    if tool in SEARCH_TOOLS:
        p = inp.get("path") or ""
        p = p if isinstance(p, str) else ""
        return "search", [_abs(p)] if p else [], "hit", None
    if tool in SHELL_TOOLS:
        cmd = inp.get("command") or inp.get("cmd") or ""
        if isinstance(cmd, list):
            cmd = " ".join(str(c) for c in cmd)
        cmd = str(cmd)
        verb = _shell_verb(cmd)
        workdir = inp.get("workdir")
        base = workdir if isinstance(workdir, str) and workdir else cwd
        paths = _shell_paths(cmd, base)
        if _is_verify(cmd):
            return "verify", paths, "hit", verb
        head = verb.split()[0]
        if head in _READ_VERBS:
            return "read", paths, "read", verb
        if head in _SEARCH_VERBS or verb == "git grep":
            return "search", paths, "hit", verb
        return "exec", paths, "hit", verb
    if tool.startswith("mcp__") or (tool.startswith("mcp-") and tool.count("-") >= 2):
        return "mcp", [], None, None
    if tool == "Skill":
        return "skill", [], None, None
    if tool in SUBAGENT_TOOLS:
        return "subagent", [], None, None
    if tool in WEB_TOOLS:
        return "web", [], None, None
    return "tool", [], None, None


# ---------------------------------------------------------------- error signals
# Closed vocabularies: only these class names (and an exit code) ever leave the
# machine; the error text itself is read locally to classify and then dropped.
_TOOL_ERROR_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "permission_denied",
        (
            "doesn't want to proceed",
            "user rejected",
            "Permission denied",
            "permission to use",
            "not allowed",
        ),
    ),
    ("blocked", ("<tool_use_error>Blocked", "blocked by", "Blocked:")),
    ("validation", ("InputValidationError", "invalid input", "Invalid tool parameters")),
    ("timeout", ("timed out", "Timeout", "timeout")),
    ("model_unavailable", ("temporarily unavailable", "model is unavailable")),
    ("rate_limit", ("rate limit", "Rate limit", " 429")),
    ("api_error", ("API Error",)),
    ("stale_file", ("has been modified since", "File has not been read yet")),
    ("not_found", ("not found", "No such file", "does not exist", "ENOENT")),
    ("interrupted", ("interrupted", "Interrupted")),
)
_EXIT_RE = re.compile(r"^\s*Exit code (\d+)")
_API_ERROR_FIELD = {
    "rate_limit": "rate_limit",
    "server_error": "server_error",
    "overloaded_error": "overloaded",
    "authentication_failed": "auth",
    "oauth_org_not_allowed": "auth",
    "permission_error": "auth",
    "invalid_request": "bad_request",
    "invalid_request_error": "bad_request",
}
TOOL_DELAY_MS = 30_000
LLM_DELAY_MS = 60_000
STALL_MS = 120_000
RETRY_WINDOW = 8


def _flat_text(content: Any, limit: int = 600) -> str:
    """Local-only text used to classify an error; never stored in the map."""
    if isinstance(content, str):
        return content[:limit]
    if isinstance(content, list):
        parts = [x.get("text", "") for x in content if isinstance(x, dict)]
        return " ".join(p for p in parts if isinstance(p, str))[:limit]
    return str(content or "")[:limit]


def classify_tool_error(text: str) -> tuple[str, int | None]:
    m = _EXIT_RE.match(text)
    if m:
        return "exit_code", int(m.group(1))
    for cls, pats in _TOOL_ERROR_PATTERNS:
        if any(p in text for p in pats):
            return cls, None
    return "other", None


def classify_api_error(field: Any, text: str) -> str:
    if isinstance(field, str) and field in _API_ERROR_FIELD:
        return _API_ERROR_FIELD[field]
    low = text.lower()
    if "spend limit" in low:
        return "spend_limit"
    if "limit" in low and ("hit your" in low or "reached your" in low):
        return "usage_limit"
    if "overloaded" in low or " 529" in low:
        return "overloaded"
    if "api error: 400" in low:
        return "bad_request"
    if "rate limit" in low or " 429" in low:
        return "rate_limit"
    if "api error: 5" in low:
        return "server_error"
    return "api_error"


_NON_CALL_KINDS = frozenset(
    {
        "llm",
        "user",
        "compaction",
        "error",
        "delay",
        "model_switch",
        *("commit", "pr_merge", "pr_close", "pr_comment", "ticket", "artifact", "skill_write"),
    }
)

# ---------------------------------------------------------------- tool categories, VCS, file ops, PRs
_PKG = {
    "pip",
    "pip3",
    "npm",
    "pnpm",
    "yarn",
    "uv",
    "poetry",
    "brew",
    "apt",
    "apt-get",
    "gem",
    "bundle",
}
_BUILD = {"make", "tsc", "webpack", "vite", "gradle", "mvn", "bazel", "just"}
_CLOUD = {
    "aws",
    "gcloud",
    "az",
    "kubectl",
    "terraform",
    "docker",
    "helm",
    "sam",
    "eb",
    "flyctl",
    "vercel",
}
_HTTP = {"curl", "wget", "http", "httpie", "xh"}
_FS = {"rm", "mv", "cp", "mkdir", "touch", "chmod", "ln", "rmdir", "tee", "rsync", "unzip", "tar"}
_VCS_CLI = {"git": "git", "gh": "github", "hub": "github", "glab": "gitlab", "bb": "bitbucket"}
_PR_URL = re.compile(
    r"https?://(?:github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/(\d+)"
    r"|[A-Za-z0-9.-]*gitlab[A-Za-z0-9.-]*/((?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+)/-/merge_requests/(\d+)"
    r"|bitbucket\.org/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull-requests/(\d+))"
)


def _cmd_words(cmd: str) -> list[str]:
    line = cmd.strip()
    if line.startswith("cd ") and "&&" in line:
        line = line.split("&&", 1)[1].strip()
    return [w.strip("'\"") for w in line.split() if "=" not in w or w.startswith("-")]


def tool_category(ev: dict[str, Any]) -> str:
    """Closed vocabulary for the tool-call breakdown; never args."""
    kind = ev["kind"]
    if kind == "mcp":
        srv = str(ev.get("server") or "").lower()
        return "vcs" if any(h in srv for h in ("github", "gitlab", "bitbucket")) else "mcp"
    if kind in ("skill", "subagent", "web", "tool"):
        return kind
    verb = str(ev.get("verb") or "")
    if not verb:
        return "file"
    head = verb.split()[0]
    if head in _VCS_CLI:
        return "vcs"
    if kind == "verify":
        return "test"
    if head in _READ_VERBS or head in _SEARCH_VERBS:
        return "file"
    if head in _FS:
        return "fs"
    if head in _PKG and any(
        w in verb for w in ("install", "add", "ci", "sync", "update", "remove")
    ):
        return "package"
    if head in _BUILD or verb in ("cargo build", "go build", "npm run", "pnpm run", "yarn build"):
        return "build"
    if head in _CLOUD:
        return "cloud"
    if head in _HTTP:
        return "http"
    return "shell"


def vcs_action(tool: str, inp: dict[str, Any], server: str | None) -> dict[str, Any] | None:
    """``{provider, action[, number]}`` for git/gh/glab/bb commands and VCS MCP tools. Never args."""
    if server is not None:
        srv = server.lower()
        prov = next((p for p in ("github", "gitlab", "bitbucket") if p in srv), None)
        if prov:
            return {"provider": prov, "action": _safe_label(tool, 48) or "mcp"}
        return None
    cmd = inp.get("command") or inp.get("cmd") or ""
    if isinstance(cmd, list):
        cmd = " ".join(str(c) for c in cmd)
    words = _cmd_words(str(cmd))
    if not words:
        return None
    head = os.path.basename(words[0])
    prov = _VCS_CLI.get(head)
    if not prov:
        return None
    rest = cli_positional_args(
        words[1:], GIT_VALUE_OPTS if head == "git" else GH_VALUE_OPTS
    )
    if head == "git":
        sub = rest[0] if rest else ""
        return {
            "provider": "git",
            "action": sub if re.fullmatch(r"[a-z-]{2,20}", sub or "") else "git",
        }
    noun = rest[0] if rest else ""
    verb = rest[1] if len(rest) > 1 else ""
    def valid_word(s: str) -> bool:
        return bool(re.fullmatch(r"[a-z][a-z-]{0,19}", s or ""))
    if not valid_word(noun):
        return {"provider": prov, "action": head}
    action = f"{noun}_{verb}" if valid_word(verb) else noun
    if noun in ("pr", "mr") and verb == "create":
        # A command shape, not an outcome: tool_event may overwrite this with the
        # resolved "pr_create" action once (and only once) a real PR/MR URL is seen
        # in the result. Kept distinct from that sentinel so an unresolved command
        # never reads as a confirmed PR (see pr_create_intent's shape fallback).
        return {"provider": prov, "action": "pr_create_cmd"}
    out: dict[str, Any] = {"provider": prov, "action": action[:40] or head}
    # Only the token immediately after the noun/verb (`gh pr view 123`): scanning the
    # whole tail picks up stray digits from free-text titles/bodies.
    num = rest[2] if len(rest) > 2 and rest[2].isdigit() and len(rest[2]) <= 8 else None
    if noun in ("pr", "mr") and num:
        out["number"] = int(num)
    return out


def _pr_from_url(text: str) -> dict[str, Any] | None:
    m = _PR_URL.search(text or "")
    if not m:
        return None
    if m.group(1):
        return {
            "provider": "github",
            "repo": m.group(1),
            "number": int(m.group(2)),
            "url": m.group(0),
        }
    if m.group(3):
        return {
            "provider": "gitlab",
            "repo": m.group(3),
            "number": int(m.group(4)),
            "url": m.group(0),
        }
    return {
        "provider": "bitbucket",
        "repo": m.group(5),
        "number": int(m.group(6)),
        "url": m.group(0),
    }


def pr_create_intent(tool: str, inp: dict[str, Any]) -> dict[str, Any] | None:
    """PR/MR creation intent via the bundled detectors (gh/glab/GitHub API/MCP) + Bitbucket."""
    try:
        from agentplay._core.ingestion.coding_agent.produced import (
            creation_command_attributes,
        )

        value = inp if tool.startswith("mcp__") else (inp.get("command") or inp.get("cmd") or "")
        attrs = creation_command_attributes(
            json.dumps(value) if isinstance(value, dict) else value, tool
        )
    except Exception:  # detection is best-effort
        logger.debug("pr create intent detection failed", exc_info=True)
        attrs = {}
    if attrs.get("pr.create.provider"):
        return {
            "provider": attrs["pr.create.provider"],
            "repo": attrs.get("pr.create.repository")
            or attrs.get("pr.create.requested_repository"),
        }
    cmd = str(inp.get("command") or "")
    if tool in SHELL_TOOLS:
        # Tier 2: the bundled detector marks a long, free-text-bearing command (a
        # real PR title/body) as "unrecognized_creation_text" rather than confirming
        # a provider — a cheap shape check on the first tokens still tells us this IS
        # a create call, so it still gets resolved by URL below.
        words = _cmd_words(cmd)
        head = os.path.basename(words[0]) if words else ""
        rest = [w for w in words[1:] if not w.startswith("-")]
        if head in ("gh", "hub") and rest[:2] == ["pr", "create"]:
            return {"provider": "github", "repo": None}
        if head == "glab" and rest[:2] == ["mr", "create"]:
            return {"provider": "gitlab", "repo": None}
    low = (tool + " " + cmd).lower()
    if re.search(r"\b(?:bb|bitbucket)\b.*\bpr\b.*\bcreate\b", low) or (
        "bitbucket" in low and "pull" in low and "create" in low
    ):
        return {"provider": "bitbucket", "repo": None}
    return None


def file_ops(tool: str, inp: dict[str, Any], cwd: str | None) -> dict[str, str]:
    """abs path -> create | modify | delete | rename-from | rename-to for file-changing calls."""
    if not isinstance(inp, dict):
        inp = {}
    if not isinstance(cwd, str):
        cwd = None

    def _abs(p: Any) -> str:
        if not isinstance(p, str) or not p:
            return ""
        return os.path.normpath(p if _isabs(p) or not cwd else os.path.join(cwd, p))

    ops: dict[str, str] = {}
    patch = inp.get("input") or inp.get("patch") or ""
    if tool == "apply_patch" or (
        isinstance(patch, str) and re.search(r"^\*\*\* (?:Update|Add|Delete) File: .+$", patch, re.M)
    ):
        patch = str(patch)
        for kind, path in re.findall(r"^\*\*\* (Add|Delete|Update) File: (.+)$", patch, re.M):
            ops[_abs(path.strip())] = {"Add": "create", "Delete": "delete", "Update": "modify"}[
                kind
            ]
        for path in re.findall(r"^\*\*\* Move to: (.+)$", patch, re.M):
            ops[_abs(path.strip())] = "rename-to"
        return ops
    if tool in SHELL_TOOLS:
        cmd = inp.get("command") or inp.get("cmd") or ""
        if isinstance(cmd, list):
            cmd = " ".join(str(c) for c in cmd)
        workdir = inp.get("workdir")
        base = workdir if isinstance(workdir, str) and workdir else cwd
        m = _CD_RE.match(str(cmd))
        if m:
            base = os.path.expanduser(m.group(2).strip())
        for seg in re.split(r"&&|;|\|\||\n", str(cmd)):
            w = _cmd_words(seg)
            if not w:
                continue
            h = os.path.basename(w[0])
            args = [a for a in w[1:] if not a.startswith("-")]
            if h == "git" and args[:1] in (["rm"], ["mv"]):
                h, args = args[0], args[1:]
            ab = [
                os.path.normpath(a if _isabs(a) or not base else os.path.join(base, a))
                for a in args
            ]
            if h in ("rm", "rmdir", "unlink"):
                for a in ab:
                    ops[a] = "delete"
            elif h == "mv" and len(ab) >= 2:
                for a in ab[:-1]:
                    ops[a] = "rename-from"
                ops[ab[-1]] = "rename-to"
            elif h == "cp" and len(ab) >= 2:
                ops[ab[-1]] = "create"
            elif h == "touch":
                for a in ab:
                    ops.setdefault(a, "create")
            # Path-safe characters only: a permissive class also matches Python f-string
            # alignment specs (`{x:>7.0f}`) as a false "redirect target"; this excludes
            # {}, (), quotes, $ outright. `:` is excluded from the lookbehind too, since
            # a real shell redirect is never preceded by one, but an f-string spec always is.
            # Nor by another `>`: a merge-conflict marker (`>>>>>>> <sha>`) in a heredoc
            # is not a write.
            for red in re.findall(r"(?<![0-9&:>])>{1,2}\s*([\w./@+-]+)", seg):
                # Excludes bare numbers, incl. decimals/durations: `[ "$rc" > 1 ]`, and
                # `echo "$val > $threshold" | bc -l` (a common bash float-comparison
                # idiom) are numeric comparisons, not redirects — a real redirect
                # target is never a bare number in practice, so this is a safe, cheap
                # guard against exactly that ambiguity (regex alone can't tell `>`
                # apart from a comparison operator).
                if (
                    red in ("/dev/null", "&1", "&2")
                    or re.fullmatch(r"[\d.]+(s|ms|h|m|x|%)?", red)
                ):
                    continue
                ops.setdefault(
                    _abs(red if _isabs(red) or not base else os.path.join(base, red)),
                    "modify" if ">>" in seg else "create",
                )
    return ops
