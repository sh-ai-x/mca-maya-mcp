import asyncio
import json

import pytest

from mca_maya_mcp import node_editor as n, server


@pytest.mark.parametrize('params', [{'limit': 0}, {'offset': -1}, {'limit': True},
                                    {'include_values': 'yes'}, {'node': 42}])
def test_invalid_queries_never_reach_maya(monkeypatch, params):
    monkeypatch.setattr(n.editor_client, 'run_capture_script', lambda code: pytest.fail('Maya called'))
    with pytest.raises(ValueError):
        n.query('node', params)


def test_generated_source_preserves_node_as_data(monkeypatch):
    captured = []
    name = 'x\'\nraise RuntimeError("injected")#'
    monkeypatch.setattr(n.editor_client, 'run_capture_script', lambda code: captured.append(code) or {})
    n.query('node', {'node': name})
    code = captured[0]
    compile(code, '<test>', 'exec')
    assert repr({'node': name}) in code


def test_document_parser_preserves_cells_and_removes_scripts():
    parser = n.DocumentText()
    parser.feed('<h1>Menu</h1><script>secret()</script><p>Pin <b>node</b></p><tr><td>A</td><td> B</td></tr>')
    value = ''.join(parser.parts)
    assert 'secret' not in value
    assert 'Pin node' in value
    assert 'A B' in ' '.join(value.split())


def test_document_search_paging_and_source(monkeypatch):
    monkeypatch.setattr(n, 'document_lines', lambda url: ['Pin node', 'Other', 'Unpin node'])
    result = n.documentation({'search': 'pin', 'limit': 1})
    assert result['total'] == 2
    assert result['next_offset'] == 1
    assert result['items'][0]['line'] == 1
    assert '/2024/ENU/' in result['source']


def test_document_path_traversal_rejected():
    with pytest.raises(ValueError):
        n.documentation({'source': 'node', 'node_type': '../../foo'})


def test_new_tool_dispatch_returns_structured_json(monkeypatch):
    monkeypatch.setattr(n, 'query', lambda action, p: {'action': action, 'items': []})
    result = asyncio.run(server.handle_call_tool('inspect_maya_graph', {}))
    assert json.loads(result[0].text) == {'action': 'graph', 'items': []}
