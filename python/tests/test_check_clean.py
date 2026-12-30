"""The publish-time leak scanner flags leak shapes and passes placeholders."""

import importlib.util
from pathlib import Path

import pytest

_script = Path(__file__).resolve().parents[2] / "scripts" / "check_clean.py"
if not _script.is_file():
    pytest.skip("scripts/ is only in a repo checkout, not the sdist", allow_module_level=True)
_spec = importlib.util.spec_from_file_location("check_clean", _script)
check_clean = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_clean)


def test_flags_leak_shapes() -> None:
    assert "ticket id" in check_clean.scan_line("fixes ZZ" + "-123")
    assert "cross-repo PR ref" in check_clean.scan_line("see widgets" + "#1234")
    assert "personal home path" in check_clean.scan_line("/Users" + "/bob/project")
    assert "personal home path" in check_clean.scan_line("~/.claude/projects/-Users" + "-bob-app")
    assert "personal home path" in check_clean.scan_line("bobs" + "-MacBook-Pro.local")
    assert "real-looking email" in check_clean.scan_line("mail bob" + "@corp.io")


def test_placeholders_pass() -> None:
    for line in (
        "UTF-8 and SHA-256", "acme/app#1234", "ACME-42", "SESS-001", "/Users/you/x", "a@example.com",
        "-Users-ada-work-app", "adas-MacBook-Pro.local",
    ):
        assert check_clean.scan_line(line) == [], line


def test_git_files_uses_nul_delimited_paths(monkeypatch) -> None:
    seen: dict[str, object] = {}

    class Result:
        stdout = "a b.py\0dir/中文.md\0".encode()

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        return Result()

    monkeypatch.setattr(check_clean.subprocess, "run", fake_run)
    assert check_clean._git_files() == ["a b.py", "dir/中文.md"]
    assert "-z" in seen["cmd"]


def test_flags_windows_and_linux_personal_homes() -> None:
    for line in (
        "open " + r"C:\Users" + r"\bob\project",
        "C:/Users" + "/bob/project",
        r"c:\users" + r"\bob\file.txt",
        "log at /home" + "/bob/project/src",
        "cwd /home" + "/bob",
    ):
        assert "personal home path" in check_clean.scan_line(line), line


def test_placeholder_windows_and_linux_homes_pass() -> None:
    for line in (
        r"C:\Users" + r"\you\project",
        r"C:\Users" + r"\runner\repo",
        "C:/Users/ada/x",
        "/home/runner/work",
        "/home/user/x",
        "/home/username/x",
        "/homepage/x",
    ):
        assert check_clean.scan_line(line) == [], (line, check_clean.scan_line(line))
