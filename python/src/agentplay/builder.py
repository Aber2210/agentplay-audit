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
import os
import re
from collections.abc import Iterable
from contextlib import suppress
from pathlib import Path
from typing import Any

from ._builder_rules import (
    _BARE_MCP_LEAVES,
    _CD_RE,
    _FAILED_TEXT,
    _NON_CALL_KINDS,
    _SKILL_FILE,
    _VERB_SHAPE,  # noqa: F401
    EDIT_TOOLS,
    LEGACY_SCHEMA,  # noqa: F401
    LLM_DELAY_MS,
    MAX_EVENTS,
    PATH_MODES,
    RETRY_WINDOW,
    ROLE_READ_MAX_BYTES,
    SCHEMA,
    SHELL_TOOLS,
    STALL_MS,
    TOOL_DELAY_MS,
    RepoResolver,
    _cost_from_events,
    _ends_in_device_name,
    _flat_text,
    _is_remote_path,
    _isabs,
    _iso,
    _outside_bucket,
    _parse_ts,
    _pr_from_url,
    _result_core,
    _safe_label,
    _shell_paths,  # noqa: F401
    _shell_verb,  # noqa: F401
    _signal_totals,
    _url_host,
    classify,
    classify_api_error,
    classify_outcome,
    classify_tool_error,
    confirm_output,
    estimate_cost_usd,
    file_ops,
    loose_command,
    output_intents,
    pr_create_intent,
    tool_category,
    unwrap_command,
    vcs_action,
)
from ._util import captured


