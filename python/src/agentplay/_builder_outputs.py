"""Output-intent extraction and confirmation rules for session maps.

Split from ``_builder_rules`` by domain: this module owns the "what did the
call attempt to produce / what did the result positively confirm" vocabulary
(commits, PR merge/close/comment, tickets, artifacts) plus outcome labels and
signal totals. Input-side classification and PR intents stay in
``_builder_rules``.
"""

from __future__ import annotations

import json
import os
import re
from contextlib import suppress
from typing import Any

from ._builder_rules import (
    GH_VALUE_OPTS,
    GIT_VALUE_OPTS,
    SHELL_TOOLS,
    _cmd_words,
)
from ._builder_shell import _is_remote_path
from ._util import cli_positional_args

# ---------------------------------------------------------------- outputs
# Every output is confirmed-only: the call's *input* says what was attempted
# (an "intent"), and an output event is emitted only when the call's *result*
# carries positive evidence it happened (git's own "[branch sha]" line, gh's
# "Merged pull request", a ticket identifier, an artifact URL). Tool status alone
# is not enough — Codex reports status OK for calls that failed ("is not
# mergeable", "Error: Could not find team"). Result text is read locally and
# dropped; only closed-vocabulary fields, ids, counts and repo names are stored.
_COMMIT_OK = re.compile(r"\[([^\]\n]{1,120}?) ([0-9a-f]{7,40})\]")
_COMMIT_STAT = re.compile(
    r"(\d+) files? changed(?:, (\d+) insertions?\(\+\))?(?:, (\d+) deletions?\(-\))?"
)
_MERGE_OK = re.compile(
    r"(?:squashed and merged|rebased and merged|\bmerged) pull request"
    r"|merge request !?\d+ (?:was |has been )?merged"
    r'|"merged"\s*:\s*true|successfully merged',
    re.I,
)
_CLOSE_OK = re.compile(r"\bclosed pull request|merge request !?\d+ (?:was )?closed", re.I)
_REVIEW_OK = re.compile(
    r"(?:approved|reviewed|requested changes (?:to|for)) pull request"
    r"|#issuecomment-\d+|#pullrequestreview-\d+|#discussion_r\d+",
    re.I,
)
# gh/glab print their success line only to a TTY: a non-interactive `gh pr merge` that
# worked prints nothing (or just the local fast-forward). So a CLI PR action is
# confirmed by a clean exit with nothing in the output saying it was refused.
_PR_REFUSED = re.compile(
    r"not mergeable|already (?:merged|closed)|is (?:still )?a draft|cannot be merged"
    r"|merge conflict|no pull requests? found|could not resolve|graphql:|http 4\d\d"
    r"|(?m:^\W*(?:x\s|error\b|failed\b))",
    re.I,
)
# gh merges on GitHub first, then switches/deletes the local branch; that local step
# failing (exit 1) happens *after* the merge.
_PR_LOCAL_AFTERMATH = re.compile(
    r"failed to run git: fatal: '[^']+' is already used by worktree|failed to delete local branch",
    re.I,
)
_TICKET_ID = re.compile(r"\b([A-Z][A-Z0-9]{1,9}-\d{1,7})\b")
_GH_ISSUE_URL = re.compile(r"github\.com/[\w.-]+/[\w.-]+/issues/(\d+)")
_ARTIFACT_OK = re.compile(r"claude\.ai/(?:code/)?artifact/[A-Za-z0-9-]+")
_ARTIFACT_VERSION = re.compile(r"\(Version (\d+)\)")
_PR_REF = re.compile(r"([\w.-]+/[\w.-]+)#(\d+)|pull request #(\d+)|/pull/(\d+)", re.I)
_SKILL_FILE = re.compile(r"(?:^|/)skills/([^/]{1,80})/SKILL\.md$")
_FAILED_TEXT = re.compile(
    r"^\W*(?:error\b|x\b|failed\b|fatal:|gh: |graphql: )|is not mergeable|could not|"
    r"not found|permission denied|unauthorized|forbidden|\"isError\"\s*:\s*true",
    re.I,
)
_LINEAR_LEAVES = {
    "save_issue",
    "create_issue",
    "update_issue",
    "save_comment",
    "create_comment",
    "linear_create_issue",
    "linear_update_issue",
    "linear_create_comment",
}
_JIRA_LEAVES = {
    "createjiraissue",
    "editjiraissue",
    "addcommenttojiraissue",
    "transitionjiraissue",
    "jira_create_issue",
    "jira_update_issue",
    "jira_add_comment",
    "jira_transition_issue",
}
_GH_PR_COMMENT_LEAVES = {
    "add_issue_comment",
    "add_pull_request_review_comment",
    "add_pull_request_review_comment_to_pending_review",
    "add_comment_to_pending_review",
    "create_pull_request_review",
    "create_and_submit_pull_request_review",
    "submit_pending_pull_request_review",
    "pull_request_review_write",
}


