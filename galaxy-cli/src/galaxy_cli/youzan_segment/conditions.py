"""Validate an internal boolean tree; never compile an unverified Youzan POST."""
import copy
import datetime as dt
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from jsonschema import Draft202012Validator, FormatChecker

from ..registry import ToolError
from .catalog import form_requirements, option_rows


def object_schema(properties, required):
    return {'type': 'object', 'properties': properties, 'required': required, 'additionalProperties': False}


PREDICATE = object_schema({'category': {'enum': ['attribute', 'measure', 'time', 'done_status']},
                          'key': {'type': 'string', 'minLength': 1},
                          'operator': {'type': 'string', 'minLength': 1}, 'value': {}}, ['category', 'key', 'value'])
LEAF = object_schema({'feature_key': {'type': 'string', 'minLength': 1},
                      'fields': {'type': 'array', 'minItems': 1, 'items': PREDICATE}}, ['feature_key', 'fields'])
GROUP = object_schema({'op': {'enum': ['and', 'or']},
                       'conditions': {'type': 'array', 'minItems': 1, 'items': {'$ref': '#/$defs/node'}}}, ['op', 'conditions'])
CONDITION_SCHEMA = {'type': 'object', '$defs': {'node': {'oneOf': [LEAF, GROUP]}}, '$ref': '#/$defs/node'}


def numeric_schema(config):
    value = {'type': 'number'}
    for source, target in [('min', 'minimum'), ('max', 'maximum')]:
        if source in config:
            value[target] = config[source]
    return value


def range_schema(value):
    return {'type': 'array', 'items': value, 'minItems': 2, 'maxItems': 2}


def field_schema(field, dictionaries):
    """Give the agent a complete predicate schema alongside every component."""
    properties = {'category': {'const': field['category']}, 'key': {'const': field['key']}}
    required = ['category', 'key', 'value']
    operators = [o['key'] for o in field['operators']]
    if operators:
        properties['operator'] = {'enum': operators}
        default = next((o['key'] for o in field['operators'] if o.get('isDefault')), None)
        if default:
            properties['operator']['default'] = default
        required.append('operator')
    config, comp, source = field['component_config'], field['component'], field['option_source']
    unsupported = not field['validation_supported']
    value = {}
    if comp in ('select', 'cascader'):
        data = field.get('options') if source['kind'] == 'inline' else dictionaries.get(source.get('biz_type'), {}).get('options')
        if not isinstance(data, list):
            unsupported = True
        else:
            rows = [r for r in option_rows(data) if not r['disabled']]
            choices = [r['path'] if comp == 'cascader' else r['value'] for r in rows]
            item = {'enum': choices} if choices else {'not': {}}
            value = item if config.get('config', {}).get('multiple') is False else {'type': 'array', 'minItems': 1, 'uniqueItems': True, 'items': item}
    elif comp == 'number_input':
        value = numeric_schema(config)
    elif comp == 'number_input_with_unit':
        units = config.get('config', [])
        if not isinstance(units, list) or not units:
            unsupported = True
        else:
            value = {'oneOf': [object_schema({'unit': {'const': u['unitVal']}, 'amount': numeric_schema(u)}, ['unit', 'amount']) for u in units]}
    elif comp == 'input':
        value = {'type': 'string', 'minLength': 1, 'maxLength': config.get('validator', {}).get('max', {}).get('value', 20)}
    elif comp == 'noop':
        value = {'const': True}
    elif comp == 'date_range_picker':
        date = {'type': 'string', 'format': 'date'}
        if config.get('config', {}).get('featureMode') == 'no-year':
            date = {'type': 'string', 'pattern': r'^\d{2}-\d{2}$'}
        value = object_schema({'start': date, 'end': date}, ['start', 'end'])
        if config.get('config', {}).get('isShowDynamicTimeUnlimitedOption'):
            value = {'oneOf': [value, object_schema({'unlimited': {'const': True}}, ['unlimited'])]}
    if unsupported:
        value = {'not': {}, 'description': '该字段的专用取值/输入适配尚未核实，不能作为已校验条件。'}
    properties['value'] = value
    result = object_schema(properties, required)
    if not unsupported and comp in ('number_input', 'number_input_with_unit') and 'RANGE' in operators:
        ranged = range_schema(numeric_schema(config)) if comp == 'number_input' else {
            'oneOf': [object_schema({'unit': {'const': u['unitVal']}, 'amount': range_schema(numeric_schema(u))}, ['unit', 'amount']) for u in config['config']]}
        # Replace the base value shape when RANGE is selected.
        result['properties']['value'] = {}
        result['allOf'] = [{'if': {'properties': {'operator': {'const': 'RANGE'}}, 'required': ['operator']},
                            'then': {'properties': {'value': ranged}}, 'else': {'properties': {'value': value}}}]
    return result