# ---------------------------------------------------------------- builder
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

    @staticmethod
    def _retry_key(e: dict[str, Any]) -> tuple[Any, ...] | None:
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
        t0 = next((e["_ts"] for e in evs if e["_ts"] is not None), None)
        last_t = 0
        for i, e in enumerate(evs):
            for private in ("_intents", "_cwd", "_prIntent"):
                e.pop(private, None)
            ts = e.pop("_ts")
            e["t"] = int((ts - t0) * 1000) if (ts is not None and t0 is not None) else last_t
            last_t = e["t"]
            e["seq"] = i
            for tg in e.get("targets", []):
                key = tg.pop("_key", None)
                if key:
                    f = self.files[key]
                    f[{"read": "reads", "edit": "edits", "hit": "hits"}[tg["touch"]]] += 1
                    if f["first"] is None:
                        f["first"] = i
                    if tg.get("op"):
                        f["op"] = tg["op"]
        for e in evs:
            ref = e.pop("_ref", None)
            if ref is not None and "seq" in ref:
                e["ref"] = ref["seq"]
        self._mark_retries(evs)
        tasks = self._assign_tasks(evs, t0)
        # A PR-creating call past MAX_EVENTS never got a home (add() drops it without a
        # seq once truncated) — the PR still happened, but there's no event to link it
        # to, so it's dropped from the list rather than crashing the whole build.
        kept: list[dict[str, Any]] = []
        for pr in self.prs_created:
            ev_ref = pr.pop("_ev")
            if "seq" in ev_ref:
                pr["seq"] = ev_ref["seq"]
                kept.append(pr)
        self.prs_created = kept
        by_agent: dict[str, list[dict[str, Any]]] = {}
        kind_counts: dict[str, int] = {}
        action_counts: dict[tuple[str, Any], int] = {}
        outcomes_by_number: dict[Any, list[dict[str, Any]]] = {}
        for e in evs:
            by_agent.setdefault(e["agent"], []).append(e)
            kind = e["kind"]
            kind_counts[kind] = kind_counts.get(kind, 0) + 1
            if kind in ("ticket", "skill_write"):
                action_counts[(kind, e.get("action"))] = action_counts.get((kind, e.get("action")), 0) + 1
            if kind in ("pr_merge", "pr_close"):
                outcomes_by_number.setdefault(e.get("number"), []).append(e)
        for a in self.agents:
            mine = by_agent.get(a["id"])
            if not mine:
                continue
            calls = requests = tokens = 0
            cost_total = 0.0
            for e in mine:
                if e["kind"] not in _NON_CALL_KINDS:
                    calls += 1
                if e["kind"] == "llm":
                    requests += 1
                tokens += e.get("in", 0) + e.get("cw", 0) + e.get("cr", 0) + e.get("out", 0)
                cost_total += e.get("cost", 0.0)
            a.update(
                start=mine[0]["t"],
                end=mine[-1]["t"],
                calls=calls,
                requests=requests,
                tokens=tokens,
                cost=round(cost_total, 4),
                outcome=classify_outcome(mine, self.last_agent_text.get(a["id"], "")),
            )
        agents = [a for a in self.agents if "start" in a]
        llm = [e for e in evs if e["kind"] == "llm"]
        prs = [dict(pr) for pr in self.prs_created]
        created_numbers = [pr["number"] for pr in prs]
        for pr in prs:
            pr["state"] = "open"
            for e in outcomes_by_number.get(pr["number"], []):
                if e.get("repo"):
                    if str(e["repo"]).lower() != str(pr["repo"]).lower():
                        continue  # same number in another repo: not this PR
                elif created_numbers.count(pr["number"]) != 1:
                    continue  # a repo-less outcome is only attributable when unambiguous
                pr["state"] = "merged" if e["kind"] == "pr_merge" else "closed"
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
            "totals": {
                "calls": sum(1 for e in evs if e["kind"] not in _NON_CALL_KINDS),
                "requests": len(llm),
                "userTurns": sum(1 for e in evs if e["kind"] == "user"),
                "subagents": len(agents) - 1 if agents else 0,
                "errors": sum(1 for e in evs if e.get("err")),
                "tokens": sum(e["in"] + e["cw"] + e["cr"] + e["out"] for e in llm),
                "costUsd": round(sum(e.get("cost", 0.0) for e in llm), 4),
                "filesTouched": len(self.files),
                "prsCreated": len(prs),
                "filesCreated": sum(1 for f in self.files.values() if f.get("op") == "create"),
                "filesDeleted": sum(1 for f in self.files.values() if f.get("op") == "delete"),
                **_signal_totals(evs),
                "tasks": len(tasks),
                "commits": kind_counts.get("commit", 0),
                "prsMerged": kind_counts.get("pr_merge", 0),
                "prsClosed": kind_counts.get("pr_close", 0),
                "prComments": kind_counts.get("pr_comment", 0),
                "ticketsCreated": action_counts.get(("ticket", "create"), 0),
                "ticketsUpdated": action_counts.get(("ticket", "update"), 0),
                "artifacts": kind_counts.get("artifact", 0),
                "skillsCreated": action_counts.get(("skill_write", "create"), 0),
                "skillsUpdated": action_counts.get(("skill_write", "update"), 0),
                "modelSwitches": kind_counts.get("model_switch", 0),
                "promptChars": sum(int(e.get("chars") or 0) for e in users),
                "promptImages": sum(int(e.get("images") or 0) for e in users),
                "promptUrls": sum(int(e.get("urls") or 0) for e in users),
            },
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


# ---------------------------------------------------------------- Claude Code
_URL_RE = re.compile(r"https?://[^\s<>\"')\]]+")


def _count_images(content: Any) -> int:
    """Image blocks in a prompt — a count only, never the image."""
    if not isinstance(content, list):
        return 0
    return sum(1 for x in content if isinstance(x, dict) and x.get("type") == "image")


def _user_text(content: Any) -> str | None:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        if any(isinstance(x, dict) and x.get("type") == "tool_result" for x in content):
            return None
        texts = [
            x["text"] for x in content
            if isinstance(x, dict) and x.get("type") == "text" and isinstance(x.get("text"), str)
        ]
        return " ".join(texts) if texts else None
    return None