def unwrap_command(cmd: str) -> tuple[str, str | None]:
    """``(command, workdir)`` with Codex code-mode unwrapped.

    Codex's code mode wraps shell calls in JS — ``const r = await
    tools.exec_command({"cmd": "gh pr merge 1 …", "workdir": "…"}); …`` — so the
    raw input is not the command. Returns the input unchanged when it isn't one.
    """
    i = cmd.find("exec_command(")
    j = cmd.find("{", i) if i >= 0 else -1
    if j < 0:
        return cmd, None
    try:
        d, _ = json.JSONDecoder().raw_decode(cmd[j:])
    except ValueError:
        # A JS object literal with bare keys (`{cmd:"…", workdir:"…"}`) is not JSON.
        inner = _js_string_field(cmd[j:], ("cmd", "command"))
        return (inner, _js_string_field(cmd[j:], ("workdir",))) if inner else (cmd, None)
    if not isinstance(d, dict):
        return cmd, None
    inner = d.get("cmd") or d.get("command")
    if isinstance(inner, list):
        inner = " ".join(str(x) for x in inner)
    if not isinstance(inner, str) or not inner.strip():
        return cmd, None
    wd = d.get("workdir")
    return inner, wd if isinstance(wd, str) else None


def _js_string_field(src: str, keys: tuple[str, ...]) -> str | None:
    """A double-quoted string value for one of ``keys`` in a JS/JSON object; tolerates a
    truncated value (Cursor clips long inputs) by taking what is there."""
    for key in keys:
        m = re.search(r'["\']?\b' + key + r'["\']?\s*:\s*"((?:\\.|[^"\\])*)("?)', src)
        if not m:
            continue
        try:
            return json.loads('"' + m.group(1) + '"')
        except ValueError:
            return m.group(1).replace('\\"', '"')
    return None


def loose_command(raw: str) -> str:
    """The shell command from a tool input that is not valid JSON (truncated JSON, or a
    Codex code-mode snippet); falls back to the raw text."""
    if raw.lstrip().startswith("{"):
        found = _js_string_field(raw, ("command", "cmd"))
        if found:
            return found
    return raw


def _segments_words(cmd: str) -> list[list[str]]:
    out = []
    for seg in re.split(r"&&|\|\||;|\n", cmd):
        w = _cmd_words(seg)
        if w:
            out.append(w)
    return out


def _gh_number(args: list[str]) -> int | None:
    for a in args:
        m = re.fullmatch(r"#?(\d{1,8})", a) or re.search(r"/pull/(\d{1,8})", a)
        if m:
            return int(m.group(1))
    return None


def _gh_repo_arg(words: list[str]) -> str | None:
    for i, w in enumerate(words):
        if w in ("--repo", "-R") and i + 1 < len(words):
            v = words[i + 1].strip("'\"")
            if re.fullmatch(r"[\w.-]+/[\w.-]+", v):
                return v
        if w.startswith("--repo="):
            v = w.split("=", 1)[1].strip("'\"")
            if re.fullmatch(r"[\w.-]+/[\w.-]+", v):
                return v
    return None


_BARE_MCP_LEAVES = (
    _LINEAR_LEAVES
    | _JIRA_LEAVES
    | _GH_PR_COMMENT_LEAVES
    | {"merge_pull_request", "update_pull_request"}
)


