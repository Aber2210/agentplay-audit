"""Tests for `agentplay cache status` and `agentplay cache clear`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentplay import cli


def _fake_status(agent: str | None = None) -> dict:
    agents = {
        "claude-code": {"files": 1, "bytes": 1024 * 1024},
        "codex": {"files": 3, "bytes": 2048},
    }
    if agent is not None:
        if agent not in agents:
            raise ValueError(f"unknown agent {agent}")
        agents = {agent: agents[agent]}
    return {"cacheRoot": str(Path("root") / "cache"), "agents": agents}


def test_cache_status_human_output(monkeypatch, capsys) -> None:
    calls: list[str | None] = []

    def fake(base=None, *, agent=None):
        calls.append(agent)
        return _fake_status(agent)

    monkeypatch.setattr("agentplay.store.cache_status", fake, raising=False)
    assert cli.main(["cache", "status"]) == 0
    assert calls == [None]
    out = capsys.readouterr().out
    assert "claude-code" in out and "codex" in out
    assert "1.00 MB" in out and "2.0 KB" in out
    assert "3 file(s)" in out and "1 file(s)" in out


def test_cache_status_agent_filter_and_json(monkeypatch, capsys) -> None:
    def fake(base=None, *, agent=None):
        return _fake_status(agent)

    monkeypatch.setattr("agentplay.store.cache_status", fake, raising=False)
    assert cli.main(["cache", "status", "--agent", "codex", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert list(data["agents"]) == ["codex"]
    assert data["agents"]["codex"] == {"files": 3, "bytes": 2048}


def test_cache_status_invalid_agent_value_error_exits_2(monkeypatch, capsys) -> None:
    def fake(base=None, *, agent=None):
        raise ValueError("bad agent name")

    monkeypatch.setattr("agentplay.store.cache_status", fake, raising=False)
    assert cli.main(["cache", "status", "--agent", "not-an-agent"]) == 2
    err = capsys.readouterr().err
    assert "agentplay: invalid --agent" in err


def test_cache_clear_without_scope_refuses_and_never_calls_store(monkeypatch, capsys) -> None:
    called: list = []

    def fake_clear(base=None, *, agent=None):
        called.append(agent)
        return {"cacheRoot": "x", "cleared": [], "bytesFreed": 0}

    monkeypatch.setattr("agentplay.store.clear_cache", fake_clear, raising=False)
    assert cli.main(["cache", "clear"]) == 2
    assert called == []
    err = capsys.readouterr().err
    assert "--agent" in err and "--all" in err


@pytest.mark.parametrize(
    ("argv", "expected_agent"),
    [
        (["cache", "clear", "--agent", "codex"], "codex"),
        (["cache", "clear", "--all"], None),
    ],
)
def test_cache_clear_scopes(monkeypatch, capsys, argv, expected_agent) -> None:
    calls: list = []

    def fake_clear(base=None, *, agent=None):
        calls.append(agent)
        return {"cacheRoot": str(Path("root") / "cache"), "cleared": ["codex"], "bytesFreed": 4096}

    monkeypatch.setattr("agentplay.store.clear_cache", fake_clear, raising=False)
    assert cli.main(argv) == 0
    assert calls == [expected_agent]
    out = capsys.readouterr().out
    assert "codex" in out and "4.0 KB" in out and "4096" in out


def test_cache_clear_json_output(monkeypatch, capsys) -> None:
    payload = {"cacheRoot": str(Path("root") / "cache"), "cleared": ["codex"], "bytesFreed": 123}

    def fake_clear(base=None, *, agent=None):
        return payload

    monkeypatch.setattr("agentplay.store.clear_cache", fake_clear, raising=False)
    assert cli.main(["cache", "clear", "--agent", "codex", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == payload


def test_cache_clear_agent_and_all_mutually_exclusive(monkeypatch, capsys) -> None:
    called: list = []
    monkeypatch.setattr(
        "agentplay.store.clear_cache",
        lambda *a, **kw: called.append(1),
        raising=False,
    )
    with pytest.raises(SystemExit) as exc:
        cli.main(["cache", "clear", "--agent", "codex", "--all"])
    assert exc.value.code == 2
    assert called == []
    capsys.readouterr()


def test_cache_clear_invalid_agent_value_error_exits_2(monkeypatch, capsys) -> None:
    def fake_clear(base=None, *, agent=None):
        raise ValueError("unsupported agent")

    monkeypatch.setattr("agentplay.store.clear_cache", fake_clear, raising=False)
    assert cli.main(["cache", "clear", "--agent", "bogus"]) == 2
    assert "agentplay: invalid --agent" in capsys.readouterr().err


def test_cache_clear_os_error_exits_1_via_main_handler(monkeypatch, capsys) -> None:
    def fake_clear(base=None, *, agent=None):
        raise OSError("disk busy")

    monkeypatch.setattr("agentplay.store.clear_cache", fake_clear, raising=False)
    assert cli.main(["cache", "clear", "--agent", "codex"]) == 1
    assert "agentplay:" in capsys.readouterr().err


def test_cache_clear_real_integration_preserves_maps_and_account(tmp_path, monkeypatch) -> None:
    """Unmocked store.cache_status / clear_cache against an isolated AGENTPLAY_HOME."""
    monkeypatch.setenv("AGENTPLAY_HOME", str(tmp_path))
    cache_file = tmp_path / "cache" / "claude-code" / "nested" / "a.jsonl"
    cache_file.parent.mkdir(parents=True)
    cache_file.write_text('{"decoded": true}\n', encoding="utf-8")
    other_cache = tmp_path / "cache" / "codex" / "b.jsonl"
    other_cache.parent.mkdir(parents=True)
    other_cache.write_text('{"other": true}\n', encoding="utf-8")
    map_file = tmp_path / "maps" / "x.json"
    map_file.parent.mkdir(parents=True)
    map_file.write_text('{"schema": "agentplay/v1"}', encoding="utf-8")
    account_file = tmp_path / "account.json"
    account_file.write_text('{"keep": true}', encoding="utf-8")

    # status must be read-only
    assert cli.main(["cache", "status", "--agent", "claude-code", "--json"]) == 0
    assert cache_file.exists()

    assert cli.main(["cache", "clear", "--agent", "claude-code"]) == 0
    assert not cache_file.exists()
    assert other_cache.exists(), "clearing one agent must not remove another agent's cache"
    assert map_file.is_file() and account_file.is_file()

    assert cli.main(["cache", "clear", "--all", "--json"]) == 0
    assert not other_cache.exists()
    assert map_file.is_file() and account_file.is_file()
    assert map_file.read_text(encoding="utf-8") == '{"schema": "agentplay/v1"}'
    assert account_file.read_text(encoding="utf-8") == '{"keep": true}'