def validate(catalog, criteria, prepared=None, *, today=None):
    prepared = prepared if prepared is not None else catalog.prepare()
    today = today or dt.datetime.now(ZoneInfo('Asia/Shanghai')).date()
    errors, normalized = [], copy.deepcopy(criteria)

    def error(path, code, message):
        errors.append({'path': path, 'code': code, 'message': message})

    if not Draft202012Validator(CONDITION_SCHEMA).is_valid(criteria):
        return {'valid': False, 'errors': [{'path': '$', 'code': 'invalid_conditions', 'message': '使用 and/or 条件组或 feature_key/fields 条件，不接受任意请求参数。'}],
                'execution_supported': False, 'input_contract': prepared['input_contract']}
    stack = [(normalized, '$')]
    while stack:
        node, path = stack.pop()
        if 'op' in node:
            stack.extend((child, path + '.conditions[' + str(i) + ']') for i, child in enumerate(node['conditions']))
            continue
        try:
            feature = catalog.feature(node['feature_key'])
        except ToolError as failure:
            error(path, failure.code, failure.message)
            continue
        identities = set()
        values_by_key = {p['key']: p['value'] for p in node['fields']}
        for index, predicate in enumerate(node['fields']):
            where = path + '.fields[' + str(index) + ']'
            identity = (predicate['category'], predicate['key'])
            if identity in identities:
                error(where, 'duplicate_field', '同一筛选项内重复子字段，请明确条件关系。')
                continue
            identities.add(identity)
            try:
                field = catalog.field(feature['key'], *identity)
            except ToolError as failure:
                error(where, failure.code, failure.message)
                continue
            if 'operator' not in predicate:
                default = next((o['key'] for o in field['operators'] if o.get('isDefault')), None)
                if default:
                    predicate['operator'] = default
            if not Draft202012Validator(field['input_schema'], format_checker=FormatChecker()).is_valid(predicate):
                error(where, 'invalid_field_value', '子字段、运算符或取值不符合 prepare 中该字段的 input_schema。')
                continue
            value, config, comp = predicate['value'], field['component_config'], field['component']
            if comp in ('number_input', 'number_input_with_unit'):
                if comp == 'number_input_with_unit':
                    config = next(u for u in config['config'] if u['unitVal'] == value['unit'])
                    value = value['amount']
                values = value if predicate.get('operator') == 'RANGE' else [value]
                try:
                    numbers = [Decimal(str(v)) for v in values]
                    precision = config.get('decimal', 0)
                    if any(not n.is_finite() or precision is not None and n.normalize().as_tuple().exponent < -precision for n in numbers):
                        raise ValueError()
                    if len(numbers) == 2 and numbers[0] > numbers[1]:
                        raise ValueError()
                except (InvalidOperation, ValueError):
                    error(where, 'invalid_number', '数值必须有限、精度符合控件配置，区间起点不能大于终点。')
            if comp == 'date_range_picker' and not value.get('unlimited'):
                mode = config.get('config', {}).get('featureMode')
                try:
                    start, end = [dt.date.fromisoformat(('2000-' if mode == 'no-year' else '') + value[k]) for k in ('start', 'end')]
                    if start > end:
                        raise ValueError()
                    if mode != 'no-year':
                        limits = config.get('validator', {})
                        past, future = limits.get('pastMaxDay'), limits.get('futureMaxDay')
                        if past is not None and past >= 0 and start < today - dt.timedelta(days=past):
                            raise ValueError()
                        if future is not None and future >= 0 and end > today + dt.timedelta(days=future):
                            raise ValueError()
                except (ValueError, OverflowError):
                    error(where, 'invalid_date_range', '日期必须真实、顺序正确且满足该控件的日期范围限制。')
            limit = config.get('validator', {}).get('max', {})
            limit = limit.get('value') if isinstance(limit, dict) else limit
            if isinstance(value, (list, str)) and isinstance(limit, (int, float)) and len(value) > limit:
                error(where, 'field_size_exceeded', '选项数量或文本长度超过该控件允许范围。')
        if feature['source'] == 'open':
            error(path, 'open_feature_adapter_required', '扩展条件已提供原始定义，输入适配尚未核实。')
            continue
        rules = form_requirements(feature['template'], values_by_key)
        if values_by_key.get('done_status') == 'undone':
            hidden = form_requirements(feature['template'])
            conditional = [(x['category'], x['key']) for x in hidden['required_fields'] if x.get('when')]
            conditional += [(f['category'], f['key']) for g in hidden['field_groups'] if g.get('when') for f in g['alternatives']]
            if identities & set(conditional):
                error(path, 'hidden_field_conflict', '未做过行为时不填写仅在做过时启用的统计字段。')
        for required in rules['required_fields']:
            if (required['category'], required['key']) not in identities:
                error(path, 'missing_field', '缺少必填子字段：' + required['key'])
        for group in rules['field_groups']:
            alternatives = {(f['category'], f['key']) for f in group['alternatives']}
            chosen = alternatives & identities
            if not chosen and not group['optional']:
                error(path, 'missing_field_group', '必须选择一个子字段：' + '/'.join(sorted(str(k) for _, k in alternatives)))
            if len(chosen) > 1 and not group['multiple']:
                error(path, 'conflicting_field_group', '同组备选字段只能选择一个。')
    result = {'valid': not errors, 'input_valid': not errors, 'errors': errors,
              'execution_supported': False, 'input_contract': prepared['input_contract']}
    if not errors:
        result['criteria'] = normalized
        from .compiler import request_for
        try:
            request_for(catalog, normalized)
            result['execution_supported'] = True
        except ToolError as failure:
            result['valid'] = False
            result['execution_error'] = {'code': failure.code, 'message': failure.message}
            error('$', failure.code, failure.message)
    return result