def output_intents(
    tool: str, inp: dict[str, Any], server: str | None, leaf: str | None
) -> list[dict[str, Any]]:
    """What a call *attempts* to produce (commit, PR merge/close/comment, ticket, …).

    Never an outcome: :meth:`MapBuilder.resolve_outputs` confirms each intent
    against the call's result before any output event exists.
    """
    intents: list[dict[str, Any]] = []
    if tool in SHELL_TOOLS:
        cmd = inp.get("command") or inp.get("cmd") or ""
        if isinstance(cmd, list):
            cmd = " ".join(str(c) for c in cmd)
        for words in _segments_words(str(cmd)):
            head = os.path.basename(words[0])
            value_opts = (
                GIT_VALUE_OPTS
                if head == "git"
                else (GH_VALUE_OPTS if head in ("gh", "hub", "glab") else frozenset())
            )
            args = cli_positional_args(words[1:], value_opts)
            if head == "git":
                if args[:1] == ["commit"]:
                    intents.append({"type": "commit"})
            elif head in ("gh", "hub", "glab") and len(args) >= 2:
                noun, verb = args[0], args[1]
                repo = _gh_repo_arg(words)
                num = _gh_number(args[2:3])
                if noun in ("pr", "mr") and verb == "merge":
                    intents.append(
                        {
                            "type": "pr_merge",
                            "repo": repo,
                            "number": num,
                            "cli": True,
                            "auto": "--auto" in words,
                        }
                    )
                elif noun in ("pr", "mr") and verb == "close":
                    intents.append({"type": "pr_close", "repo": repo, "number": num, "cli": True})
                elif noun in ("pr", "mr") and verb in ("comment", "review", "note"):
                    intents.append({"type": "pr_comment", "repo": repo, "number": num, "cli": True})
                elif noun == "issue" and verb in ("create", "edit", "comment", "close"):
                    intents.append(
                        {
                            "type": "ticket",
                            "tracker": "github",
                            "action": "create" if verb == "create" else "update",
                            "id": f"#{num}" if num else None,
                            "tool": f"{head} issue {verb}",
                        }
                    )
        return intents
    if server is not None or leaf is not None:
        srv = (server or "").lower()
        name = (leaf or tool).lower()
        if "github" in srv or (not srv and (name == "merge_pull_request" or _mcp_repo(inp))):
            if name == "merge_pull_request":
                intents.append(
                    {
                        "type": "pr_merge",
                        "repo": _mcp_repo(inp),
                        "number": _int_or_none(inp.get("pullNumber") or inp.get("pull_number")),
                    }
                )
            elif name == "update_pull_request" and str(inp.get("state") or "") == "closed":
                intents.append(
                    {
                        "type": "pr_close",
                        "repo": _mcp_repo(inp),
                        "number": _int_or_none(inp.get("pullNumber") or inp.get("pull_number")),
                    }
                )
            elif name in _GH_PR_COMMENT_LEAVES:
                intents.append(
                    {
                        "type": "pr_comment",
                        "repo": _mcp_repo(inp),
                        "number": _int_or_none(
                            inp.get("pullNumber")
                            or inp.get("pull_number")
                            or inp.get("issue_number")
                        ),
                    }
                )
            elif name in ("create_issue", "update_issue"):
                intents.append(
                    {
                        "type": "ticket",
                        "tracker": "github",
                        "action": "create" if name == "create_issue" else "update",
                        "id": None,
                        "tool": name[:60],
                    }
                )
            return intents
        tracker = None
        if "linear" in srv or name.startswith("linear") or (not srv and name in _LINEAR_LEAVES):
            tracker = "linear"
        elif "jira" in srv or "atlassian" in srv or "jira" in name:
            tracker = "jira"
        if tracker and (name in _LINEAR_LEAVES or name in _JIRA_LEAVES or "issue" in name):
            if any(k in name for k in ("get", "list", "search", "fetch", "read")):
                return intents
            has_id = any(inp.get(k) for k in ("id", "issueId", "issue_id", "issueIdOrKey"))
            create = ("create" in name and "comment" not in name) or (
                name == "save_issue" and not has_id
            )
            ref = next(
                (
                    str(inp.get(k))
                    for k in ("id", "issueId", "issue_id", "issueIdOrKey")
                    if isinstance(inp.get(k), str) and _TICKET_ID.fullmatch(str(inp.get(k)))
                ),
                None,
            )
            intents.append(
                {
                    "type": "ticket",
                    "tracker": tracker,
                    "action": "create" if create else "update",
                    "id": ref,
                    "tool": name[:60],
                }
            )
        return intents
    if tool == "Artifact":
        action = str(inp.get("action") or "publish")
        if action == "publish" and not inp.get("asset"):
            fp = inp.get("file_path")
            size = None
            if isinstance(fp, str) and fp and not _is_remote_path(fp):
                with suppress(OSError):
                    size = os.path.getsize(fp)
            intents.append({"type": "artifact", "bytes": size, "tool": "Artifact"})
    return intents


