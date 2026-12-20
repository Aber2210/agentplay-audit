#!/usr/bin/env python3
"""Repeatable large-session parse benchmarks (standard library only).

Generates deterministic synthetic Claude Code and Codex transcripts in memory
(no disk, no network), times the parsers over a few runs and reports throughput.
``--check`` turns the medians into generous regression gates scaled to the
generated size, so a catastrophic slowdown fails while slow CI runners pass:

    python scripts/benchmark.py
    python scripts/benchmark.py --check --turns 600
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "python" / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from agentplay._core.ingestion.coding_agent._sources.local.parsers.claude_code import parse_claude_code  # noqa: E402
from agentplay._core.ingestion.coding_agent._sources.local.parsers.codex import parse_codex  # noqa: E402

START = datetime(2026, 9, 1, 10, 0, 0, tzinfo=UTC)
# Gates are ~10x slower than a laptop baseline, expressed per generated line so
# --turns changes them proportionally.
MAX_SECONDS_PER_LINE = 0.0015


def _ts(seconds: int) -> str:
    return (START + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_claude_code(turns: int) -> bytes:
    """One user turn + tool-call assistant + tool result + final assistant per turn."""
    lines: list[dict[str, Any]] = []
    for i in range(turns):
        base = i * 4
        session = "bench-claude"
        cwd = "/repo/bench"
        lines.append(
            {
                "type": "user",
                "uuid": f"u-{i}",
                "timestamp": _ts(base),
                "sessionId": session,
                "cwd": cwd,
                "version": "2.0.0",
                "message": {"role": "user", "content": f"Update module {i} and rerun its tests"},
            }
        )
        lines.append(
            {
                "type": "assistant",
                "uuid": f"a-{i}",
                "parentUuid": f"u-{i}",
                "timestamp": _ts(base + 1),
                "sessionId": session,
                "cwd": cwd,
                "requestId": f"req-{i}",
                "message": {
                    "id": f"msg-{i}",
                    "type": "message",
                    "role": "assistant",
                    "model": "claude-sonnet-4-5",
                    "content": [
                        {"type": "text", "text": "Applying the edit."},
                        {
                            "type": "tool_use",
                            "id": f"tool-{i}",
                            "name": "Edit",
                            "input": {
                                "file_path": f"src/mod{i % 200}.py",
                                "old_string": f"x = {i}",
                                "new_string": f"x = {i + 1}",
                            },
                        },
                    ],
                    "stop_reason": "tool_use",
                    "usage": {
                        "input_tokens": 1000 + (i % 500),
                        "output_tokens": 100,
                        "cache_creation_input_tokens": 50,
                        "cache_read_input_tokens": 500,
                    },
                },
            }
        )
        lines.append(
            {
                "type": "user",
                "uuid": f"r-{i}",
                "parentUuid": f"a-{i}",
                "timestamp": _ts(base + 2),
                "sessionId": session,
                "cwd": cwd,
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": f"tool-{i}",
                            "content": "The file has been updated.",
                        }
                    ],
                },
            }
        )
        lines.append(
            {
                "type": "assistant",
                "uuid": f"a-{i}-done",
                "parentUuid": f"r-{i}",
                "timestamp": _ts(base + 3),
                "sessionId": session,
                "cwd": cwd,
                "requestId": f"req-{i}-done",
                "message": {
                    "id": f"msg-{i}-done",
                    "type": "message",
                    "role": "assistant",
                    "model": "claude-sonnet-4-5",
                    "content": [{"type": "text", "text": "Done."}],
                    "stop_reason": "end_turn",
                    "usage": {"input_tokens": 500, "output_tokens": 20},
                },
            }
        )
    return ("\n".join(json.dumps(row, separators=(",", ":")) for row in lines) + "\n").encode()


def build_codex(turns: int) -> bytes:
    """One user turn + function call/output + token_count + assistant message per turn."""
    lines: list[dict[str, Any]] = []
    cumulative = 0
    for i in range(turns):
        base = i * 5
        lines.append(
            {
                "type": "session_meta",
                "timestamp": _ts(0),
                "payload": {"id": "bench-codex", "cwd": "/repo/bench"},
            }
        )
        lines.append(
            {
                "type": "response_item",
                "timestamp": _ts(base),
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": f"Fix failing test {i}"}],
                },
            }
        )
        lines.append(
            {
                "type": "turn_context",
                "timestamp": _ts(base + 1),
                "payload": {"model": "gpt-5-codex", "turn_id": f"turn-{i}", "cwd": "/repo/bench"},
            }
        )
        lines.append(
            {
                "type": "response_item",
                "timestamp": _ts(base + 2),
                "payload": {
                    "type": "function_call",
                    "name": "exec_command",
                    "call_id": f"call-{i}",
                    "arguments": json.dumps({"cmd": f"pytest tests/test_{i % 40}.py"}),
                },
            }
        )
        lines.append(
            {
                "type": "response_item",
                "timestamp": _ts(base + 3),
                "payload": {
                    "type": "function_call_output",
                    "call_id": f"call-{i}",
                    "output": "Process exited with code 0\n" + ("passed\n" * 8),
                },
            }
        )
        usage = {
            "input_tokens": 1000 + (i % 300),
            "cached_input_tokens": 400,
            "output_tokens": 120,
            "reasoning_output_tokens": 0,
            "total_tokens": 1120 + (i % 300),
        }
        cumulative += 1120 + (i % 300)
        lines.append(
            {
                "type": "event_msg",
                "timestamp": _ts(base + 4),
                "payload": {
                    "type": "token_count",
                    "info": {
                        "last_token_usage": usage,
                        "total_token_usage": {**usage, "total_tokens": cumulative},
                    },
                },
            }
        )
    return ("\n".join(json.dumps(row, separators=(",", ":")) for row in lines) + "\n").encode()


def measure(name: str, data: bytes, parse: Any, runs: int) -> dict[str, float]:
    timings: list[float] = []
    spans = 0
    for _ in range(runs):
        start = time.perf_counter()
        _trace, spans_list = parse(data, f"bench-{name}")
        timings.append(time.perf_counter() - start)
        spans = len(spans_list)
    assert spans > 0, f"{name} benchmark produced no spans"
    lines = data.count(b"\n")
    best, median = min(timings), statistics.median(timings)
    mb = len(data) / 1e6
    print(
        f"{name:6} lines={lines:5} bytes={mb:5.2f}MB spans={spans:5} "
        f"best={best * 1000:7.1f}ms median={median * 1000:7.1f}ms throughput={mb / median:5.1f}MB/s"
    )
    return {"lines": lines, "best": best, "median": median, "spans": spans}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--turns", type=int, default=600, help="synthetic turns per agent (default 600)")
    parser.add_argument("--runs", type=int, default=3, help="timed repetitions (default 3)")
    parser.add_argument("--check", action="store_true", help="fail when a median exceeds the per-line budget")
    args = parser.parse_args()
    if args.turns < 1 or args.runs < 1:
        parser.error("--turns and --runs must be positive")

    results = {
        "claude": measure("claude", build_claude_code(args.turns), parse_claude_code, args.runs),
        "codex": measure("codex", build_codex(args.turns), parse_codex, args.runs),
    }
    if args.check:
        failed = False
        for name, result in results.items():
            budget = result["lines"] * MAX_SECONDS_PER_LINE
            ok = result["median"] <= budget
            print(f"check {name}: median {result['median']:.3f}s <= budget {budget:.3f}s: {'ok' if ok else 'FAIL'}")
            failed = failed or not ok
        return 1 if failed else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
