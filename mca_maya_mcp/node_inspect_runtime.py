"""Read-only queries executed inside Maya; never creates nodes or loads plugins."""
import maya.cmds as cmds
import maya.api.OpenMaya as om


def page(items, offset, limit):
    return dict(items=items[offset:offset + limit], total=len(items), offset=offset,
                next_offset=offset + limit if offset + limit < len(items) else None)


def attr_info(obj):
    fn = om.MFnAttribute(obj)
    result = dict(name=fn.name, short_name=fn.shortName, api_type=obj.apiTypeStr)
    for key in ('readable', 'writable', 'connectable', 'keyable', 'hidden', 'array',
                'storable', 'dynamic', 'channelBox'):
        result[key] = getattr(fn, key)
    parent = fn.parent
    result['parent'] = None if parent.isNull() else om.MFnAttribute(parent).name
    if obj.hasFn(om.MFn.kCompoundAttribute):
        compound = om.MFnCompoundAttribute(obj)
        result['children'] = [om.MFnAttribute(compound.child(i)).name
                              for i in range(compound.numChildren())]
    return result


def attribute_page(attributes, search, offset, limit):
    """Build detailed metadata only for the requested page."""
    matches = [a for a in attributes if search in om.MFnAttribute(a).name.lower()]
    result = page(matches, offset, limit)
    result['items'] = [attr_info(a) for a in result['items']]
    return result


def connection_index(connected_plugs, attribute_names):
    """Index existing connections once, including array/compound ancestors."""
    result = {name: dict(incoming=[], outgoing=[]) for name in attribute_names}
    for local in connected_plugs:
        ancestor = local
        names = set()
        while True:
            name = om.MFnAttribute(ancestor.attribute()).name
            if name in result:
                names.add(name)
            if ancestor.isChild:
                ancestor = ancestor.parent()
            elif ancestor.isElement:
                ancestor = ancestor.array()
            else:
                break
        if names:
            for direction, destination, source in (('incoming', True, False),
                                                   ('outgoing', False, True)):
                pairs = []
                for remote in local.connectedTo(destination, source):
                    pairs.extend([local.name(), remote.name()])
                for name in names:
                    result[name][direction].extend(pairs)
    return result


def inspect(action, p):
    version = cmds.about(version=True)
    if not str(version).startswith('2024'):
        raise RuntimeError('These tools target Maya 2024; connected version: ' + str(version))
    offset, limit = p.get('offset', 0), p.get('limit', 100)
    search = p.get('search', '').lower()
    if action == 'types':
        types = sorted(set(cmds.allNodeTypes(includeAbstract=p.get('include_abstract', False)) or []))
        result = page([t for t in types if search in t.lower()], offset, limit)
        result['scope'] = 'Registered types only; unloaded plugins are excluded. Abstract types may not be creatable.'
    elif action == 'type':
        name = p['node_type']
        cls = om.MNodeClass(name)
        result = attribute_page((cls.attribute(i) for i in range(cls.attributeCount)),
                                search, offset, limit)
        for a in result['items']:
            for flag in ('attributeType', 'listDefault', 'listEnum', 'minimum', 'maximum', 'softMin', 'softMax'):
                try:
                    a[flag] = cmds.attributeQuery(a['name'], type=name, **{flag: True})
                except RuntimeError:
                    pass  # Not every attribute supports defaults, ranges, or enum fields.
        result.update(node_type=name, classification=cls.classification,
                      plugin=cls.pluginName, type_id=cls.typeId.id(),
                      documentation='https://help.autodesk.com/cloudhelp/2024/ENU/Maya-Tech-Docs/Nodes/' + name + '.html',
                      limitations='Class attributes only; instance dynamic attributes and values require inspect_maya_node.')
    elif action == 'graph':
        editors = sorted(e for e in (cmds.lsUI(editors=True) or [])
                         if cmds.objectTypeUI(e) == 'nodeEditor')
        scope = p.get('scope', 'scene')
        if scope == 'editor':
            editor = p.get('editor')
            if not editor:
                if len(editors) != 1:
                    raise ValueError('Specify editor from available editors: ' + repr(editors))
                editor = editors[0]
            if editor not in editors:
                raise ValueError('Unknown node editor: ' + editor)
            nodes = cmds.nodeEditor(editor, query=True, getNodeList=True) or []
            nodes = cmds.ls(nodes, long=True) or []
        else:
            nodes = cmds.ls(selection=scope == 'selection', long=True, dependencyNodes=True) or []
        nodes = sorted(set(n for n in nodes if search in n.lower()))
        result = page(nodes, offset, limit)
        result['items'] = [dict(name=n, node_type=cmds.nodeType(n)) for n in result['items']]
        result.update(scope=scope, available_editors=editors,
                      connection_detail_tool='inspect_maya_node')
    elif action == 'node':
        matches = cmds.ls(p['node'], long=True) or []
        if len(matches) != 1:
            raise ValueError('Node must resolve to exactly one object: ' + repr(matches))
        node = matches[0]
        selection = om.MSelectionList()
        selection.add(node)
        fn = om.MFnDependencyNode(selection.getDependNode(0))
        result = attribute_page((fn.attribute(i) for i in range(fn.attributeCount())),
                                search, offset, limit)
        try:
            connections = connection_index(fn.getConnections(), [a['name'] for a in result['items']])
            connection_error = None
        except Exception as exc:
            connections, connection_error = {}, str(exc)
        for a in result['items']:
            plug = node + '.' + a['name']
            a['connections_format'] = 'Alternating local plug, remote plug; includes array/compound descendants.'
            if connection_error is None:
                a['connections'] = connections[a['name']]
            else:
                a['connection_query_error'] = connection_error
            try:
                if not cmds.objExists(plug):
                    a['value_status'] = 'No directly addressable plug; array descendants require element indices.'
                    continue
                a['data_type'] = cmds.getAttr(plug, type=True)
                a['locked'] = cmds.getAttr(plug, lock=True)
                if p.get('include_values', False):
                    if a['array'] or a['data_type'] not in (
                            'bool', 'byte', 'char', 'short', 'long', 'enum', 'float', 'double',
                            'doubleAngle', 'doubleLinear', 'time', 'string', 'float2', 'float3',
                            'double2', 'double3', 'long2', 'long3', 'short2', 'short3', 'matrix'):
                        a['value_status'] = 'Skipped array or bulk/unsupported data; connections remain available.'
                    else:
                        value = cmds.getAttr(plug)
                        if isinstance(value, str) and len(value) > 4096:
                            a['value'], a['value_truncated'] = value[:4096], True
                        else:
                            a['value'] = value
            except Exception as exc:
                a['query_error'] = str(exc)
        result.update(node=node, node_type=fn.typeName,
                      values_requested=p.get('include_values', False),
                      limitations='Values can evaluate the dependency graph. Large arrays are omitted. Connections are queried per attribute page.')
    else:
        raise ValueError('Unknown action: ' + action)
    result['maya_version'] = version
    return result