def user_turn_text(rec: Any, agent_id: str = "main") -> str | None:
    """Prompt text of a Claude Code record that becomes a ``user`` event, else None.

    The single rule for "is this a user turn". Anything that answers None here
    contributes no ``user`` event, so it must not take a slot in anything
    indexed by turn either: task titles are looked up by ``firstTurn``, which
    counts *emitted* user events, and one extra entry shifts every later label.

    Args:
        rec: one decoded transcript record.
        agent_id: the agent the record is being read into; only ``main`` turns
            are emitted, subagent prompts never are.

    Returns:
        The prompt text (unstripped, as the event's ``chars`` counts it), or
        None for tool results, meta and compact-summary records, interruptions,
        harness-only turns, and records with no usable timestamp.
    """
    if not isinstance(rec, dict) or rec.get("type") != "user":
        return None
    if rec.get("isCompactSummary") or rec.get("isMeta") or agent_id != "main":
        return None
    if _parse_ts(rec.get("timestamp")) is None:
        return None
    msg = rec.get("message") if isinstance(rec.get("message"), dict) else {}
    text = _user_text(msg.get("content"))
    if text is None:
        return None
    stripped = text.lstrip()
    if not stripped or stripped.startswith("[Request interrupted") or stripped.startswith("<"):
        return None
    if "[SYSTEM NOTIFICATION" in stripped:
        return None
    return text


def user_turns(lines: Iterable[str]) -> list[tuple[int, dict[str, Any], str]]:
    """Every record of a Claude Code transcript that becomes a ``user`` event, in turn order.

    Turn ``k`` (1-based, as ``firstTurn`` counts it) is element ``k - 1``. The
    builder numbers turns after a stable sort of its events by timestamp, not in
    file order: a resumed session replays earlier prompts with their original
    timestamps, so file order would point every later turn at the wrong prompt.
    Anything indexed by turn (task titles, prompt images) must order the same way.

    Args:
        lines: raw transcript lines; ones that are not JSON are skipped.

    Returns:
        ``(line_no, record, text)`` per emitted turn, ``line_no`` being the
        0-based position of the record's line within ``lines``.
    """
    # Holds every user record (pasted images included) until the sort; keeping only
    # (timestamp, line_no) and re-reading records would cut memory on huge transcripts.
    turns: list[tuple[int, dict[str, Any], str]] = []
    for line_no, line in enumerate(lines):
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        text = user_turn_text(rec)
        if text is not None:
            turns.append((line_no, rec, text))
    # `user_turn_text` only accepts records with a parseable timestamp.
    turns.sort(key=lambda t: _parse_ts(t[1]["timestamp"]) or 0.0)
    return turns


def _tool_result_ids(path: Path, wanted: set[str]) -> set[str]:
    """Which of ``wanted`` have a ``tool_result`` anywhere in the transcript.

    Only used when a map was truncated: it separates "the result is past the cut"
    (``truncated``) from "no result was ever recorded" (``no_result``). Two cheap
    filters keep the pass near-free: lines without the ``tool_result`` marker are
    skipped before ``json.loads``, and so are lines that do not contain any wanted
    id in quoted form (a huge session usually has many results for other calls).
    """
    ids: set[str] = set()
    needles = [f'"{tid}"' for tid in wanted]
    if not needles:
        return ids
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"tool_result"' not in line:
                    continue
                if not any(n in line for n in needles):
                    continue
                try:
                    d = json.loads(line)
                except (ValueError, TypeError, RecursionError):
                    continue
                msg = d.get("message") if isinstance(d, dict) else None
                content = msg.get("content") if isinstance(msg, dict) else None
                if not isinstance(content, list):
                    continue
                for x in content:
                    if isinstance(x, dict) and x.get("type") == "tool_result":
                        tid = x.get("tool_use_id")
                        if isinstance(tid, str):
                            ids.add(tid)
                if len(ids) == len(wanted):
                    break
    except OSError:
        return set()
    return ids


