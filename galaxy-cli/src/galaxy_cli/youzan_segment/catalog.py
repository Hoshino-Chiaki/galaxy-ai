"""Expose shop-defined fields without evaluating frontend JavaScript expressions."""
import copy
import json

from ..registry import ToolError
from .client import FEATURES, OPEN_FEATURES, DICTIONARY

BASIC_COMPONENTS = {'select', 'cascader', 'number_input', 'number_input_with_unit', 'date_range_picker', 'input', 'noop'}


def settings(value):
    if value is None:
        return {}
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            raise ToolError('invalid_upstream_response', '有赞返回的控件配置不是有效 JSON。', 1) from None
    if not isinstance(value, dict):
        raise ToolError('invalid_upstream_response', '有赞返回的控件配置格式异常。', 1)
    return value


def nodes(template):
    if not isinstance(template, list):
        raise ToolError('invalid_upstream_response', '筛选控件模板必须是数组。', 1)
    for item in template:
        if not isinstance(item, dict):
            raise ToolError('invalid_upstream_response', '筛选控件模板格式异常。', 1)
        yield item
        for key in ('children', 'group'):
            if key in item:
                yield from nodes(item[key])


def normalize_feature(feature):
    required = ('key', 'name', 'group', 'filterFields', 'formSchema')
    if not isinstance(feature, dict) or any(k not in feature for k in required):
        raise ToolError('invalid_upstream_response', '筛选定义缺少字段配置。', 1)
    feature = copy.deepcopy(feature)
    if not isinstance(feature['formSchema'], dict) or not isinstance(feature['filterFields'], list):
        raise ToolError('invalid_upstream_response', '筛选定义的字段或模板格式异常。', 1)
    template = feature['formSchema'].get('template', [])
    all_nodes = list(nodes(template))
    bindings = {}
    for item in all_nodes:
        if item.get('tag') == 'field':
            bindings.setdefault((item.get('category'), item.get('key')), []).append(item)
    fields = []
    for source in feature['filterFields']:
        if not isinstance(source, dict) or not all(isinstance(source.get(k), str) for k in ('category', 'key')):
            raise ToolError('invalid_upstream_response', '筛选子字段标识缺失。', 1)
        identity = (source['category'], source['key'])
        widgets = bindings.get(identity, [])
        components = list(dict.fromkeys(w.get('comp', '') for w in widgets))
        configs = [settings(w.get('compProps')) for w in widgets]
        # Preserve differing renderings instead of quietly choosing the first one.
        consistent = bool(widgets) and len(set(components)) == 1 and all(c == configs[0] for c in configs)
        field = {
            'category': identity[0], 'key': identity[1], 'title': source.get('title', identity[1]),
            'operators': copy.deepcopy(source.get('opts', [])),
            'component': components[0] if len(components) == 1 else None,
            'component_config': configs[0] if consistent else {},
            'validation_supported': consistent and components[0] in BASIC_COMPONENTS,
        }
        if consistent:
            field['dynamic_config'] = [settings(w.get('dynamicProps')) for w in widgets if w.get('dynamicProps')]
        if 'dataSources' in source:
            field['options'] = copy.deepcopy(source['dataSources'])
            field['option_source'] = {'kind': 'inline'}
        elif source.get('dataSourceBizType'):
            field['option_source'] = {'kind': 'dictionary', 'biz_type': source['dataSourceBizType']}
        else:
            field['option_source'] = {'kind': 'specialized' if field['component'] not in BASIC_COMPONENTS else 'none'}
        fields.append(field)
    return {
        'key': feature['key'], 'name': feature['name'], 'group': feature['group'],
        'subgroup': feature.get('subGroup', ''), 'sort': feature.get('featureSort', 0),
        'source': 'native', 'fields': fields, 'template': template,
    }


