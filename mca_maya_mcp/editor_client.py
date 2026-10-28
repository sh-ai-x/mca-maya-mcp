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
