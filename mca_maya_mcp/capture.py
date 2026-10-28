"""
MCA Maya MCP - Maya-side capture scripts.

Builds the Python source sent into Maya (via editor_client's
execute_in_dcc bridge) to capture the viewport and the Outliner panel
as PNGs, and decodes the base64 result each one hands back.

Dependencies:
    - base64 (stdlib)
    - mca_maya_mcp.editor_client
"""

import base64
import binascii

from mca_maya_mcp import editor_client


class CaptureDecodeError(Exception):
    """Raised when a capture's result string isn't valid base64."""


_VIEWPORT_CAPTURE_CODE = """
import maya.cmds as cmds
import tempfile, os, base64 as _b64

_tmp = tempfile.mktemp(suffix=".png")
try:
    cmds.playblast(
        completeFilename=_tmp,
        frame=[cmds.currentTime(query=True)],
        format="image",
        compression="png",
        viewer=False,
        showOrnaments=False,
        percent=100,
        quality=100,
        widthHeight=(960, 540),
        forceOverwrite=True,
    )
    with open(_tmp, "rb") as _f:
        _mcp_maya_results = _b64.b64encode(_f.read()).decode("ascii")
finally:
    if os.path.isfile(_tmp):
        os.remove(_tmp)
"""

_OUTLINER_CAPTURE_CODE = """
import maya.OpenMayaUI as omui
import tempfile, os, base64 as _b64

try:
    from PySide6 import QtWidgets
    import shiboken6 as shiboken
except ImportError:
    from PySide2 import QtWidgets
    import shiboken2 as shiboken

_ptr = omui.MQtUtil.findControl("outlinerPanel1")
if _ptr is None:
    raise RuntimeError("Outliner panel 'outlinerPanel1' not found -- is it open?")
_widget = shiboken.wrapInstance(int(_ptr), QtWidgets.QWidget)
_pixmap = _widget.grab()

_tmp = tempfile.mktemp(suffix=".png")
try:
    _pixmap.save(_tmp, "PNG")
    with open(_tmp, "rb") as _f:
        _mcp_maya_results = _b64.b64encode(_f.read()).decode("ascii")
finally:
    if os.path.isfile(_tmp):
        os.remove(_tmp)
"""


def capture_viewport_png_bytes():
    """
    Capture Maya's active viewport as a PNG.

    :return: PNG file bytes.
    :rtype: bytes
    """
    return _decode(editor_client.run_capture_script(_VIEWPORT_CAPTURE_CODE))


def capture_outliner_png_bytes():
    """
    Capture Maya's Outliner panel as a PNG.

    :return: PNG file bytes.
    :rtype: bytes
    """
    return _decode(editor_client.run_capture_script(_OUTLINER_CAPTURE_CODE))


def _decode(b64_string):
    """
    Decode a base64 string into bytes, raising a clear error on garbage input.

    :param str b64_string: Base64-encoded data.
    :return: Decoded bytes.
    :rtype: bytes
    :raises CaptureDecodeError: If the string isn't valid base64.
    """
    try:
        return base64.b64decode(b64_string, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise CaptureDecodeError("Capture result was not valid base64: {}".format(exc))
