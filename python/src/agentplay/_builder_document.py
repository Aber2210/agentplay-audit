"""Document-assembly helpers for ``builder.MapBuilder.finish``.

Split from the builder's orchestration so the pure aggregation steps —
timeline numbering/file counters, agent summaries, PR state resolution and
totals computation — have one explicit home and stay independent of the
event stream construction.
"""

from __future__ import annotations

from typing import Any

from ._builder_outputs import _signal_totals, classify_outcome
from ._builder_rules import _NON_CALL_KINDS


def number_events(evs: list[dict[str, Any]], files: dict[str, dict[str, Any]]) -> float | None:
    """Assign ``t``/``seq`` to events, fold target touches into `files`, return t0."""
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
                f = files[key]
                f[{"read": "reads", "edit": "edits", "hit": "hits"}[tg["touch"]]] += 1
                if f["first"] is None:
                    f["first"] = i
                if tg.get("op"):
                    f["op"] = tg["op"]
    for e in evs:
        ref = e.pop("_ref", None)
        if ref is not None and "seq" in ref:
            e["ref"] = ref["seq"]
    return t0


def prune_created_prs(prs_created: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Attach each created PR to its event seq; drop PRs whose event was truncated."""
    kept: list[dict[str, Any]] = []
    for pr in prs_created:
        ev_ref = pr.pop("_ev")
        if "seq" in ev_ref:
            pr["seq"] = ev_ref["seq"]
            kept.append(pr)
    return kept


def summarize_agents(
    agents: list[dict[str, Any]],
    evs: list[dict[str, Any]],
    last_agent_text: dict[str, str],
) -> tuple[list[dict[str, Any]], dict[str, int], dict[tuple[str, Any], int]]:
    """Per-agent stats/outcomes plus event kind/action counts; returns active agents."""
    by_agent: dict[str, list[dict[str, Any]]] = {}
    kind_counts: dict[str, int] = {}
    action_counts: dict[tuple[str, Any], int] = {}
    for e in evs:
        by_agent.setdefault(e["agent"], []).append(e)
        kind = e["kind"]
        kind_counts[kind] = kind_counts.get(kind, 0) + 1
        if kind in ("ticket", "skill_write"):
            action_counts[(kind, e.get("action"))] = (
                action_counts.get((kind, e.get("action")), 0) + 1
            )
    for a in agents:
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
            outcome=classify_outcome(mine, last_agent_text.get(a["id"], "")),
        )
    return [a for a in agents if "start" in a], kind_counts, action_counts


def resolve_prs(
    prs_created: list[dict[str, Any]], evs: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Copy created PRs and derive each one's open/merged/closed state from outcomes."""
    prs = [dict(pr) for pr in prs_created]
    created_numbers = [pr["number"] for pr in prs]
    outcomes_by_number: dict[Any, list[dict[str, Any]]] = {}
    for e in evs:
        if e["kind"] in ("pr_merge", "pr_close"):
            outcomes_by_number.setdefault(e.get("number"), []).append(e)
    for pr in prs:
        pr["state"] = "open"
        for e in outcomes_by_number.get(pr["number"], []):
            if e.get("repo"):
                if str(e["repo"]).lower() != str(pr["repo"]).lower():
                    continue  # same number in another repo: not this PR
            elif created_numbers.count(pr["number"]) != 1:
                continue  # a repo-less outcome is only attributable when unambiguous
            pr["state"] = "merged" if e["kind"] == "pr_merge" else "closed"
    return prs


def aggregate_totals(
    evs: list[dict[str, Any]],
    *,
    llm: list[dict[str, Any]],
    agents: list[dict[str, Any]],
    prs: list[dict[str, Any]],
    files: dict[str, dict[str, Any]],
    tasks: list[dict[str, Any]],
    users: list[dict[str, Any]],
    kind_counts: dict[str, int],
    action_counts: dict[tuple[str, Any], int],
) -> dict[str, Any]:
    """The map's top-level ``totals`` block."""
    return {
        "calls": sum(1 for e in evs if e["kind"] not in _NON_CALL_KINDS),
        "requests": len(llm),
        "userTurns": sum(1 for e in evs if e["kind"] == "user"),
        "subagents": len(agents) - 1 if agents else 0,
        "errors": sum(1 for e in evs if e.get("err")),
        "tokens": sum(e["in"] + e["cw"] + e["cr"] + e["out"] for e in llm),
        "costUsd": round(sum(e.get("cost", 0.0) for e in llm), 4),
        "filesTouched": len(files),
        "prsCreated": len(prs),
        "filesCreated": sum(1 for f in files.values() if f.get("op") == "create"),
        "filesDeleted": sum(1 for f in files.values() if f.get("op") == "delete"),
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
    }