def normalize_open(feature):
    """Open behavior definitions use component metadata, not native formSchema."""
    if not isinstance(feature, dict) or not all(k in feature for k in ('key', 'name', 'group', 'type')):
        raise ToolError('invalid_upstream_response', '扩展筛选定义格式异常。', 1)
    fields = []
    for category, items in [('attribute', feature.get('attributeComponents', [])), ('measure', feature.get('measureComponents', []))]:
        for source in items:
            datatype = source.get('dataType')
            component = ('select' if datatype in ('ENUM', 'LIST') else 'number_input' if datatype in ('INTEGER', 'DECIMAL', 'NUMBER') else 'input' if datatype == 'STRING' else None)
            config = {'unit': source.get('unit', '')}
            if datatype == 'INTEGER':
                config['decimal'] = 0
            field = {'category': category, 'key': source['key'], 'title': source.get('name', source['key']),
                     'component': component, 'component_config': config,
                     'operators': [],
                     'validation_supported': False, 'option_source': {'kind': 'none'}, 'data_type': datatype}
            if 'dictDataList' in source:
                field.update(options=copy.deepcopy(source['dictDataList']), option_source={'kind': 'inline'})
            elif source.get('attributeSearchKey'):
                field['option_source'] = {'kind': 'open_attribute', 'search_key': source['attributeSearchKey']}
            fields.append(field)
    if feature.get('timeComponent', {}).get('enabled'):
        fields.insert(0, {'category': 'time', 'key': 'time', 'title': '时间', 'component': 'date_range_picker',
                         'operators': [], 'component_config': copy.deepcopy(feature['timeComponent']),
                         'option_source': {'kind': 'none'}, 'validation_supported': False})
    return {'key': feature['key'], 'name': feature['name'], 'group': feature['group'],
            'subgroup': feature.get('subGroup', ''), 'sort': 10000,
            'source': 'open', 'type': feature['type'], 'fields': fields,
            'definition': copy.deepcopy(feature), 'template': []}


class Catalog:
    def __init__(self, client):
        self.client = client
        self.features = [normalize_feature(f) for f in client.get(FEATURES, {'bizSource': 'CROWD'})]
        self.features += [normalize_open(f) for f in client.get(OPEN_FEATURES)]
        self.features.sort(key=lambda f: f['sort'])
        self.by_key = {f['key']: f for f in self.features}
        if len(self.by_key) != len(self.features):
            raise ToolError('invalid_upstream_response', '有赞返回重复筛选标识，不能确定字段含义。', 1)
        self.dictionaries = {}

    def feature(self, key):
        if key not in self.by_key:
            raise ToolError('unknown_feature', '筛选字段不在当前店铺配置中，请重新 prepare。')
        return self.by_key[key]

    def field(self, feature_key, category, key):
        matches = [f for f in self.feature(feature_key)['fields'] if f['category'] == category and f['key'] == key]
        if len(matches) != 1:
            raise ToolError('unknown_field', '子字段不存在或不能唯一确定，请使用 prepare 返回的字段。')
        return matches[0]

    def values(self, field):
        kind = field['option_source']['kind']
        if kind == 'inline':
            return field['options']
        if kind == 'dictionary':
            biz = field['option_source']['biz_type']
            if biz not in self.dictionaries:
                self.dictionaries[biz] = self.client.get(DICTIONARY, {'bizType': biz})
            return self.dictionaries[biz]
        raise ToolError('option_source_unavailable', '该控件使用专用取值接口或自由输入，当前基础层未提供候选列表。')

    def prepare(self):
        """Resolve every dictionary once, sharing it by reference across fields."""
        from .conditions import field_schema, CONDITION_SCHEMA
        from .compiler import field_execution_error
        groups, dictionaries, unresolved, components, features = {}, {}, [], {}, []
        component_ids = {}
        for feature in self.features:
            group = groups.setdefault(feature['group'], {})
            group[feature['subgroup']] = group.get(feature['subgroup'], 0) + 1
            for field in feature['fields']:
                source = field['option_source']
                if source['kind'] == 'inline':
                    option_rows(field['options'])  # Fail on malformed definitions, not an empty success.
                    source['status'] = 'ready'
                elif source['kind'] == 'dictionary':
                    biz = source['biz_type']
                    if biz not in dictionaries:
                        try:
                            rows = self.values(field)
                            option_rows(rows)
                            dictionaries[biz] = {'status': 'ready', 'options': rows}
                        except ToolError as error:
                            if error.code == 'credential_expired':
                                raise
                            dictionaries[biz] = {'status': 'unavailable', 'error': {'code': error.code, 'message': error.message}}
                    source['status'] = dictionaries[biz]['status']
                    source['dictionary_ref'] = biz
                elif source['kind'] in ('specialized', 'open_attribute'):
                    source['status'] = 'adapter_required'
                else:
                    source['status'] = 'not_applicable'
                if source['status'] in ('adapter_required', 'unavailable'):
                    unresolved.append({'feature_key': feature['key'], 'category': field['category'], 'field_key': field['key'], 'status': source['status']})
                    field['validation_supported'] = False
                field['input_schema'] = field_schema(field, dictionaries)
                reason = field_execution_error(field)
                field['execution_supported'] = reason is None and feature['source'] == 'native'
                if reason or feature['source'] == 'open':
                    field['execution_error'] = {'code': 'condition_adapter_required',
                        'message': reason or '开放平台扩展条件的提交适配尚未核实。'}
                    if not any(x['feature_key'] == feature['key'] and x['category'] == field['category']
                               and x['field_key'] == field['key'] for x in unresolved):
                        unresolved.append({'feature_key': feature['key'], 'category': field['category'],
                            'field_key': field['key'], 'status': 'adapter_required'})
            # Repeated event fields share a definition. All referenced definitions
            # and dictionaries travel in this response; no further discovery call.
            view = {key: value for key, value in feature.items() if key not in ('fields', 'template', 'definition')}
            view['fields'] = []
            for field in feature['fields']:
                definition = {key: value for key, value in field.items() if key != 'dynamic_config'}
                signature = json.dumps(definition, sort_keys=True, ensure_ascii=False)
                identifier = component_ids.setdefault(signature, 'c' + str(len(component_ids) + 1))
                components[identifier] = definition
                view['fields'].append({'category': field['category'], 'key': field['key'], 'component_ref': identifier})
            view['field_requirements'] = form_requirements(feature['template']) if feature['source'] == 'native' else {'adapter_required': True}
            view['execution_supported'] = feature['source'] == 'native' and all(f['execution_supported'] for f in feature['fields'])
            if feature['source'] == 'open':
                view['source_definition'] = feature['definition']
            features.append(view)
        return {'schema_version': 1, 'groups': [{'name': group, 'count': sum(sub.values()),
                            'subgroups': [{'name': name, 'count': count} for name, count in sub.items()]}
                           for group, sub in groups.items()],
                'features': features, 'components': components, 'total': len(self.features), 'dictionaries': dictionaries,
                'unresolved_fields': unresolved, 'options_complete': not unresolved,
                'condition_schema': CONDITION_SCHEMA, 'execution_supported': False,
                'input_contract': 'galaxy.customer-segment.conditions.v1',
                'notes': ['以上条件是 Galaxy 内部输入格式，不是有赞保存请求。',
                          'features[].fields[].component_ref 在同包 components 中对应完整子字段定义，无需再次调用工具；提交条件时使用 category/key，不传 component_ref。',
                          '金额和数量按 component_config 显示单位填写，基础校验不应用 multiplier。',
                          '字段 execution_supported=true 才已适配提交；含可选未适配字段的功能仍可只选择已支持的字段，最终以 validate 的整组结果为准。',
                          'adapter_required/unavailable 的字段不可编造候选值；prepare 不创建、估算、读取或删除分群。']}


