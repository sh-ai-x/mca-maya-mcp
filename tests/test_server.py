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
