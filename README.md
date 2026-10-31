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

These live tools require MCA Editor's registered API and internal server.
A missing discovery file reports a connection problem; it does not prove
that Maya or the editor UI is closed.

## Doctor and recovery

```powershell
python -m mca_maya_mcp.doctor
python -m mca_maya_mcp.recover --port 50007 --timeout 60
python -m mca_maya_mcp.doctor
```

Doctor tests each tool separately, preserves timestamped failure/recovery
history and can inspect live stacks with `--stack-tool PATH_TO_PY_SPY`.
Recovery is explicit and requires an existing Maya command port; Maya may
ask you to approve the intended command. It never bypasses that confirmation.
Read [the diagnostic guide](docs/doctor.md) for evidence codes, limitations,
exit codes and the verified incident analysis.

## Register with Claude Code

```bash
claude mcp add-json mca-maya '{"command": "python", "args": ["-m", "mca_maya_mcp"]}' --scope user
```

`--scope user` makes it available in every project/session regardless
of working directory. The default scope (`local`) is tied to whatever
directory you run the command from, which is almost never what you
want for a general-purpose tool like this -- omitting it means the
server only shows up in sessions started from that one directory.

Replace `python` with the full path to the interpreter you installed
this package into if it's not the one on your default PATH (e.g.
`C:/path/to/mca-maya-mcp/.venv/Scripts/python.exe` on Windows).

Verify with `claude mcp list` -- it should show `mca-maya` as
`✔ Connected`.

## Register with Codex CLI

```bash
codex mcp add mca-maya -- python -m mca_maya_mcp
```

(Or add the equivalent `[mcp_servers.mca-maya]` table with `command`
and `args` keys to `~/.codex/config.toml` by hand.) Same path
substitution note as above. Verify with `codex mcp list`.

## Manual verification

1. With MCA Editor closed, call any tool through your client and
   confirm you get a clear "not running" message, not a hang or crash.
2. Open Maya, load a scene, open MCA Editor. Call
   `capture_maya_viewport` and `capture_maya_outliner` and confirm the
   images actually show your scene (not blank).
3. Write something to the Output panel in Maya's Script Editor, call
   `read_mca_output`, confirm the text matches.

Confirmed working end-to-end through a real Claude Code session
against a live Maya + MCA Editor instance: all three tools returned
correct, non-blank results (viewport and Outliner screenshots matched
the actual scene; Output panel text matched Maya's Script Editor).

## Maya 2024 Node Editor tools

Five additional tools (eight total), using the existing MCA Editor API:

- `get_maya_node_editor_documentation`: official Maya 2024 ENU text; source is `menus`, `marking_menus`, `preferences`, `command`, or `node` (requires `node_type`). Returns source URL, line numbers, search and pagination. Internet required. Successful pages are cached until MCP server restart.
- `list_maya_node_types`: registered types, including loaded plugins. Optional `include_abstract`. Does not load plugins or create nodes.
- `inspect_maya_node_type(node_type)`: class attributes, input/output flags, structure, supported defaults/ranges/enums, classification, plugin and documentation URL.
- `inspect_maya_graph`: `scope` is `scene`, `selection`, or `editor` (active tab). Returns node paths/types and available editor names. Specify `editor` if multiple are open. Does not open windows or switch tabs.
- `inspect_maya_node(node)`: instance attributes (including dynamic ones), incoming/outgoing plug pairs and optional `include_values`. Values can evaluate the dependency graph. Bulk/array values are skipped. Strings over 4096 characters are truncated and marked. Connection arrays alternate local and remote plugs; compound/child relationships can repeat.

All tools support case-insensitive `search`, `offset=0`, `limit=100` (1-200). Follow `next_offset` until null to collect all pages. Live queries require Maya 2024 and MCA Editor; documentation lookup works independently. No extra dependencies or configuration changes. Restart MCP client/server to discover tools after installation.

Coverage: official documented menu/toolbar, contextual marking menus, preferences and command flags, plus registered Maya types and the current scene. Dynamic/plugin UI entries are not guaranteed. Unloaded/uninstalled plugin types cannot be inspected. Autodesk documentation may not exist for plugin nodes; failures return MCP errors, never invented descriptions. Class attributes exclude instance dynamic attributes. Scene pages are not a snapshot; collect while scene edits are paused.

Examples: types `{"search":"multiply"}`; type `{"node_type":"multiplyDivide"}`; reference `{"source":"node","node_type":"multiplyDivide"}`; graph `{"scope":"editor"}`; node `{"node":"|group|node","include_values":true}`.
