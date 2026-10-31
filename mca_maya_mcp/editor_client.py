"""
MCA Maya MCP - Editor API Client.

Discovers and talks to MCA Editor's Editor API server (a JSON-RPC
server running inside Maya's process via MCA Editor's embedded
plugin). This is the only channel this project uses to reach Maya --
see docs/superpowers/specs/2026-10-28-mca-maya-mcp-design.md for why
Maya's raw commandPort is deliberately not used.

Dependencies:
    - socket, json, os, sys, ctypes (stdlib only)
"""

import ctypes
import json
import os
import socket
import sys
import tempfile
import time
import uuid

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
            "MCA Editor API discovery unavailable (no discovery file at {}). "
            "This does not prove Maya or MCA Editor is closed. "
            "Open MCA Editor or run the recovery helper, then run "
            "python -m mca_maya_mcp.doctor.".format(DISCOVERY_FILE)
        )

    try:
        with open(DISCOVERY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError) as exc:
        raise EditorNotRunning(
            "Could not read MCA Editor discovery file: {}".format(exc)
        )

    if not isinstance(data, dict):
        raise EditorNotRunning("Could not read MCA Editor discovery: expected a JSON object")
    pid = data.get("pid")
    if pid is not None and (type(pid) is not int or pid <= 0):
        raise EditorNotRunning("Could not read MCA Editor discovery: pid must be a positive integer")
    if pid and not _is_process_alive(pid):
        raise EditorNotRunning(
            "MCA Editor discovery file refers to a process that is no "
            "longer running (pid {}). Open MCA Editor in Maya and try "
            "again.".format(pid)
        )

    port = data.get("port")
    if type(port) is not int or not 1 <= port <= 65535:
        raise EditorNotRunning(
            "Could not read MCA Editor discovery file at {}: port must be an integer in 1..65535.".format(DISCOVERY_FILE)
        )

    return {"port": port, "pid": pid}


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


_RESULT_DIR = os.path.join(tempfile.gettempdir(), "mca_mcp_results")
_RESULT_POLL_INTERVAL_SECS = 0.1
# execute_in_dcc() is synchronous -- by the time call() returns, Maya has
# already finished running the script (and, with the fix above, always
# writes the result file, success or failure). 5s is a generous margin
# for filesystem caching delays, not a wait for Maya to still be working;
# matches MCA Editor's own mcp_maya_server.py, which uses the same 5s
# margin for this same synchronous path.
_RESULT_POLL_MAX_WAIT_SECS = 5.0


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
    # uuid4, not a time.time()-based id: on Windows, time.time() only
    # advances every ~15.6ms (GetSystemTimeAsFileTime resolution), so two
    # calls landing in the same tick produced the same filename and could
    # read/delete each other's result file.
    result_id = uuid.uuid4().hex
    result_path = os.path.join(_RESULT_DIR, "mcp_result_{}.json".format(result_id))
    result_path_maya = result_path.replace("\\", "/")

    # The capture code itself runs INSIDE the try (via exec() into a
    # private namespace), not just the result-file write -- a previous
    # version only wrapped the write, so an exception raised by the
    # capture code itself (e.g. the Outliner panel not being open)
    # propagated straight out of execute_in_dcc's exec() in Maya's
    # __main__, the result file was never written, and the caller saw
    # a 15s timeout instead of the real error.
    #
    # repr() on both the code and the output path handles all escaping
    # (quotes, backslashes in the Windows temp path) the same way
    # MCA Editor's own maya_adapter.py serializes arguments.
    full_script = (
        "import json as _mcp_json, traceback as _mcp_tb\n"
        "_mcp_ns = {}\n"
        "try:\n"
        "    exec(compile(" + repr(code) + ", '<mca_maya_mcp_capture>', 'exec'), _mcp_ns)\n"
        "    with open(" + repr(result_path_maya) + ", 'w') as _mcp_f:\n"
        "        _mcp_json.dump({'success': True, "
        "'result': _mcp_ns['_mcp_maya_results']}, _mcp_f)\n"
        "except Exception as _mcp_e:\n"
        "    with open(" + repr(result_path_maya) + ", 'w') as _mcp_f:\n"
        "        _mcp_json.dump({'success': False, 'error': str(_mcp_e), "
        "'traceback': _mcp_tb.format_exc()}, _mcp_f)\n"
    )

    execution = call("execute_in_dcc", {"code": full_script, "language": "python"})
    if isinstance(execution, dict) and execution.get("success") is False:
        raise EditorApiError("Maya execution rejected: {}".format(execution.get("error", "unknown error")))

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