def _mcp_repo(inp: dict[str, Any]) -> str | None:
    owner, repo = inp.get("owner"), inp.get("repo")
    if isinstance(owner, str) and isinstance(repo, str) and owner and repo:
        slug = f"{owner}/{repo}"
        return slug if _REPO_SLUG_RE.fullmatch(slug) else None
    return None


_REPO_SLUG_RE = re.compile(r"[A-Za-z0-9_.-]{1,60}/[A-Za-z0-9_.-]{1,60}")


def _int_or_none(v: Any) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _result_core(text: str) -> str:
    """Drop harness framing (Codex: ``Script completed Wall time … Output:``)."""
    i = text.find("Output:")
    return text[i + len("Output:") :] if 0 <= i < 120 else text


def confirm_output(
    intent: dict[str, Any], text: str, err: bool, *, repo_name: str | None = None
) -> dict[str, Any] | None:
    """The output event fields for a confirmed intent, else ``None`` (never a guess)."""
    core = _result_core(text or "")
    # The one error that follows a real merge: gh's *local* branch cleanup.
    after_merge = (
        intent["type"] == "pr_merge"
        and intent.get("cli")
        and _PR_LOCAL_AFTERMATH.search(core)
        and not _PR_REFUSED.search(_PR_LOCAL_AFTERMATH.sub("", core))
    )
    if err and not after_merge:
        return None
    failed = bool(_FAILED_TEXT.search(core[:400]))
    typ = intent["type"]
    if typ == "commit":
        m = _COMMIT_OK.search(core)
        if not m:
            return None
        out: dict[str, Any] = {"kind": "commit", "sha": m.group(2)[:12]}
        if repo_name:
            out["repo"] = repo_name
        st = _COMMIT_STAT.search(core, m.end())
        if st:
            out["files"] = int(st.group(1))
            out["ins"] = int(st.group(2) or 0)
            out["del"] = int(st.group(3) or 0)
        return out
    if typ in ("pr_merge", "pr_close", "pr_comment"):
        ok = {"pr_merge": _MERGE_OK, "pr_close": _CLOSE_OK, "pr_comment": _REVIEW_OK}[typ]
        if intent.get("auto"):
            return None  # `--auto` only queues the merge for when checks pass
        confirmed = bool(ok.search(core)) or (
            typ == "pr_comment" and not failed and "html_url" in core
        )
        if not confirmed and intent.get("cli"):
            confirmed = not _PR_REFUSED.search(_PR_LOCAL_AFTERMATH.sub("", core))
        if not confirmed:
            return None
        out = {"kind": typ}
        repo, num = intent.get("repo"), intent.get("number")
        m = _PR_REF.search(core)
        if m:
            repo = repo or m.group(1)
            num = num or _int_or_none(m.group(2) or m.group(3) or m.group(4))
        if repo:
            out["repo"] = str(repo)[:120]
        if num:
            out["number"] = num
        return out
    if typ == "ticket":
        if failed:
            return None
        tid = intent.get("id")
        if intent.get("tracker") == "github":
            m = _GH_ISSUE_URL.search(core)
            tid = tid or (f"#{m.group(1)}" if m else None)
        else:
            m = _TICKET_ID.search(core)
            tid = tid or (m.group(1) if m else None)
        if intent.get("action") == "create" and not tid:
            return None  # a create with no identifier in its result never demonstrably happened
        if not tid and not core.strip():
            return None
        out = {
            "kind": "ticket",
            "tracker": intent["tracker"],
            "action": intent["action"],
            "tool": intent.get("tool"),
        }
        if tid:
            out["id"] = tid
        return out
    if typ == "artifact":
        if failed or not _ARTIFACT_OK.search(core):
            return None
        out = {"kind": "artifact", "tool": intent.get("tool") or "Artifact"}
        if intent.get("bytes") is not None:
            out["bytes"] = int(intent["bytes"])
        v = _ARTIFACT_VERSION.search(core)
        if v:
            out["version"] = int(v.group(1))
        return out
    return None


