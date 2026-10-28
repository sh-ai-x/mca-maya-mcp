# mca-maya-mcp Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a standalone MCP server that lets Claude Code / Codex CLI capture Maya's viewport, Maya's Outliner panel, and MCA Editor's Output panel text, on demand, by talking to MCA Editor's already-running Editor API.

**Architecture:** A stdio MCP server (`python -m mca_maya_mcp`) with three tools. It discovers MCA Editor's Editor API port via `api_port.json`, sends JSON-RPC requests over a local TCP socket, and for the two screenshot tools, has Maya run a small Python snippet (via the existing `execute_in_dcc` method) that captures a PNG and writes it to a temp result file, which the server then polls and reads — matching the result-retrieval pattern MCA Editor's own bundled `mcp_maya_server.py` already uses for the same reason (`execute_in_dcc`'s direct response does not reliably carry return values).

**Tech Stack:** Python 3.10+, the `mcp` SDK (same package MCA Editor's bundled server uses), stdlib only otherwise (`socket`, `json`, `tempfile`, `base64`, `ctypes` for the Windows PID liveness check).

**Spec:** `docs/superpowers/specs/2026-10-28-mca-maya-mcp-design.md`

## Global Constraints

- Discovery file: `~/Documents/mca_preferences/MCAEditor/api_port.json` on Windows/macOS, `$XDG_CONFIG_HOME/mca_preferences/MCAEditor/api_port.json` (default `~/.config/...`) on Linux.
- Connect to `127.0.0.1` only — never a remote host.
- Timeouts: 5.0s connect, 10.0s first-read, 0.2s idle-read (copied from MCA Editor's proven adapter constants, not re-derived).
- No fallback to Maya's raw `commandPort` — Editor API only. If it's unavailable, fail with a clear message, don't try anything else.
- Shared result-file directory: `tempfile.gettempdir() / "mca_mcp_results"` (matches the convention MCA Editor's own `mcp_maya_server.py` uses, so both could coexist on the same machine without colliding on temp file naming schemes).
- Result file poll: 0.1s interval, 15.0s max wait (same values as `mcp_maya_server.py`'s `DEFERRED_POLL_INTERVAL`/`DEFERRED_MAX_WAIT`).

## Review Focus

- MCA Editor not running (no discovery file) → every tool must return a clear text error naming the fix, never hang or raise an unhandled exception out of the MCP transport. Pinned in Task 1 (`read_discovery` missing-file test) and Task 5 (tool-level error-wrapping test).
- Discovery file present but its PID is dead (stale from a crashed/previous Maya session) → must be detected before attempting a connection, not surfaced as a confusing connection-refused error. Pinned in Task 1 (`read_discovery` stale-pid test).
- Outliner panel not open (`MQtUtil.findControl("outlinerPanel1")` returns None) → the Maya-side `RuntimeError` must come back as a readable text error, not an opaque "capture failed" with no detail. Pinned in Task 3 (`run_capture_script` propagates the Maya-side error message test).
- A capture's base64 payload is truncated or corrupt (network hiccup, Maya-side exception after partially writing the result file) → must raise a clear error rather than returning corrupt image bytes to the model. Pinned in Task 4 (`capture.py` invalid-base64 test).
- Two tool calls in quick succession must not collide on the same result-file name (a user might capture the viewport, then immediately capture the Outliner). Pinned in Task 3 (unique filename test: two calls produce two different result file paths).

---

## File Structure

```
mca-maya-mcp/
  pyproject.toml                   # package metadata, mcp dependency
  README.md                        # install + registration (Claude Code + Codex)
  mca_maya_mcp/
    __init__.py                    # __version__
    editor_client.py               # discovery, JSON-RPC call(), run_capture_script()
    capture.py                     # Maya-side source strings + capture_*_png_bytes()
    server.py                      # MCP Server, 3 tools
    __main__.py                    # stdio entry point
  tests/
    test_editor_client.py
    test_capture.py
    test_server.py
```

---

### Task 1: Project scaffolding + discovery-file parsing

**Files:**
- Create: `pyproject.toml`
- Create: `mca_maya_mcp/__init__.py`
- Create: `mca_maya_mcp/editor_client.py`
- Test: `tests/test_editor_client.py`

**Interfaces:**
- Produces: `editor_client.EditorNotRunning(Exception)`, `editor_client.EditorApiError(Exception)`, `editor_client.read_discovery() -> dict` (keys `port`, `pid`), `editor_client.DISCOVERY_FILE: str` (module-level path, read at import time from the real home directory — tests override it per-test via `monkeypatch.setattr` / direct attribute assignment, not an argument).

- [ ] **Step 1: Create the package skeleton**

`pyproject.toml`:
```toml
[project]
name = "mca-maya-mcp"
version = "0.1.0"
description = "MCP server exposing Maya viewport/outliner screenshots and MCA Editor output to Claude Code / Codex"
requires-python = ">=3.10"
dependencies = [
    "mcp>=1.0.0",
]

[build-system]
requires = ["setuptools>=65"]
build-backend = "setuptools.build_meta"

[tool.setuptools.packages.find]
include = ["mca_maya_mcp*"]
```

`mca_maya_mcp/__init__.py`:
```python
"""mca-maya-mcp: Maya viewport/Outliner/Output visibility for MCP clients."""

__version__ = "0.1.0"
```

- [ ] **Step 2: Write the failing tests for discovery-file parsing**

`tests/test_editor_client.py`:
```python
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
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `python -m pytest tests/test_editor_client.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'mca_maya_mcp.editor_client'` (or `AttributeError` once the package exists but the module doesn't).

- [ ] **Step 4: Implement `editor_client.py`'s discovery piece**

`mca_maya_mcp/editor_client.py`:
```python
"""
MCA Maya MCP - Editor API Client.

Discovers and talks to MCA Editor's Editor API server (a JSON-RPC
server running inside Maya's process via MCA Editor's embedded
plugin). This is the only channel this project uses to reach Maya --
see docs/superpowers/specs/2026-10-28-mca-maya-mcp-design.md for why
Maya's raw commandPort is deliberately not used.

Dependencies:
    - socket, json, os, sys, time, tempfile, ctypes (stdlib only)
"""

import ctypes
import json
import os
import socket
import sys
import time

# --- Discovery file location -------------------------------------------------

_home = os.path.expanduser("~")
if sys.platform in ("win32", "darwin"):
    _PREFS_DIR = os.path.join(_home, "Documents", "mca_preferences", "MCAEditor")
else:
    _xdg = os.environ.get("XDG_CONFIG_HOME", os.path.join(_home, ".config"))
    _PREFS_DIR = os.path.join(_xdg, "mca_preferences", "MCAEditor")

DISCOVERY_FILE = os.path.join(_PREFS_DIR, "api_port.json")

# --- Connection constants (copied from MCA Editor's proven adapters) --------

LOCAL_HOST = "127.0.0.1"
CONNECT_TIMEOUT_SECS = 5.0
FIRST_RECV_TIMEOUT_SECS = 10.0
IDLE_RECV_TIMEOUT_SECS = 0.2
RECV_BUFFER_SIZE = 4096


class EditorNotRunning(Exception):
    """Raised when MCA Editor's Editor API is not reachable."""


class EditorApiError(Exception):
    """Raised when the Editor API responds but reports an error."""


def _is_process_alive(pid):
    """
    Check whether a process with the given PID is still running.

    :param int pid: The process ID to check.
    :return: True if the process appears to be alive.
    :rtype: bool
    """
    if pid is None or pid <= 0:
        return False

    if sys.platform == "win32":
        try:
            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
            if handle:
                ctypes.windll.kernel32.CloseHandle(handle)
                return True
            return False
        except Exception:
            return True
    else:
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except Exception:
            return True


def read_discovery():
    """
    Read and validate MCA Editor's Editor API discovery file.

    :return: Dict with ``port`` and ``pid``.
    :rtype: dict
    :raises EditorNotRunning: If the file is missing, unreadable, has
        no port, or refers to a dead process.
    """
    if not os.path.isfile(DISCOVERY_FILE):
        raise EditorNotRunning(
            "MCA Editor is not running (no discovery file at {}). "
            "Open MCA Editor in Maya and try again.".format(DISCOVERY_FILE)
        )

    try:
        with open(DISCOVERY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError) as exc:
        raise EditorNotRunning(
            "Could not read MCA Editor discovery file: {}".format(exc)
        )

    pid = data.get("pid")
    if pid and not _is_process_alive(pid):
        raise EditorNotRunning(
            "MCA Editor discovery file refers to a process that is no "
            "longer running (pid {}). Open MCA Editor in Maya and try "
            "again.".format(pid)
        )

    port = data.get("port")
    if not port:
        raise EditorNotRunning(
            "MCA Editor discovery file at {} has no port.".format(DISCOVERY_FILE)
        )

    return {"port": port, "pid": pid}
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `python -m pytest tests/test_editor_client.py -v`
Expected: 3 passed

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml mca_maya_mcp/__init__.py mca_maya_mcp/editor_client.py tests/test_editor_client.py
git commit -m "Add discovery-file parsing for MCA Editor's Editor API"
```

---

### Task 2: JSON-RPC call() over the discovered port

**Files:**
- Modify: `mca_maya_mcp/editor_client.py`
- Test: `tests/test_editor_client.py`

**Interfaces:**
- Consumes: `read_discovery() -> dict` (from Task 1), `EditorNotRunning`, `EditorApiError`.
- Produces: `editor_client.call(method: str, params: dict | None = None) -> Any` -- sends one JSON-RPC request to the discovered port and returns the `result` field.

- [ ] **Step 1: Write the failing test using a local TCP stub**

Append to `tests/test_editor_client.py`:
```python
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
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python -m pytest tests/test_editor_client.py -v`
Expected: FAIL with `AttributeError: module 'mca_maya_mcp.editor_client' has no attribute 'call'`

- [ ] **Step 3: Implement `call()`**

Append to `mca_maya_mcp/editor_client.py`:
```python
def call(method, params=None):
    """
    Send one JSON-RPC request to MCA Editor's Editor API and return its result.

    :param str method: The JSON-RPC method name (e.g. ``execute_in_dcc``).
    :param dict params: Keyword arguments for the method.
    :return: The ``result`` field of the response.
    :rtype: object
    :raises EditorNotRunning: If discovery fails or the connection
        cannot be made.
    :raises EditorApiError: If the Editor API responds with an error,
        or the response is empty/malformed.
    """
    discovery = read_discovery()
    port = discovery["port"]

    request = {"jsonrpc": "2.0", "method": method, "params": params or {}, "id": 1}
    request_line = json.dumps(request) + "\n"

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(CONNECT_TIMEOUT_SECS)

    try:
        sock.connect((LOCAL_HOST, port))
        sock.sendall(request_line.encode("utf-8"))

        sock.settimeout(FIRST_RECV_TIMEOUT_SECS)
        response_data = b""
        while True:
            try:
                chunk = sock.recv(RECV_BUFFER_SIZE)
            except socket.timeout:
                break
            if not chunk:
                break
            response_data += chunk
            sock.settimeout(IDLE_RECV_TIMEOUT_SECS)
            if b"\n" in response_data:
                break
    except (ConnectionRefusedError, socket.timeout, OSError) as exc:
        raise EditorNotRunning(
            "Could not connect to MCA Editor's Editor API on port {}: {}. "
            "Open MCA Editor in Maya and try again.".format(port, exc)
        )
    finally:
        sock.close()

    response_str = response_data.decode("utf-8", errors="replace").strip()
    if not response_str:
        raise EditorApiError(
            "Empty response from MCA Editor's Editor API for method '{}'.".format(method)
        )

    try:
        response = json.loads(response_str)
    except json.JSONDecodeError as exc:
        raise EditorApiError(
            "Invalid JSON from MCA Editor's Editor API: {}".format(exc)
        )

    if "error" in response:
        error = response["error"]
        msg = error.get("message", "Unknown error") if isinstance(error, dict) else str(error)
        raise EditorApiError(
            "MCA Editor's Editor API returned an error for method "
            "'{}': {}".format(method, msg)
        )

    return response.get("result")
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python -m pytest tests/test_editor_client.py -v`
Expected: 6 passed

- [ ] **Step 5: Commit**

```bash
git add mca_maya_mcp/editor_client.py tests/test_editor_client.py
git commit -m "Add JSON-RPC call() to MCA Editor's Editor API"
```

---

### Task 3: Result-file capture helper (`run_capture_script`)

**Files:**
- Modify: `mca_maya_mcp/editor_client.py`
- Test: `tests/test_editor_client.py`

**Interfaces:**
- Consumes: `call(method, params) -> Any` (Task 2) -- monkeypatched in tests to simulate Maya writing the result file, so this task's tests never need a real socket or Maya.
- Produces: `editor_client.run_capture_script(code: str) -> str` -- runs `code` via `execute_in_dcc`, polls for the JSON result file it's expected to write, and returns the string value of its `result` key. Raises `EditorApiError` if the script errors, times out, or writes invalid data.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_editor_client.py`:
```python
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
        import re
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
        import re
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
        import re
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
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python -m pytest tests/test_editor_client.py -v`
Expected: FAIL with `AttributeError: module 'mca_maya_mcp.editor_client' has no attribute 'run_capture_script'`

- [ ] **Step 3: Implement `run_capture_script()`**

Append to `mca_maya_mcp/editor_client.py`:
```python
import tempfile
import time

_RESULT_DIR = os.path.join(tempfile.gettempdir(), "mca_mcp_results")
_RESULT_POLL_INTERVAL_SECS = 0.1
_RESULT_POLL_MAX_WAIT_SECS = 15.0


def run_capture_script(code):
    """
    Run a Maya-side Python snippet via execute_in_dcc and return its result.

    Appends code that writes ``_mcp_maya_results`` to a unique temp
    JSON file, calls ``execute_in_dcc``, then polls for that file --
    execute_in_dcc's own response does not reliably carry a return
    value (the same limitation MCA Editor's bundled mcp_maya_server.py
    works around the same way).

    The snippet is expected to set a local variable named
    ``_mcp_maya_results`` to the string it wants returned (e.g. a
    base64-encoded PNG).

    :param str code: Maya-side Python source. Must set
        ``_mcp_maya_results`` to a string before finishing.
    :return: The string value of ``_mcp_maya_results``.
    :rtype: str
    :raises EditorApiError: If the Maya-side code raises, the result
        file never appears, or its contents are invalid.
    """
    os.makedirs(_RESULT_DIR, exist_ok=True)
    result_id = "{:.6f}".format(time.time()).replace(".", "_")
    result_path = os.path.join(_RESULT_DIR, "mcp_result_{}.json".format(result_id))
    result_path_maya = result_path.replace("\\", "/")

    full_script = (
        code
        + "\n"
        + "import json as _mcp_json, traceback as _mcp_tb\n"
        + "try:\n"
        + "    with open('{outfile}', 'w') as _mcp_f:\n"
        + "        _mcp_json.dump({{'success': True, "
        + "'result': _mcp_maya_results}}, _mcp_f)\n"
        + "except Exception as _mcp_e:\n"
        + "    with open('{outfile}', 'w') as _mcp_f:\n"
        + "        _mcp_json.dump({{'success': False, "
        + "'error': str(_mcp_e)}}, _mcp_f)\n"
    ).format(outfile=result_path_maya)

    call("execute_in_dcc", {"code": full_script, "language": "python"})

    elapsed = 0.0
    while elapsed < _RESULT_POLL_MAX_WAIT_SECS:
        if os.path.isfile(result_path):
            try:
                with open(result_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (json.JSONDecodeError, OSError):
                time.sleep(_RESULT_POLL_INTERVAL_SECS)
                elapsed += _RESULT_POLL_INTERVAL_SECS
                continue

            try:
                os.remove(result_path)
            except OSError:
                pass

            if data.get("success"):
                return data.get("result")
            raise EditorApiError(
                "Maya-side capture failed: {}".format(data.get("error", "unknown error"))
            )

        time.sleep(_RESULT_POLL_INTERVAL_SECS)
        elapsed += _RESULT_POLL_INTERVAL_SECS

    raise EditorApiError(
        "Timed out after {:.1f}s waiting for capture result at {}".format(
            _RESULT_POLL_MAX_WAIT_SECS, result_path
        )
    )
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python -m pytest tests/test_editor_client.py -v`
Expected: 10 passed

- [ ] **Step 5: Commit**

```bash
git add mca_maya_mcp/editor_client.py tests/test_editor_client.py
git commit -m "Add run_capture_script() result-file polling helper"
```

---

### Task 4: Maya-side capture scripts (`capture.py`)

**Files:**
- Create: `mca_maya_mcp/capture.py`
- Test: `tests/test_capture.py`

**Interfaces:**
- Consumes: `editor_client.run_capture_script(code: str) -> str` (Task 3).
- Produces: `capture.capture_viewport_png_bytes() -> bytes`, `capture.capture_outliner_png_bytes() -> bytes`. Both raise whatever `run_capture_script`/`editor_client` raise, plus `capture.CaptureDecodeError(Exception)` if the returned string isn't valid base64.

- [ ] **Step 1: Write the failing tests**

`tests/test_capture.py`:
```python
import base64
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from mca_maya_mcp import capture


def test_capture_viewport_decodes_base64_result(monkeypatch):
    expected_bytes = b"not really a png, just test bytes"
    encoded = base64.b64encode(expected_bytes).decode("ascii")

    calls = []

    def _fake_run_capture_script(code):
        calls.append(code)
        return encoded

    monkeypatch.setattr(capture.editor_client, "run_capture_script", _fake_run_capture_script)

    result = capture.capture_viewport_png_bytes()
    assert result == expected_bytes
    assert "playblast" in calls[0]


def test_capture_outliner_decodes_base64_result(monkeypatch):
    expected_bytes = b"another fake payload"
    encoded = base64.b64encode(expected_bytes).decode("ascii")

    monkeypatch.setattr(capture.editor_client, "run_capture_script", lambda code: encoded)

    result = capture.capture_outliner_png_bytes()
    assert result == expected_bytes


def test_capture_viewport_raises_on_invalid_base64(monkeypatch):
    monkeypatch.setattr(capture.editor_client, "run_capture_script", lambda code: "not-valid-base64!!")

    with pytest.raises(capture.CaptureDecodeError):
        capture.capture_viewport_png_bytes()
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python -m pytest tests/test_capture.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'mca_maya_mcp.capture'`

- [ ] **Step 3: Implement `capture.py`**

`mca_maya_mcp/capture.py`:
```python
"""
MCA Maya MCP - Maya-side capture scripts.

Builds the Python source sent into Maya (via editor_client's
execute_in_dcc bridge) to capture the viewport and the Outliner panel
as PNGs, and decodes the base64 result each one hands back.

Dependencies:
    - base64 (stdlib)
    - mca_maya_mcp.editor_client
"""

import base64
import binascii

from mca_maya_mcp import editor_client


class CaptureDecodeError(Exception):
    """Raised when a capture's result string isn't valid base64."""


_VIEWPORT_CAPTURE_CODE = """
import maya.cmds as cmds
import tempfile, os, base64 as _b64

_tmp = tempfile.mktemp(suffix=".png")
try:
    cmds.playblast(
        completeFilename=_tmp,
        frame=[cmds.currentTime(query=True)],
        format="image",
        compression="png",
        viewer=False,
        showOrnaments=False,
        percent=100,
        quality=100,
        widthHeight=(960, 540),
        forceOverwrite=True,
    )
    with open(_tmp, "rb") as _f:
        _mcp_maya_results = _b64.b64encode(_f.read()).decode("ascii")
finally:
    if os.path.isfile(_tmp):
        os.remove(_tmp)
"""

_OUTLINER_CAPTURE_CODE = """
import maya.OpenMayaUI as omui
import tempfile, os, base64 as _b64

try:
    from PySide6 import QtWidgets
    import shiboken6 as shiboken
except ImportError:
    from PySide2 import QtWidgets
    import shiboken2 as shiboken

_ptr = omui.MQtUtil.findControl("outlinerPanel1")
if _ptr is None:
    raise RuntimeError("Outliner panel 'outlinerPanel1' not found -- is it open?")
_widget = shiboken.wrapInstance(int(_ptr), QtWidgets.QWidget)
_pixmap = _widget.grab()

_tmp = tempfile.mktemp(suffix=".png")
try:
    _pixmap.save(_tmp, "PNG")
    with open(_tmp, "rb") as _f:
        _mcp_maya_results = _b64.b64encode(_f.read()).decode("ascii")
finally:
    if os.path.isfile(_tmp):
        os.remove(_tmp)
"""


def capture_viewport_png_bytes():
    """
    Capture Maya's active viewport as a PNG.

    :return: PNG file bytes.
    :rtype: bytes
    """
    return _decode(editor_client.run_capture_script(_VIEWPORT_CAPTURE_CODE))


def capture_outliner_png_bytes():
    """
    Capture Maya's Outliner panel as a PNG.

    :return: PNG file bytes.
    :rtype: bytes
    """
    return _decode(editor_client.run_capture_script(_OUTLINER_CAPTURE_CODE))


def _decode(b64_string):
    """
    Decode a base64 string into bytes, raising a clear error on garbage input.

    :param str b64_string: Base64-encoded data.
    :return: Decoded bytes.
    :rtype: bytes
    :raises CaptureDecodeError: If the string isn't valid base64.
    """
    try:
        return base64.b64decode(b64_string, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise CaptureDecodeError("Capture result was not valid base64: {}".format(exc))
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python -m pytest tests/test_capture.py -v`
Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add mca_maya_mcp/capture.py tests/test_capture.py
git commit -m "Add Maya-side viewport/Outliner capture scripts"
```

---

### Task 5: MCP server with 3 tools

**Files:**
- Create: `mca_maya_mcp/server.py`
- Create: `mca_maya_mcp/__main__.py`
- Test: `tests/test_server.py`

**Interfaces:**
- Consumes: `capture.capture_viewport_png_bytes() -> bytes`, `capture.capture_outliner_png_bytes() -> bytes` (Task 4); `editor_client.call("get_output_text", {"max_lines": n}) -> str` (Task 2's `call`, against the Editor API method already documented in the spec); `editor_client.EditorNotRunning`, `editor_client.EditorApiError`, `capture.CaptureDecodeError`.
- Produces: `server.list_tools() -> list[mcp.types.Tool]` (async), `server.call_tool(name: str, arguments: dict) -> list` (async, returns MCP content objects: `ImageContent` for the two screenshot tools, `TextContent` for `read_mca_output` and for any error).

- [ ] **Step 1: Write the failing tests**

`tests/test_server.py`:
```python
import asyncio
import base64
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mca_maya_mcp import server, editor_client, capture
from mcp.types import ImageContent, TextContent


def test_list_tools_returns_three_tools():
    tools = asyncio.run(server.handle_list_tools())
    names = {t.name for t in tools}
    assert names == {"capture_maya_viewport", "capture_maya_outliner", "read_mca_output"}


def test_call_tool_viewport_returns_image_content(monkeypatch):
    fake_png = b"\x89PNG fake bytes"
    monkeypatch.setattr(capture, "capture_viewport_png_bytes", lambda: fake_png)

    result = asyncio.run(server.handle_call_tool("capture_maya_viewport", {}))
    assert len(result) == 1
    assert isinstance(result[0], ImageContent)
    assert base64.b64decode(result[0].data) == fake_png
    assert result[0].mimeType == "image/png"


def test_call_tool_outliner_returns_image_content(monkeypatch):
    fake_png = b"outliner fake bytes"
    monkeypatch.setattr(capture, "capture_outliner_png_bytes", lambda: fake_png)

    result = asyncio.run(server.handle_call_tool("capture_maya_outliner", {}))
    assert isinstance(result[0], ImageContent)
    assert base64.b64decode(result[0].data) == fake_png


def test_call_tool_read_output_returns_text_content(monkeypatch):
    monkeypatch.setattr(editor_client, "call", lambda method, params: "line1\nline2")

    result = asyncio.run(server.handle_call_tool("read_mca_output", {"max_lines": 50}))
    assert isinstance(result[0], TextContent)
    assert result[0].text == "line1\nline2"


def test_call_tool_wraps_editor_not_running_as_text_error(monkeypatch):
    def _raise(*args, **kwargs):
        raise editor_client.EditorNotRunning("MCA Editor is not running. Open it and try again.")

    monkeypatch.setattr(capture, "capture_viewport_png_bytes", _raise)

    result = asyncio.run(server.handle_call_tool("capture_maya_viewport", {}))
    assert isinstance(result[0], TextContent)
    assert "not running" in result[0].text


def test_call_tool_unknown_tool_returns_text_error():
    result = asyncio.run(server.handle_call_tool("not_a_real_tool", {}))
    assert isinstance(result[0], TextContent)
    assert "not_a_real_tool" in result[0].text
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python -m pytest tests/test_server.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'mca_maya_mcp.server'`

- [ ] **Step 3: Implement `server.py`**

`mca_maya_mcp/server.py`:
```python
"""
MCA Maya MCP - MCP server.

Exposes three tools to any MCP client (Claude Code, Codex CLI, ...):
    - capture_maya_viewport: screenshot of Maya's active viewport
    - capture_maya_outliner: screenshot of Maya's Outliner panel
    - read_mca_output: text from MCA Editor's Output panel

Dependencies:
    - mcp (the MCP Python SDK)
    - mca_maya_mcp.capture, mca_maya_mcp.editor_client
"""

import base64
import logging

from mcp.server.lowlevel import Server
from mcp.types import ImageContent, TextContent, Tool

from mca_maya_mcp import capture, editor_client

logger = logging.getLogger("mca_maya_mcp")

server = Server("mca-maya-mcp")

_TOOLS = [
    Tool(
        name="capture_maya_viewport",
        description="Screenshot of Maya's currently active 3D viewport.",
        inputSchema={"type": "object", "properties": {}},
    ),
    Tool(
        name="capture_maya_outliner",
        description="Screenshot of Maya's Outliner panel (scene hierarchy).",
        inputSchema={"type": "object", "properties": {}},
    ),
    Tool(
        name="read_mca_output",
        description="Recent text from MCA Editor's Output panel.",
        inputSchema={
            "type": "object",
            "properties": {
                "max_lines": {
                    "type": "integer",
                    "description": "Maximum number of recent lines to return.",
                    "default": 100,
                },
            },
        },
    ),
]


@server.list_tools()
async def handle_list_tools():
    """
    Return the tools this server provides.

    :return: List of Tool objects.
    :rtype: list
    """
    return _TOOLS


@server.call_tool()
async def handle_call_tool(name, arguments):
    """
    Dispatch a tool call and convert its result (or any error) to MCP content.

    :param str name: Tool name.
    :param dict arguments: Tool arguments.
    :return: List of MCP content objects.
    :rtype: list
    """
    arguments = arguments or {}

    try:
        if name == "capture_maya_viewport":
            png_bytes = capture.capture_viewport_png_bytes()
            return [_image_content(png_bytes)]

        if name == "capture_maya_outliner":
            png_bytes = capture.capture_outliner_png_bytes()
            return [_image_content(png_bytes)]

        if name == "read_mca_output":
            max_lines = arguments.get("max_lines", 100)
            text = editor_client.call("get_output_text", {"max_lines": max_lines})
            return [TextContent(type="text", text=text or "")]

        return [TextContent(type="text", text="Unknown tool: '{}'".format(name))]

    except (editor_client.EditorNotRunning, editor_client.EditorApiError, capture.CaptureDecodeError) as exc:
        logger.warning("Tool '%s' failed: %s", name, exc)
        return [TextContent(type="text", text=str(exc))]


def _image_content(png_bytes):
    """
    Wrap PNG bytes as an MCP ImageContent.

    :param bytes png_bytes: Raw PNG file bytes.
    :return: An ImageContent with base64-encoded data.
    :rtype: ImageContent
    """
    return ImageContent(
        type="image",
        data=base64.b64encode(png_bytes).decode("ascii"),
        mimeType="image/png",
    )
```

`mca_maya_mcp/__main__.py`:
```python
"""Stdio entry point: python -m mca_maya_mcp"""

import asyncio
import logging

import mcp.server.stdio
from mcp.server.models import InitializationOptions
from mcp.server.lowlevel import NotificationOptions

from mca_maya_mcp.server import server


async def run():
    """Run the MCP stdio server loop until the client disconnects."""
    async with mcp.server.stdio.stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            InitializationOptions(
                server_name="mca-maya-mcp",
                server_version="0.1.0",
                capabilities=server.get_capabilities(
                    notification_options=NotificationOptions(),
                    experimental_capabilities={},
                ),
            ),
        )


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(run())
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python -m pytest tests/test_server.py -v`
Expected: 6 passed

- [ ] **Step 5: Commit**

```bash
git add mca_maya_mcp/server.py mca_maya_mcp/__main__.py tests/test_server.py
git commit -m "Add MCP server with capture_maya_viewport/outliner and read_mca_output tools"
```

---

### Task 6: README with registration instructions for both clients

**Files:**
- Create: `README.md`

**Interfaces:**
- Consumes: nothing code-level — documents how to run what Tasks 1-5 built.
- Produces: the README a user follows to install and register the server.

- [ ] **Step 1: Install the package locally and confirm the module runs**

Run: `pip install -e .` (from the repo root, in whatever Python environment will run the server — the same `python.exe` MCA Editor's own venv uses is a safe default since the `mcp` package is already proven to work there).
Run: `python -m mca_maya_mcp --help` is NOT a thing (no argparse) — instead confirm it starts and waits on stdio without crashing: `python -c "import mca_maya_mcp.server"` should exit 0.
Expected: both commands exit without a traceback.

- [ ] **Step 2: Write the README**

`README.md`:
```markdown
# mca-maya-mcp

MCP server that lets Claude Code or Codex CLI see Maya's viewport,
Maya's Outliner panel, and MCA Editor's Output panel, on demand.

## Requirements

- MCA Editor (https://github.com/ncomes/MCAEditor) running inside Maya
  -- this server only talks to MCA Editor's Editor API, it does not
  talk to Maya directly.
- Python 3.10+ with the `mcp` package installed.

## Install

```bash
pip install -e .
```

## Tools

- `capture_maya_viewport` -- screenshot of the active 3D viewport.
- `capture_maya_outliner` -- screenshot of the Outliner panel.
- `read_mca_output(max_lines=100)` -- recent text from the Output panel.

All three require MCA Editor to be open in Maya. If it isn't, each
tool returns a text error explaining that, instead of hanging or
crashing.

## Register with Claude Code

```bash
claude mcp add-json mca-maya '{"command": "python", "args": ["-m", "mca_maya_mcp"]}'
```

Replace `python` with the full path to the interpreter you installed
this package into if it's not the one on your default PATH.

## Register with Codex CLI

Add to `~/.codex/config.toml`:

```toml
[mcp_servers.mca-maya]
command = "python"
args = ["-m", "mca_maya_mcp"]
```

Same substitution note as above for the `python` path.

## Manual verification

1. With MCA Editor closed, call any tool through your client and
   confirm you get a clear "not running" message, not a hang or crash.
2. Open Maya, load a scene, open MCA Editor. Call
   `capture_maya_viewport` and `capture_maya_outliner` and confirm the
   images actually show your scene (not blank).
3. Write something to the Output panel in Maya's Script Editor, call
   `read_mca_output`, confirm the text matches.
```

- [ ] **Step 3: Commit**

```bash
git add README.md
git commit -m "Add README with install and registration instructions"
```

---

### Task 7: Manual end-to-end verification (requires Maya + MCA Editor running)

**Files:** none (verification only).

**Interfaces:**
- Consumes: everything built in Tasks 1-6.

- [ ] **Step 1: Direct smoke test against a live Maya, bypassing the MCP transport**

With Maya open and MCA Editor loaded, run from the repo root:

```bash
python -c "
from mca_maya_mcp import capture, editor_client
png = capture.capture_viewport_png_bytes()
open('viewport_test.png', 'wb').write(png)
print('viewport bytes:', len(png))

png = capture.capture_outliner_png_bytes()
open('outliner_test.png', 'wb').write(png)
print('outliner bytes:', len(png))

print('output text:', repr(editor_client.call('get_output_text', {'max_lines': 20})))
"
```

Expected: both byte counts are well over a few hundred bytes (a trivial/blank PNG is usually only tens of bytes), and `viewport_test.png` / `outliner_test.png` visibly show the current scene and hierarchy when opened.

- [ ] **Step 2: Confirm the "not running" path**

Close MCA Editor (or close Maya entirely), then re-run the same script.
Expected: `editor_client.EditorNotRunning` is raised with a message naming the discovery file and telling the user to open MCA Editor -- not a hang, not a raw socket traceback.

- [ ] **Step 3: Register with Claude Code and verify via the real client**

```bash
claude mcp add-json mca-maya '{"command": "<path-to-python>", "args": ["-m", "mca_maya_mcp"]}'
claude mcp list
```

Expected: `mca-maya` shows as connected. Ask Claude Code (in a session) to call `capture_maya_viewport` and confirm it receives and can describe the image.

- [ ] **Step 4: Register with Codex CLI and verify**

Add the `[mcp_servers.mca-maya]` block from the README to `~/.codex/config.toml`, then:

```bash
codex mcp list
```

Expected: `mca-maya` shows as connected.

- [ ] **Step 5: Delete the local smoke-test images**

```bash
rm -f viewport_test.png outliner_test.png
```

(These are just verification artifacts -- there is nothing to commit for this task.)
