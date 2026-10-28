# mca-maya-mcp: Viewport/Outliner/Output visibility MCP server

## Purpose

Give an AI coding agent (Claude Code, Codex CLI) a way to actually *see*
what's happening in Maya and MCA Editor while it works on a rig/script,
instead of relying on the user to describe it. Three things, on demand:

1. Maya's 3D viewport (screenshot)
2. Maya's Outliner panel, bottom-left (screenshot)
3. MCA Editor's Output panel (text)

## Non-goals

- No continuous/streaming capture — each tool call captures the
  current state once, on request.
- No new capability added to the MCA Editor repo itself — this is a
  separate, standalone server that only *talks to* an already-running
  MCA Editor instance.
- No support for Maya running without the MCA Editor plugin loaded —
  that plugin's Editor API server is the only channel this server
  uses to reach Maya (see Architecture).

## Why reuse MCA Editor's Editor API instead of a new Maya bridge

Maya 2024's raw `commandPort` (MEL/Python socket) has a confirmed,
reproducible bug: non-interactive stdin parsing can silently corrupt
non-ASCII input, and `maya.cmds` calls made inside the commandPort
handler can crash with `TypeError: a bytes-like object is required,
not 'str'` (both hit and root-caused while building the MCA Editor
terminal plugin — see that repo's `native_console_widget.py` history).

MCA Editor's own `mca_core/editor_api_server.py` sidesteps this
entirely: it's a JSON-RPC server that runs inside Maya's process via
Maya's own Qt event loop (`QTimer`-driven drain), so `maya.cmds` runs
on Maya's main thread through a path that never touches the broken
commandPort handler. MCA Editor's bundled `mcp_maya_server.py` already
uses this exact channel for the same reason. This project reuses it
rather than re-deriving a Maya communication layer from scratch.

## Architecture

```
Claude Code / Codex CLI
        | stdio (MCP protocol)
        v
mca-maya-mcp server (this repo, python -m mca_maya_mcp)
        | reads ~/Documents/mca_preferences/MCAEditor/api_port.json
        | to discover {port, pid}
        | JSON-RPC over TCP, localhost only
        v
MCA Editor's Editor API server (inside Maya's process)
        | execute_in_dcc(code) -- runs inside Maya, has maya.cmds
        | get_output_text(max_lines) -- reads the editor's own Output panel
        v
Maya (viewport, Outliner) / MCA Editor's Output widget
```

This server has **no dependency on the MCA Editor Python package** --
it only needs to speak the same small JSON-RPC wire protocol
(`{"jsonrpc": "2.0", "method": ..., "params": ..., "id": 1}\n`,
newline-delimited response) that `mcp_maya_server.py` already uses
against this same port. That protocol is treated as a fixed external
contract for this project; it is not re-derived here, only consumed.

## Components

- `mca_maya_mcp/editor_client.py` -- discovers and talks to the Editor
  API port. Responsibilities: read/validate `api_port.json` (including
  checking the PID is alive, same approach as `mcp_maya_server.py`'s
  `_read_editor_discovery`), open a TCP connection, send one JSON-RPC
  request, read the newline-delimited response, surface a clear error
  (`EditorNotRunning`) when the discovery file is missing/stale or the
  connection is refused.
- `mca_maya_mcp/capture.py` -- builds the Python source strings sent
  via `execute_in_dcc` for the two screenshot tools, and decodes the
  base64 PNG they hand back into bytes.
  - Viewport: `cmds.playblast(...)` to a temp PNG, single frame at the
    current time, read back and base64-encode, delete the temp file.
  - Outliner: `maya.OpenMayaUI.MQtUtil.findControl("outlinerPanel1")`
    wrapped via `shiboken6`/`shiboken2` (whichever import succeeds,
    mirroring MCA Editor's own PySide6/PySide2 fallback) into a
    `QWidget`, `.grab()` to a `QPixmap`, saved to a temp PNG, same
    base64 round trip.
  - Both run as a single `execute_in_dcc` call per tool invocation --
    no persistent state kept in Maya between calls.
- `mca_maya_mcp/server.py` -- the MCP server itself (`mcp` SDK, same
  dependency MCA Editor's own bundled server uses), registering three
  tools:
  - `capture_maya_viewport()` -> `ImageContent` (PNG)
  - `capture_maya_outliner()` -> `ImageContent` (PNG)
  - `read_mca_output(max_lines: int = 100)` -> `TextContent` (calls
    the Editor API's existing `get_output_text` method directly --
    no `execute_in_dcc` needed, it's already a first-class RPC method)
- `mca_maya_mcp/__main__.py` -- stdio entry point (`python -m
  mca_maya_mcp`), matching the stdio contract both Claude Code and
  Codex CLI expect.

## Error handling

- Editor not running / discovery file missing or stale PID: each tool
  returns a text error result (not a protocol-level failure) naming
  the problem and the fix ("Open MCA Editor in Maya and try again."),
  mirroring how `mcp_maya_server.py` reports a closed commandPort today.
- `execute_in_dcc` succeeding at the transport level but the Maya-side
  code raising (e.g. no viewport panel exists, Outliner was closed):
  surfaced as a text error result with the Maya-side traceback, not a
  crash.
- Connection timeouts use the same two-phase timeout shape already
  proven in MCA Editor's adapters (short connect timeout, longer first
  read timeout to tolerate a slow Maya, short idle timeout once data
  is flowing) -- not reinvented, just the same constants.

## Registration (both clients, one server)

- Claude Code: `claude mcp add-json mca-maya '{"command": "<python>",
  "args": ["-m", "mca_maya_mcp"]}'`
- Codex CLI: `~/.codex/config.toml`
  ```toml
  [mcp_servers.mca-maya]
  command = "<python>"
  args = ["-m", "mca_maya_mcp"]
  ```
- Same server process, same stdio transport -- only the registration
  step differs per client. Documented in the repo README with exact
  commands for this machine's Python path.

## Testing

Manual (requires a running Maya + MCA Editor, so not unit-testable
headlessly the way the terminal plugin's reparenting logic was):

1. With MCA Editor closed: call each tool, confirm a clear
   "editor not running" error, not a crash or hang.
2. With MCA Editor open in Maya and a scene loaded: call
   `capture_maya_viewport`, confirm a valid, non-trivial PNG comes
   back (decode it and check dimensions).
3. Same for `capture_maya_outliner` -- confirm it shows the actual
   scene hierarchy, not a blank image.
4. Write something to the Output panel from Maya's Script Editor,
   call `read_mca_output`, confirm the exact text comes back.
5. Register the server in both Claude Code and Codex CLI per the
   README and confirm each lists `mca-maya` as a connected server
   (`claude mcp list` / `codex mcp list`) and can successfully call at
   least one tool through the actual client.

Automated: a small script-level test for `editor_client.py`'s
discovery-file parsing (missing file, stale PID, valid file) since
that logic is pure and doesn't need Maya running.
