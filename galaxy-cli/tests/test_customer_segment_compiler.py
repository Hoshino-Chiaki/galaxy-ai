"""Regression checks against the captured editor's Dt, AR, R6 and Dn contracts."""
import itertools
import json

import pytest

from galaxy_cli.tools.youzan.customer_segment import run, DESCRIPTION
from galaxy_cli.youzan_segment.catalog import Catalog
from galaxy_cli.youzan_segment.compiler import request_for
from test_customer_segment import leaf, field
from test_customer_segment_jobs import FlowClient


class CategoryClient(FlowClient):
    def get(self, path, params=None):
        if params and params.get('bizType') == 'GOODS_CATEGORY':
            return [{'text': '童装', 'value': '28340194', 'children': [{'text': '外套', 'value': 'coat'}]},
                    {'text': '童鞋', 'value': '28340177'}]
        return super().get(path, params)


def combined():
    return {'op': 'and', 'conditions': [
        leaf('babyAgeStage', field('diyBabyAgeStage', {'unit': 4, 'amount': 6}, operator='LESS_THAN_OR_EQUALS')),
        leaf('boughtCategoryIds', field('time', {'start': '2026-06-01', 'end': '2026-08-31'}, 'time'),
             field('sales_channel_id', ['0', '1']),
             field('boughtCategoryIds', [['28340194'], ['28340177']]))]}


def expressions(payload):
    return [child['featureRule'] for branch in payload['condition']['children'] for child in branch['children']]


def native_fields(rule):
    return [json.loads(f['categoryDataStr']) for f in rule['conditions']]


def test_combined_count_compiles_all_conditions_and_sends_one_estimate_only():
    client = CategoryClient()
    result = run(client, {'action': 'validate', 'criteria': combined()})['data']
    assert result['valid'] and result['input_valid'] and result['execution_supported']
    result = run(client, {'action': 'estimate', 'criteria': combined()})['data']
    assert result['estimated_count'] == 2 and result['estimate_only']
    assert [action for action, _ in client.api_calls] == ['estimate']
    age, purchase = expressions(client.api_calls[0][1])
    assert native_fields(age) == [{'attributeKey': 'diyBabyAgeStage', 'operator': 'LESS_THAN_OR_EQUALS',
                                  'metricValueList': [{'unit': 4, 'value': 6}]}]
    time, channel, category = native_fields(purchase)
    assert time == {'mode': 'static', 'start': {'dateValue': '2026-06-01'},
                    'end': {'dateValue': '2026-08-31'}, 'timeKey': 'time'}
    assert channel['metricValueList'] == ['0', '1']
    assert category['metricValueList'] == [['28340194'], ['28340177']]


@pytest.mark.parametrize('unit,amount', [(4, [1, 6]), (3, [6, 72]), (1, [0, 180])])
def test_age_unit_ranges_preserve_each_unit_and_value(unit, amount):
    client = CategoryClient()
    criteria = leaf('babyAgeStage', field('diyBabyAgeStage', {'unit': unit, 'amount': amount}, operator='RANGE'))
    run(client, {'action': 'estimate', 'criteria': criteria})
    values = native_fields(expressions(client.api_calls[0][1])[0])[0]['metricValueList']
    assert values == [{'unit': unit, 'value': n} for n in amount]


@pytest.mark.parametrize('value', [{'unit': 4, 'amount': 15}, {'unit': 4, 'amount': -1},
    {'unit': 999, 'amount': 6}, {'unit': 4, 'amount': True}, {'unit': 4, 'amount': 1.5}])
def test_bad_age_is_rejected_before_any_business_request(value):
    client = CategoryClient()
    result = run(client, {'action': 'estimate', 'criteria': leaf('babyAgeStage', field('diyBabyAgeStage', value))})['data']
    assert not result['valid'] and not client.api_calls


