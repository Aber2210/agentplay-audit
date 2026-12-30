"""Global test isolation guard (autouse).

Every test runs with a private HOME / USERPROFILE / AGENTPLAY_HOME and network
disabled (`AGENTPLAY_NO_NETWORK=1`) so a test that forgets its own fixture never
reads or writes a developer's real agent homes or `~/.agentplay`, never inherits
machine-specific `AGENTPLAY_*_HOMES` / `COPILOT_HOME` overrides, and never makes
an outbound request. Materialize's process-wide `_warn_once` dedup set is reset
around each test so warning assertions cannot leak order-dependent state.

Tests that set their own env via `monkeypatch` or fixtures run AFTER this autouse
fixture, so their explicit overrides always win.
"""

from __future__ import annotations

import pytest

_HOME_ENV_VARS = (
    "COPILOT_HOME",
    "AGENTPLAY_CLAUDE_HOMES",
    "AGENTPLAY_CODEX_HOMES",
    "AGENTPLAY_CURSOR_HOMES",
    "AGENTPLAY_COPILOT_HOMES",
    "AGENTPLAY_COPILOT_VSCODE_HOMES",
    "AGENTPLAY_OPENCODE_HOMES",
    "AGENTPLAY_KIRO_HOMES",
    "AGENTPLAY_ANTIGRAVITY_HOMES",
    "AGENTPLAY_ZED_HOMES",
    "AGENTPLAY_WORKBUDDY_HOMES",
    "AGENTPLAY_ZCODE_HOMES",
    "AGENTPLAY_TRAE_HOMES",
    "AGENTPLAY_QODER_HOMES",
)


@pytest.fixture(autouse=True)
def _agentplay_isolated_env(tmp_path, monkeypatch):
    fake_home = tmp_path / "_isolated_home"
    fake_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    monkeypatch.setenv("AGENTPLAY_HOME", str(fake_home / ".agentplay"))
    monkeypatch.setenv("AGENTPLAY_NO_NETWORK", "1")
    for var in _HOME_ENV_VARS:
        monkeypatch.delenv(var, raising=False)

    from agentplay.materialize import _common as mat_common

    mat_common._reset_warnings_for_tests()
    try:
        yield
    finally:
        mat_common._reset_warnings_for_tests()
