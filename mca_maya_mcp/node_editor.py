"""Node Editor knowledge and bounded, read-only Maya inspection."""
import json
import re
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from urllib.request import urlopen

from . import editor_client

BASE = 'https://help.autodesk.com/cloudhelp/2024/ENU/'
SOURCES = {
    'menus': BASE + 'Maya-Basics/files/GUID-6AA14E01-4E9D-4DD4-9ECE-49646C9A917C.htm',
    'marking_menus': BASE + 'Maya-Basics/files/GUID-B99E6112-CECD-4F1A-8520-265C1407E904.htm',
    'preferences': BASE + 'Maya-Customizing/files/GUID-29B4D1FC-1861-4828-8236-6E6F1F24BFD3.htm',
    'command': BASE + 'Maya-Tech-Docs/CommandsPython/nodeEditor.html',
}


class DocumentText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.skip += 1
        if tag in ('p', 'div', 'br', 'tr', 'li', 'h1', 'h2', 'h3', 'h4', 'dt', 'dd'):
            self.parts.append('\n')
        if tag in ('td', 'th'):
            self.parts.append(' ')

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.skip = max(0, self.skip - 1)
        if tag in ('p', 'div', 'tr', 'li', 'h1', 'h2', 'h3', 'h4', 'dt', 'dd'):
            self.parts.append('\n')

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


@lru_cache(maxsize=128)
def document_lines(url):
    with urlopen(url, timeout=15) as response:
        if not response.geturl().startswith(BASE):
            raise ValueError('Documentation redirected outside Maya 2024 ENU sources')
        data = response.read(2_000_001)
        if len(data) > 2_000_000:
            raise ValueError('Documentation exceeds 2 MB limit')
    parser = DocumentText()
    parser.feed(data.decode('utf-8-sig', errors='replace'))
    lines = [' '.join(line.split()) for line in ''.join(parser.parts).splitlines()]
    lines = [line for line in lines if line]
    if not lines:
        raise ValueError('Documentation contains no readable text')
    return lines


def validate(p):
    for name, default, minimum, maximum in (('offset', 0, 0, 10_000_000), ('limit', 100, 1, 200)):
        value = p.get(name, default)
        if type(value) is not int or not minimum <= value <= maximum:
            raise ValueError('%s must be an integer in [%s, %s]' % (name, minimum, maximum))
    for name in ('search', 'node', 'node_type', 'editor'):
        if name in p and (not isinstance(p[name], str) or len(p[name]) > 1024):
            raise ValueError(name + ' must be a string of at most 1024 characters')
    for name in ('include_values', 'include_abstract'):
        if name in p and type(p[name]) is not bool:
            raise ValueError(name + ' must be a boolean')


def query(action, p):
    validate(p)
    if action in ('type', 'node') and not p.get('node_type' if action == 'type' else 'node'):
        raise ValueError('node_type or node is required')
    if action == 'graph' and p.get('scope', 'scene') not in ('scene', 'selection', 'editor'):
        raise ValueError('scope must be scene, selection or editor')
    source = Path(__file__).with_name('node_inspect_runtime.py').read_text(encoding='utf-8')
    code = source + '\n_mcp_maya_results = inspect(' + repr(action) + ', ' + repr(p) + ')\n'
    result = editor_client.run_capture_script(code)
    if not isinstance(result, dict):
        raise editor_client.EditorApiError('Expected an inspection object from Maya')
    return result


def documentation(p):
    validate(p)
    source = p.get('source', 'menus')
    if source == 'node':
        node_type = p.get('node_type', '')
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', node_type):
            raise ValueError('node_type must be a Maya node type identifier')
        url = BASE + 'Maya-Tech-Docs/Nodes/' + node_type + '.html'
    elif source in SOURCES:
        url = SOURCES[source]
    else:
        raise ValueError('Unknown documentation source')
    try:
        lines = document_lines(url)
    except Exception as exc:
        raise RuntimeError('Could not retrieve Maya 2024 documentation from %s: %s. Plugin nodes may have no Autodesk page.' % (url, exc)) from exc
    search = p.get('search', '').lower()
    matches = [dict(line=i + 1, text=line) for i, line in enumerate(lines) if search in line.lower()]
    offset, limit = p.get('offset', 0), p.get('limit', 100)
    return dict(source=url, maya_version='2024', items=matches[offset:offset + limit],
                total=len(matches), offset=offset,
                next_offset=offset + limit if offset + limit < len(matches) else None,
                available_sources=list(SOURCES) + ['node'],
                coverage='Official documentation text, including menu/toolbar, contextual marking menus, preferences, command flags and node references. Not a guarantee of every plugin or dynamic UI entry.',
                cache='Successful documents cached until MCP server restart.')


PAGE = {'offset': {'type': 'integer', 'minimum': 0, 'default': 0},
        'limit': {'type': 'integer', 'minimum': 1, 'maximum': 200, 'default': 100},
        'search': {'type': 'string', 'maxLength': 1024, 'description': 'Case-insensitive substring filter.'}}


def tool_definitions():
    from mcp.types import Tool
    specs = [
        ('get_maya_node_editor_documentation', 'Read searchable Maya 2024 official documentation. Page through menus, marking_menus, preferences, command, or node (requires node_type). Internet required; returns source URL and coverage limits.',
         dict(source={'type': 'string', 'enum': list(SOURCES) + ['node'], 'default': 'menus'}, node_type={'type': 'string'}), []),
        ('list_maya_node_types', 'Search all node types currently registered in Maya 2024, including loaded plugins. Does not load plugins or create nodes.',
         dict(include_abstract={'type': 'boolean', 'default': False}), []),
        ('inspect_maya_node_type', 'Read node type classification, plugin, and paginated attribute structure/flags without creating nodes. For descriptions/defaults/ranges use official node documentation.',
         dict(node_type={'type': 'string'}), ['node_type']),
        ('inspect_maya_graph', 'List scene, selected, or active-tab Node Editor nodes and types, and available Node Editor names. Use inspect_maya_node for connections and values.',
         dict(scope={'type': 'string', 'enum': ['scene', 'selection', 'editor'], 'default': 'scene'}, editor={'type': 'string'}), []),
        ('inspect_maya_node', 'Read one scene node: paginated attributes, incoming/outgoing plug pairs, and optional values. Values may evaluate DG; bulk arrays are skipped. No scene edits.',
         dict(node={'type': 'string'}, include_values={'type': 'boolean', 'default': False}), ['node']),
    ]
    return [Tool(name=name, description=desc, inputSchema=dict(type='object',
                properties=dict(PAGE, **props), required=required, additionalProperties=False))
            for name, desc, props, required in specs]


def dispatch(name, arguments):
    if name == 'get_maya_node_editor_documentation':
        result = documentation(arguments)
    else:
        action = {'list_maya_node_types': 'types', 'inspect_maya_node_type': 'type',
                  'inspect_maya_graph': 'graph', 'inspect_maya_node': 'node'}[name]
        result = query(action, arguments)
    return json.dumps(result, ensure_ascii=False)
