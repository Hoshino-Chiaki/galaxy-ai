"""Compile validated display values to the observed official crowd request."""
import json
from decimal import Decimal

from ..registry import ToolError


COMPONENTS = {'select', 'cascader', 'number_input', 'number_input_with_unit', 'date_range_picker', 'input', 'noop'}


def field_execution_error(field):
    """Wire support is distinct from having a dictionary or an input schema."""
    if not field['validation_supported']:
        return '该字段的候选值或专用输入适配尚未完成。'
    if field['component'] not in COMPONENTS:
        return '该控件的官方提交格式尚未核实。'
    if field['key'] in ('memberAllChannelIds', 'relationType', 'memberBindKdtIds'):
        return '该字段还需要专用关系人/店铺转换。'
    if field['component'] == 'date_range_picker' and field['component_config'].get('config', {}).get('isLunarMode'):
        return '农历日期的提交格式尚未核实，不能按公历提交。'
    if field['category'] not in ('attribute', 'measure', 'time', 'done_status'):
        return '该字段类别尚未适配。'
    return None


def scaled(value, multiplier):
    number = Decimal(str(value)) * Decimal(str(multiplier))
    return int(number) if number == number.to_integral_value() else float(number)


def native_values(spec, predicate):
    value, comp, config = predicate['value'], spec['component'], spec['component_config']
    if comp == 'number_input_with_unit':
        unit = next(u for u in config['config'] if u['unitVal'] == value['unit'])
        amounts = value['amount'] if predicate['operator'] == 'RANGE' else [value['amount']]
        # Frontend AR stores [{unit, value}] and scales using the selected unit.
        return [{'unit': value['unit'], 'value': scaled(v, unit.get('multiplier', 1))} for v in amounts]
    if comp == 'noop':
        # The native noop control registers an empty array, not a boolean.
        return []
    if comp == 'cascader':
        # Preserve paths, including a single-select path as one list item.
        return [value] if config.get('config', {}).get('multiple') is False else value
    values = value if isinstance(value, list) else [value]
    return [scaled(v, config.get('multiplier', 1)) for v in values] if comp == 'number_input' else values


def compile_conditions(catalog, node):
    if 'op' in node:
        return {'crowdRuleType': 'OPERATION', 'operator': node['op'].upper(),
                'children': [compile_conditions(catalog, child) for child in node['conditions']]}
    fields, done_state = [], None
    for predicate in node['fields']:
        category, key, value = predicate['category'], predicate['key'], predicate['value']
        spec = catalog.field(node['feature_key'], category, key)
        comp, config = spec['component'], spec['component_config']
        failure = field_execution_error(spec)
        if failure:
            raise ToolError('condition_adapter_required', node['feature_key'] + '/' + key + '：' + failure)
        if category == 'done_status' and comp == 'select':
            done_state = value
            continue
        if category == 'time' and comp == 'date_range_picker':
            if value.get('unlimited'):
                raise ToolError('condition_adapter_required', '不限时间与动态“截止今日”的语义不同，尚未核实完整不限时请求；请指定明确日期。')
            native = {'mode': 'static', 'start': {'dateValue': value['start']},
                'end': {'dateValue': value['end']}, 'timeKey': key}
        elif category in ('attribute', 'measure') and comp != 'date_range_picker':
            values = native_values(spec, predicate)
            if category == 'attribute':
                native = {'attributeKey': key, 'metricValueList': values}
            else:
                native = {'measureDimension': key, 'measureValue': values}
            if predicate.get('operator'):
                native['operator'] = predicate['operator']
        else:
            raise ToolError('condition_adapter_required', '该条件的官方请求转换尚未核实：' + node['feature_key'] + '/' + key)
        fields.append({'category': category, 'categoryDataStr': json.dumps(native, ensure_ascii=False, separators=(',', ':'), allow_nan=False)})
    rule = {'featureKey': node['feature_key'], 'conditions': fields}
    if done_state is not None:
        rule['doneState'] = done_state
    return {'crowdRuleType': 'EXPRESSION', 'featureRule': rule}


def flatten_groups(node):
    """Collapse associative groups without distributing or changing AND/OR."""
    if node['crowdRuleType'] == 'EXPRESSION':
        return node
    children = []
    for child in node['children']:
        child = flatten_groups(child)
        if child['crowdRuleType'] == 'OPERATION' and len(child['children']) == 1:
            child = child['children'][0]
        if child.get('operator') == node['operator']:
            children.extend(child['children'])
        else:
            children.append(child)
    return {**node, 'children': children}


def request_for(catalog, criteria, name=''):
    condition = flatten_groups(compile_conditions(catalog, criteria))
    if condition['crowdRuleType'] != 'OPERATION':
        condition = {'crowdRuleType': 'OPERATION', 'operator': 'AND', 'children': [condition]}
    # Official advanced editor has root -> branch -> expression. Preserve boolean
    # meaning without distributing AND/OR (which can exponentially enlarge input).
    condition['children'] = [
        {'crowdRuleType': 'OPERATION', 'operator': 'AND', 'children': [child]}
        if child['crowdRuleType'] == 'EXPRESSION' else child for child in condition['children']]
    if any(c['crowdRuleType'] != 'OPERATION' or any(g['crowdRuleType'] != 'EXPRESSION' for g in c['children']) for c in condition['children']):
        raise ToolError('condition_depth_unsupported', '平台已验证的高级筛选支持外层条件组和内层条件；请保持逻辑意义并简化嵌套，不擅自展开或丢失条件。')
    return {'editorMode': 'advance_version', 'condition': condition, 'crowdName': name}
