"""Pure map-document serialization, hashing and index-summary helpers.

Kept independent of ``builder`` and ``store`` so both can share the exact same
functions without introducing a module dependency cycle.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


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


__all__ = ["canonical_bytes", "content_hash", "summary"]
