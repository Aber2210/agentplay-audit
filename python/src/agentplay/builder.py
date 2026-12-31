"""Session maps: a redacted, chronological replay of one coding-agent session.

A session map (schema ``agentplay/v1``) is what the Agentplay viewer
renders: every tool call, file touch, MCP call, skill, subagent
and LLM request of a session, in order, with repo-relative paths.

This module is **pure**: it reads local transcripts and returns a dict. It never
touches the network or the CLI's state files. Anything that goes wrong raises;
callers decide how soft to be.

Redaction contract (raw transcripts never leave the machine):

* no prompt / assistant text, no tool inputs or outputs, no file contents;
* shell commands contribute only their verb (``git log``, ``pytest``), never args;
* subagents contribute their type and model, never their prompt/description;
* file paths inside a git repo are repo-relative; paths outside any repo collapse
  to coarse buckets (``/tmp (scratch)``, ``~/Documents``, ``~/.claude/…``);
* ``path_mode`` = ``dirs_only`` drops file names, ``hashed`` HMACs every segment.

Claude Code is read directly from its JSONL (main transcript plus
``<session>/subagents/agent-*.jsonl``) because the shared span parser does not
emit subagent tool calls and only keeps per-turn token totals. Every other agent
goes through the shared ``LocalSource`` spans (``build_map_from_spans``).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
from collections.abc import Iterable
from contextlib import suppress
from pathlib import Path
from typing import Any

from ._builder_claude import (
    _URL_RE,
    build_claude_code_map,  # noqa: F401
    user_turn_text,  # noqa: F401
    user_turns,  # noqa: F401
)
from ._builder_document import (
    aggregate_totals,
    number_events,
    prune_created_prs,
    resolve_prs,
    summarize_agents,
)
from ._builder_outputs import (
    _BARE_MCP_LEAVES,
    _FAILED_TEXT,
    _SKILL_FILE,
    _result_core,
    classify_outcome,
    confirm_output,
    loose_command,
    output_intents,
    unwrap_command,
)
from ._builder_rules import (
    _NON_CALL_KINDS,
    EDIT_TOOLS,
    LEGACY_SCHEMA,  # noqa: F401
    LLM_DELAY_MS,
    MAX_EVENTS,
    PATH_MODES,
    RETRY_WINDOW,
    SCHEMA,
    SHELL_TOOLS,
    STALL_MS,
    TOOL_DELAY_MS,
    RepoResolver,
    _cost_from_events,
    _ends_in_device_name,
    _iso,
    _outside_bucket,
    _parse_ts,
    _safe_label,
    classify,
    classify_api_error,
    classify_tool_error,
    clean_compaction_trigger,
    clean_stop_reason,
    clean_uuid_label,
    clean_vcs_action,
    estimate_cost_usd,
    file_ops,
    pr_create_intent,
    tool_category,
    vcs_action,
)
from ._builder_shell import (
    _CD_RE,
    _VERB_SHAPE,  # noqa: F401
    _is_remote_path,
    _isabs,
    _shell_paths,  # noqa: F401
    _shell_verb,  # noqa: F401
    _url_host,
)
from ._util import captured

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------- builder
def _clean_event_for_map(ev: dict[str, Any]) -> None:
    """Last-line-of-defence field hygiene on every event added to a map.

    Individual readers also clean on ingest, but every map path funnels through
    ``MapBuilder.add``: no identifier/enum field may ever carry free-form prose
    even if a future producer forgets to clean it.
    """
    m = ev.get("model")
    if isinstance(m, str):
        ev["model"] = _safe_label(m, 60)
    kind = ev.get("kind")
    if kind == "llm" and ev.get("stop") is not None:
        stop = clean_stop_reason(ev["stop"])
        if stop is None:
            ev.pop("stop", None)
        else:
            ev["stop"] = stop
    elif kind == "compaction" and "trigger" in ev:
        trig = clean_compaction_trigger(ev["trigger"])
        if trig is None:
            ev.pop("trigger", None)
        else:
            ev["trigger"] = trig
    elif kind == "error" and ev.get("srcUuid") is not None:
        uid = clean_uuid_label(ev["srcUuid"])
        if uid is None:
            ev.pop("srcUuid", None)
        else:
            ev["srcUuid"] = uid
    vcs = ev.get("vcs")
    if isinstance(vcs, dict) and "action" in vcs:
        vcs["action"] = clean_vcs_action(vcs.get("action")) or "other"


# Bump when map extraction, redaction or outcome/totals rules change so existing
# stores rebuild once even when the package version string is unchanged.
MAP_BUILD_REVISION = 4


class MapBuilder:
    """Accumulates events for one session (main agent plus subagents) and emits the map."""

    def __init__(
        self,
        *,
        path_mode: str = "relative",
        hmac_key: bytes | None = None,
        resolver: RepoResolver | None = None,
    ) -> None:
        if path_mode not in PATH_MODES:
            path_mode = "relative"
        if path_mode == "hashed" and not hmac_key:
            path_mode = "dirs_only"  # never emit plain names when a hash was asked for
        self.path_mode = path_mode
        self.hmac_key = hmac_key or b""
        self.resolver = resolver or RepoResolver()
        self.repos: dict[str, dict[str, Any]] = {}
        self.files: dict[str, dict[str, Any]] = {}
        self.events: list[dict[str, Any]] = []
        self.agents: list[dict[str, Any]] = [{"id": "main", "parent": None, "kind": "main"}]
        self.t0: float | None = None
        self.truncated = False
        # Lines that could not be read as a record (bad JSON, non-object, no
        # timestamp). Silent drops made a short map look complete (O-02).
        self.skipped_lines = 0
        self._touched_keys: set[str] = set()
        self.prs_created: list[dict[str, Any]] = []
        self.last_agent_text: dict[str, str] = {}
        # Model used when a harness reports none per request (Cursor: "default"),
        # and the CLI's own task segmentation for this session, when it has any.
        self.default_model: str = ""
        self.task_specs: list[dict[str, Any]] | None = None
        # In-memory-only shell command fingerprints for retry grouping; never on events.
        self._cmd_fp: dict[int, str] = {}

    # -- paths
    def _seg(self, s: str) -> str:
        return hmac.new(self.hmac_key, s.encode(), hashlib.sha256).hexdigest()[:10]

    def _redact_rel(self, rel: str) -> str:
        if self.path_mode == "relative":
            return rel
        parts = rel.split("/")
        if self.path_mode == "dirs_only":
            return "/".join(parts[:-1] + ["•" + hashlib.sha256(rel.encode()).hexdigest()[:6]])
        return "/".join(self._seg(p) for p in parts)

    def target(self, abspath: str, touch: str) -> dict[str, Any] | None:
        abspath = abspath.rstrip(".,:;)'\"")
        if not abspath or not _isabs(abspath):
            return None
        if _is_remote_path(abspath):
            # Never hand a network path to the filesystem: see `_is_remote_path`.
            return {"scope": "outside", "label": "outside-repo", "touch": touch}
        if _ends_in_device_name(abspath):
            return {"scope": "outside", "label": _outside_bucket(abspath), "touch": touch}
        found = None
        # Only the user's own ~/.claude (config, transcripts, skills) is bucketed without
        # repo lookup; a repo's checked-in .claude/ files stay repo-relative.
        home_claude = os.path.join(str(Path.home()), ".claude")
        if not (abspath == home_claude or abspath.startswith(home_claude + os.sep)):
            try:
                found = self.resolver.resolve(abspath)
            except Exception:
                logger.debug("repo resolution failed for %s", abspath, exc_info=True)
                found = None
        if not found:
            return {"scope": "outside", "label": _outside_bucket(abspath), "touch": touch}
        root, name, slug = found
        try:
            rel = os.path.relpath(abspath, root)
        except ValueError:
            # A DOS device name (`…\nul`) makes ntpath treat the leaf as its own
            # mount. One such path must not fail the whole session.
            return {"scope": "outside", "label": _outside_bucket(abspath), "touch": touch}
        if rel in (".", "") or rel.startswith("..") or rel.split(os.sep)[0] == ".git":
            return None
        rel = rel.replace(os.sep, "/")
        repo_key = slug or f"local:{root}"  # a local-path remote has no slug; key by checkout
        repo = self.repos.get(repo_key)
        if repo is None:
            repo = {"id": f"r{len(self.repos)}", "name": name, "remote": slug or None}
            self.repos[repo_key] = repo
        key = f"{repo['id']}:{rel}"
        f = self.files.get(key)
        if f is None:
            f = {
                "id": len(self.files),
                "repo": repo["id"],
                "path": self._redact_rel(rel),
                "reads": 0,
                "edits": 0,
                "hits": 0,
                "first": None,
            }
            self.files[key] = f
        return {"file": f["id"], "touch": touch, "_key": key}

    # -- events

    def add(self, ev: dict[str, Any], ts: float | None) -> dict[str, Any]:
        _clean_event_for_map(ev)
        ev["_ts"] = ts
        ev.setdefault("err", False)
        if len(self.events) >= MAX_EVENTS:
            self.truncated = True
            return ev
        self.events.append(ev)
        return ev

    def tool_event(
        self, *, tool: str, inp: dict[str, Any], cwd: str | None, agent: str, ts: float | None
    ) -> dict[str, Any]:
        inp = inp if isinstance(inp, dict) else {}
        cwd = cwd if isinstance(cwd, str) else None
        # Never trust a transcript-supplied identifier verbatim: see `_safe_label`.
        tool = _safe_label(tool, 80) or "tool"
        if tool in SHELL_TOOLS or tool == "js":
            raw = inp.get("command") or inp.get("cmd") or ""
            if isinstance(raw, str) and "exec_command(" in raw:
                unwrapped, wd = unwrap_command(raw)
                if unwrapped is not raw:
                    inp = {**inp, "command": unwrapped}
                    if wd:
                        inp["workdir"] = wd
                    tool = "Bash" if tool == "js" else tool
        kind, paths, touch, verb = classify(tool, inp, cwd)
        ev: dict[str, Any] = {"kind": kind, "tool": tool, "agent": agent}
        if verb:
            ev["verb"] = verb
        if kind == "mcp":
            if tool.startswith("mcp__"):
                parts = tool.split("__")
                ev["server"] = parts[1] if len(parts) > 2 else "mcp"
                ev["tool"] = parts[-1]
            else:  # Cursor: "mcp-<server>-<tool>"; tool names use underscores, servers dashes
                server, _, leaf = tool[len("mcp-") :].rpartition("-")
                ev["server"] = (server or "mcp")[:80]
                ev["tool"] = (leaf or tool)[:80]
        elif kind == "skill":
            skill = str((inp or {}).get("skill") or (inp or {}).get("name") or "")
            ev["skill"] = _safe_label(skill, 80)
        elif kind == "subagent":
            ev["subagentType"] = _safe_label(
                (inp or {}).get("subagent_type") or (inp or {}).get("agent_type") or "general", 40
            ) or "general"
            if (inp or {}).get("model"):
                ev["model"] = _safe_label(inp["model"], 60)
        elif kind == "web":
            url = str((inp or {}).get("url") or "")
            ev["host"] = _url_host(url) or "search"
        ops = file_ops(tool, inp if isinstance(inp, dict) else {}, cwd)
        if tool == "Write" and paths:
            ops.setdefault(os.path.normpath(paths[0]), "write")
        elif tool in EDIT_TOOLS and paths:
            ops.setdefault(os.path.normpath(paths[0]), "modify")
        targets = []
        intents: list[dict[str, Any]] = []
        seen_paths: set[str] = set()
        for p in list(paths) + [q for q in ops if q not in {os.path.normpath(x) for x in paths}]:
            np_ = os.path.normpath(p) if _isabs(p) else p
            if np_ in seen_paths:
                continue
            seen_paths.add(np_)
            op = ops.get(np_)
            t = self.target(p, "edit" if op else (touch or "hit"))
            if t:
                if op:
                    key = t.get("_key")
                    if op == "write":
                        if key in self._touched_keys:
                            op = "modify"
                        else:
                            # First Write to this path in the session: only "create" when
                            # the path didn't already exist on disk before this Write (a
                            # local stat, same trust level as the shell-path existence
                            # check above) — not merely unseen so far in-session.
                            with suppress(OSError):
                                op = (
                                    "modify"
                                    if not _is_remote_path(np_) and os.path.exists(np_)
                                    else "create"
                                )
                            if op == "write":
                                op = "create"
                    t["op"] = op
                    sk = (
                        _SKILL_FILE.search(np_.replace(os.sep, "/")) if tool in EDIT_TOOLS else None
                    )
                    if sk:
                        intents.append(
                            {
                                "type": "skill_write",
                                "name": sk.group(1)[:80],
                                "action": "create" if op == "create" else "update",
                            }
                        )
                if t.get("_key"):
                    self._touched_keys.add(t["_key"])
                targets.append(t)
        if targets:
            ev["targets"] = targets
        server = ev.get("server") if kind == "mcp" else None
        vcs = vcs_action(
            ev.get("tool", tool) if kind == "mcp" else tool,
            inp if isinstance(inp, dict) else {},
            server,
        )
        intent = pr_create_intent(tool, inp if isinstance(inp, dict) else {})
        if intent:
            vcs = {**(vcs or {}), "provider": intent["provider"], "action": "pr_create"}
            ev["_prIntent"] = intent
        if vcs:
            ev["vcs"] = vcs
        ev["cat"] = tool_category(ev)
        leaf = ev.get("tool") if kind == "mcp" else None
        if leaf is None and tool.lower() in _BARE_MCP_LEAVES:
            leaf = tool  # Codex reports MCP tools without their server
        intents.extend(
            output_intents(
                leaf if kind == "mcp" else tool,
                inp,
                ev.get("server") if kind == "mcp" else None,
                leaf,
            )
        )
        if intents:
            ev["_intents"] = intents
            base = inp.get("workdir")
            base = base if isinstance(base, str) and base else cwd
            cmd = inp.get("command") or inp.get("cmd") or ""
            m = _CD_RE.match(cmd) if isinstance(cmd, str) else None
            if m:
                base = os.path.expanduser(m.group(2).strip())
            ev["_cwd"] = base
        cmd_raw = inp.get("command") or inp.get("cmd")
        if isinstance(cmd_raw, str) and cmd_raw.strip():
            self._cmd_fp[id(ev)] = hashlib.blake2b(
                cmd_raw.strip().encode("utf-8", errors="replace"), digest_size=8
            ).hexdigest()
        return self.add(ev, ts)

    def resolve_outputs(self, ev: dict[str, Any], text: str, err: bool, ts: float | None) -> None:
        """Confirm a call's output intents against its result; emit output events."""
        intents = ev.pop("_intents", None)
        cwd = ev.pop("_cwd", None)
        if not intents:
            return
        found = None
        if cwd and _isabs(cwd):
            with captured():
                found = self.resolver.resolve(cwd)
        for it in intents:
            if it["type"] == "skill_write":
                # Status alone is not proof (Codex/Cursor report OK for a failed edit):
                # the result must not say the write failed either.
                core = _result_core(text or "")
                failed = err or "tool_use_error" in core or _FAILED_TEXT.search(core[:400])
                out = (
                    None
                    if failed
                    else {"kind": "skill_write", "name": it["name"], "action": it["action"]}
                )
            else:
                out = confirm_output(it, text, err, repo_name=found[1] if found else None)
            if (
                out
                and out["kind"] in ("pr_merge", "pr_close", "pr_comment")
                and not out.get("repo")
                and found
                and "/" in found[2]
            ):
                out["repo"] = found[2][:120]  # the checkout's own origin (owner/repo)
            if out:
                out.update(agent=ev["agent"], err=False, _ref=ev)
                self.add(out, ts)

    def llm_event(
        self,
        *,
        agent: str,
        model: str | None,
        usage: dict[str, Any],
        ts: float | None,
        meta: dict[str, Any] | None = None,
        aggregate: bool = False,
        cost_events: list[dict[str, Any]] | None = None,
    ) -> None:
        """One LLM request. ``meta`` carries response metadata only (never text):
        ``stop``, ``thinking``, ``toolCalls``, ``textChars``, ``latency``.

        ``aggregate`` marks ``usage`` as a turn's summed requests; ``cost_events``
        (the turn span's ``llm.cost_events``) then prices each request on its own,
        so the per-request long-context tier applies only where one request
        actually crossed it.
        """
        # `model` comes from the transcript; keep it identifier-shaped only.
        model = _safe_label(model, 60)
        fresh = int(usage.get("input_tokens") or 0)
        cw = int(usage.get("cache_creation_input_tokens") or 0)
        cr = int(usage.get("cache_read_input_tokens") or 0)
        out = int(usage.get("output_tokens") or 0)
        ev: dict[str, Any] = {
            "kind": "llm",
            "agent": agent,
            "model": model or "",
            "in": fresh,
            "cw": cw,
            "cr": cr,
            "out": out,
        }
        cost = _cost_from_events(model, cost_events) if cost_events else None
        if cost is None:
            cost = estimate_cost_usd(model, fresh, cw, cr, out, single_request=not aggregate)
        if cost is not None:
            ev["cost"] = cost
        for k, v in (meta or {}).items():
            if v not in (None, "", 0, False) or k == "toolCalls":
                ev[k] = v
        self.add(ev, ts)

    def signal(
        self, *, agent: str, source: str, err_class: str, ts: float | None, **extra: Any
    ) -> dict[str, Any]:
        """An error signal that is not the result of one of our tool events."""
        ev: dict[str, Any] = {
            "kind": "error",
            "agent": agent,
            "source": source,
            "errClass": err_class,
            "err": True,
        }
        ev.update({k: v for k, v in extra.items() if v is not None})
        return self.add(ev, ts)

    def _derive(self, evs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Add delay events (slow tools, slow LLM responses, stalls). Returns new events."""
        extra: list[dict[str, Any]] = []
        for e in evs:
            ts = e.get("_ts")
            if ts is None:
                continue
            if e["kind"] not in ("llm", "user", "compaction", "error", "delay"):
                dur = e.get("dur") or 0
                if dur >= TOOL_DELAY_MS:
                    extra.append(
                        {
                            "kind": "delay",
                            "agent": e["agent"],
                            "err": False,
                            "cause": "subagent" if e["kind"] == "subagent" else "tool",
                            "ms": int(dur),
                            "_ref": e,
                            "_ts": ts + 0.0005,
                        }
                    )
            elif e["kind"] == "llm" and (e.get("latency") or 0) >= LLM_DELAY_MS:
                extra.append(
                    {
                        "kind": "delay",
                        "agent": e["agent"],
                        "err": False,
                        "cause": "llm",
                        "ms": int(e["latency"]),
                        "_ref": e,
                        "_ts": ts - e["latency"] / 1000.0,
                    }
                )
        main = [e for e in evs if e["agent"] == "main" and e.get("_ts") is not None]
        for prev, nxt in zip(main, main[1:], strict=False):
            gap = (nxt["_ts"] - prev["_ts"]) * 1000
            if gap >= STALL_MS and nxt["kind"] not in ("user",) and prev["kind"] != "user":
                covered = (prev.get("dur") or 0) >= gap * 0.8 or (
                    nxt.get("latency") or 0
                ) >= gap * 0.8
                if not covered:
                    extra.append(
                        {
                            "kind": "delay",
                            "agent": "main",
                            "err": False,
                            "cause": "stall",
                            "ms": int(gap),
                            "_ts": prev["_ts"] + 0.0005,
                        }
                    )
        return extra

    def _retry_key(self, e: dict[str, Any]) -> tuple[Any, ...] | None:
        if e["kind"] in _NON_CALL_KINDS:
            return None
        tg = (e.get("targets") or [{}])[0]
        return (
            e["agent"],
            e.get("tool"),
            e.get("server"),
            e.get("verb"),
            e.get("skill"),
            tg.get("file"),
            tg.get("label"),
            self._cmd_fp.get(id(e)),
        )

    def _mark_retries(self, evs: list[dict[str, Any]]) -> None:
        # The window keeps each event's key beside it: comparing by key used to
        # recompute `_retry_key` for every candidate up to RETRY_WINDOW times.
        recent: dict[str, list[tuple[tuple[Any, ...], dict[str, Any]]]] = {}
        for e in evs:
            key = self._retry_key(e)
            if key is None:
                continue
            window = recent.setdefault(e["agent"], [])
            prev = next((p for k, p in reversed(window) if k == key), None)
            if prev is not None and prev.get("err"):
                e["retryOf"] = prev["seq"]
                e["attempt"] = int(prev.get("attempt") or 1) + 1
            window.append((key, e))
            del window[:-RETRY_WINDOW]

    # -- finalize
    def finish(self, *, session: dict[str, Any]) -> dict[str, Any]:
        evs = [e for e in self.events if e.get("_ts") is not None] + [
            e for e in self.events if e.get("_ts") is None
        ]
        evs.sort(key=lambda e: e["_ts"] if e["_ts"] is not None else float("inf"))
        derived = self._derive(evs)
        room = max(MAX_EVENTS - len(evs), 0)  # raw events are already capped in add()
        if len(derived) > room:
            derived = derived[:room]
            self.truncated = True
        evs.extend(derived)
        evs.sort(key=lambda e: e["_ts"] if e["_ts"] is not None else float("inf"))
        switches = self._assign_models(evs)
        room = max(MAX_EVENTS - len(evs), 0)
        if len(switches) > room:
            switches = switches[:room]
            self.truncated = True
        if switches:
            evs.extend(switches)
            evs.sort(key=lambda e: e["_ts"] if e["_ts"] is not None else float("inf"))
        # Drop files only referenced by events that did not survive the event cap
        # (or derived/model-switch truncation), then renumber `file`/`id` so `file`
        # ids stay dense 0..N-1 indices into the emitted `files` list (mirrors
        # `prune_created_prs` for truncated PR events).
        live_file_keys = {
            tg["_key"]
            for e in evs
            for tg in (e.get("targets") or [])
            if isinstance(tg, dict) and tg.get("_key")
        }
        if len(live_file_keys) != len(self.files):
            old_id_to_new: dict[int, int] = {}
            pruned: dict[str, dict[str, Any]] = {}
            for key in sorted(self.files, key=lambda k: self.files[k]["id"]):
                if key not in live_file_keys:
                    continue
                entry = dict(self.files[key])
                old_id_to_new[entry["id"]] = len(old_id_to_new)
                entry["id"] = old_id_to_new[entry["id"]]
                pruned[key] = entry
            for e in evs:
                for tg in e.get("targets") or []:
                    if isinstance(tg, dict) and tg.get("file") in old_id_to_new:
                        tg["file"] = old_id_to_new[tg["file"]]
            self.files = pruned
        t0 = number_events(evs, self.files)
        self._mark_retries(evs)
        tasks = self._assign_tasks(evs, t0)
        self.prs_created = prune_created_prs(self.prs_created)
        agents, kind_counts, action_counts = summarize_agents(
            self.agents, evs, self.last_agent_text
        )
        llm = [e for e in evs if e["kind"] == "llm"]
        prs = resolve_prs(self.prs_created, evs)
        users = [e for e in evs if e["kind"] == "user" and e["agent"] == "main"]

        doc = {
            "schema": SCHEMA,
            "session": {
                **session,
                "startedAt": _iso(t0) if t0 else session.get("startedAt"),
                "durationMs": evs[-1]["t"] if evs else 0,
                "models": sorted({e["model"] for e in llm if e.get("model")}),
                "pathMode": self.path_mode,
                "truncated": self.truncated,
                "skippedLines": self.skipped_lines,
                "outcome": classify_outcome(evs, self.last_agent_text.get("main", "")),
            },
            "totals": aggregate_totals(
                evs,
                llm=llm,
                agents=agents,
                prs=prs,
                files=self.files,
                tasks=tasks,
                users=users,
                kind_counts=kind_counts,
                action_counts=action_counts,
            ),
            "repos": list(self.repos.values()),
            "files": sorted(self.files.values(), key=lambda f: f["id"]),
            "agents": agents,
            "prs": prs,
            "tasks": tasks,
            "events": evs,
        }
        return doc

    def _assign_models(self, evs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Stamp each event with the model driving its agent; return model_switch events.

        An agent's model is its latest LLM request's model (its first one for events
        before any request; the harness default — Cursor's ``"default"`` — when the
        harness never names one). A ``subagent`` launch keeps its own ``model``: that
        is the *requested child* model.
        """
        first: dict[str, str] = {}
        for e in evs:
            if e["kind"] == "llm" and e.get("model"):
                first.setdefault(e["agent"], e["model"])
        last: dict[str, str] = {}
        switches: list[dict[str, Any]] = []
        for e in evs:
            agent = e["agent"]
            if e["kind"] == "llm":
                if not e.get("model"):
                    e["model"] = last.get(agent) or first.get(agent) or self.default_model
                prev = last.get(agent)
                if e.get("model") and prev and prev != e["model"] and e.get("_ts") is not None:
                    switches.append(
                        {
                            "kind": "model_switch",
                            "agent": agent,
                            "err": False,
                            "from": prev,
                            "to": e["model"],
                            "model": e["model"],
                            "_ts": e["_ts"] - 1e-6,
                        }
                    )
                if e.get("model"):
                    last[agent] = e["model"]
            elif not (e["kind"] == "subagent" and e.get("model")):
                m = last.get(agent) or first.get(agent) or self.default_model
                if m:
                    e["model"] = m
        return switches

    def _assign_tasks(self, evs: list[dict[str, Any]], t0: float | None) -> list[dict[str, Any]]:
        """Split the session into tasks (time windows); stamp each event's ``task``.

        Source ``segments``: the CLI's own segmentation of this session, cached on
        disk. Source ``turns`` (fallback): one task per user prompt, since a
        task starts at a prompt and runs until the next one. Events before the first
        boundary belong to task 1.
        """
        if not evs:
            return []
        specs: list[dict[str, Any]] = []
        if self.task_specs and t0 is not None:
            seen: set[int] = set()
            for sp in self.task_specs:
                st = _parse_ts(sp.get("startAt"))
                if st is None:
                    continue
                start = max(0, int((st - t0) * 1000))
                if start in seen:
                    continue
                seen.add(start)
                specs.append(
                    {
                        "id": f"task:{sp.get('n')}",
                        "name": (str(sp["name"])[:120] if sp.get("name") else None),
                        "source": "segments",
                        "startT": start,
                        "firstTurn": sp.get("firstTurn"),
                        "lastTurn": sp.get("lastTurn"),
                    }
                )
            specs.sort(key=lambda x: x["startT"])
        if not specs:
            users = [e for e in evs if e["kind"] == "user" and e["agent"] == "main"]
            specs = [
                {"id": f"turn:{i + 1}", "name": None, "source": "turns", "startT": u["t"]}
                for i, u in enumerate(users)
            ] or [{"id": "turn:1", "name": None, "source": "turns", "startT": 0}]
        specs[0]["startT"] = 0
        k = 0
        turn = 0
        for e in evs:
            while k + 1 < len(specs) and e["t"] >= specs[k + 1]["startT"]:
                k += 1
            e["task"] = k + 1
            if e["kind"] == "user" and e["agent"] == "main":
                turn += 1
                spec = specs[k]
                if spec["source"] == "turns":
                    spec.setdefault("firstTurn", turn)
                    spec["lastTurn"] = turn
        by_task: dict[int, list[dict[str, Any]]] = {}
        for e in evs:
            by_task.setdefault(e["task"], []).append(e)
        out = []
        for i, spec in enumerate(specs):
            mine = by_task.get(i + 1)
            if not mine:
                continue  # a boundary with no events of its own (e.g. two prompts, no work)
            n = len(out) + 1
            for e in mine:
                e["task"] = n
            llm = [e for e in mine if e["kind"] == "llm"]
            out.append(
                {
                    "n": n,
                    "id": spec["id"],
                    "name": spec["name"],
                    "source": spec["source"],
                    "startSeq": mine[0]["seq"],
                    "endSeq": mine[-1]["seq"],
                    "startT": mine[0]["t"],
                    "endT": mine[-1]["t"],
                    "firstTurn": spec.get("firstTurn"),
                    "lastTurn": spec.get("lastTurn"),
                    "requests": len(llm),
                    "calls": sum(1 for e in mine if e["kind"] not in _NON_CALL_KINDS),
                    "costUsd": round(sum(e.get("cost", 0.0) for e in llm), 4),
                }
            )
        return out


# ---------------------------------------------------------------- generic spans
def _span_ts(v: Any) -> float | None:
    """Epoch seconds from a span time (ISO string or datetime); ``None`` if unusable."""
    try:
        if isinstance(v, str):
            return _parse_ts(v)
        if hasattr(v, "timestamp"):
            return float(v.timestamp())
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    return None


_SPAN_EXIT_CODE_RE = re.compile(r"(?:exit(?:ed)?(?:\s+with)?\s+code)\s*:?\s*(\d+)", re.I)


def _classify_turn_error(err_code: Any, msg: str) -> str:
    low = f"{err_code or ''} {msg}".lower()
    if "quota" in low:
        return "usage_limit"
    if "spend limit" in low:
        return "spend_limit"
    return classify_api_error(err_code, msg)


def build_map_from_spans(
    spans: Iterable[Any],
    *,
    session_id: str,
    agent_tool: str,
    path_mode: str = "relative",
    hmac_key: bytes | None = None,
    cli_version: str = "",
    resolver: RepoResolver | None = None,
    tasks: list[dict[str, Any]] | None = None,
    role: str | None = None,
    parent_session_id: str | None = None,
    started_at_hint: float | None = None,
) -> dict[str, Any]:
    """Build a map from the shared ``LocalSource`` span tree (Codex, Cursor, Kiro, …).

    Turn spans become one ``llm`` event (turn-level tokens) plus a ``user`` event;
    tool spans (children of turns) become tool events. Subagent traffic is not in
    the span tree, so these maps have only the main agent.

    ``started_at_hint`` (epoch seconds, typically the source file's own mtime) is
    the session's ``startedAt`` when no span carries a timestamp — a real gap seen
    on tiny Cursor sessions (a handful of untimestamped events). Without it
    ``finish()``'s own fallback (``session.get("startedAt")``) has nothing to fall
    back to, since this dict never set that key, so the map ships with no
    ``startedAt`` at all and readers cannot place it on the timeline, so the
    map is invalid rather than merely incomplete.
    """
    b = MapBuilder(path_mode=path_mode, hmac_key=hmac_key, resolver=resolver)
    b.task_specs = tasks
    spans = list(spans)
    turn_ids = {s.span_id for s in spans if str(getattr(s, "name", "")).startswith("Turn ")}
    root = next((s for s in spans if getattr(s, "parent_id", None) is None), None)
    if root is not None:
        # Cursor stamps its model ("default", unresolved) on the session root only.
        b.default_model = _safe_label(
            (getattr(root, "attributes", {}) or {}).get("llm.model_name"), 60
        )
    # Group by turn so each turn's user prompt and tool calls are emitted together;
    # keep original `llm` timestamps so timeline positions and delays do not shift,
    # and attach non-text `textChars` so trailing-summary outcome parity holds.
    children_by_turn: dict[str, list[Any]] = {}
    turn_spans: list[Any] = []
    for s in spans:
        pid = getattr(s, "parent_id", None)
        if s.span_id in turn_ids:
            turn_spans.append(s)
        elif pid in turn_ids:
            children_by_turn.setdefault(pid, []).append(s)

    for s in turn_spans:
        attrs = getattr(s, "attributes", {}) or {}
        ts = _span_ts(getattr(s, "start_time", None))
        prompt = attrs.get("input.value")
        if prompt:
            pc = attrs.get("prompt.chars")
            chars = int(pc) if isinstance(pc, int | float) and not isinstance(pc, bool) and pc > 0 else len(str(prompt))
            b.add(
                {
                    "kind": "user",
                    "agent": "main",
                    "chars": chars,
                    "images": 0,
                    "urls": len(_URL_RE.findall(str(prompt))),
                },
                ts,
            )

        # Batched-request producers (ZCode) report per-request usage on the turn:
        # emit their per-request events in their original position and usage form.
        per_request = attrs.get("llm.requests")
        if isinstance(per_request, list) and per_request:
            for req in per_request:
                if not isinstance(req, dict):
                    continue
                req_ts = req.get("ts")
                b.llm_event(
                    agent="main",
                    model=req.get("model") or attrs.get("llm.model_name"),
                    usage=req.get("usage") if isinstance(req.get("usage"), dict) else {},
                    ts=float(req_ts) if isinstance(req_ts, int | float) else ts,
                    meta={"latency": req.get("latency")} if req.get("latency") else None,
                )

        child_spans = children_by_turn.get(s.span_id, [])
        for cs in child_spans:
            cattrs = getattr(cs, "attributes", {}) or {}
            cts = _span_ts(getattr(cs, "start_time", None))
            raw = cattrs.get("input.value")
            tool_name = str(cattrs.get("tool.name") or cs.name)
            try:
                inp = json.loads(raw) if isinstance(raw, str) else (raw or {})
            except ValueError:
                # Codex code mode: the input is a JS snippet wrapping the shell command.
                inp = (
                    {"command": loose_command(raw)}
                    if tool_name in SHELL_TOOLS or tool_name == "js"
                    else {}
                )
            if isinstance(inp, dict) and not any(
                key in inp for key in ("file_path", "path", "notebook_path")
            ):
                # Parsers truncate `input.value` at 2000 chars, which turns an Edit's
                # `old_string`/`new_string` payload into invalid JSON. Without this
                # stamp the file target was lost and the edit rendered as an event
                # with no file (about 40% of edits on a real WorkBuddy install).
                stamped = cattrs.get("file_path")
                if isinstance(stamped, str) and stamped:
                    inp = {**inp, "file_path": stamped}
            ev = b.tool_event(
                tool=tool_name,
                inp=inp if isinstance(inp, dict) else {},
                cwd=cattrs.get("cwd"),
                agent="main",
                ts=cts,
            )
            cstatus = str(getattr(cs, "status_code", "") or "")
            out = cattrs.get("output.value")
            out_text = str(out)[:4000] if out is not None else ""
            if cstatus == "UNSET":
                # Span parsers use UNSET specifically for a tool call with no result
                # in the transcript; mirror the direct path's `no_result` contract.
                ev["err"] = True
                ev["errClass"] = "no_result"
                ev.pop("_prIntent", None)
                if (ev.get("vcs") or {}).get("action") == "pr_create":
                    ev["vcs"]["action"] = "pr_create_failed"
            elif cstatus == "ERROR" or ev.get("err"):
                ev["err"] = True
                cls, code = classify_tool_error(out_text) if out_text else ("other", None)
                if code is None and out_text:
                    m = _SPAN_EXIT_CODE_RE.search(out_text)
                    if m:
                        cls, code = "exit_code", int(m.group(1))
                attr_code = cattrs.get("exit_code", cattrs.get("exitCode"))
                if isinstance(attr_code, int) and not isinstance(attr_code, bool):
                    code = attr_code
                    if attr_code != 0 and cls == "other":
                        cls = "exit_code"
                ev["errClass"] = cls
                if code is not None:
                    ev["exitCode"] = int(code)
            else:
                ev["err"] = False
            end_ts = _span_ts(getattr(cs, "end_time", None))
            if cts is not None and end_ts is not None and end_ts >= cts:
                ev["dur"] = int((end_ts - cts) * 1000)
            if out is not None:
                ev["outBytes"] = len(str(out))
            b.resolve_outputs(
                ev, str(out or "")[:20_000], ev["err"], end_ts if end_ts is not None else cts
            )

        # Standalone request/API error on the Turn (e.g. Copilot VS Code errorDetails),
        # avoiding double counting when Turn ERROR only mirrors a failed child tool.
        err_code = attrs.get("error.code") or attrs.get("error_code")
        has_child_tool_err = any(str(getattr(cs, "status_code", "") or "") == "ERROR" for cs in child_spans)
        t_status = str(getattr(s, "status_code", "") or "")
        if err_code or (t_status == "ERROR" and not has_child_tool_err):
            emsg = str(attrs.get("error.message") or "")[:2000]
            cls = _classify_turn_error(err_code, emsg)
            b.signal(agent="main", source="llm", err_class=cls, ts=ts)

        usage = {
            "input_tokens": attrs.get("llm.token_count.input_fresh") or attrs.get("llm.token_count.prompt") or 0,
            "cache_creation_input_tokens": attrs.get("llm.token_count.cache_write") or 0,
            "cache_read_input_tokens": attrs.get("llm.token_count.cache_read") or 0,
            "output_tokens": attrs.get("llm.token_count.completion") or 0,
        }
        t_out = attrs.get("output.value")
        raw_tc = attrs.get("llm.text_chars", attrs.get("output.value.chars"))
        if isinstance(raw_tc, int | float) and not isinstance(raw_tc, bool):
            text_chars = int(raw_tc)
        else:
            text_chars = len(t_out) if isinstance(t_out, str) else 0
        # Non-empty marker consumed only by classify_outcome's boolean length check;
        # never stored in the map or index. Keep `llm` timestamps unchanged so
        # timeline positions and derived delay events do not shift.
        b.last_agent_text["main"] = "present" if text_chars > 0 else ""
        # One request per turn even when the parser has no usage (Cursor stamps zeros).
        if not (isinstance(per_request, list) and per_request):
            events = attrs.get("llm.cost_events")
            b.llm_event(
                agent="main",
                model=attrs.get("llm.model_name"),
                usage=usage,
                ts=ts,
                meta={"textChars": text_chars} if text_chars > 0 else None,
                aggregate=True,
                cost_events=events if isinstance(events, list) else None,
            )
    # Compaction marker spans sit under the session root (not under a turn).
    for s in spans:
        cattrs = getattr(s, "attributes", {}) or {}
        if not cattrs.get("compaction"):
            continue
        cev: dict[str, Any] = {"kind": "compaction", "agent": "main"}
        if "compaction.trigger" in cattrs:
            cev["trigger"] = cattrs["compaction.trigger"]
        for tk in ("preTokens", "postTokens"):
            tv = cattrs.get(tk)
            if isinstance(tv, int | float) and not isinstance(tv, bool) and tv >= 0:
                cev[tk] = int(tv)
        b.add(cev, _span_ts(getattr(s, "start_time", None)))
    return b.finish(
        session={
            "id": session_id,
            "agentTool": agent_tool,
            "cliVersion": cli_version,
            "role": role,
            "parentSessionId": parent_session_id,
            "startedAt": _iso(started_at_hint) if started_at_hint else None,
        }
    )


# ---------------------------------------------------------------- serialization
def canonical_bytes(doc: dict[str, Any]) -> bytes:
    """Deterministic JSON bytes (sorted keys, compact) — the content hash input."""
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode(
        "utf-8"
    )


def content_hash(doc: dict[str, Any]) -> str:
    """sha256 over the map minus volatile fields, so rebuilding an unchanged session is a no-op."""
    # `provenance` says where a map came from, not what it holds: including it would
    # make every re-import of the same bytes look like a content conflict (F-01).
    stable = {k: v for k, v in doc.items() if k != "provenance"}
    stable["session"] = {k: v for k, v in doc.get("session", {}).items() if k != "cliVersion"}
    return hashlib.sha256(canonical_bytes(stable)).hexdigest()


def summary(doc: dict[str, Any]) -> dict[str, Any]:
    """The small index-row summary stored alongside each map in the local index."""
    s, t = doc["session"], doc["totals"]
    return {
        "startedAt": s.get("startedAt"),
        "durationMs": s.get("durationMs"),
        "agentTool": s.get("agentTool"),
        "models": s.get("models", []),
        "repos": [r["name"] for r in doc.get("repos", [])],
        "calls": t["calls"],
        "requests": t["requests"],
        "subagents": t["subagents"],
        "errors": t["errors"],
        "filesTouched": t["filesTouched"],
        "costUsd": t["costUsd"],
        "tokens": t["tokens"],
        "userTurns": t["userTurns"],
        "truncated": bool(s.get("truncated")),
        "errorsBySource": t.get("errorsBySource", {}),
        "retries": t.get("retries", 0),
        "delays": t.get("delays", 0),
        "maxContext": t.get("maxContext", 0),
        "compactions": t.get("compactions", 0),
        # The sidebar filters on role (main sessions only) and shows
        # outputs/PR state without opening the map.
        "role": s.get("role"),
        "parentSessionId": s.get("parentSessionId"),
        "tasks": t.get("tasks", 0),
        "outputs": {
            "commits": t.get("commits", 0),
            "prsCreated": t.get("prsCreated", 0),
            "prsMerged": t.get("prsMerged", 0),
            "prsClosed": t.get("prsClosed", 0),
            "prComments": t.get("prComments", 0),
            "ticketsCreated": t.get("ticketsCreated", 0),
            "ticketsUpdated": t.get("ticketsUpdated", 0),
            "artifacts": t.get("artifacts", 0),
            "skillsCreated": t.get("skillsCreated", 0),
            "skillsUpdated": t.get("skillsUpdated", 0),
        },
        "prs": [
            {k: pr.get(k) for k in ("repo", "number", "url", "state")}
            for pr in doc.get("prs", [])[:20]
        ],
    }
