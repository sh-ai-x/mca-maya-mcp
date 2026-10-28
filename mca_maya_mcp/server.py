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
