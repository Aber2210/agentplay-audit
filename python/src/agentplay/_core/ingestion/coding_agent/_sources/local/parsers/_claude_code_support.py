"""Turn de-duplication, fallback billing and sanitising helpers for the Claude Code parser."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

from agentplay._core.claude_edit_evidence import call_edit_evidence
from agentplay._core.ingestion.coding_agent._sources._jsonl_utils import (
    SOURCE_HASH_KEY,
    drop_untyped,
    parse_dt,
    safe_parse_dt,
)
from agentplay._core.ingestion.coding_agent.spans import model_id_or_none

logger = logging.getLogger(__name__)


def _turn_index_for(at: datetime | None, turn_starts: list[datetime | None]) -> int:
    """1-based turn whose start is the latest at or before ``at``.

    A call before the first turn, or one whose turn has no clock, lands on
    turn 1; a call with no timestamp of its own lands on the last turn
    (subagent files are appended after the parent, so "latest" is the
    honest default). 0 when there are no turns at all.
    """
    if not turn_starts:
        return 0
    if at is None:
        return len(turn_starts)
    index = 1
    latest_start = None
    for i, started in enumerate(turn_starts, start=1):
        if (
            started is not None
            and started <= at
            and (latest_start is None or started > latest_start)
        ):
            index = i
            latest_start = started
    return index


def _merge_replayed_turns(turns: list[dict]) -> list[dict]:
    """Keep each original turn anchor and merge its replayed observations."""
    unique: dict[tuple[str, str], dict] = {}
    for turn in turns:
        user = turn.get("user")
        anchor = user if user is not None else turn["assistants"][0]
        key = (
            "user" if user is not None else "assistant",
            anchor.get("uuid") or anchor[SOURCE_HASH_KEY],
        )
        if key not in unique:
            unique[key] = turn
            continue
        original = unique[key]
        seen = {line[SOURCE_HASH_KEY] for line in original["assistants"]}
        for line in turn["assistants"]:
            if line[SOURCE_HASH_KEY] not in seen:
                original["assistants"].append(line)
                seen.add(line[SOURCE_HASH_KEY])
        for tool_id, result in turn["tool_results"].items():
            timestamp = turn["tool_result_timestamps"].get(tool_id)
            old_timestamp = original["tool_result_timestamps"].get(tool_id)
            if tool_id not in original["tool_results"] or (
                timestamp and (not old_timestamp or parse_dt(timestamp) >= parse_dt(old_timestamp))
            ):
                original["tool_results"][tool_id] = result
                original["tool_result_timestamps"][tool_id] = timestamp
    return list(unique.values())


def _message_key(line: dict) -> str:
    """Native message identity, with stable record identity for legacy records."""
    return line.get("message", {}).get("id") or line.get("uuid") or line[SOURCE_HASH_KEY]


def _fallback_iterations(line: dict) -> list | None:
    """Validate iteration evidence before choosing its accounting contract.

    Evidence that cannot be trusted is ignored (None), so the response keeps its
    top-level usage rather than aborting the session.
    """
    message = line.get("message", {})
    iterations = (message.get("usage") or {}).get("iterations")
    if iterations is None or iterations == []:
        return None
    if not isinstance(iterations, list) or not all(
        isinstance(item, dict) and isinstance(item.get("type"), str) and item["type"]
        for item in iterations
    ):
        logger.debug("ignoring malformed Claude usage iterations")
        return None
    for item in iterations:
        for field in (
            "input_tokens",
            "output_tokens",
            "cache_creation_input_tokens",
            "cache_read_input_tokens",
        ):
            value = (
                item.get(field)
                if field in {"input_tokens", "output_tokens"}
                else item.get(field, 0)
            )
            if type(value) is not int or value < 0:
                logger.debug("ignoring Claude usage iterations with a bad token count")
                return None
    if len(iterations) == 1 and iterations[0].get("model") in (None, message.get("model")):
        # Native ordinary responses carry one message iteration with model=null.
        # They retain the top-level streaming usage contract.
        return None
    # Any other shape means the response served more than one billed attempt —
    # a fallback after a refusal, or a side call such as an advisor iteration
    # whose tokens the top-level usage does not include. Per-attempt accounting
    # is the only contract that bills all of them. An iteration without a model
    # was served by the response's own model, so only a present one is checked.
    if not all(
        model_id_or_none(item["model"]) for item in iterations if item.get("model") is not None
    ):
        logger.debug("ignoring Claude usage iterations with a bad model")
        return None
    return iterations


def _expand_fallback_requests(requests: dict) -> dict:
    """Use per-attempt usage when fallback makes top-level usage serving-only.

    Anthropic's refusals-and-fallback billing contract bills each attempt that
    produced output. An earlier refusal with no output is not billed. Retain
    the original response's source/clock, and distinguish attempts by position.
    Preliminary streaming fragments must not also become a top-level charge.
    """
    expanded = {}
    for key, (turn_num, fragments) in requests.items():
        snapshots = [line for line in fragments if _fallback_iterations(line) is not None]
        if not snapshots:
            expanded[key] = (turn_num, fragments)
            continue
        for line in snapshots:
            message = line["message"]
            usage = message["usage"]
            iterations = usage["iterations"]
            for index, item in enumerate(iterations):
                refused = index < len(iterations) - 1 or message.get("stop_reason") == "refusal"
                if refused and item["output_tokens"] == 0:
                    continue
                attempt_key = f"{key}:iteration:{index}"
                attempt_usage = {**item}
                # Fallback messages never carry `server_tool_use` per iteration --
                # only the message-level `usage` has it. Same carry-forward as
                # speed/service_tier below, or a fallback response's web
                # search/fetch counts become 0 on the billed attempt.
                for field in ("speed", "service_tier", "server_tool_use"):
                    if (
                        field not in attempt_usage
                        and field in usage
                        and index == len(iterations) - 1
                    ):
                        attempt_usage[field] = usage[field]
                # Fallback configuration can override speed per attempt. The
                # serving model's mode cannot establish a prior attempt's price.
                if index < len(iterations) - 1 and "speed" not in attempt_usage:
                    attempt_usage["speed"] = "unknown"
                attempt = {
                    **line,
                    "requestId": f"{line['requestId']}:iteration:{index}"
                    if line.get("requestId")
                    else None,
                    "message": {
                        **message,
                        "id": attempt_key,
                        "model": item.get("model") or message.get("model"),
                        "usage": attempt_usage,
                    },
                }
                expanded.setdefault(attempt_key, (turn_num, []))[1].append(attempt)
    return expanded


def _fallback_tool_request_id(line: dict, request_id: str | None) -> str | None:
    """Point tools in a fallback response at the billed attempt they came from."""
    if not request_id:
        return None
    if ":iteration:" in request_id:
        return request_id
    iterations = _fallback_iterations(line)
    if not iterations:
        return request_id
    billed_indexes = []
    for index, item in enumerate(iterations):
        refused = (
            index < len(iterations) - 1 or line.get("message", {}).get("stop_reason") == "refusal"
        )
        if not (refused and item["output_tokens"] == 0):
            billed_indexes.append(index)
    if not billed_indexes:
        return request_id
    return f"{request_id}:iteration:{billed_indexes[-1]}"


def _tool_request_id(line: dict, msg_meta: dict, fallback: str | None) -> str | None:
    """Resolve a tool to the highest billed fallback attempt for its message."""
    prefix = f"{_message_key(line)}:iteration:"
    candidates = [entry for entry in msg_meta.items() if entry[0].startswith(prefix)]
    if candidates:
        _key, metadata = max(
            candidates,
            key=lambda entry: int(entry[0].rsplit(":iteration:", 1)[1]),
        )
        return metadata.get("request_id") or fallback
    return fallback


def _subagent_edit_calls(
    trace_id: str,
    turns: list[dict],
    main_lines: list[dict],
    sidechain_lines: list[dict],
    native_results: dict[str, dict | None],
) -> list[dict[str, Any]]:
    """Captured code edits made by Agent-tool subagents, in completion order.

    Deliberately NOT tool spans: every span-derived metric (tool counts, error
    rate, tool distribution) selects spans by ``tool.name`` and
    stays parent-only. These entries exist for code-authorship replay alone and
    are kept in a separate ``subagent_edit_calls`` array. Each keeps its
    own completion time, so it replays in its real order among the parent's
    edits even when the subagent ran in the background long after its spawning
    call returned.

    Args:
        trace_id: The session's trace id; turn ids derive from it.
        turns: The parent's turns, whose start times place each call.
        main_lines: Parent lines. A tool_use id recorded there with its
            successful result is already a parent tool span (Claude Code echoes
            some subagent lines into the parent), so it is skipped here rather
            than counted twice.
        sidechain_lines: Subagent lines (``isSidechain: true``).
        native_results: ``result_patches`` over the whole folded transcript.

    Returns:
        One dict per successful call with captured, non-empty evidence:
        ``turn_id``, ``tool_name``, ``subagent_id``, ``native_call_id``,
        ``started_at``/``completed_at`` (ISO, UTC), ``cwd``, ``input_value``
        (the same 2000-char input a tool span carries, for the input digest)
        and ``edit_evidence``. Ordered by completion time, then call id.
    """

    def blocks(line: dict, kind: str) -> list[dict]:
        message = line.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            return []
        return [b for b in content if isinstance(b, dict) and b.get("type") == kind]

    # An echoed call is the parent's only when the parent also recorded its
    # successful result; otherwise its span is unsuccessful and only the
    # sidechain carries the edit.
    parent_used = {b.get("id") for line in main_lines for b in blocks(line, "tool_use")}
    parent_calls = {
        b.get("tool_use_id")
        for line in main_lines
        for b in blocks(line, "tool_result")
        if b.get("tool_use_id") in parent_used and not b.get("is_error")
    }
    results: dict[str, tuple[dict, Any]] = {}
    for line in sidechain_lines:
        for block in blocks(line, "tool_result"):
            results[block.get("tool_use_id")] = (block, line.get("timestamp"))
    starts = [safe_parse_dt((turn.get("user") or {}).get("timestamp")) for turn in turns]
    calls: dict[str, tuple[datetime, dict[str, Any]]] = {}
    for line in sidechain_lines:
        for block in blocks(line, "tool_use"):
            call_id = block.get("id")
            if not isinstance(call_id, str) or not call_id:
                continue
            if call_id in parent_calls or call_id in calls or call_id not in results:
                continue
            result, result_at = results[call_id]
            completed = safe_parse_dt(result_at)
            if result.get("is_error") or completed is None or not line.get("agentId"):
                continue
            tool_name, tool_input = block.get("name"), block.get("input", {})
            evidence = call_edit_evidence(
                tool_name,
                tool_input,
                native_results.get(call_id),
                has_native=call_id in native_results,
                successful=True,
            )
            started = safe_parse_dt(line.get("timestamp"))
            turn_num = _turn_index_for(started or completed, starts)
            if evidence["status"] != "captured" or not evidence["edits"] or not turn_num:
                continue
            input_str = json.dumps(tool_input) if isinstance(tool_input, dict) else str(tool_input)
            calls[call_id] = (
                completed,
                {
                    "turn_id": f"{trace_id}:turn:{turn_num}",
                    "tool_name": tool_name,
                    "subagent_id": line["agentId"],
                    "native_call_id": call_id,
                    "started_at": started.astimezone(UTC).isoformat() if started else None,
                    "completed_at": completed.astimezone(UTC).isoformat(),
                    "cwd": line.get("cwd") or "",
                    "input_value": input_str[:2000],
                    "edit_evidence": evidence,
                },
            )
    ordered = sorted(calls.values(), key=lambda c: (c[0], c[1]["native_call_id"]))
    return [call for _, call in ordered]


def _billed_lines_by_turn(turns: list[dict], sidechains: list[dict]) -> dict[int, list[dict]]:
    """Assign all fragments of a request once, before summing any turn's usage."""
    requests: dict[str, tuple[int, list[dict]]] = {}
    for turn_num, lines in [
        *((i, turn["assistants"]) for i, turn in enumerate(turns, 1)),
        (0, sidechains),
    ]:
        for line in lines:
            if line.get("type") == "assistant":
                message = line.get("message", {})
                usage = message.get("usage") or {}
                if (
                    message.get("model") == "<synthetic>"
                    and not any(
                        usage.get(key, 0)
                        for key in (
                            "input_tokens",
                            "output_tokens",
                            "cache_creation_input_tokens",
                            "cache_read_input_tokens",
                        )
                    )
                    and not any((usage.get("cache_creation") or {}).values())
                    and not any((usage.get("server_tool_use") or {}).values())
                ):
                    # Harness markers retain their turn/content, but are not API
                    # requests. An unpriced marker would block the whole session's bill.
                    continue
                requests.setdefault(_message_key(line), (turn_num, []))[1].append(line)
    requests = _expand_fallback_requests(requests)
    starts = [safe_parse_dt((turn.get("user") or {}).get("timestamp")) for turn in turns]
    billed: dict[int, list[dict]] = {}
    for message_id, (turn_num, fragments) in requests.items():
        # One message id legitimately reaches this loop from SEVERAL files, so
        # only genuinely irreconcilable facts about the call may raise.
        # `LocalSource` folds a session's `subagents/agent-<id>.jsonl` files into
        # the parent transcript, and Claude Code writes the same assistant line
        # into every file it belongs to:
        #   * a subagent's own call lands in the parent (`isSidechain: false`,
        #     no `agentId`) AND in that subagent's file (`isSidechain: true`,
        #     its own `agentId`);
        #   * a call that spawns N subagents in parallel lands in the parent and
        #     in ALL N files, each stamping a DIFFERENT `agentId` — one billed
        #     call, N+1 copies, N distinct subagent ids.
        # Both shapes are duplication, not corruption: the copies share one
        # `message.id` and one `requestId`, and the token merge in
        # `parse_claude_code` is a per-message-id `max()` per component, so they
        # collapse to a single billed call exactly like streamed fragments do.
        # Raising on them ("parent ownership" / "subagent id") would abort the
        # WHOLE session's parse and drop every day it touched from the bill.
        # Model and request id still raise: those cannot legitimately differ
        # for one message id.
        metadata = {
            "model": {model_id_or_none(line.get("message", {}).get("model")) for line in fragments},
            "request id": {line.get("requestId") for line in fragments},
        }
        for field, values in metadata.items():
            if len(values - {None, ""}) > 1:
                raise ValueError(f"Conflicting {field} for Claude message {message_id}")
        # The parent transcript is authoritative for ownership: a call recorded
        # there belongs to the turn it was found in, and the subagent-file copies
        # are echoes. Only a call that appears NOWHERE but in sidechain files is
        # re-dated onto the turn that spawned it. `all` (not `any`) preserves
        # exactly what the old `fragments[0]` test did — parent turns are grouped
        # before sidechains above, so fragment 0 was the parent copy whenever one
        # existed — without depending on that ordering.
        if fragments and all(line.get("isSidechain") is True for line in fragments):
            instants = [safe_parse_dt(line.get("timestamp")) for line in fragments]
            at = min((instant for instant in instants if instant is not None), default=None)
            turn_num = _turn_index_for(at, starts)
        billed.setdefault(turn_num, []).extend(fragments)
    return billed


