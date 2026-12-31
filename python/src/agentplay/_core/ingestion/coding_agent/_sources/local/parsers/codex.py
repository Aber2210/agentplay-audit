"""Parse OpenAI Codex JSONL sessions into the universal SpanData shape.

Codex's format differs from Claude Code's: lines are typed `session_meta`,
`response_item`, `event_msg`, and turns are bracketed by user
`response_item` messages with `input_text` content blocks. Token counts
arrive as native `token_usage_record` records or legacy `event_msg` lines
(`type=token_count`). Native response IDs survive display-counter resets.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import UTC, datetime

from agentplay._core.ingestion.coding_agent._paths import basename as path_basename
from agentplay._core.ingestion.coding_agent._sources._jsonl_utils import (
    safe_parse_dt,
    source_attrs,
)
from agentplay._core.ingestion.coding_agent._sources.local.parsers._codex_usage import (
    _native_usage_events,
    _parse_jsonl,
    _reasoning_tokens,
    _reject_unpriceable_components,
    _token_components,
    _token_usage,
    _total_only_usage,
)
from agentplay._core.ingestion.coding_agent.native_operations import (
    ProcessEvidence,
    literal_operations,
    literal_results,
    shell_result,
)
from agentplay._core.ingestion.coding_agent.produced import (
    creation_command_attributes,
    creation_output_attributes,
)
from agentplay._core.ingestion.coding_agent.spans import SpanData, TraceData, model_id_or_none
from agentplay._core.ingestion.coding_agent.tool_taxonomy import aliases_for

logger = logging.getLogger(__name__)

# Raw -> canonical tool names live in the shared table (tool_taxonomy.py).
_TOOL_ALIASES: dict[str, str] = aliases_for("codex")

# Codex tool calls arrive as two `response_item` payload types: regular
# `function_call` (JSON `arguments`) and `custom_tool_call` (freeform
# `input` — this is how `apply_patch` ships its patch text). Both pair with
# a `*_output` line via `call_id`, so both types must be matched or
# apply_patch spans are lost.
_TOOL_CALL_TYPES = ("function_call", "custom_tool_call")
_TOOL_OUTPUT_TYPES = ("function_call_output", "custom_tool_call_output")

# First `Process exited with code N` line in an exec-style output — the
# unified-exec header Codex prepends before the command's own `Output:`
# section. Full-line MULTILINE match so a stray substring inside the
# command's stdout can't trigger it, and `search` (first match) so the
# header verdict wins even when the output body echoes a similar line.
_RE_EXEC_EXIT_CODE = re.compile(r"^Process exited with code (\d+)$", re.MULTILINE)

# File headers inside an `apply_patch` body. The codex patch format brackets
# hunks with `*** Begin Patch` / `*** End Patch` and names each touched file
# on a `*** <Verb> File: <path>` header; renames add a `*** Move to: <dest>`
# line under the Update header. `Update File` and `Add File` are the forms
# seen in transcripts; `Delete File` / `Move to` are documented parts of the
# same grammar and matched for completeness. Full-line MULTILINE match so
# patch BODY lines that merely quote a header (e.g. an added doc line
# `+*** Update File: x`) can't inject phantom paths.
_RE_PATCH_FILE_HEADER = re.compile(
    r"^\*\*\* (?:(?:Update|Add|Delete) File|Move to): (.+?)\s*$", re.MULTILINE
)


def _apply_patch_input(patch_text: str) -> str:
    """Rewrite an apply_patch body into a JSON string with `file_path` and `patch` keys.

    The map builder parses `input.value` with `json.loads`: `file_ops` matches
    `*** Add/Update/Delete File` headers inside `patch` (or `input`), and
    `file_path` keeps a touched-file key visible to the builder's fallback. A
    `file_path` pair is written per file header before `patch` so the keys are
    not lost when `input.value` is capped at 2,000 characters.
    """
    paths = list(dict.fromkeys(_RE_PATCH_FILE_HEADER.findall(patch_text)))
    if not paths:
        return patch_text
    pairs = [f'"file_path": {json.dumps(p)}' for p in paths]
    pairs.append(f'"patch": {json.dumps(patch_text)}')
    return "{" + ", ".join(pairs) + "}"


_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def parse_codex(
    data: bytes,
    trace_id: str,
    user_id: str | None = None,
    project_name: str | None = None,
) -> tuple[TraceData, list[SpanData]]:
    """Parse a Codex JSONL file into a span tree."""
    lines = _parse_jsonl(data)
    if not lines:
        trace = TraceData(trace_id=trace_id, start_time=_EPOCH, end_time=_EPOCH)
        return trace, []

    # Session-level metadata. cwd, the native session id, and the CLI
    # version come from session_meta; the model name lives on
    # `turn_context` (session_meta only carries model_provider) —
    # reading only session_meta would leave `model_name` empty. Take the
    # first of each we see.
    model_name = ""
    cwd = ""
    agent_session_id = ""
    agent_version = ""
    for line in lines:
        payload = line.get("payload", {})
        ltype = line.get("type")
        if ltype == "session_meta":
            if not cwd:
                cwd = payload.get("cwd", "")
            if not agent_session_id:
                agent_session_id = payload.get("id", "") or ""
            if not agent_version:
                agent_version = payload.get("cli_version", "") or ""
        elif ltype == "turn_context" and not model_name:
            model_name = model_id_or_none(payload.get("model")) or ""
        if cwd and model_name and agent_session_id and agent_version:
            break

    if not project_name and cwd:
        project_name = path_basename(cwd)

    turns, native_ledger_rejected = _group_into_turns(lines)

    all_spans: list[SpanData] = []
    root_id = f"{trace_id}:root"

    all_timestamps = [dt for line in lines if (dt := safe_parse_dt(line.get("timestamp")))]
    if all_timestamps:
        session_start = min(all_timestamps)
        session_end = max(all_timestamps)
    else:
        session_start = _EPOCH
        session_end = session_start

    for turn_num, turn in enumerate(turns, 1):
        turn_id = f"{trace_id}:turn:{turn_num}"

        turn_start = safe_parse_dt(turn.get("start_ts")) or session_start
        turn_end = safe_parse_dt(turn.get("end_ts")) or turn_start

        total_prompt = turn.get("input_tokens", 0)
        total_completion = turn.get("output_tokens", 0)
        total_reasoning = turn.get("reasoning_tokens", 0)
        cache_read = turn.get("cache_read", 0)

        # Match the attribute shape Claude parsers use so consumers
        # read every agent consistently. Codex doesn't expose
        # cache_write - leave it zero.
        turn_span = SpanData(
            span_id=turn_id,
            trace_id=trace_id,
            parent_id=root_id,
            name=f"Turn {turn_num}",
            span_kind="CHAIN",
            status_code="OK",
            start_time=turn_start,
            end_time=turn_end,
            attributes={
                "input.value": turn.get("user_query", "")[:2000],
                # Session metadata is a fallback; individual calls retain
                # the working directory observed in their turn_context.
                "cwd": cwd or "",
                "llm.token_count.prompt": total_prompt,
                "llm.token_count.completion": total_completion,
                # Subset of total_completion, not additive -- see
                # `_reasoning_tokens`. Display-only; no consumer bills off it.
                "llm.token_count.reasoning": total_reasoning,
                "llm.token_count.cache_read": cache_read,
                "llm.token_count.cache_write": 0,
                "llm.token_count.input_fresh": max(0, total_prompt - cache_read),
                "prompt.chars": len(turn["user_query"]) if isinstance(turn.get("user_query"), str) else 0,
                "llm.text_chars": int(turn.get("text_chars") or 0),
                "llm.cost_events": turn["cost_events"],
                # Per-turn model — Codex can switch models mid-session; fall
                # back to the session model when a turn carries none.
                "llm.model_name": turn.get("model") or model_name,
            },
        )
        turn_span.attributes.update(source_attrs(turn.get("_src")))
        all_spans.append(turn_span)

        for tool in turn.get("tools", []):
            tool_start = safe_parse_dt(tool.get("start_ts")) or turn_start
            tool_end = safe_parse_dt(tool.get("end_ts")) or tool_start

            # Canonical name on both span name and `tool.name` — matching
            # cursor_store.py, which also doesn't keep the raw name; the
            # the tool distribution reads `tool.name`, so it shows the same
            # canonical vocabulary for every agent.
            tool_name = _TOOL_ALIASES.get(tool["name"], tool["name"])
            tool_span = SpanData(
                span_id=f"{trace_id}:tool:{tool['call_id']}",
                trace_id=trace_id,
                parent_id=turn_id,
                name=tool_name,
                span_kind="CHAIN",
                # `is_error` is decided from the untruncated output payload
                # when the matching `*_output` line lands (see
                # `_tool_output_is_error`); dangling calls carry no verdict
                # and remain UNSET.
                status_code=(
                    "UNSET"
                    if "is_error" not in tool or tool.get("provenance.capture") == "pending_process"
                    else "ERROR"
                    if tool.get("is_error")
                    else "OK"
                ),
                start_time=tool_start,
                end_time=tool_end,
                attributes={
                    "tool.name": tool_name,
                    "cwd": tool.get("cwd", ""),
                    "input.value": tool.get("input", "")[:2000],
                    **{
                        key: tool[key]
                        for key in (
                            "pr.create.provider",
                            "pr.create.repository",
                            "pr.create.requested_repository",
                            "pr.create.command_sha256",
                            "pr.create.output_url",
                            "pr.create.capture",
                            "provenance.capture",
                        )
                        if key in tool
                    },
                    "output.value": tool.get("output", "")[:2000],
                },
            )
            tool_span.attributes.update(source_attrs(tool.get("_src")))
            all_spans.append(tool_span)

    # Session-level model: the last model actually used in a turn (handles
    # mid-session switches), falling back to the first turn_context model.
    session_model = next((t["model"] for t in reversed(turns) if t.get("model")), model_name)

    root_span = SpanData(
        span_id=root_id,
        trace_id=trace_id,
        parent_id=None,
        name="Session",
        span_kind="CHAIN",
        status_code="OK",
        start_time=session_start,
        end_time=session_end,
        attributes={
            "user.id": user_id or "",
            "llm.model_name": session_model,
            "session.id": trace_id,
            "project.name": project_name or "",
            "harness.agent_session_id": agent_session_id,
            "harness.agent_version": agent_version,
        },
    )
    all_spans.insert(0, root_span)
    all_spans.extend(_compaction_spans(lines, trace_id, root_id))
    incomplete_turns = [turn for turn in turns if turn.get("usage_incomplete")]
    # native_ledger_rejected covers the case a rejected native ledger leaves no
    # turn to mark: e.g. token_usage_record lines with no matching legacy
    # event_msg usage, so the session-wide loss would otherwise go unrecorded.
    if incomplete_turns or native_ledger_rejected:
        root_span.attributes["llm.usage_complete"] = False
        root_span.attributes["llm.usage_state"] = "unknown_components"
        totals = [
            turn["reported_total_tokens"]
            for turn in incomplete_turns
            if "reported_total_tokens" in turn
        ]
        if totals:
            root_span.attributes["llm.reported_total_tokens"] = max(totals)

    trace = TraceData(
        trace_id=trace_id,
        start_time=session_start,
        end_time=session_end,
        spans=all_spans,
    )
    return trace, all_spans


def _compaction_spans(lines: list[dict], trace_id: str, root_id: str) -> list[SpanData]:
    """Codex rollout compaction records -> root-level compaction spans.

    Codex writes either a top-level ``type="compacted"`` record or an
    ``event_msg`` with ``payload.type="context_compacted"``; when both describe
    the same timestamp only one span is emitted.
    """
    from agentplay._core.ingestion.coding_agent._sources.local.parsers._common import (
        make_compaction_span,
    )

    out: list[SpanData] = []
    compacted_ts: set[object] = set()
    for line in lines:
        if line.get("type") != "compacted":
            continue
        ts = safe_parse_dt(line.get("timestamp"))
        if ts is None:
            continue
        compacted_ts.add(line.get("timestamp"))
        out.append(
            make_compaction_span(
                trace_id=trace_id, parent_id=root_id, start_time=ts, seq=len(out) + 1
            )
        )
    for line in lines:
        payload = line.get("payload")
        if (
            line.get("type") != "event_msg"
            or line.get("timestamp") in compacted_ts
            or not isinstance(payload, dict)
            or payload.get("type") != "context_compacted"
        ):
            continue
        ts = safe_parse_dt(line.get("timestamp"))
        if ts is not None:
            out.append(
                make_compaction_span(
                    trace_id=trace_id, parent_id=root_id, start_time=ts, seq=len(out) + 1
                )
            )
    return out


_CODEX_INJECTED_PREFIXES = (
    "<environment_context",
    "<user_instructions",
    "# AGENTS.md instructions",
)


def _is_codex_context_injection(text: object) -> bool:
    """Whether a user-role text block is one of Codex's own context envelopes.

    Narrow on purpose: users legitimately start Markdown prompts with ``# `` or
    paste ``<...>`` snippets, which must open turns just like any other prompt.
    """
    return isinstance(text, str) and text.startswith(_CODEX_INJECTED_PREFIXES)


def _record_turn_reply_text(turn: dict | None, text: object) -> None:
    """Accumulate non-text assistant reply length on a turn, deduping identical text.

    Codex transcripts repeat the same reply in both `response_item` and `event_msg`
    (`agent_message`); an in-memory content digest prevents double counting. Only
    the integer length and a private digest set are kept — never reply text.
    """
    if turn is None or not isinstance(text, str) or not text:
        return
    digests = turn.setdefault("_reply_digests", set())
    key = hashlib.blake2b(text.encode("utf-8"), digest_size=8).digest()
    if key in digests:
        return
    digests.add(key)
    turn["text_chars"] = int(turn.get("text_chars") or 0) + len(text)


def _group_into_turns(lines: list[dict]) -> tuple[list[dict], bool]:
    """Group Codex lines into turns keyed on user `response_item` messages.

    Codex turn boundary = a `response_item` with `role=user` carrying text that
    isn't one of Codex's context envelopes (`<environment_context>`,
    `<user_instructions>`, `# AGENTS.md instructions`). Tokens land on
    `event_msg` `token_count` lines and accumulate into the current turn.
    """
    turns: list[dict] = []
    current_turn: dict | None = None
    session_id = (
        next(
            (
                line.get("payload", {}).get("id")
                for line in lines
                if line.get("type") == "session_meta"
            ),
            "",
        )
        or ""
    )
    native_ledger_rejected = False
    try:
        native_events = _native_usage_events(lines)
    except ValueError as exc:
        # A vendor change to the native usage ledger must degrade the whole
        # session to the legacy token_count accounting path below, never abort
        # the transcript. Every turn and tool span still parses; only the more
        # precise native basis is lost for this session.
        native_ledger_rejected = True
        logger.debug(
            "session %s: native Codex usage ledger rejected (%s); falling back to legacy token_count accounting",
            session_id,
            exc,
        )
        native_events = None
    pending_native_events: dict[str, list[dict]] = {}
    emitted_native: set[str] = set()
    native_source_records = {
        source_attrs(line)["source.content_hash"]: line
        for line in lines
        if line.get("type") == "token_usage_record"
    }

    pending_calls: dict[str, dict] = {}  # call_id → pending function call
    processes = ProcessEvidence()

    # Session-wide counter minting synthetic call_ids for unpaired
    # `web_search_call` lines (they carry no call_id of their own).
    websearch_seq = 0

    prev_total_tokens: int | None = None
    prev_usage: tuple[int, int, int] | None = None
    seen_usage_records: set[str] = set()

    # Model active for the current turn. Codex emits a `turn_context` line
    # (with the model) before each turn and can switch models mid-session,
    # so we track the latest and stamp it on each turn.
    current_model = ""
    current_cwd = ""
    active_native_turn_id = ""

    for line in lines:
        line_type = line.get("type", "")
        payload = line.get("payload", {})
        ts = line.get("timestamp", "")

        if line_type in {"session_meta", "turn_context"}:
            observed_cwd = payload.get("cwd")
            if isinstance(observed_cwd, str) and observed_cwd:
                current_cwd = observed_cwd

        if line_type == "turn_context":
            model_id = model_id_or_none(payload.get("model"))
            active_native_turn_id = payload.get("turn_id") or ""
            if model_id:
                current_model = model_id
                # A context can precede the NEXT user message. Never relabel
                # already observed usage on the preceding turn with that model.
                if (
                    native_events is None
                    and current_turn is not None
                    and not current_turn["cost_events"]
                ):
                    current_turn["model"] = model_id
            continue

        if line_type == "response_item" and payload.get("role") == "user":
            content = payload.get("content", [])
            user_text = ""
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and block.get("type") == "input_text":
                    text = block.get("text", "")
                    if isinstance(text, str) and text and not _is_codex_context_injection(text):
                        user_text = text
                        break

            if user_text:
                if current_turn:
                    turns.append(current_turn)
                current_turn = {
                    "_src": line,  # the line that opened the turn
                    "user_query": user_text,
                    "start_ts": ts,
                    "end_ts": ts,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "reasoning_tokens": 0,
                    "cache_read": 0,
                    "tools": [],
                    "cost_events": [],
                    "model": current_model,
                    "_native_turn_id": active_native_turn_id,
                }

        elif line_type == "token_usage_record" and native_events is not None:
            event = native_events.get(source_attrs(line)["source.content_hash"])
            if event is not None and event["message_id"] not in emitted_native:
                emitted_native.add(event["message_id"])
                pending_native_events.setdefault(event["turn_id"], []).append(event)

        elif line_type == "event_msg":
            evt_type = payload.get("type", "")
            if evt_type == "agent_message":
                _record_turn_reply_text(current_turn, payload.get("message"))
            if evt_type == "user_message" and not current_turn:
                msg_text = payload.get("message")
                if isinstance(msg_text, str) and msg_text and not _is_codex_context_injection(msg_text):
                    current_turn = {
                        "_src": line,
                        "user_query": msg_text,
                        "start_ts": ts,
                        "end_ts": ts,
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "reasoning_tokens": 0,
                        "cache_read": 0,
                        "tools": [],
                        "cost_events": [],
                        "model": current_model,
                        "_native_turn_id": active_native_turn_id,
                    }
            elif evt_type == "token_count" and current_turn:
                if native_events is not None:
                    continue
                info = payload.get("info") or {}
                cum = info.get("total_token_usage") or {}
                last = info.get("last_token_usage") or {}
                if not cum and not last:
                    continue  # Rate-limit-only observation; no usage was reported.
                anchor = source_attrs(line)
                record_id = anchor["source.content_hash"]
                if record_id in seen_usage_records:
                    continue
                seen_usage_records.add(record_id)
                # Set only once this record's own cumulative figures have passed
                # every check that judges THEM, so the except below can move the
                # baseline forward without trusting a number that was itself the
                # problem. Leaving the baseline behind on an otherwise sound
                # record would make the next record's delta include the rejected
                # tokens and bill them twice; adopting the figures from a record
                # rejected BECAUSE its counter moved backwards or contradicted
                # itself would corrupt every turn after it. Neither is acceptable,
                # hence the narrow window.
                rejected_total: int | None = None
                rejected_cumulative: tuple[int, int, int] | None = None
                try:
                    cur_total = cum.get("total_tokens")
                    if cur_total is not None and (
                        isinstance(cur_total, bool)
                        or not isinstance(cur_total, int)
                        or cur_total < 0
                    ):
                        raise ValueError("Invalid Codex cumulative token count")
                    # Components only. The priceability refusal is deferred to
                    # just after the baseline is recorded below: a cache-write
                    # figure is well formed and its total is trustworthy, so
                    # raising here would hold the baseline at the previous
                    # record and make every later delta span two records.
                    cumulative = (
                        _token_components(cum)
                        if "input_tokens" in cum and not _total_only_usage(cum)
                        else None
                    )
                    if cur_total is not None and prev_total_tokens is not None:
                        if cur_total < prev_total_tokens:
                            # No inferred counter epochs. A decrease may be
                            # a reset or stale snapshot; hold capture for reconciliation.
                            raise ValueError("Codex cumulative usage moved backwards")
                        if cur_total == prev_total_tokens:
                            if (
                                cumulative is not None
                                and prev_usage is not None
                                and cumulative != prev_usage
                            ):
                                raise ValueError(
                                    "Codex repeated total has conflicting token components"
                                )
                            # Nothing to bill, but still something to say: a
                            # repeated total that carries an unpriceable
                            # component has shown us a cost we did not account
                            # for, and continuing quietly would let the session
                            # report a complete picture that is not complete.
                            # The baseline is untouched either way, the total
                            # has not moved.
                            _reject_unpriceable_components(cum)
                            continue
                    # Past this point the cumulative figures are trustworthy:
                    # well formed, not moving backwards, not contradicting a
                    # repeated total. Anything rejected from here on is a fault
                    # in `last`, in the delta, or in a component this parser
                    # cannot price, none of which impugns the running total.
                    rejected_total = cur_total
                    rejected_cumulative = cumulative
                    # Safe to refuse now: whatever happens next, the baseline
                    # moves to this record's own figures rather than staying on
                    # the one before it.
                    _reject_unpriceable_components(cum)
                    if _total_only_usage(cum) or _total_only_usage(last):
                        current_turn["usage_incomplete"] = True
                        if cur_total is not None:
                            current_turn["reported_total_tokens"] = cur_total
                        if not last or _total_only_usage(last):
                            if cur_total is not None:
                                prev_total_tokens = cur_total
                            prev_usage = cumulative
                            if ts:
                                current_turn["end_ts"] = ts
                            continue
                    basis = "last_token_usage"
                    if last:
                        usage = _token_usage(last)
                        reasoning = _reasoning_tokens(last, usage[2])
                        if cur_total is not None and prev_total_tokens is not None:
                            # The snapshot says the counter moved by exactly this
                            # much; the per-call components must add up to it or
                            # the billed figure disagrees with the vendor's own
                            # total. Same total definition as
                            # `_token_usage` (input incl. cached + output).
                            delta = cur_total - prev_total_tokens
                            if usage[0] + usage[2] != delta:
                                raise ValueError(
                                    "Codex last_token_usage disagrees with the cumulative delta"
                                )
                    elif cumulative is not None:
                        basis = "cumulative_delta"
                        # No per-call snapshot to read reasoning_output_tokens
                        # from here, only a running total with no matching
                        # prev-reasoning baseline tracked alongside prev_usage
                        # -- report 0 rather than fabricate a delta.
                        reasoning = 0
                        if prev_total_tokens is not None and prev_usage is None:
                            # A total-only prefix cannot provide a component delta.
                            # Establish this baseline for later observed increments.
                            current_turn["usage_incomplete"] = True
                            prev_total_tokens, prev_usage = cur_total, cumulative
                            continue
                        usage = tuple(
                            a - b for a, b in zip(cumulative, prev_usage or (0, 0, 0), strict=True)
                        )
                        if min(usage) < 0 or usage[1] > usage[0]:
                            # The total climbed, so `rejected_total` stays: that
                            # figure passed its own guards above. These components
                            # did not, and adopting them would measure every later
                            # delta against numbers this parser has just refused,
                            # rejecting the rest of the session off one bad record.
                            rejected_cumulative = None
                            raise ValueError("Codex cumulative components moved backwards")
                    else:
                        raise ValueError("Codex usage has no billed token components")
                    if cur_total is not None:
                        prev_total_tokens = cur_total
                    prev_usage = cumulative
                    in_t, cache_r, out_t = usage
                    if in_t or out_t:
                        if not ts:
                            raise ValueError("Codex billed usage has no timestamp")
                        current_turn["input_tokens"] += in_t
                        current_turn["output_tokens"] += out_t
                        current_turn["reasoning_tokens"] += reasoning
                        current_turn["cache_read"] += cache_r
                        current_turn["model"] = current_model
                        current_turn["cost_events"].append(
                            {
                                "timestamp": ts,
                                "request_id": None,
                                "message_id": f"codex-usage:{record_id}",
                                "model": current_model,
                                "input_tokens": in_t - cache_r,
                                "cache_read_tokens": cache_r,
                                "cache_write_5m_tokens": 0,
                                "cache_write_1h_tokens": 0,
                                "output_tokens": out_t,
                                "reasoning_tokens": reasoning,
                                "usage_basis": basis,
                                **anchor,
                            }
                        )
                except ValueError as exc:
                    # A vendor change to this one usage snapshot must not cost the
                    # whole transcript: lose this record's token accounting only,
                    # mark the turn's usage incomplete (same signal as a total-only
                    # export), and keep every other turn and tool span intact.
                    logger.debug(
                        "session %s record %s: Codex token_count usage rejected (%s); "
                        "marking turn usage incomplete and continuing",
                        session_id,
                        record_id,
                        exc,
                    )
                    current_turn["usage_incomplete"] = True
                    # Resync to whatever the vendor reported for THIS record, so
                    # the next record's delta starts from the right place. Only
                    # values that passed their own validation above are used; if
                    # the totals themselves were the unreadable part, the
                    # baseline stays put and the next record is judged against
                    # the last figure we could trust.
                    if rejected_total is not None:
                        prev_total_tokens = rejected_total
                    if rejected_cumulative is not None:
                        prev_usage = rejected_cumulative
                    continue

            if current_turn and ts:
                current_turn["end_ts"] = ts

        elif line_type == "response_item" and payload.get("type") == "message" and payload.get("role") == "assistant":
            content = payload.get("content")
            parts = [
                b["text"]
                for b in (content if isinstance(content, list) else [])
                if isinstance(b, dict) and b.get("type") in ("output_text", "text") and isinstance(b.get("text"), str)
            ]
            if parts:
                _record_turn_reply_text(current_turn, "\n".join(parts))

        elif line_type == "response_item" and payload.get("type") in _TOOL_CALL_TYPES:
            call_id = payload.get("call_id", "")
            name = payload.get("name", "unknown")
            if not isinstance(name, str) or not name:
                name = "unknown"
            # function_call carries JSON `arguments`; custom_tool_call
            # (apply_patch) carries the raw patch text under `input`.
            arguments = str(payload.get("arguments") or payload.get("input") or "")
            if name == "apply_patch":
                # Rewrite BEFORE truncation — paths must land in the
                # retained 2000-char prefix (see `_apply_patch_input`).
                arguments = _apply_patch_input(arguments)
            pending_calls[call_id] = {
                "_src": line,  # the line that requested the call
                "_owner_turn": current_turn,  # turn dict active when call was issued
                "call_id": call_id,
                "name": name,
                "input": arguments[:2000],
                "_operations": literal_operations(arguments) if name == "exec" else [],
                "provenance.capture": "unsupported_orchestration"
                if name == "exec"
                else "native_operation",
                "_arguments": arguments if name in {"exec_command", "write_stdin"} else "",
                **creation_command_attributes(arguments, name),
                "cwd": current_cwd,
                "output": "",
                "start_ts": ts,
                "end_ts": ts,
            }
            if current_turn and ts:
                current_turn["end_ts"] = ts

        elif line_type == "response_item" and payload.get("type") == "web_search_call":
            # Codex built-in browsing: a single completed line per action —
            # no call_id, no paired `*_output`. Emit a point-in-time tool
            # (start == end, empty output) parented to the current turn,
            # mirroring how the other parsers surface single-event tools
            # (Cursor's `web_search` rows also carry no separate result
            # event). The `action` dict is the whole input: `search`
            # carries `query`/`queries`, `open_page` a `url`,
            # `find_in_page` a `url` + `pattern`.
            if current_turn is not None:
                websearch_seq += 1
                current_turn["tools"].append(
                    {
                        "_src": line,  # the line that carried the search
                        "call_id": f"websearch:{websearch_seq}",
                        "name": "web_search_call",
                        "input": json.dumps(payload.get("action") or {})[:2000],
                        "output": "",
                        "start_ts": ts,
                        "end_ts": ts,
                        # Only an explicit `failed` status is failure
                        # evidence; completed calls report `completed`.
                        "is_error": payload.get("status") == "failed",
                    }
                )
                if ts:
                    current_turn["end_ts"] = ts

        elif line_type == "response_item" and payload.get("type") in _TOOL_OUTPUT_TYPES:
            call_id = payload.get("call_id", "")
            output = payload.get("output", "")
            pending = pending_calls.get(call_id)
            owner_turn = (pending.get("_owner_turn") if pending else None) or current_turn
            operations = pending.get("_operations", []) if pending else []
            results = literal_results(output, len(operations)) if operations else []
            if pending and results and owner_turn:
                for index, ((name, args), result) in enumerate(
                    zip(operations, results, strict=False)
                ):
                    arguments = args if isinstance(args, str) else json.dumps(args)
                    failed = _tool_output_is_error(json.dumps(result))
                    native = {
                        "_src": pending["_src"],
                        "call_id": f"{call_id}:op:{index}",
                        "name": name,
                        "provenance.capture": "literal_operation",
                        "input": arguments[:2000],
                        "cwd": args.get("workdir", pending["cwd"])
                        if isinstance(args, dict)
                        else pending["cwd"],
                        "start_ts": pending["start_ts"],
                        "end_ts": ts,
                        "output": json.dumps(result)[:2000],
                        "is_error": failed,
                        **creation_command_attributes(arguments, name),
                    }
                    native.update(
                        creation_output_attributes(
                            result,
                            native.get("pr.create.provider"),
                            native.get("pr.create.repository"),
                        )
                    )
                    processes.observe(native, args, result)
                    owner_turn["tools"].append(native)
                pending_calls.pop(call_id)
                if ts:
                    owner_turn["end_ts"] = ts
                continue
            if isinstance(output, list):
                output = "\n".join(
                    block["text"]
                    for block in output
                    if isinstance(block, dict)
                    and block.get("type") in {"text", "input_text", "output_text"}
                    and isinstance(block.get("text"), str)
                )
            if call_id in pending_calls:
                pending_calls[call_id].update(
                    creation_output_attributes(
                        output,
                        pending_calls[call_id].get("pr.create.provider"),
                        pending_calls[call_id].get("pr.create.repository"),
                    )
                )
                pending_calls[call_id]["output"] = str(output)[:2000]
                # Decide failure on the FULL payload, before truncation —
                # apply_patch's JSON output carries `metadata.exit_code`
                # after a potentially long `output` text, so a truncated
                # string would no longer parse.
                pending_calls[call_id]["is_error"] = _tool_output_is_error(output)
                pending_calls[call_id]["end_ts"] = ts
                try:
                    args = json.loads(pending_calls[call_id].get("_arguments") or "null")
                    result = shell_result(output)
                except (ValueError, TypeError, RecursionError):
                    pass
                else:
                    if isinstance(result, dict):
                        processes.observe(pending_calls[call_id], args, result)
                target_turn = pending_calls[call_id].get("_owner_turn") or current_turn
                if target_turn is not None:
                    target_turn["tools"].append(pending_calls.pop(call_id))
                    if ts:
                        target_turn["end_ts"] = ts

        elif current_turn and ts:
            current_turn["end_ts"] = ts

    # Flush calls that never got an output onto the turn that ISSUED them (not
    # the last turn, which may have opened after an interrupted call); only fall
    # back to current_turn when no issuing turn was active for that call.
    for call in list(pending_calls.values()):
        owner_turn = call.get("_owner_turn") or current_turn
        if owner_turn is not None:
            owner_turn["tools"].append(call)
    if current_turn:
        turns.append(current_turn)

    turns_by_native_id = {
        turn["_native_turn_id"]: turn for turn in turns if turn.get("_native_turn_id")
    }
    for native_turn_id, events in pending_native_events.items():
        target = turns_by_native_id.get(native_turn_id)
        if target is None:
            target = {
                "_src": native_source_records[events[0]["source.content_hash"]],
                "user_query": "",
                "start_ts": events[0]["timestamp"],
                "end_ts": events[-1]["timestamp"],
                "input_tokens": 0,
                "output_tokens": 0,
                "reasoning_tokens": 0,
                "cache_read": 0,
                "tools": [],
                "cost_events": [],
                "model": events[0]["model"],
                "_native_turn_id": native_turn_id,
            }
            turns.append(target)
            turns_by_native_id[native_turn_id] = target
        for event in events:
            target["input_tokens"] += event["input_tokens"] + event["cache_read_tokens"]
            target["cache_read"] += event["cache_read_tokens"]
            target["output_tokens"] += event["output_tokens"]
            target["reasoning_tokens"] += event["reasoning_tokens"]
            target["model"] = event["model"] or target["model"]
            target["cost_events"].append(event)
            target["start_ts"] = min(target["start_ts"], event["timestamp"])
            target["end_ts"] = max(target["end_ts"], event["timestamp"])

    return turns, native_ledger_rejected


def _tool_output_is_error(output: object) -> bool:
    """Best-effort failure detection on a Codex tool-call output payload.

    Same conservative semantics as `cursor_store._tool_result_is_error` /
    Claude Code's `is_error` flag: only clear failure evidence flips a tool
    span to ERROR; anything ambiguous stays OK. Codex never sets a failure
    status on the call line itself (`custom_tool_call.status` is
    `"completed"` even for rejected patches), so the output payload is the
    only signal. Recognized shapes:

    - exec-style plain text (`exec_command`/`write_stdin`): a
      `Process exited with code N` header line — nonzero N is a failure.
      Backgrounded processes (`Process running with session ID ...`) carry
      no header and stay OK.
    - `apply_patch` JSON (`{"output": ..., "metadata": {"exit_code": N}}`):
      nonzero `metadata.exit_code` is a failure; a truthy top-level
      `"error"` key too (mirrors cursor's `result.get("error")` check).
    - `apply_patch` plain text: the verifier's
      `apply_patch verification failed: ...` message is a failure.
    - MCP JSON dicts / image-block lists: no failure evidence — OK.

    Args:
        output: The `*_output` payload's `output` field, UNtruncated —
            usually a string, occasionally a list of content blocks.

    Returns:
        True only when the payload carries one of the failure shapes above.
    """
    if not isinstance(output, str) or not output:
        return False
    if output.startswith("apply_patch verification failed"):
        return True
    try:
        parsed = json.loads(output)
    except (json.JSONDecodeError, UnicodeDecodeError):
        parsed = None
    if isinstance(parsed, dict):
        if parsed.get("isError") is True:
            return True
        exit_code = parsed.get("exit_code")
        if type(exit_code) is int and exit_code != 0:
            return True
        metadata = parsed.get("metadata")
        if isinstance(metadata, dict):
            exit_code = metadata.get("exit_code")
            if isinstance(exit_code, int) and not isinstance(exit_code, bool) and exit_code != 0:
                return True
        return bool(parsed.get("error"))
    m = _RE_EXEC_EXIT_CODE.search(output)
    return bool(m and m.group(1) != "0")


__all__ = ["parse_codex"]
