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