def _read_claude_transcript(
    b: MapBuilder, path: Path, agent_id: str, child_links: dict[str, str]
) -> None:
    """One Claude Code JSONL (main or subagent) into events.

    LLM requests are keyed by message id: a streamed response spans several
    lines, so usage/stop reason come from the last line and content-derived
    metadata (thinking, tool-call count, text length) is summed across lines.
    Error text is read only to classify it (``classify_*``); it is never stored.
    """
    msgs: dict[str, dict[str, Any]] = {}
    pending: dict[str, dict[str, Any]] = {}
    tool_events: dict[str, dict[str, Any]] = {}  # tool_use id -> event; hook errors link back to it
    ready_ts: float | None = None  # when the agent last had new input (user turn / tool result)
    last_text = ""  # last assistant text block; only its length feeds classify_outcome, never stored
    with path.open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            # The event cap is a budget, not only a product limit: `add()` stops
            # appending at MAX_EVENTS, but parsing, classifying and shlex-splitting
            # the remaining lines still cost full price. Stop reading once the map
            # is truncated instead of paying for a map that can never grow.
            if b.truncated:
                break
            if not line.strip():
                # A blank line is layout, not missing input; counting it would make
                # `skippedLines` non-zero on clean transcripts.
                continue
            try:
                d = json.loads(line)
            except (ValueError, TypeError, RecursionError):
                # Deeply nested JSON raises RecursionError, not ValueError; one
                # hostile line must not take the session down (O-03).
                b.skipped_lines += 1
                continue
            if not isinstance(d, dict):
                b.skipped_lines += 1
                continue
            ts = _parse_ts(d.get("timestamp"))
            if ts is None:
                b.skipped_lines += 1
                continue
            msg = d.get("message") if isinstance(d.get("message"), dict) else {}
            content = msg.get("content")
            blocks = content if isinstance(content, list) else []
            typ = d.get("type")
            if typ == "system":
                sub = d.get("subtype")
                if sub == "compact_boundary":
                    cm = (
                        d.get("compactMetadata")
                        if isinstance(d.get("compactMetadata"), dict)
                        else {}
                    )
                    ev = {"kind": "compaction", "agent": agent_id}
                    for src, dst in (
                        ("trigger", "trigger"),
                        ("preTokens", "preTokens"),
                        ("postTokens", "postTokens"),
                        ("durationMs", "ms"),
                    ):
                        v = cm.get(src)
                        if isinstance(v, (int, float)) or (src == "trigger" and isinstance(v, str)):
                            ev[dst] = v if src == "trigger" else int(v)
                    b.add(ev, ts)
                elif sub == "model_refusal_fallback":
                    b.signal(
                        agent=agent_id,
                        source="llm",
                        err_class="refusal_fallback",
                        ts=ts,
                        retry=d.get("direction") == "retry",
                    )
                elif sub == "api_error" or (sub and "error" in str(sub)):
                    b.signal(
                        agent=agent_id,
                        source="llm",
                        err_class=classify_api_error(d.get("error"), _flat_text(d.get("content"))),
                        ts=ts,
                    )
                continue
            if typ == "attachment":
                att = d.get("attachment") if isinstance(d.get("attachment"), dict) else {}
                at = att.get("type")
                if at in ("hook_blocking_error", "hook_non_blocking_error"):
                    b.signal(
                        agent=agent_id,
                        source="hook",
                        err_class="hook_blocking" if at == "hook_blocking_error" else "hook_error",
                        ts=ts,
                        hook=_safe_label(att.get("hookName") or att.get("hookEvent") or "", 60) or None,
                        hookEvent=_safe_label(att.get("hookEvent") or "", 60) or None,
                        # The record's random id, so a local viewer can look the message up.
                        srcUuid=d["uuid"][:64] if isinstance(d.get("uuid"), str) else None,
                        _ref=tool_events.get(str(att.get("toolUseID"))),
                    )
                continue
            if typ == "user":
                if d.get("isCompactSummary"):
                    continue
                content = msg.get("content")
                text = _user_text(content)
                if (
                    text is not None
                    and not d.get("isMeta")
                    and text.lstrip().startswith("[Request interrupted")
                ):
                    b.signal(
                        agent=agent_id, source="orchestration", err_class="interrupted", ts=ts
                    )
                else:
                    turn = user_turn_text(d, agent_id)
                    if turn is not None:
                        b.add(
                            {
                                "kind": "user",
                                "agent": agent_id,
                                "chars": len(turn),
                                "images": _count_images(content),
                                "urls": len(_URL_RE.findall(turn)),
                            },
                            ts,
                        )
                        ready_ts = ts
                if isinstance(content, list):
                    for x in content:
                        if not isinstance(x, dict) or x.get("type") != "tool_result":
                            continue
                        ready_ts = ts
                        tid = x.get("tool_use_id")
                        if not isinstance(tid, str):
                            continue
                        ev = pending.pop(tid, None)
                        if ev is None:
                            continue
                        body = x.get("content")
                        ev["err"] = bool(x.get("is_error"))
                        if ev["err"]:
                            cls, code = classify_tool_error(_flat_text(body))
                            ev["errClass"] = cls
                            if code is not None:
                                ev["exitCode"] = code
                        ev["outBytes"] = (
                            len(json.dumps(body, ensure_ascii=False)) if body is not None else 0
                        )
                        if ev.get("_ts") is not None:
                            ev["dur"] = max(0, int((ts - ev["_ts"]) * 1000))
                        intent = ev.pop("_prIntent", None)
                        if intent:
                            hit = None if ev["err"] else _pr_from_url(_flat_text(body, 4000))
                            if hit and (
                                not intent.get("repo")
                                or hit["repo"].endswith(intent["repo"].split("/")[-1])
                            ):
                                ev["vcs"] = {
                                    "provider": hit["provider"],
                                    "action": "pr_create",
                                    "repo": hit["repo"],
                                    "number": hit["number"],
                                }
                                b.prs_created.append(
                                    {
                                        "provider": hit["provider"],
                                        "repo": hit["repo"],
                                        "number": hit["number"],
                                        "url": hit["url"],
                                        "_ev": ev,
                                    }
                                )
                            else:
                                # Optimistic action set at tool_event time didn't resolve to a
                                # real PR/MR URL: the command errored, or its output didn't
                                # contain one (e.g. `gh pr create --web`, a dry run).
                                ev["vcs"]["action"] = (
                                    "pr_create_failed" if ev["err"] else "pr_create_attempt"
                                )
                        b.resolve_outputs(ev, _flat_text(body, 20_000), ev["err"], ts)
                        res = d.get("toolUseResult")
                        if ev.get("kind") == "subagent" and isinstance(res, dict):
                            if res.get("agentId"):
                                child = "sa-" + str(res["agentId"])[:12]
                                ev["child"] = child
                                child_links[str(res["agentId"])] = child
                            status = str(res.get("status") or "")
                            if status in ("failed", "error", "killed", "cancelled"):
                                ev["err"] = True
                                ev.setdefault("errClass", "subagent_" + status)
                continue
            if typ == "assistant":
                if d.get("isApiErrorMessage"):
                    b.signal(
                        agent=agent_id,
                        source="llm",
                        err_class=classify_api_error(
                            d.get("error"), _flat_text(msg.get("content"))
                        ),
                        ts=ts,
                    )
                    continue
                # A non-string id cannot key `msgs`; a malformed line must not take
                # the whole session down (O-03).
                mid = msg.get("id") if isinstance(msg.get("id"), str) else None
                if mid and msg.get("model") != "<synthetic>":
                    m = msgs.get(mid)
                    if m is None:
                        latency = (
                            int((ts - ready_ts) * 1000)
                            if ready_ts is not None and ts >= ready_ts
                            else None
                        )
                        m = msgs[mid] = {
                            "ts": ts,
                            "model": msg.get("model"),
                            "usage": {},
                            "thinking": False,
                            "toolCalls": 0,
                            "textChars": 0,
                            "stop": None,
                            "latency": latency,
                        }
                    if isinstance(msg.get("usage"), dict):
                        # Counters must stay numeric; a malformed transcript has been
                        # seen with objects where token counts belong (O-03).
                        m["usage"] = {
                            k: v for k, v in msg["usage"].items()
                            if isinstance(v, (int, float)) and not isinstance(v, bool)
                        }
                    if msg.get("stop_reason"):
                        m["stop"] = str(msg["stop_reason"])[:32]
                    for c in blocks:
                        if not isinstance(c, dict):
                            continue
                        if c.get("type") in ("thinking", "redacted_thinking"):
                            m["thinking"] = True
                        elif c.get("type") == "text":
                            text = str(c.get("text") or "")
                            m["textChars"] += len(text)
                            if text.strip():
                                last_text = text
                        elif c.get("type") == "tool_use":
                            m["toolCalls"] += 1
                for c in blocks:
                    if not isinstance(c, dict) or c.get("type") != "tool_use":
                        continue
                    ev = b.tool_event(
                        tool=str(c.get("name") or "tool"),
                        inp=c.get("input") if isinstance(c.get("input"), dict) else {},
                        cwd=d.get("cwd"),
                        agent=agent_id,
                        ts=ts,
                    )
                    cid = c.get("id")
                    if isinstance(cid, str) and cid:
                        pending[cid] = ev
                        tool_events[cid] = ev
    for m in msgs.values():
        if not m["usage"]:
            continue
        b.llm_event(
            agent=agent_id,
            model=m["model"],
            usage=m["usage"],
            ts=m["ts"],
            meta={
                "stop": m["stop"],
                "thinking": m["thinking"],
                "toolCalls": m["toolCalls"],
                "textChars": m["textChars"],
                "latency": m["latency"],
            },
        )
    b.last_agent_text[agent_id] = last_text
    # A truncated map stopped reading before some results arrived. Those calls are
    # not "no_result" (the tool never failed), they are unknown; calls with no result
    # anywhere keep the old class. One marker-only pass over the file tells them apart.
    after_cut = _tool_result_ids(path, set(pending)) if (b.truncated and pending) else set()
    for tid, ev in pending.items():  # tool calls that never got a result (killed, interrupted, crash)
        if b.truncated and tid in after_cut:
            # The result exists past the cut. This is unknown, not an error: marking
            # it `err` would inflate totals.errors and flip the outcome for a call
            # that never failed. The class alone says why there is no result here.
            ev.setdefault("errClass", "truncated")
        else:
            ev["err"] = True
            ev.setdefault("errClass", "no_result")
        ev.pop("_prIntent", None)
        if (ev.get("vcs") or {}).get("action") == "pr_create":
            ev["vcs"]["action"] = "pr_create_failed"