def test_selected_unit_currency_multiplier_applied_once():
    client = CategoryClient()
    criteria = leaf('consumeUpgradeProgress',
        field('consumeUpgradeInput', {'unit': 1, 'amount': 12.34}, operator='GREATER_THAN'),
        field('consumeLevel', 'test-level'))
    catalog = Catalog(client)
    # The fixture lacks the live level dictionary; set only this captured select's options.
    level = catalog.field('consumeUpgradeProgress', 'attribute', 'consumeLevel')
    level.update(options=[{'value': 'test-level', 'text': '测试等级'}], option_source={'kind': 'inline'})
    bundle = catalog.prepare()
    from galaxy_cli.youzan_segment.conditions import validate
    result = validate(catalog, criteria, bundle)
    assert result['valid']
    payload = request_for(catalog, result['criteria'])
    assert native_fields(expressions(payload)[0])[0]['metricValueList'] == [{'unit': 1, 'value': 1234}]


def test_cascader_paths_not_flattened_and_invalid_parent_child_rejected():
    client = CategoryClient()
    criteria = combined()
    criteria['conditions'][1]['fields'][-1]['value'] = [['28340194', 'coat']]
    run(client, {'action': 'estimate', 'criteria': criteria})
    assert native_fields(expressions(client.api_calls[0][1])[1])[-1]['metricValueList'] == [['28340194', 'coat']]
    criteria['conditions'][1]['fields'][-1]['value'] = [['28340177', 'coat']]
    client.api_calls.clear()
    result = run(client, {'action': 'estimate', 'criteria': criteria})['data']
    assert not result['valid'] and not client.api_calls


def test_event_text_and_done_state_are_native_not_attribute_hacks():
    client = CategoryClient()
    criteria = leaf('yz_order', field('yz_order_time', {'start': '2026-06-01', 'end': '2026-08-31'}, 'time'),
                    field('done_status', 'done', 'done_status'), field('total_count', 0, 'measure'),
                    field('goods_name', '鞋'))
    result = run(client, {'action': 'estimate', 'criteria': criteria})['data']
    assert result['status'] == 'estimated'
    rule = expressions(client.api_calls[0][1])[0]
    assert rule['doneState'] == 'done'
    assert all(f['category'] != 'done_status' for f in rule['conditions'])
    assert native_fields(rule)[-1]['metricValueList'] == ['鞋']
    criteria['fields'][1]['value'] = 'undone'
    criteria['fields'].pop(2)
    client.api_calls.clear()
    assert run(client, {'action': 'estimate', 'criteria': criteria})['data']['status'] == 'estimated'
    assert expressions(client.api_calls[0][1])[0]['doneState'] == 'undone'
    criteria['fields'].append(field('total_count', 1, 'measure'))
    client.api_calls.clear()
    result = run(client, {'action': 'estimate', 'criteria': criteria})['data']
    assert not result['valid'] and not client.api_calls
    assert result['errors'][0]['code'] == 'hidden_field_conflict'


def test_noop_and_month_day_birthday():
    client = CategoryClient()
    run(client, {'action': 'estimate', 'criteria': leaf('ascriptionShop', field('noAscriptionShop', True))})
    assert native_fields(expressions(client.api_calls[0][1])[0]) == [{'attributeKey': 'noAscriptionShop', 'metricValueList': []}]
    client.api_calls.clear()
    run(client, {'action': 'estimate', 'criteria': leaf('birthday', field('birthday', {'start': '02-29', 'end': '03-01'}, 'time'))})
    assert native_fields(expressions(client.api_calls[0][1])[0])[0]['start'] == {'dateValue': '02-29'}
    result = run(client, {'action': 'validate', 'criteria': leaf('birthday', field('birthday', {'start': '12-20', 'end': '01-10'}, 'time'))})['data']
    assert not result['valid']


