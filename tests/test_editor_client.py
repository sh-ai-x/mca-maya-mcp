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


import socket
import threading


def _start_stub_server(response_dict):
    """
    Start a background TCP server that accepts one connection, reads
    one newline-delimited request, and replies with response_dict.

    :param dict response_dict: JSON-RPC response to send back.
    :return: (port, thread) -- the bound port and the server thread.
    :rtype: tuple
    """
    server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server_sock.bind(("127.0.0.1", 0))
    port = server_sock.getsockname()[1]
    server_sock.listen(1)

    def _serve():
        conn, _ = server_sock.accept()
        with conn:
            conn.recv(4096)  # the request -- not inspected here
            conn.sendall((json.dumps(response_dict) + "\n").encode("utf-8"))
        server_sock.close()

    thread = threading.Thread(target=_serve, daemon=True)
    thread.start()
    return port, thread


def test_call_returns_result_on_success(tmp_path, monkeypatch):
    port, thread = _start_stub_server({"jsonrpc": "2.0", "result": {"ok": True}, "id": 1})
    discovery_path = tmp_path / "api_port.json"
    discovery_path.write_text(json.dumps({"port": port, "pid": os.getpid()}))
    monkeypatch.setattr(editor_client, "DISCOVERY_FILE", str(discovery_path))

    result = editor_client.call("some_method", {"x": 1})
    thread.join(timeout=2)
    assert result == {"ok": True}


def test_call_raises_editor_api_error_on_rpc_error(tmp_path, monkeypatch):
    port, thread = _start_stub_server(
        {"jsonrpc": "2.0", "error": {"message": "boom"}, "id": 1}
    )
    discovery_path = tmp_path / "api_port.json"
    discovery_path.write_text(json.dumps({"port": port, "pid": os.getpid()}))
    monkeypatch.setattr(editor_client, "DISCOVERY_FILE", str(discovery_path))

    with pytest.raises(editor_client.EditorApiError):
        editor_client.call("some_method")
    thread.join(timeout=2)


def test_call_raises_editor_not_running_on_connection_refused(tmp_path, monkeypatch):
    discovery_path = tmp_path / "api_port.json"
    # Bind-and-close to get a port number that's very likely free, then
    # don't listen on it -- connecting should be refused.
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    free_port = probe.getsockname()[1]
    probe.close()

    discovery_path.write_text(json.dumps({"port": free_port, "pid": os.getpid()}))
    monkeypatch.setattr(editor_client, "DISCOVERY_FILE", str(discovery_path))

    with pytest.raises(editor_client.EditorNotRunning):
        editor_client.call("some_method")


import re


def test_run_capture_script_returns_result_value(tmp_path, monkeypatch):
    monkeypatch.setattr(editor_client, "_RESULT_DIR", str(tmp_path))

    written_scripts = []

    def _fake_call(method, params):
        assert method == "execute_in_dcc"
        full_script = params["code"]
        written_scripts.append(full_script)
        # Simulate Maya running the script: find the result file path
        # the wrapper embedded, and write a success result to it --
        # exactly what the real Maya-side exec would do.
        match = re.search(r"'([^']+mcp_result_[^']+\.json)'", full_script)
        result_path = match.group(1)
        with open(result_path, "w") as f:
            json.dump({"success": True, "result": "aGVsbG8="}, f)
        return {"success": True}

    monkeypatch.setattr(editor_client, "call", _fake_call)

    value = editor_client.run_capture_script("# pretend maya code")
    assert value == "aGVsbG8="


def test_run_capture_script_raises_on_maya_side_error(tmp_path, monkeypatch):
    monkeypatch.setattr(editor_client, "_RESULT_DIR", str(tmp_path))

    def _fake_call(method, params):
        match = re.search(r"'([^']+mcp_result_[^']+\.json)'", params["code"])
        result_path = match.group(1)
        with open(result_path, "w") as f:
            json.dump({"success": False, "error": "Outliner panel not found"}, f)
        return {"success": True}

    monkeypatch.setattr(editor_client, "call", _fake_call)

    with pytest.raises(editor_client.EditorApiError, match="Outliner panel not found"):
        editor_client.run_capture_script("# pretend maya code")


def test_run_capture_script_times_out_if_no_result_file(tmp_path, monkeypatch):
    monkeypatch.setattr(editor_client, "_RESULT_DIR", str(tmp_path))
    monkeypatch.setattr(editor_client, "_RESULT_POLL_MAX_WAIT_SECS", 0.3)
    monkeypatch.setattr(editor_client, "call", lambda method, params: {"success": True})

    with pytest.raises(editor_client.EditorApiError, match="Timed out"):
        editor_client.run_capture_script("# pretend maya code")


def test_run_capture_script_uses_unique_filenames(tmp_path, monkeypatch):
    monkeypatch.setattr(editor_client, "_RESULT_DIR", str(tmp_path))
    seen_paths = []

    def _fake_call(method, params):
        match = re.search(r"'([^']+mcp_result_[^']+\.json)'", params["code"])
        result_path = match.group(1)
        seen_paths.append(result_path)
        with open(result_path, "w") as f:
            json.dump({"success": True, "result": "x"}, f)
        return {"success": True}

    monkeypatch.setattr(editor_client, "call", _fake_call)

    editor_client.run_capture_script("# a")
    editor_client.run_capture_script("# b")
    assert seen_paths[0] != seen_paths[1]
