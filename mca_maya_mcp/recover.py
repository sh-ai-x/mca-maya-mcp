"""Explicit recovery through an EXISTING Maya command port (no UI automation).

Default 50007 is MEL. A Maya security confirmation may require the user to
allow this one command. Never disables warnings or opens a command port.
"""
import argparse
import json
from pathlib import Path
import socket
import struct
import tempfile
import time
import uuid
from mca_maya_mcp import editor_client


def build_command(payload, result, token, port):
    code = 'import runpy; runpy.run_path(' + repr(str(payload)) + ', run_name="__main__", init_globals=' + repr({
        '_MCA_RECOVERY_RESULT': str(result), '_MCA_RECOVERY_TOKEN': token}) + ')'
    command = 'import maya.utils; maya.utils.executeDeferred(' + repr(code) + ')'
    if port != 7002:
        command = 'python(' + json.dumps(command) + ');'
    wire = (command + '\n').encode('utf-8')
    if len(wire) >= 4096:
        raise ValueError('Recovery command exceeds the default command-port buffer.')
    return wire


def read_result(path, token):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(value, dict) or value.get('token') != token:
        return None
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, choices=[50007, 7001, 7002], default=50007)
    parser.add_argument('--timeout', type=float, default=60)
    args = parser.parse_args()
    if not 0 < args.timeout <= 300:
        parser.error('--timeout must be in (0, 300]')
    token = uuid.uuid4().hex
    result = Path(tempfile.gettempdir()) / 'mca_mcp_recovery' / (token + '.json')
    payload = Path(__file__).with_name('recovery_maya.py')
    wire = build_command(payload, result, token, args.port)
    print('Sending ONE recovery command to existing Maya port', args.port, flush=True)
    print('If Maya asks, allow only this recovery command. Security settings will not change.', flush=True)
    deadline = time.monotonic() + args.timeout
    try:
        with socket.create_connection(('127.0.0.1', args.port), timeout=min(3, args.timeout)) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('ii', 1, 0))
            sock.settimeout(.2)
            sock.sendall(wire)
            receiving = True
            while time.monotonic() < deadline:
                data = read_result(result, token)
                if data is not None:
                    print(json.dumps(data, indent=2))
                    if not data.get('success') or not data.get('dispatcher_active'):
                        return 1
                    identity = editor_client.read_discovery()
                    if identity['pid'] != data['pid'] or identity['port'] != data['port']:
                        raise RuntimeError('Recovery receipt and active discovery identify different processes.')
                    state = editor_client.call('get_state')
                    if not isinstance(state, dict) or state.get('server', {}).get('api_port') != data['port']:
                        raise RuntimeError('Live API identity verification failed.')
                    print('PASS: recovery receipt and live get_state verified. Run python -m mca_maya_mcp.doctor next.')
                    return 0
                if receiving:
                    try:
                        receiving = bool(sock.recv(4096))
                    except socket.timeout:
                        pass
                    except OSError:
                        receiving = False
                else:
                    time.sleep(.2)
    except (OSError, ValueError, RuntimeError, editor_client.EditorNotRunning, editor_client.EditorApiError) as exc:
        print('FAIL:', type(exc).__name__, str(exc))
        return 1
    print('UNCONFIRMED: no matching Maya receipt before the deadline. A pending security confirmation may still execute the submitted command later; do not repeatedly resend it.')
    print('Receipt:', result)
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