# Fields the parser indexes or hashes on, per record / per message / per content
# block / per usage dict. A newer or damaged transcript can retype any of them.
_LINE_STR_FIELDS = ("uuid", "requestId", "sessionId", "cwd", "version", "entrypoint")
_MESSAGE_STR_FIELDS = ("id", "model", "stop_reason")
_BLOCK_STR_FIELDS = ("type", "text", "id", "name", "tool_use_id")
_USAGE_COUNTS = (
    "input_tokens",
    "output_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
)


def _sanitize_usage(usage: dict) -> None:
    for key in _USAGE_COUNTS:
        if key in usage and type(usage[key]) is not int:
            del usage[key]
    for key in ("cache_creation", "server_tool_use"):
        nested = usage.get(key)
        if isinstance(nested, dict):
            for count in [k for k, v in nested.items() if type(v) is not int]:
                del nested[count]
        elif key in usage:
            del usage[key]


def _sanitize_line(line: dict) -> bool:
    """Drop wrong-typed fields from one record; False when the record is unreadable.

    A retyped value would raise deep inside the span build and lose the whole
    session, so it is removed (read as absent) instead.
    """
    drop_untyped(line, _LINE_STR_FIELDS, str)
    if "message" not in line:
        return True
    message = line["message"]
    if not isinstance(message, dict):
        return False
    drop_untyped(message, _MESSAGE_STR_FIELDS, str)
    drop_untyped(message, ("content",), (str, list))
    drop_untyped(message, ("usage",), dict)
    if "usage" in message:
        _sanitize_usage(message["usage"])
    if isinstance(message.get("content"), list):
        message["content"] = [b for b in message["content"] if isinstance(b, (dict, str))]
        for block in message["content"]:
            if isinstance(block, dict):
                drop_untyped(block, _BLOCK_STR_FIELDS, str)
    return True
