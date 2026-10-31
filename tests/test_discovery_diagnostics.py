import json
import pytest
from mca_maya_mcp import editor_client


@pytest.mark.parametrize('data', [[], None, {'port': True}, {'port': '7003'},
                                  {'port': 65536}, {'port': 7003, 'pid': 'bad'},
                                  {'port': 7003, 'pid': False}])
def test_malformed_discovery_is_actionable(tmp_path, monkeypatch, data):
    path = tmp_path / 'api_port.json'
    path.write_text(json.dumps(data))
    monkeypatch.setattr(editor_client, 'DISCOVERY_FILE', str(path))
    with pytest.raises(editor_client.EditorNotRunning, match='Could not read'):
        editor_client.read_discovery()


def test_missing_discovery_does_not_claim_editor_is_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(editor_client, 'DISCOVERY_FILE', str(tmp_path / 'absent'))
    with pytest.raises(editor_client.EditorNotRunning) as error:
        editor_client.read_discovery()
    assert 'does not prove' in str(error.value)


def test_rejected_dcc_execution_does_not_wait_for_missing_capture(tmp_path, monkeypatch):
    monkeypatch.setattr(editor_client, '_RESULT_DIR', str(tmp_path))
    monkeypatch.setattr(editor_client, 'call', lambda *a: {'success': False, 'error': 'Editor panel not registered'})
    monkeypatch.setattr(editor_client.time, 'sleep', lambda _: pytest.fail('Must not poll after a rejected execution'))
    with pytest.raises(editor_client.EditorApiError, match='Editor panel not registered'):
        editor_client.run_capture_script('# read only')
