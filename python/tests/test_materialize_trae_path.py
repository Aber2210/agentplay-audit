"""Workspace URI handling for the Trae materializer."""

from __future__ import annotations

import json
from pathlib import Path

from agentplay.materialize._trae import _trae_workspace_path


def test_posix_file_uri_keeps_its_root(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "workspace.json").write_text(
        json.dumps({"folder": "file:///Users/ada/proj"}), encoding="utf-8"
    )
    assert _trae_workspace_path(ws) == "/Users/ada/proj"


def test_windows_file_uri_strips_the_drive_leading_slash(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "workspace.json").write_text(
        json.dumps({"folder": "file:///C:/Users/ada/proj"}), encoding="utf-8"
    )
    assert _trae_workspace_path(ws) == "C:/Users/ada/proj"
