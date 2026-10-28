import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from mca_maya_mcp import editor_client


def test_read_discovery_missing_file_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(editor_client, "DISCOVERY_FILE", str(tmp_path / "nope.json"))
    with pytest.raises(editor_client.EditorNotRunning):
        editor_client.read_discovery()


def test_read_discovery_stale_pid_raises(tmp_path, monkeypatch):
    discovery_path = tmp_path / "api_port.json"
    # A PID essentially guaranteed not to exist.
    discovery_path.write_text(json.dumps({"port": 12345, "pid": 999999999}))
    monkeypatch.setattr(editor_client, "DISCOVERY_FILE", str(discovery_path))
    with pytest.raises(editor_client.EditorNotRunning):
        editor_client.read_discovery()


def test_read_discovery_valid_file_returns_port_and_pid(tmp_path, monkeypatch):
    discovery_path = tmp_path / "api_port.json"
    # Use our own PID -- guaranteed to be alive for the duration of the test.
    discovery_path.write_text(json.dumps({"port": 54321, "pid": os.getpid()}))
    monkeypatch.setattr(editor_client, "DISCOVERY_FILE", str(discovery_path))
    result = editor_client.read_discovery()
    assert result == {"port": 54321, "pid": os.getpid()}
