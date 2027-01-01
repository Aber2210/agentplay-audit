#!/usr/bin/env python3
"""Build a synthetic on-disk store for browser-level extended E2E checks.

Writes 61 synthetic Claude Code sessions (one deliberately older target outside
the first 50 list rows) plus a 20,000-event map into a fresh store directory.
Only synthetic transcripts are generated; nothing reads real user home data.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "python" / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from agentplay import pipeline  # noqa: E402
from agentplay.store import Store  # noqa: E402

TARGET_STEM = "33333333-0000-0000-0000-999999999999"
BIG_ID = "local:claude-code:big20k-playback"


def build_store(out: Path) -> dict[str, str]:
    if out.exists():
        shutil.rmtree(out, ignore_errors=True)
    claude_dir = out / "claude_home" / ".claude"
    proj = claude_dir / "projects" / "-work-app"
    proj.mkdir(parents=True, exist_ok=True)
    os.environ["AGENTPLAY_CLAUDE_HOMES"] = str(claude_dir)
    os.environ["AGENTPLAY_NO_NETWORK"] = "1"

    stems = [f"33333333-0000-0000-0000-{i:012d}" for i in range(1, 61)] + [TARGET_STEM]
    for idx, stem in enumerate(stems):
        is_target = stem == TARGET_STEM
        ts = "2026-09-01T01:00:00Z" if is_target else f"2026-09-10T10:{idx % 60:02d}:00Z"
        prompt = "deep link target session unique prompt" if is_target else f"filler session number {idx + 1}"
        lines = [
            json.dumps({
                "type": "user", "timestamp": ts, "cwd": "/work/app", "sessionId": stem,
                "message": {"role": "user", "content": prompt},
            })
        ]
        rounds = 6 if is_target else 2
        for k in range(rounds):
            tid = f"r{idx}_{k}"
            sec = f"{(idx + k) % 55 + 1:02d}"
            base_ts = f"2026-09-01T01:01:{sec}Z" if is_target else f"2026-09-10T10:{sec}:01Z"
            end_ts = f"2026-09-01T01:01:{sec}Z" if is_target else f"2026-09-10T10:{sec}:02Z"
            lines.append(json.dumps({
                "type": "assistant", "timestamp": base_ts, "cwd": "/work/app", "sessionId": stem,
                "message": {
                    "id": f"m{idx}_{k}", "model": "claude-sonnet-5", "role": "assistant",
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                    "content": [{"type": "tool_use", "id": tid, "name": "Read",
                                 "input": {"file_path": f"/work/app/a{k}.py"}}],
                },
            }))
            lines.append(json.dumps({
                "type": "user", "timestamp": end_ts, "cwd": "/work/app", "sessionId": stem,
                "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid, "content": "ok"}]},
            }))
        lines.append(json.dumps({
            "type": "assistant", "timestamp": ts, "cwd": "/work/app", "sessionId": stem,
            "message": {
                "id": f"m{idx}_end", "model": "claude-sonnet-5", "role": "assistant",
                "usage": {"input_tokens": 10, "output_tokens": 8},
                "content": [{"type": "text", "text": "All done checking files."}],
            },
        }))
        (proj / f"{stem}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    store_base = out / "store"
    st = Store(store_base)
    rep = pipeline.build_all(agents={"claude-code"}, store=st)
    if rep.built != 61 or len(st.index) != 61:
        raise RuntimeError(f"expected 61 built sessions, got built={rep.built} failed={rep.failed} index={len(st.index)}")
    target_sid = next(
        sid for sid, r in st.index.items() if r.get("sessionTitle") == "deep link target session unique prompt"
    )
    if not target_sid.endswith(TARGET_STEM):
        raise RuntimeError(f"unexpected target session id: {target_sid}")

    events = []
    for i in range(20_000):
        base = {"seq": i, "t": i * 1000, "agent": "main", "err": False}
        if i in (1, 4, 7):
            events.append({**base, "kind": "edit", "tool": "Edit", "verb": "Edit", "cat": "file",
                           "targets": [{"file": 99, "touch": "edit"}]})
        elif i % 500 == 3:
            events.append({**base, "kind": "compaction", "trigger": "auto",
                           "preTokens": 100000, "postTokens": 20000})
        elif i % 20 == 0:
            events.append({**base, "kind": "user", "chars": 50})
        elif i % 20 == 1:
            events.append({**base, "kind": "llm", "model": "claude-sonnet-5",
                           "in": 1000, "out": 100, "cost": 0.01})
        elif i % 31 == 0:
            events.append({**base, "kind": "error", "err": True, "source": "tool", "errClass": "exit_code"})
        else:
            f = i % 80  # never file 99, which already has blind edits above
            touch = "edit" if i % 2 else "read"
            events.append({**base, "kind": "edit" if touch == "edit" else "read",
                           "tool": touch.capitalize(), "verb": touch.capitalize(), "cat": "file",
                           "targets": [{"file": f, "touch": touch}]})

    doc = {
        "schema": "agentplay/v1",
        "session": {
            "id": BIG_ID, "agentTool": "claude-code", "startedAt": "2026-09-10T12:00:00Z",
            "durationMs": 20_000_000, "models": ["claude-sonnet-5"],
            "pathMode": "relative", "outcome": "completed",
        },
        "totals": {"calls": 18_000, "requests": 1_000, "costUsd": 10.0, "tokens": 1_100_000},
        "repos": [{"id": "r0", "name": "playback-bench", "remote": "acme/playback-bench"}],
        "files": [
            {"id": i, "repo": "r0", "path": f"src/mod{i % 10}/f{i}.ts", "reads": 2, "edits": 2, "op": "modify"}
            for i in range(100)
        ],
        "agents": [{"id": "main", "parent": None, "kind": "main", "cost": 10.0, "calls": 18_000}],
        "events": events,
    }
    row = {
        "sessionId": BIG_ID,
        "sessionTitle": "Twenty thousand event playback map",
        "contentHash": "big20k-hash",
        "sourceMtime": 1_789_000_000.0,
        "startedAt": doc["session"]["startedAt"],
        "sessionDate": "2026-09-10",
        "agentTool": "claude-code",
        "role": "main",
        "calls": 18_000,
    }
    st.put(doc, row)
    st.save_index()

    meta = {
        "targetSid": target_sid,
        "bigId": BIG_ID,
        "storeBase": str(store_base),
        "claudeDir": str(claude_dir),
    }
    (out / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return meta


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True, help="output directory for synthetic store and meta.json")
    args = ap.parse_args()
    meta = build_store(args.out.resolve())
    print(json.dumps({"ok": True, "indexCount": 62, **meta}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
