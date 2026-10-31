"""Doctor must not turn missing evidence into an asserted root cause."""
import base64
import json
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest
from mca_maya_mcp import doctor, editor_client


def test_missing_discovery_is_not_editor_closed(tmp_path):
    result = doctor.discovery_check(tmp_path / 'absent.json', .1)
    assert result['cause'] == 'DISCOVERY_MISSING'


@pytest.mark.parametrize('value', [True, '7003', 0, 65536, None])
def test_invalid_port_is_not_contacted(tmp_path, value):
    path = tmp_path / 'api.json'
    path.write_text(json.dumps({'port': value}))
    with patch.object(doctor.socket, 'create_connection') as connect:
        assert doctor.discovery_check(path, .1)['cause'] == 'DISCOVERY_INVALID'
    connect.assert_not_called()


def test_stale_pid_is_not_contacted(tmp_path, monkeypatch):
    path = tmp_path / 'api.json'
    path.write_text('{"port":7003,"pid":123}')
    monkeypatch.setattr(editor_client, '_is_process_alive', lambda pid: False)
    assert doctor.discovery_check(path, .1)['cause'] == 'DISCOVERY_STALE_PID'


def test_success_flag_does_not_hide_bad_capture():
    result = NS(isError=False, content=[NS(type='image', mimeType='image/png',
                                          data=base64.b64encode(b'bad').decode())])
    with pytest.raises(ValueError):
        doctor.summarize_result(result, 'capture_maya_viewport')


def test_tool_error_is_failure():
    result = NS(isError=True, content=[NS(type='text', text='no discovery file at X')])
    assert doctor.summarize_result(result, 'read_mca_output')['status'] == 'FAIL'


def test_capture_timeout_is_distinct_from_connection():
    assert doctor.classify('Timed out waiting for capture result') == 'DCC_RESULT_TIMEOUT'
    assert doctor.classify('Could not connect to MCA Editor') == 'API_CONNECT_FAILED'


def test_live_stack_proves_approval_wait():
    response = NS(returncode=0, stdout='MainThread\npostSecurityWarning (CommandPort.py:61)', stderr='')
    with patch.object(doctor.subprocess, 'run', return_value=response):
        result = doctor.stack_snapshot(Path('py-spy.exe'), [123])
    assert result['cause'] == 'COMMAND_PORT_APPROVAL_PENDING'


def test_stack_access_denied_is_not_healthy():
    response = NS(returncode=1, stdout='', stderr='Access denied')
    with patch.object(doctor.subprocess, 'run', return_value=response):
        assert doctor.stack_snapshot(Path('py-spy.exe'), [123])['status'] == 'UNTESTED'


def test_unknown_startup_cause_remains_unknown():
    report = {'checks': {'editor_api': {'status': 'FAIL', 'cause': 'DISCOVERY_MISSING'}}, 'tools': {}}
    findings = doctor.diagnose(report)['findings']
    assert next(f for f in findings if f['code'] == 'STARTUP_CAUSE_NOT_ESTABLISHED')['confidence'] == 'unknown'
    assert not doctor.diagnose(report)['healthy']


def test_history_retains_failure_after_recovery(tmp_path):
    target = tmp_path / 'latest.json'
    failed = dict(timestamp_utc='before', checks={}, tools={'read_mca_output': {'status': 'FAIL'}}, limitations=[])
    failed['diagnosis'] = doctor.diagnose(failed)
    doctor.save_report(failed, target)
    healthy = dict(timestamp_utc='after', checks={}, tools={'read_mca_output': {'status': 'PASS'}}, limitations=[])
    healthy['diagnosis'] = doctor.diagnose(healthy)
    doctor.save_report(healthy, target)
    assert json.loads(target.read_text())['diagnosis']['healthy']
    assert healthy['tool_status_changes'] == [{'tool': 'read_mca_output', 'before': 'FAIL', 'after': 'PASS'}]
    history = [json.loads(p.read_text()) for p in (tmp_path / 'latest_history').glob('*.json')]
    assert any(r['tools']['read_mca_output']['status'] == 'FAIL' for r in history)


def test_empty_tool_list_never_counts_as_healthy():
    assert not doctor.diagnose({'checks': {}, 'tools': {}})['healthy']


def test_startup_evidence_keeps_counts_not_user_text(tmp_path):
    config = tmp_path / 'config.toml'
    config.write_text('SECRET_SETTING_DO_NOT_EXPORT')
    (tmp_path / 'output.log').write_text('EditorAPI server error: PRIVATE_OUTPUT\n')
    result = doctor.startup_evidence(tmp_path / 'api_port.json', config)
    encoded = json.dumps(result)
    assert 'SECRET_SETTING_DO_NOT_EXPORT' not in encoded
    assert 'PRIVATE_OUTPUT' not in encoded
    assert result['startup_log']['signature_counts']['EditorAPI server error:'] == 1
