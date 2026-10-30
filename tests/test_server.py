import asyncio
import base64
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from mca_maya_mcp import server, editor_client, capture
from mcp.types import ImageContent, TextContent


def test_list_tools_returns_eight_tools():
    tools = asyncio.run(server.handle_list_tools())
    names = {t.name for t in tools}
    assert names == {"capture_maya_viewport", "capture_maya_outliner", "read_mca_output", "get_maya_node_editor_documentation", "list_maya_node_types", "inspect_maya_node_type", "inspect_maya_graph", "inspect_maya_node"}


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


def test_call_tool_lets_editor_not_running_propagate(monkeypatch):
    """
    handle_call_tool must NOT catch EditorNotRunning/EditorApiError/
    CaptureDecodeError itself -- it must let them propagate. The mcp
    SDK's @server.call_tool() decorator (verified by reading
    mcp.server.lowlevel.server.Server.call_tool's source for the
    installed 1.30.0) catches any exception raised by the registered
    handler and turns it into CallToolResult(isError=True,
    content=[TextContent(text=str(exc))]) itself. Catching the
    exception here and returning a plain TextContent, as a previous
    version did, loses that isError flag -- the client sees ordinary,
    success-shaped content for what is actually a failed tool call.
    """
    def _raise(*args, **kwargs):
        raise editor_client.EditorNotRunning("MCA Editor is not running. Open it and try again.")

    monkeypatch.setattr(capture, "capture_viewport_png_bytes", _raise)

    with pytest.raises(editor_client.EditorNotRunning, match="not running"):
        asyncio.run(server.handle_call_tool("capture_maya_viewport", {}))


def test_call_tool_unknown_tool_raises_value_error():
    with pytest.raises(ValueError, match="not_a_real_tool"):
        asyncio.run(server.handle_call_tool("not_a_real_tool", {}))


def test_handle_call_tool_does_not_block_the_event_loop(monkeypatch):
    """
    capture_*_png_bytes() are blocking (socket I/O, time.sleep polling,
    up to ~15s total). If handle_call_tool() runs them directly on the
    asyncio event loop instead of a worker thread, nothing else the
    server needs to do concurrently (respond to other requests, pings)
    can run while a capture is in flight. This proves the opposite: a
    concurrently-running counter keeps incrementing while a (fake,
    short) blocking capture call is "in progress".
    """
    import time

    def _slow_blocking_capture():
        time.sleep(0.2)
        return b"fake png bytes"

    monkeypatch.setattr(capture, "capture_viewport_png_bytes", _slow_blocking_capture)

    async def _tick_counter(counter):
        while True:
            counter[0] += 1
            await asyncio.sleep(0.01)

    async def _run_both():
        counter = [0]
        ticker = asyncio.ensure_future(_tick_counter(counter))
        await server.handle_call_tool("capture_maya_viewport", {})
        ticker.cancel()
        return counter[0]

    tick_count = asyncio.run(_run_both())
    # 0.2s / 0.01s tick ~= 20 ticks if the loop was never blocked; a
    # blocked loop gets 0 or 1 (whatever ran before the blocking call
    # started). 5 is a safe floor well clear of that.
    assert tick_count >= 5, (
        "event loop ticked only {} times during a 0.2s capture -- "
        "looks like handle_call_tool is blocking the loop".format(tick_count)
    )


def test_sdk_wrapped_handler_marks_errors_isError_true(monkeypatch):
    """
    End-to-end proof (not just "our function raises") that a failed
    tool call reaches the client with isError=True: invokes the actual
    request handler the mcp SDK registered for CallToolRequest (what a
    real stdio client triggers), not the bare handle_call_tool.
    """
    from mcp import types

    def _raise(*args, **kwargs):
        raise editor_client.EditorNotRunning("MCA Editor is not running. Open it and try again.")

    monkeypatch.setattr(capture, "capture_viewport_png_bytes", _raise)

    handler = server.server.request_handlers[types.CallToolRequest]
    request = types.CallToolRequest(
        method="tools/call",
        params=types.CallToolRequestParams(name="capture_maya_viewport", arguments={}),
    )
    result = asyncio.run(handler(request))

    assert result.root.isError is True
    assert "not running" in result.root.content[0].text
