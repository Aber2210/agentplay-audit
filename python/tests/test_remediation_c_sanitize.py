"""Tests for scripts/sanitize_fixture.py (synthetic secrets only, no real home reads)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "sanitize_fixture.py"


def _run_sanitizer(*args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["AGENTPLAY_NO_NETWORK"] = "1"
    env.pop("PYTHONPATH", None)
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        check=False,
    )


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--agent", "claude-code"],
        ["--agent", "claude-code", "--out", "out-only"],
        ["--input", "in.jsonl", "--out", "out-only"],
    ],
)
def test_missing_required_args_exit_2(argv) -> None:
    proc = _run_sanitizer(*argv)
    assert proc.returncode == 2


def test_unknown_agent_and_missing_input_do_not_scan_defaults(tmp_path) -> None:
    out_dir = tmp_path / "out"
    p_unknown = _run_sanitizer("--agent", "unknown-agent", "--input", str(tmp_path), "--out", str(out_dir))
    assert p_unknown.returncode == 2
    assert not out_dir.exists()

    p_missing = _run_sanitizer("--agent", "claude-code", "--input", str(tmp_path / "nope.jsonl"), "--out", str(out_dir))
    assert p_missing.returncode == 1
    assert not out_dir.exists()


def test_jsonl_and_json_redaction_and_manifest(tmp_path) -> None:
    user_name = "alice_" + "k9"
    win_sep = chr(92)
    win_home = "C:" + win_sep + "Users" + win_sep + user_name + win_sep + "project"
    posix_home = "/" + "Users" + "/" + user_name + "/project"
    linux_home = "/" + "home" + "/" + user_name + "/code"

    sk_secret = "sk-" + "a1B2c3" * 6
    gh_secret = "ghp_" + "Z9y8X7w6" * 5
    aws_secret = "AKIA" + "ABCDEFGH12345678"
    slack_secret = "xoxb-" + "1234567890abcdef"
    bearer_secret = "t0k3n1234567890abcd"
    pem_secret = (
        "-----BEGIN " + "PRIVATE " + "KEY-----\n"
        "fake-private-key-body-98765\n"
        "-----END " + "PRIVATE " + "KEY-----"
    )
    personal_email = "alice.smith@" + "personal-mail.net"

    rows = [
        {
            "type": "user",
            "cwd": win_home,
            "api_key": "raw-api-key-123456",
            "token": "raw-token-abcdef",
            "authorization": "Bearer " + bearer_secret,
            "message": {
                "content": f"Edit {win_home}{win_sep}a.py, {posix_home}/b.py and {linux_home}/c.py; "
                           f"keys: {sk_secret} {gh_secret} {aws_secret} {slack_secret} mail {personal_email}",
            },
        },
        {
            "type": "assistant",
            "file_path": posix_home + "/a.py",
            "text": f"{pem_secret}\ncontact {personal_email} or dev@example.com",
            "nested": [{"path": "safe/relative.py", "keep": "中文保留"}],
        },
        {"type": "summary", "note": f"aws {aws_secret} gh {gh_secret}"},
    ]
    in_dir = tmp_path / "inputs"
    in_dir.mkdir()
    src_jsonl = in_dir / "session.jsonl"
    src_jsonl.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    src_json = in_dir / "meta.json"
    src_json.write_text(json.dumps([{"cwd": posix_home, "api_key": "nested-key"}, {"ok": True}]), encoding="utf-8")
    (in_dir / "ignore.txt").write_text(f"do not copy {sk_secret}", encoding="utf-8")

    out_dir = tmp_path / "out"
    stamp = "2026-12-31T00:00:00Z"
    proc = _run_sanitizer(
        "--agent", "claude-code",
        "--input", str(in_dir),
        "--out", str(out_dir),
        "--version", "2.1.0-test",
        "--timestamp", stamp,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout

    out_jsonl = out_dir / "session.jsonl"
    out_json = out_dir / "meta.json"
    assert out_jsonl.is_file() and out_json.is_file()
    assert not (out_dir / "ignore.txt").exists(), "non-json/.jsonl inputs must not be copied"

    combined = (out_jsonl.read_text(encoding="utf-8") + out_json.read_text(encoding="utf-8"))
    for forbidden in (
        sk_secret, gh_secret, aws_secret, slack_secret, bearer_secret, pem_secret,
        personal_email, user_name, "raw-api-key-123456", "raw-token-abcdef",
    ):
        assert forbidden not in combined, f"secret or identifier leaked: {forbidden!r}"

    clean_rows = [json.loads(line) for line in out_jsonl.read_text(encoding="utf-8").splitlines()]
    assert len(clean_rows) == 3
    # Structure and key names preserved; redacted field values replaced in place.
    assert clean_rows[0]["api_key"] == "[REDACTED]"
    assert clean_rows[0]["token"] == "[REDACTED]"
    assert str(clean_rows[0]["cwd"]).startswith("<HOME>")
    assert str(clean_rows[1]["file_path"]).startswith("<HOME>")
    assert clean_rows[1]["nested"][0]["path"] == "safe/relative.py"
    assert clean_rows[1]["nested"][0]["keep"] == "中文保留"
    assert "dev@example.com" in clean_rows[1]["text"]

    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["manifestVersion"] == 1
    assert manifest["generator"] == "scripts/sanitize_fixture.py"
    assert manifest["agentTool"] == "claude-code"
    assert manifest["sourceCliVersion"] == "2.1.0-test"
    assert manifest["synthetic"] is False
    assert manifest["sanitized"] is True
    assert isinstance(manifest["sanitizationRules"], list) and manifest["sanitizationRules"]
    assert manifest["createdAtUtc"] == stamp

    by_path = {entry["path"]: entry for entry in manifest["files"]}
    assert set(by_path) == {"session.jsonl", "meta.json"}
    for rel, expected_records in (("session.jsonl", 3), ("meta.json", 2)):
        blob = (out_dir / rel).read_bytes()
        entry = by_path[rel]
        assert entry["sha256"] == hashlib.sha256(blob).hexdigest()
        assert entry["bytes"] == len(blob)
        assert entry["records"] == expected_records


def test_refuses_overwrite_without_force_then_force_allows(tmp_path) -> None:
    src = tmp_path / "in.jsonl"
    src.write_text('{"cwd": "ok"}\n', encoding="utf-8")
    out_dir = tmp_path / "out"
    first = _run_sanitizer("--agent", "codex", "--input", str(src), "--out", str(out_dir), "--timestamp", "2026-12-31T00:00:00Z")
    assert first.returncode == 0
    before = (out_dir / "in.jsonl").read_bytes()

    src.write_text('{"cwd": "changed"}\n', encoding="utf-8")
    second = _run_sanitizer("--agent", "codex", "--input", str(src), "--out", str(out_dir))
    assert second.returncode == 1
    assert "overwrite" in second.stderr.lower()
    assert (out_dir / "in.jsonl").read_bytes() == before

    third = _run_sanitizer(
        "--agent", "codex", "--input", str(src), "--out", str(out_dir), "--force",
    )
    assert third.returncode == 0
    assert (out_dir / "in.jsonl").read_bytes() != before
    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["sourceCliVersion"] is None  # omitted --version defaults to null


def test_max_text_chars_truncates_after_redaction(tmp_path) -> None:
    sk_secret = "sk-" + "z" * 40
    src = tmp_path / "in.jsonl"
    src.write_text(json.dumps({"text": "prefix " + sk_secret + " tail"}) + "\n", encoding="utf-8")
    out_dir = tmp_path / "out"
    proc = _run_sanitizer(
        "--agent", "claude-code", "--input", str(src), "--out", str(out_dir), "--max-text-chars", "10"
    )
    assert proc.returncode == 0
    val = json.loads((out_dir / "in.jsonl").read_text(encoding="utf-8"))["text"]
    assert sk_secret not in val
    assert val.endswith("...[truncated]")


def test_malformed_jsonl_line_is_still_redacted_and_emitted_as_valid_json(tmp_path) -> None:
    sk_secret = "sk-" + "q" * 40
    src = tmp_path / "in.jsonl"
    src.write_text("not json at all " + sk_secret + "\n", encoding="utf-8")
    out_dir = tmp_path / "out"
    proc = _run_sanitizer("--agent", "claude-code", "--input", str(src), "--out", str(out_dir))
    assert proc.returncode == 0
    lines = (out_dir / "in.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    decoded = json.loads(lines[0])
    assert isinstance(decoded, str) and sk_secret not in decoded
