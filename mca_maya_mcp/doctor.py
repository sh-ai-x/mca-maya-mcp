"""Read-only MCA MCP doctor. Run outside Maya with the installed MCP Python.

Uses the configured MCP server over real stdio, with one isolated process per
probe. Only explicitly allowlisted read tools are invoked. Unknown tools are
reported as untested. No repair, raw commandPort commands, or UI automation.
"""
import argparse
import asyncio
import base64
import csv
import hashlib
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
try:
    import tomllib
except ImportError:  # Python 3.10, matching the server's supported runtime.
    import tomli as tomllib
import uuid

ROOT = Path(__file__).resolve().parents[1]
PROBES = {
    'read_mca_output': {'max_lines': 1},
    'capture_maya_viewport': {},
    'capture_maya_outliner': {},
    'get_maya_node_editor_documentation': {'source': 'command', 'limit': 1},
    'list_maya_node_types': {'limit': 1},
    'inspect_maya_node_type': {'node_type': 'transform', 'limit': 1},
    'inspect_maya_graph': {'scope': 'scene', 'limit': 1},
    'inspect_maya_node': None,
}


def diagnose(report):
    """Separate direct observations from explanations that remain unproven."""
    checks = report['checks']
    findings = []
    snapshot = checks.get('os_snapshot', {})
    if snapshot.get('status') == 'PASS' and not snapshot.get('maya_pids'):
        findings.append(dict(code='MAYA_NOT_RUNNING', confidence='confirmed',
                             evidence='Windows process inventory contains no maya.exe.',
                             action='Start Maya and open MCA Editor.'))
    stacks = checks.get('maya_python_stacks', {})
    if stacks.get('cause') == 'COMMAND_PORT_APPROVAL_PENDING':
        findings.append(dict(code='COMMAND_PORT_APPROVAL_PENDING', confidence='confirmed',
                             evidence='A live Python stack contains CommandPort.postSecurityWarning.',
                             action='Approve only the intended recovery command in Maya. Do not disable the security warning.'))
    api = checks.get('editor_api', {})
    if api.get('status') == 'FAIL':
        cause = api.get('cause', 'API_CHECK_FAILED')
        findings.append(dict(code=cause, confidence='confirmed',
                             evidence=api.get('error', 'See checks.editor_api for the observed discovery/API failure.'),
                             action='Run the explicit recovery command, then repeat the doctor.'))
        if cause == 'DISCOVERY_MISSING':
            findings.append(dict(code='STARTUP_CAUSE_NOT_ESTABLISHED', confidence='unknown',
                                 evidence='Missing discovery alone cannot distinguish unopened editor, failed startup, shutdown, or removed file.',
                                 action='Collect live stacks and MCA startup logs before attributing the original failure.'))
    counts = {}
    for record in report['tools'].values():
        counts[record['status']] = counts.get(record['status'], 0) + 1
    healthy = bool(report['tools']) and all(r['status'] == 'PASS' for r in report['tools'].values())
    healthy = healthy and all(c.get('status') != 'FAIL' for c in checks.values())
    return dict(healthy=healthy, tool_counts=counts, findings=findings)


