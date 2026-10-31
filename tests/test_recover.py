import json
from pathlib import Path
import sys
from types import ModuleType

import pytest
from mca_maya_mcp import recover, recovery_maya


@pytest.mark.parametrize('port', [50007, 7001, 7002])
def test_recovery_wire_quotes_paths_and_preserves_receipt_token(monkeypatch, port):
    pending = []
    maya = ModuleType('maya')
    utils = ModuleType('maya.utils')
    utils.executeDeferred = pending.append
    maya.utils = utils
    monkeypatch.setitem(sys.modules, 'maya', maya)
    monkeypatch.setitem(sys.modules, 'maya.utils', utils)
    wire = recover.build_command(Path("C:/space dir/한글'quote/recovery_maya.py"), Path('C:/tmp/result.json'), 'token-123', port)
    source = wire.decode().strip()
    if port != 7002:
        source = json.loads(source[len('python('):-2])
    exec(compile(source, '<recovery-wire>', 'exec'), {})
    assert len(pending) == 1
    calls = []
    import runpy
    monkeypatch.setattr(runpy, 'run_path', lambda *a, **kw: calls.append((a, kw)))
    exec(pending[0], {})
    assert calls[0][1]['init_globals']['_MCA_RECOVERY_TOKEN'] == 'token-123'
    assert calls[0][1]['run_name'] == '__main__'
    assert 'securityWarning' not in source


def test_previous_or_partial_receipt_cannot_claim_success(tmp_path):
    path = tmp_path / 'receipt.json'
    path.write_text('{"success":true,"token":"old"}')
    assert recover.read_result(path, 'new') is None
    path.write_text('{')
    assert recover.read_result(path, 'new') is None


def test_payload_records_import_error_with_matching_token(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, 'maya', None)
    result = tmp_path / 'receipt.json'
    recovery_maya.restore(str(result), 'current-token')
    data = json.loads(result.read_text())
    assert data['token'] == 'current-token'
    assert data['success'] is False
    assert 'maya' in data['error']
