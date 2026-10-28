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