def save_report(report, output):
    """Preserve every run so a successful recovery cannot erase its evidence."""
    output.parent.mkdir(parents=True, exist_ok=True)
    previous = None
    if output.exists():
        try:
            previous = json.loads(output.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            pass
    report['tool_status_changes'] = []
    if previous:
        for name, item in report['tools'].items():
            before = previous.get('tools', {}).get(name, {}).get('status')
            if before != item['status']:
                report['tool_status_changes'].append(dict(tool=name, before=before, after=item['status']))
    history = output.parent / (output.stem + '_history')
    history.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    if previous:
        # Also preserve a latest report created by an older doctor without history.
        (history / (stamp + '_previous.json')).write_text(json.dumps(previous, ensure_ascii=False, indent=2), encoding='utf-8')
    encoded = json.dumps(report, ensure_ascii=False, indent=2)
    archive = history / (stamp + '_' + uuid.uuid4().hex[:8] + '.json')
    archive.write_text(encoded, encoding='utf-8')
    temporary = output.with_name(output.name + '.' + uuid.uuid4().hex + '.tmp')
    temporary.write_text(encoded, encoding='utf-8')
    temporary.replace(output)
    lines = ['# MCA MCP Doctor', '', report['timestamp_utc'], '',
             '| Tool | Status | Cause |', '|---|---|---|']
    lines.extend('| {} | {} | {} |'.format(n, r['status'], r.get('cause', '')) for n, r in report['tools'].items())
    lines += ['', '## Diagnosis', '']
    for item in report['diagnosis']['findings']:
        lines.append('- **{} ({})**: {} Next: {}'.format(item['code'], item['confidence'], item['evidence'], item['action']))
    lines += ['', *report['limitations'], '', 'History: ' + str(history)]
    output.with_suffix('.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


def process_snapshot():
    """OS process/listener evidence, without sending commands to Maya."""
    if os.name != 'nt':
        return {'status': 'UNTESTED', 'cause': 'WINDOWS_ONLY_OS_SNAPSHOT'}
    processes = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq maya.exe', '/FO', 'CSV', '/NH'],
                               capture_output=True, text=True, errors='replace', timeout=8)
    pids = []
    for row in csv.reader(processes.stdout.splitlines()):
        if len(row) > 1 and row[0].lower() == 'maya.exe' and row[1].isdigit():
            pids.append(int(row[1]))
    sockets = subprocess.run(['netstat', '-ano', '-p', 'tcp'], capture_output=True,
                             text=True, errors='replace', timeout=8)
    listeners = []
    for line in sockets.stdout.splitlines():
        parts = line.split()
        if len(parts) == 5 and parts[3] == 'LISTENING' and parts[4].isdigit() and int(parts[4]) in pids:
            listeners.append({'address': parts[1], 'pid': int(parts[4])})
    return {'status': 'PASS' if processes.returncode == sockets.returncode == 0 else 'UNTESTED',
            'maya_pids': pids, 'maya_tcp_listeners': listeners,
            'note': 'A listening socket is not proof that commands can execute.'}


def stack_snapshot(executable, pids):
    records = []
    for pid in pids:
        try:
            result = subprocess.run([str(executable), 'dump', '--pid', str(pid)],
                                    capture_output=True, text=True, encoding='utf-8',
                                    errors='replace', timeout=8)
            text = result.stdout
            record = {'pid': pid, 'status': 'PASS' if result.returncode == 0 else 'UNTESTED',
                      'stack': text, 'error': result.stderr[:1500]}
            if 'postSecurityWarning' in text:
                record.update(status='FAIL', cause='COMMAND_PORT_APPROVAL_PENDING',
                              explanation='Maya main thread is waiting for its command-port security confirmation. Do not bypass it.')
            records.append(record)
        except (OSError, subprocess.TimeoutExpired) as exc:
            records.append({'pid': pid, 'status': 'UNTESTED', 'error': str(exc)})
    blocked = any(r.get('cause') == 'COMMAND_PORT_APPROVAL_PENDING' for r in records)
    return {'status': 'FAIL' if blocked else 'PASS' if records and all(r['status'] == 'PASS' for r in records) else 'UNTESTED',
            'cause': 'COMMAND_PORT_APPROVAL_PENDING' if blocked else None, 'processes': records}


def startup_evidence(discovery_path, config_path):
    """Record change evidence without exporting user settings or editor text."""
    sources = {
        'config': config_path,
        'client': Path(__file__).with_name('editor_client.py'),
        'doctor': Path(__file__),
    }
    if sys.platform == 'win32':
        scripts = Path(os.environ.get('MAYA_APP_DIR', str(Path.home() / 'Documents/maya'))) / '2024/scripts'
        sources.update(api_server=scripts / 'mca_core/editor_api_server.py',
                       editor_panel=scripts / 'mca_qt/editor_panel.py', user_setup=scripts / 'userSetup.py')
    files = {}
    for key, path in sources.items():
        try:
            stat = path.stat()
            files[key] = dict(path=str(path), modified_utc=datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                              sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        except OSError as exc:
            files[key] = {'path': str(path), 'unavailable': type(exc).__name__}
    log = discovery_path.parent / 'output.log'
    signatures = ['EditorAPI server error:', 'Failed to find available port:',
                  'Auto-open editor failed:', '_open_editor_window failed:', 'Discovery file removed:']
    try:
        # Inspect a bounded tail and retain only counts of known startup signatures.
        with log.open('rb') as stream:
            stream.seek(max(0, log.stat().st_size - 256_000))
            text = stream.read().decode('utf-8', errors='replace')
        logs = {'path': str(log), 'signature_counts': {s: text.count(s) for s in signatures},
                'note': 'Zero counts do not prove startup succeeded; logging levels may suppress events.'}
    except OSError as exc:
        logs = {'path': str(log), 'unavailable': type(exc).__name__}
    return {'status': 'PASS', 'files': files, 'startup_log': logs,
            'note': 'Modification times/hashes establish changes, not their causal relationship to a failure.'}


def classify(message):
    text = message.lower()
    for fragments, code in [
        (('no discovery file',), 'DISCOVERY_MISSING'),
        (('no longer running',), 'DISCOVERY_STALE_PID'),
        (('could not read', 'discovery'), 'DISCOVERY_INVALID'),
        (('could not connect',), 'API_CONNECT_FAILED'),
        (('empty response',), 'API_EMPTY_RESPONSE'),
        (('invalid json',), 'API_INVALID_JSON'),
        (('timed out', 'capture result'), 'DCC_RESULT_TIMEOUT'),
        (('could not retrieve', 'documentation'), 'DOCUMENTATION_FETCH_FAILED'),
        (('no module named',), 'PYTHON_IMPORT_FAILED'),
        (('timeout',), 'TIMEOUT'),
    ]:
        if all(fragment in text for fragment in fragments):
            return code
    return 'TOOL_ERROR'


def summarize_result(result, name):
    texts = [item.text for item in result.content if item.type == 'text']
    if result.isError:
        error = '\n'.join(texts)[:2500]
        return {'status': 'FAIL', 'cause': classify(error), 'error': error}
    if name.startswith('capture_'):
        images = [item for item in result.content if item.type == 'image']
        if not images:
            raise ValueError('Successful capture returned no image')
        sizes = []
        for item in images:
            raw = base64.b64decode(item.data, validate=True)
            if item.mimeType != 'image/png' or not raw.startswith(b'\x89PNG\r\n\x1a\n'):
                raise ValueError('Capture is not a valid PNG header')
            sizes.append(len(raw))
        return {'status': 'PASS', 'image_bytes': sizes}
    record = {'status': 'PASS'}
    if name != 'read_mca_output':
        if not texts:
            raise ValueError('Inspection returned no text payload')
        payload = json.loads(texts[0])
        if not isinstance(payload, dict):
            raise ValueError('Inspection payload must be an object')
        record['payload'] = payload
    else:
        record['text_chars'] = sum(map(len, texts))
    return record


async def worker(request):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    cfg = request['server']
    extra_env = dict(cfg.get('env', {}))
    for key in cfg.get('env_vars', []):
        if key in os.environ:
            extra_env[key] = os.environ[key]
    params = StdioServerParameters(command=cfg['command'], args=cfg.get('args', []),
                                   env=extra_env or None, cwd=cfg.get('cwd'))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=request['timeout'])) as session:
            initialized = await session.initialize()
            if request['action'] == 'list':
                tools = []
                cursor = None
                while True:
                    page = await session.list_tools(cursor=cursor)
                    tools.extend({'name': t.name, 'inputSchema': t.inputSchema} for t in page.tools)
                    cursor = page.nextCursor
                    if not cursor:
                        break
                import importlib.metadata
                from mca_maya_mcp import editor_client
                return {'status': 'PASS', 'server_info': initialized.serverInfo.model_dump(),
                        'sdk_version': importlib.metadata.version('mcp'),
                        'discovery_path': editor_client.DISCOVERY_FILE,
                        'client_module': editor_client.__file__, 'tools': tools}
            result = await session.call_tool(request['name'], request['arguments'])
            return summarize_result(result, request['name'])


