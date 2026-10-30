"""
MCA Maya MCP - MCP server.

Exposes viewport/output and read-only Node Editor inspection tools to any MCP client (Claude Code, Codex CLI, ...):
    - capture_maya_viewport: screenshot of Maya's active viewport
    - capture_maya_outliner: screenshot of Maya's Outliner panel
    - read_mca_output: text from MCA Editor's Output panel

Dependencies:
    - mcp (the MCP Python SDK)
    - mca_maya_mcp.capture, mca_maya_mcp.editor_client
"""

import base64

import anyio.to_thread
from mcp.server.lowlevel import Server
from mcp.types import ImageContent, TextContent, Tool

from mca_maya_mcp import capture, editor_client, node_editor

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


_NODE_TOOL_DEFINITIONS = node_editor.tool_definitions()
_TOOLS.extend(_NODE_TOOL_DEFINITIONS)
_NODE_TOOLS = {tool.name for tool in _NODE_TOOL_DEFINITIONS}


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
    Dispatch a tool call and convert its result to MCP content.

    Deliberately does NOT catch EditorNotRunning/EditorApiError/
    CaptureDecodeError here -- the mcp SDK's @server.call_tool()
    decorator already catches any exception this function raises and
    turns it into a CallToolResult with isError=True and the exception
    message as its text content. Catching it here and returning a
    plain TextContent would produce ordinary, success-shaped content
    for what is actually a failed call, leaving the client (and the
    model) to guess that it failed from the wording alone.

    The actual Maya/Editor API work (sockets, polling sleeps -- up to a
    few seconds) is blocking, so it runs in a worker thread via
    anyio.to_thread.run_sync() rather than directly on this coroutine:
    running it inline would freeze the whole server (pings, other
    requests) for the duration of every capture.

    :param str name: Tool name.
    :param dict arguments: Tool arguments.
    :return: List of MCP content objects.
    :rtype: list
    :raises ValueError: If ``name`` isn't a known tool.
    :raises editor_client.EditorNotRunning: If MCA Editor isn't reachable.
    :raises editor_client.EditorApiError: If the Editor API reports an error.
    :raises capture.CaptureDecodeError: If a capture's result wasn't valid base64.
    """
    arguments = arguments or {}

    if name == "capture_maya_viewport":
        png_bytes = await anyio.to_thread.run_sync(capture.capture_viewport_png_bytes)
        return [_image_content(png_bytes)]

    if name == "capture_maya_outliner":
        png_bytes = await anyio.to_thread.run_sync(capture.capture_outliner_png_bytes)
        return [_image_content(png_bytes)]

    if name == "read_mca_output":
        max_lines = arguments.get("max_lines", 100)
        text = await anyio.to_thread.run_sync(
            editor_client.call, "get_output_text", {"max_lines": max_lines}
        )
        return [TextContent(type="text", text=text or "")]

    if name in _NODE_TOOLS:
        text = await anyio.to_thread.run_sync(node_editor.dispatch, name, arguments)
        return [TextContent(type="text", text=text)]

    raise ValueError("Unknown tool: '{}'".format(name))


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