def form_requirements(template, values=None):
    optional = {n.get('target') for n in nodes(template) if n.get('tag') == 'group-btn'}
    result = {'required_fields': [], 'field_groups': []}
    def visit(items, when=None):
        for item in items:
            visible = item.get('style', {}).get('visible')
            # Only interpret this exact observed dependency. Never eval templates.
            if visible in ("${done_status}=='done'", '${done_status}==done', "${done_status}='done'"):
                condition = {'key': 'done_status', 'value': 'done'}
                if values is not None and values.get('done_status') != 'done':
                    continue
            else:
                condition = when
            if item.get('tag') == 'field':
                if item.get('category') not in optional:
                    result['required_fields'].append({'category': item['category'], 'key': item['key'],
                        **({'when': condition} if condition else {})})
            elif item.get('tag') == 'field-group':
                options = [{'category': n['category'], 'key': n['key']} for n in nodes(item.get('group', [])) if n.get('tag') == 'field']
                result['field_groups'].append({'optional': item.get('category') in optional,
                                              'multiple': item.get('category') in optional, 'alternatives': options,
                                              **({'when': condition} if condition else {})})
            elif item.get('tag') == 'fragment':
                visit(item.get('children', []), condition)
    visit(template)
    return result


def option_rows(options):
    """Flatten dictionaries without losing parent paths (cascaders)."""
    result = []
    def visit(rows, parents, disabled=False):
        if not isinstance(rows, list):
            raise ToolError('invalid_upstream_response', '候选字典结构异常。', 1)
        for row in rows:
            if not isinstance(row, dict) or 'value' not in row or not isinstance(row.get('text'), str):
                raise ToolError('invalid_upstream_response', '候选字典缺少名称或实际取值。', 1)
            path = parents + [row['value']]
            unavailable = disabled or bool(row.get('disabled', False))
            result.append({'text': row['text'], 'value': row['value'], 'path': path,
                           'disabled': unavailable, 'is_default': bool(row.get('isDefault', False))})
            if row.get('children'):
                visit(row['children'], path, unavailable)
    visit(options, [])
    return result
