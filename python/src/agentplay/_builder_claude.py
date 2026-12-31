"""Claude Code transcript -> session map reader.

Extracted from ``builder.py`` so the Claude-specific file reader lives in one
module; it shares record decoding and usage cleaning with the core span parser
via ``claude_common``, keeping the two Claude readers from drifting apart.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from ._builder_rules import (
    ROLE_READ_MAX_BYTES,
    RepoResolver,
    _flat_text,
    _parse_ts,
    _pr_from_url,
    _safe_label,
    classify_api_error,
    classify_tool_error,
    clean_compaction_trigger,
    clean_stop_reason,
    clean_uuid_label,
)
from ._core.ingestion.coding_agent.claude_common import decode_claude_line, numeric_usage

logger = logging.getLogger(__name__)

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
        rec = decode_claude_line(line)
        if rec is None:
            continue
        text = user_turn_text(rec)
        if text is not None:
            turns.append((line_no, rec, text))
    # `user_turn_text` only accepts records with a parseable timestamp.
    turns.sort(key=lambda t: _parse_ts(t[1]["timestamp"]) or 0.0)
    return turns


_TOOL_USE_ID_RE = re.compile(r'"tool_use_id"\s*:\s*"((?:[^"\\]|\\.)*)"')


def _tool_result_ids(path: Path, wanted: set[str]) -> set[str]:
    """Which of ``wanted`` have a ``tool_result`` anywhere in the transcript.

    Only used when a map was truncated: it separates "the result is past the cut"
    (``truncated``) from "no result was ever recorded" (``no_result``). Linear in
    file size: lines without ``tool_result`` are skipped, and other lines are
    scanned once in C by a single ``tool_use_id`` regex with O(1) set lookups (no
    O(needles x lines) substring loop). Candidate lines are then verified with
    ``json.loads`` so only real ``tool_result`` blocks contribute ids in ``wanted``.
    """
    ids: set[str] = set()
    if not wanted:
        return ids
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"tool_result"' not in line:
                    continue
                for match in _TOOL_USE_ID_RE.finditer(line):
                    raw_id = match.group(1)
                    if "\\" in raw_id:
                        try:
                            cand = json.loads(f'"{raw_id}"')
                        except ValueError:
                            continue
                    else:
                        cand = raw_id
                    if cand in wanted and cand not in ids:
                        break
                else:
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
                        if isinstance(tid, str) and tid in wanted:
                            ids.add(tid)
                if len(ids) >= len(wanted):
                    break
    except OSError:
        return set()
    return ids


def _read_claude_transcript(
    b: Any,
    path: Path,
    agent_id: str,
    child_links: dict[str, str],
    _info: dict[str, Any] | None = None,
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
    saw_sidechain = False
    saw_main_conv = False
    head_records: list[dict[str, Any]] = []
    complete = True
    with path.open(encoding="utf-8", errors="replace") as fh:
        for line_no, line in enumerate(fh):
            # The event cap is a budget, not only a product limit: `add()` stops
            # appending at MAX_EVENTS, but parsing, classifying and shlex-splitting
            # the remaining lines still cost full price. Stop reading once the map
            # is truncated instead of paying for a map that can never grow.
            if b.truncated:
                complete = False
                break
            if not line.strip():
                # A blank line is layout, not missing input; counting it would make
                # `skippedLines` non-zero on clean transcripts.
                continue
            d = decode_claude_line(line)
            if d is None:
                # Bad JSON, deeply nested JSON or a non-object line must not take
                # the session down (O-03).
                b.skipped_lines += 1
                continue
            if _info is not None:
                typ_d = d.get("type")
                if typ_d in ("user", "assistant"):
                    if d.get("isSidechain") is True:
                        saw_sidechain = True
                    else:
                        saw_main_conv = True
                if line_no < 4001:
                    head_records.append(d)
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
                    trig = clean_compaction_trigger(cm.get("trigger"))
                    if trig is not None:
                        ev["trigger"] = trig
                    for src, dst in (
                        ("preTokens", "preTokens"),
                        ("postTokens", "postTokens"),
                        ("durationMs", "ms"),
                    ):
                        v = cm.get(src)
                        if isinstance(v, (int, float)):
                            ev[dst] = int(v)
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
                        srcUuid=clean_uuid_label(d.get("uuid")),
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
                        m["usage"] = numeric_usage(msg["usage"])
                    m["stop"] = clean_stop_reason(msg.get("stop_reason"))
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
    if _info is not None:
        _info["role"] = "subagent" if (saw_sidechain and not saw_main_conv) else "root"
        _info["head_records"] = head_records
        _info["complete"] = complete


def build_claude_code_map(
    transcript: Path,
    *,
    path_mode: str = "relative",
    hmac_key: bytes | None = None,
    cli_version: str = "",
    resolver: RepoResolver | None = None,
    tasks: list[dict[str, Any]] | None = None,
    _pass_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a map for one Claude Code session file (plus its subagent transcripts)."""
    from .builder import MapBuilder

    transcript = Path(transcript)
    b = MapBuilder(path_mode=path_mode, hmac_key=hmac_key, resolver=resolver)
    b.task_specs = tasks
    links: dict[str, str] = {}
    main_info: dict[str, Any] = {}
    _read_claude_transcript(b, transcript, "main", links, _info=main_info)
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
    try:
        if transcript.stat().st_size > ROLE_READ_MAX_BYTES:
            role: str | None = "root"
        elif main_info.get("complete"):
            role = main_info.get("role")
        else:
            role = _claude_role(transcript)
    except Exception:  # a role is metadata; never fail the map over it
        logger.debug("claude role lookup failed", exc_info=True)
        role = None
    if _pass_info is not None:
        _pass_info["head_records"] = main_info.get("head_records", [])
        _pass_info["complete"] = bool(main_info.get("complete"))
    doc = b.finish(
        session={
            "id": f"local:claude-code:{transcript.stem}",
            "agentTool": "claude-code",
            "cliVersion": cli_version,
            "role": role,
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
    except Exception:  # a role is metadata; never fail the map over it
        logger.debug("_claude_role read failed", exc_info=True)
        return None