def invoke(python, cfg, timeout, action='list', name=None, arguments=None):
    request = dict(server=cfg, timeout=timeout, action=action, name=name, arguments=arguments)
    started = time.monotonic()
    process = subprocess.Popen([python, str(Path(__file__).resolve()), '--worker'],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, encoding='utf-8', errors='replace',
                               env=dict(os.environ, PYTHONIOENCODING='utf-8'))
    try:
        stdout, stderr = process.communicate(json.dumps(request), timeout=timeout + 12)
        try:
            record = json.loads(stdout)
        except ValueError:
            record = {'status': 'FAIL', 'cause': 'WORKER_PROTOCOL_ERROR', 'error': stdout[-2000:]}
        if stderr and record.get('status') != 'PASS':
            record['stderr'] = stderr[-3000:]
    except subprocess.TimeoutExpired:
        # Terminate only this doctor's worker and its diagnostic MCP child.
        if os.name == 'nt':
            subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'], capture_output=True)
        else:
            process.kill()
        try:
            process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
        record = {'status': 'FAIL', 'cause': 'WORKER_TIMEOUT',
                  'error': 'Probe exceeded its deadline; diagnostic worker was terminated.'}
    record['seconds'] = round(time.monotonic() - started, 3)
    return record


def discovery_check(path, timeout):
    record = {'path': str(path)}
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
        port, pid = data.get('port'), data.get('pid')
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('Discovery port must be an integer in 1..65535')
        record.update(port=port, pid=pid)
        if pid is not None:
            if type(pid) is not int or pid <= 0:
                raise ValueError('Discovery pid must be a positive integer')
            from mca_maya_mcp.editor_client import _is_process_alive
            if not _is_process_alive(pid):
                return dict(record, status='FAIL', cause='DISCOVERY_STALE_PID')
    except FileNotFoundError:
        return dict(record, status='FAIL', cause='DISCOVERY_MISSING')
    except (OSError, ValueError, AttributeError) as exc:
        return dict(record, status='FAIL', cause='DISCOVERY_INVALID', error=str(exc))
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall(b'{"jsonrpc":"2.0","id":7821,"method":"get_state","params":{}}\n')
            with sock.makefile('rb') as stream:
                raw = stream.readline(1024 * 1024)
            if not raw:
                return dict(record, status='FAIL', cause='API_EMPTY_RESPONSE')
            response = json.loads(raw)
            if response.get('id') != 7821 or response.get('jsonrpc') != '2.0':
                raise ValueError('JSON-RPC response identity mismatch')
            if 'error' in response:
                return dict(record, status='FAIL', cause='API_RPC_ERROR', error=response['error'])
            state = response.get('result')
            if not isinstance(state, dict) or state.get('server', {}).get('api_port') != port:
                raise ValueError('Listener did not identify as the expected MCA API')
            return dict(record, status='PASS', api_identity_verified=True)
    except socket.timeout as exc:
        return dict(record, status='FAIL', cause='API_RESPONSE_TIMEOUT', error=str(exc))
    except OSError as exc:
        return dict(record, status='FAIL', cause='API_CONNECT_FAILED', error=str(exc))
    except (ValueError, AttributeError) as exc:
        return dict(record, status='FAIL', cause='API_INVALID_RESPONSE', error=str(exc))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=Path.home() / '.codex/config.toml')
    parser.add_argument('--server', default='mca-maya')
    parser.add_argument('--python', help='Worker Python with the MCP SDK installed')
    parser.add_argument('--timeout', type=float, default=20)
    parser.add_argument('--output', type=Path, default=ROOT / 'validation/results/mca_mcp_doctor.json')
    parser.add_argument('--stack-tool', type=Path, help='Optional installed py-spy executable; reads stacks without UI automation')
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        try:
            record = asyncio.run(worker(json.load(sys.stdin)))
        except Exception as exc:
            message = str(exc)
            # ExceptionGroup's top-level message hides the actual transport failure.
            def leaves(error):
                children = getattr(error, 'exceptions', None)
                return [s for child in children for s in leaves(child)] if children else [str(error)]
            message = ' | '.join(leaves(exc))
            record = {'status': 'FAIL', 'cause': classify(message), 'error': message[:3000]}
        print(json.dumps(record, ensure_ascii=True))
        return 0
    if not 0 < args.timeout <= 300:
        parser.error('--timeout must be positive')
    if args.stack_tool is None:
        candidate = shutil.which('py-spy')
        if candidate:
            args.stack_tool = Path(candidate)
    report = {'timestamp_utc': datetime.now(timezone.utc).isoformat(),
              'scope': 'New stdio client using configured server; not the existing Codex host session.',
              'checks': {}, 'tools': {}}
    try:
        report['checks']['os_snapshot'] = process_snapshot()
        if args.stack_tool:
            report['checks']['maya_python_stacks'] = stack_snapshot(args.stack_tool, report['checks']['os_snapshot'].get('maya_pids', []))
        cfg = tomllib.loads(args.config.read_text(encoding='utf-8-sig'))['mcp_servers'][args.server]
        if not cfg.get('command'):
            raise ValueError('Only a configured stdio server with command is supported')
        python = args.python or cfg['command']
        report['checks']['config'] = {'status': 'PASS', 'server': args.server,
                                     'command': cfg['command'], 'enabled': cfg.get('enabled', True)}
        if not cfg.get('enabled', True):
            report['checks']['config'].update(status='FAIL', cause='SERVER_DISABLED_IN_CONFIG')
        print('Checking MCP initialize / tools/list ...', flush=True)
        listing = invoke(python, cfg, args.timeout)
        report['checks']['mcp_handshake'] = listing
        path = Path(listing.get('discovery_path', Path.home() / 'Documents/mca_preferences/MCAEditor/api_port.json'))
        report['checks']['editor_api'] = discovery_check(path, min(args.timeout, 5))
        report['checks']['startup_evidence'] = startup_evidence(path, args.config)
        if listing['status'] == 'PASS':
            node = None
            tools = sorted(listing['tools'], key=lambda t: t['name'] == 'inspect_maya_node')
            for tool in tools:
                name = tool['name']
                print('Checking ' + name + ' ...', flush=True)
                if name not in PROBES:
                    record = {'status': 'UNTESTED', 'cause': 'NO_READ_ONLY_PROBE'}
                elif name == 'inspect_maya_node' and node is None:
                    record = {'status': 'BLOCKED', 'cause': 'NO_NODE_FROM_GRAPH',
                              'error': 'Graph probe must supply a real scene node; no node name is hardcoded.'}
                    api = report['checks']['editor_api']
                    if api['status'] == 'FAIL':
                        record['dependency_cause'] = api['cause']
                else:
                    arguments = {'node': node, 'include_values': False, 'limit': 1} if name == 'inspect_maya_node' else PROBES[name]
                    record = invoke(python, cfg, args.timeout, 'call', name, arguments)
                    if name == 'inspect_maya_graph' and record['status'] == 'PASS':
                        payload = record.get('payload', {})
                        nodes = payload.get('nodes', payload.get('items', []))
                        if nodes:
                            first = nodes[0]
                            node = first.get('name') if isinstance(first, dict) else first
                report['tools'][name] = record
                print('  ' + record['status'] + ' ' + record.get('cause', ''), flush=True)
            advertised = {t['name'] for t in tools}
            for name in PROBES.keys() - advertised:
                report['tools'][name] = {'status': 'MISSING', 'cause': 'NOT_ADVERTISED'}
    except Exception as exc:
        report['checks']['doctor'] = {'status': 'FAIL', 'cause': type(exc).__name__, 'error': str(exc)}
    failures = [c.get('cause') for c in report['checks'].values() if c.get('status') == 'FAIL']
    report['confirmed_failures'] = [c for c in failures if c]
    report['limitations'] = [
        'Missing discovery proves a missing connection file, not that MCA Editor UI is closed.',
        'A timeout alone cannot prove a deadlock, firewall block, or dispatcher failure.',
        'PASS applies only to the recorded probe arguments and time.',
        'Captures may write temporary capture files; reports contain no screenshots or output text.',
    ]
    report['diagnosis'] = diagnose(report)
    save_report(report, args.output)
    print('Report: ' + str(args.output))
    return int(not report['diagnosis']['healthy'])


if __name__ == '__main__':
    raise SystemExit(main())