def test_prepare_does_not_confuse_validation_and_execution_capability():
    result = run(CategoryClient(), {'action': 'prepare'})['data']
    for key in ['boughtCategoryIds', 'babyAgeStage']:
        feature = next(f for f in result['features'] if f['key'] == key)
        assert feature['execution_supported']
        assert all(result['components'][f['component_ref']]['execution_supported'] for f in feature['fields'])
    special = next(f for f in result['features'] if f['key'] == 'cartGoods')
    assert not special['execution_supported']
    assert any(not result['components'][f['component_ref']]['execution_supported'] for f in special['fields'])
    # A legal field value alone is insufficient if wire conversion is unverified.
    result = run(CategoryClient(), {'action': 'validate', 'criteria': leaf('createdAt', field('createdAt', {'unlimited': True}, 'time'))})['data']
    assert result['input_valid'] and not result['valid'] and not result['execution_supported']
    assert result['errors'][0]['code'] == 'condition_adapter_required'


@pytest.mark.parametrize('op', ['and', 'or'])
def test_nested_associative_boolean_groups_preserve_truth_table(op):
    leaves = [leaf('gender', field('gender', ['1'])), leaf('age', field('age', 6)), leaf('storedBalance', field('storedBalance', 1))]
    # Use known unique feature keys for checking grouping truth, not live execution.
    catalog = Catalog(CategoryClient()); catalog.prepare()
    criteria = {'op': op, 'conditions': [leaves[0], {'op': op, 'conditions': [leaves[1], leaves[2]]}]}
    wire = request_for(catalog, criteria)['condition']
    def evaluate(node, values):
        if node['crowdRuleType'] == 'EXPRESSION':return values[node['featureRule']['featureKey']]
        return (all if node['operator'] == 'AND' else any)(evaluate(c, values) for c in node['children'])
    for flags in itertools.product([False, True], repeat=3):
        values = dict(zip(['gender', 'age', 'storedBalance'], flags))
        assert evaluate(wire, values) == (all if op == 'and' else any)(flags)


def test_unrepresentable_boolean_depth_fails_instead_of_changing_logic():
    a = leaf('gender', field('gender', ['1']))
    criteria = {'op': 'and', 'conditions': [a, {'op': 'or', 'conditions': [a, {'op': 'and', 'conditions': [a, a]}]}]}
    client = CategoryClient()
    result = run(client, {'action': 'estimate', 'criteria': criteria})['data']
    assert not result['valid'] and not client.api_calls
    assert result['execution_error']['code'] == 'condition_depth_unsupported'


def test_invalid_export_column_names_identify_the_actual_error():
    client = CategoryClient()
    result = run(client, {'action': 'validate', 'criteria': combined(), 'export_columns': ['lastTradeTime']})['data']
    assert not result['valid'] and 'lastTradeTime' in result['errors'][-1]['message']
    assert '一次 estimate' in DESCRIPTION and '不自行删条件' in DESCRIPTION


def test_default_integer_precision_accepts_integral_float_but_not_fraction():
    client = CategoryClient()
    for number, valid in [(6.0, True), (6.5, False)]:
        result = run(client, {'action': 'validate', 'criteria': leaf('babyAgeStage',
            field('diyBabyAgeStage', {'unit': 4, 'amount': number}, operator='LESS_THAN_OR_EQUALS'))})['data']
        assert result['valid'] is valid


def test_single_select_category_path_remains_nested_in_native_array():
    catalog = Catalog(CategoryClient())
    spec = catalog.field('boughtCategoryIds', 'attribute', 'boughtCategoryIds')
    spec['component_config'] = {'config': {'multiple': False}}
    bundle = catalog.prepare()
    criteria = combined(); criteria['conditions'][1]['fields'][-1]['value'] = ['28340194', 'coat']
    from galaxy_cli.youzan_segment.conditions import validate
    checked = validate(catalog, criteria, bundle)
    assert checked['valid']
    rule = expressions(request_for(catalog, checked['criteria']))[1]
    assert native_fields(rule)[-1]['metricValueList'] == [['28340194', 'coat']]