def build_claude_code_map(
    transcript: Path,
    *,
    path_mode: str = "relative",
    hmac_key: bytes | None = None,
    cli_version: str = "",
    resolver: RepoResolver | None = None,
    tasks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a map for one Claude Code session file (plus its subagent transcripts)."""
    transcript = Path(transcript)
    b = MapBuilder(path_mode=path_mode, hmac_key=hmac_key, resolver=resolver)
    b.task_specs = tasks
    links: dict[str, str] = {}
    _read_claude_transcript(b, transcript, "main", links)
    launch_by_child = {e["child"]: e for e in b.events if e.get("child")}
    sub_dir = transcript.with_suffix("") / "subagents"
    if sub_dir.is_dir():
        for f in sorted(sub_dir.glob("agent-*.jsonl")):
            raw_id = f.stem[len("agent-") :]
            if raw_id.startswith("acompact-"):
                # Auto-compaction snapshots re-record parent API messages, not an agent's
                # work: a subagent would be fake and its llm events would double-count them.
                # The compaction call itself stays billed on the parent.
                continue
            aid = links.get(raw_id) or ("sa-" + raw_id[:12])
            sub_type, model = "general", ""
            meta = f.with_suffix(".meta.json")
            if meta.exists():
                try:
                    m = json.loads(meta.read_text(encoding="utf-8"))
                    sub_type = _safe_label(
                        m.get("agentType") or m.get("subagent_type") or sub_type, 40
                    ) or sub_type
                    model = _safe_label(m.get("model") or "", 60)
                except (ValueError, OSError):
                    pass
            launch = launch_by_child.get(aid)
            if launch is not None:
                sub_type = launch.get("subagentType", sub_type)
            b.agents.append(
                {
                    "id": aid,
                    "parent": "main",
                    "kind": "subagent",
                    "subagentType": sub_type,
                    **({"model": model} if model else {}),
                }
            )
            before = len(b.events)
            _read_claude_transcript(b, f, aid, {})
            for ev in b.events[before:]:
                child = ev.get("child")
                if child:
                    launch_by_child.setdefault(child, ev)
    doc = b.finish(
        session={
            "id": f"local:claude-code:{transcript.stem}",
            "agentTool": "claude-code",
            "cliVersion": cli_version,
            "role": _claude_role(transcript),
            "parentSessionId": None,
        }
    )
    launch_by_child = {}
    for e in doc["events"]:
        child = e.get("child")
        if child:
            launch_by_child.setdefault(child, e)
    for a in doc["agents"]:
        launch = launch_by_child.get(a["id"])
        if launch is not None:
            a["launchSeq"] = launch["seq"]
    return doc


def _claude_role(transcript: Path) -> str | None:
    """root / subagent / helper - the transcript's own classification, reused so the
    sidebar and the recorded facts can never disagree. ``None`` when it can't be read."""
    try:
        if transcript.stat().st_size > ROLE_READ_MAX_BYTES:
            return "root"  # classifying needs the whole file; a transcript this big is real work
        from ._claude_role import claude_subagent_transcript as _claude_subagent_transcript

        data = transcript.read_bytes()
        if _claude_subagent_transcript(data):
            return "subagent"
        return "root"
    except Exception:  # noqa: BLE001 — a role is metadata; never fail the map over it
        return None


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
        b.default_model = str((getattr(root, "attributes", {}) or {}).get("llm.model_name") or "")[
            :60
        ]
    for s in spans:
        attrs = getattr(s, "attributes", {}) or {}
        ts = _span_ts(getattr(s, "start_time", None))
        if s.span_id in turn_ids:
            prompt = attrs.get("input.value")
            if prompt:
                b.add(
                    {
                        "kind": "user",
                        "agent": "main",
                        "chars": len(str(prompt)),
                        "images": 0,
                        "urls": len(_URL_RE.findall(str(prompt))),
                    },
                    ts,
                )
            usage = {
                "input_tokens": attrs.get("llm.token_count.input_fresh") or 0,
                "cache_creation_input_tokens": attrs.get("llm.token_count.cache_write") or 0,
                "cache_read_input_tokens": attrs.get("llm.token_count.cache_read") or 0,
                "output_tokens": attrs.get("llm.token_count.completion") or 0,
            }
            # One request per turn even when the parser has no usage (Cursor stamps zeros).
            per_request = attrs.get("llm.requests")
            if isinstance(per_request, list) and per_request:
                # A producer whose turn batches several requests (ZCode) reports
                # each one, so `totals.requests` and the timeline keep their
                # documented per-request meaning instead of collapsing to one
                # lumped event per turn.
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
                continue
            events = attrs.get("llm.cost_events")
            b.llm_event(
                agent="main",
                model=attrs.get("llm.model_name"),
                usage=usage,
                ts=ts,
                aggregate=True,
                cost_events=events if isinstance(events, list) else None,
            )
            continue
        if getattr(s, "parent_id", None) not in turn_ids:
            continue
        raw = attrs.get("input.value")
        tool_name = str(attrs.get("tool.name") or s.name)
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
            stamped = attrs.get("file_path")
            if isinstance(stamped, str) and stamped:
                inp = {**inp, "file_path": stamped}
        ev = b.tool_event(
            tool=tool_name,
            inp=inp if isinstance(inp, dict) else {},
            cwd=attrs.get("cwd"),
            agent="main",
            ts=ts,
        )
        ev["err"] = getattr(s, "status_code", "") == "ERROR"
        end_ts = _span_ts(getattr(s, "end_time", None))
        if ts is not None and end_ts is not None and end_ts >= ts:
            ev["dur"] = int((end_ts - ts) * 1000)
        out = attrs.get("output.value")
        if out is not None:
            ev["outBytes"] = len(str(out))
        b.resolve_outputs(
            ev, str(out or "")[:20_000], ev["err"], end_ts if end_ts is not None else ts
        )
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
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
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