def classify_outcome(events: list[dict[str, Any]], last_text: str) -> str:
    """A single closed-vocabulary label for how a session/agent ended.

    Reads local signals only (error/verify/PR events, and the *length* of the
    final assistant reply as a tie-breaker heuristic — never its content) and
    returns one of ``OUTCOME_KIND``. Priority: an actual PR/MR created beats
    everything; then whether the run ends mid-work vs cleanly.
    """
    if not events:
        return "incomplete"
    if any((e.get("vcs") or {}).get("action") == "pr_create" for e in events):
        return "pr_created"
    tail = events[-12:]
    if any(e.get("kind") == "error" and e.get("errClass") == "interrupted" for e in tail):
        return "interrupted"
    if any(e.get("errClass") in ("blocked", "permission_denied") for e in tail if e.get("err")):
        return "blocked"
    verifies = [e for e in events if e.get("kind") == "verify"]
    if verifies and not verifies[-1].get("err"):
        # `seq` is the event's position in the whole session, and `events` may be one
        # agent's slice of it, so compare seqs rather than slicing by one.
        last_verify = verifies[-1]["seq"]
        if not any(e.get("kind") == "edit" and e["seq"] > last_verify for e in events):
            return "verified"
    # Count every error in the tail once: tool/other events carrying `err` AND
    # standalone `kind == "error"` events. The old `sum(...) or sum(...)` short-circuit
    # dropped standalone errors whenever any tool error existed.
    trailing_errors = sum(1 for e in tail if e.get("err") or e.get("kind") == "error")
    if trailing_errors >= 2:
        return "unresolved_errors"
    # Rule 6: lane ends on an edit/exec with no assistant text after it. The
    # `llm` request event for that tool-use response is emitted after `edit`/`exec`,
    # so check for trailing assistant text (`textChars`) rather than `events[-1].kind`.
    last_work_idx = next(
        (i for i in range(len(events) - 1, -1, -1) if events[i].get("kind") in ("edit", "exec")),
        None,
    )
    if last_work_idx is not None:
        after = events[last_work_idx + 1 :]
        text_after = any(e.get("kind") == "llm" and (e.get("textChars") or 0) > 0 for e in after)
        ends_on_work = (
            # Only trailing `llm` request records after the work event: a later
            # `pr_merge`/`commit`/`user`/`error` etc. means the lane did NOT end on
            # the edit/exec itself.
            all(e.get("kind") == "llm" for e in after)
            and not text_after
            and (not last_text.strip() or bool(after))
        )
        if ends_on_work:
            return "incomplete"
    return "completed"


def _error_source(e: dict[str, Any]) -> str:
    if e["kind"] == "error":
        return str(e.get("source") or "tool")
    if e["kind"] == "mcp":
        return "mcp"
    if e["kind"] == "subagent":
        return "orchestration"
    return "tool"


def _signal_totals(evs: list[dict[str, Any]]) -> dict[str, Any]:
    by_src: dict[str, int] = {}
    by_cls: dict[str, int] = {}
    for e in evs:
        if not e.get("err"):
            continue
        src = _error_source(e)
        by_src[src] = by_src.get(src, 0) + 1
        cls = str(e.get("errClass") or "other")
        by_cls[cls] = by_cls.get(cls, 0) + 1
    llm = [e for e in evs if e["kind"] == "llm"]
    lats = sorted(int(e["latency"]) for e in llm if e.get("latency"))
    ctx = [e["in"] + e["cw"] + e["cr"] for e in llm if e["agent"] == "main"]
    delays = [e for e in evs if e["kind"] == "delay"]
    return {
        "errorsBySource": by_src,
        "errorsByClass": by_cls,
        "retries": sum(1 for e in evs if e.get("retryOf") is not None),
        "delays": len(delays),
        "delayMs": sum(int(e.get("ms") or 0) for e in delays),
        "maxContext": max(ctx, default=0),
        "compactions": sum(1 for e in evs if e["kind"] == "compaction"),
        "llmLatencyP50": lats[len(lats) // 2] if lats else 0,
        "llmLatencyP95": lats[min(len(lats) - 1, int(len(lats) * 0.95))] if lats else 0,
        "outputTokens": sum(e["out"] for e in llm),
    }
