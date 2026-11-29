"""Captured component definitions; no live customer queries or platform writes."""
import copy
import datetime as dt
import io
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from jsonschema import Draft202012Validator

from galaxy_cli.cli import main
from galaxy_cli.context import FRAME
from galaxy_cli.registry import ToolError, load_registry
from galaxy_cli.tools.youzan.customer_segment import INPUT, normalize, run
from galaxy_cli.youzan_segment.catalog import Catalog, option_rows
from galaxy_cli.youzan_segment.client import SegmentClient, FEATURES, OPEN_FEATURES, DICTIONARY, EXPORT_FIELDS, CUSTOMER_PAGE
from galaxy_cli.youzan_segment.conditions import validate
from galaxy_cli.youzan_segment.export_options import normalize_export_options, choose_export_columns

FIXTURE = json.loads((Path(__file__).parent / 'fixtures/customer_segment.json').read_text())
CREDS = {'sid': 'fixture-private-sid-123456', 'csrf': 'fixture-private-csrf-123456', 'kdt_id': '123456', 'origin': 'https://crm.youzan.com'}


class Client:
    def __init__(self):
        self.calls = []
    def get(self, path, params=None):
        self.calls.append((path, params))
        if path == FEATURES:
            return copy.deepcopy(FIXTURE['native'])
        if path == OPEN_FEATURES:
            return copy.deepcopy(FIXTURE['open'])
        if path == DICTIONARY and params['bizType'] in FIXTURE['dictionaries']:
            return copy.deepcopy(FIXTURE['dictionaries'][params['bizType']])
        raise ToolError('fixture_dictionary_missing', '此测试只捕获了销售渠道字典。')
    def redact(self, value):
        return value
    def export_fields(self):
        return copy.deepcopy(FIXTURE['export_fields'])


@pytest.fixture
def prepared():
    client = Client()
    catalog = Catalog(client)
    return client, catalog, catalog.prepare()


def leaf(key, *fields):
    return {'feature_key': key, 'fields': list(fields)}


def field(key, value, category='attribute', operator=None):
    return {'category': category, 'key': key, 'value': value, **({'operator': operator} if operator else {})}


def check(prepared, criteria):
    _, catalog, bundle = prepared
    return validate(catalog, criteria, bundle, today=dt.date(2026, 11, 28))


def test_full_bundle_and_each_dynamic_dictionary_requested_once(prepared):
    client, catalog, bundle = prepared
    assert bundle['total'] == 150 and len(bundle['features']) == 150 and len(bundle['groups']) == 8
    requested = [p['bizType'] for path, p in client.calls if path == DICTIONARY]
    assert len(requested) == len(set(requested)) == 18
    refs = [f['component_ref'] for feature in bundle['features'] for f in feature['fields']]
    assert len(refs) > len(set(refs)) and set(refs) == set(bundle['components'])
    assert bundle['dictionaries']['SALES_CHANNEL']['options'] == FIXTURE['dictionaries']['SALES_CHANNEL']
    assert bundle['dictionaries']['GOODS_CATEGORY']['status'] == 'unavailable'
    assert not bundle['options_complete'] and not bundle['execution_supported']
    assert len({f['component'] for feat in catalog.features if feat['source'] == 'native' for f in feat['fields']}) == 22
    for component in bundle['components'].values():
        Draft202012Validator.check_schema(component['input_schema'])
    assert 'template' not in bundle['features'][0]


def test_nested_boolean_conditions_and_actual_values(prepared):
    criteria = {'op': 'and', 'conditions': [leaf('gender', field('gender', ['1'])),
        {'op': 'or', 'conditions': [leaf('age', field('age', 18, operator='GREATER_THAN')),
                                   leaf('age', field('age', [30, 40], operator='RANGE'))]}]}
    result = check(prepared, criteria)
    assert result['valid'] and result['criteria']['conditions'][0]['fields'][0]['operator'] == 'CONTAIN'
    assert result['criteria']['conditions'][1]['op'] == 'or'
    assert 'operator' not in criteria['conditions'][0]['fields'][0]
    assert not check(prepared, leaf('gender', field('gender', ['男'])))['valid']
    assert not check(prepared, leaf('gender', field('gender', ['1', '1'])))['valid']


def test_payment_requires_time_channel_and_measure(prepared):
    criteria = leaf('payTradeCount', field('time', {'start': '2026-11-01', 'end': '2026-11-28'}, 'time'),
                    field('sales_channel_id', ['0', '1']), field('total_count', 0, 'measure'))
    result = check(prepared, criteria)
    assert result['valid'] and result['criteria']['fields'][-1]['operator'] == 'GREATER_THAN'
    missing = check(prepared, leaf('payTradeCount', field('total_count', 0, 'measure')))
    assert not missing['valid'] and 'missing_field' in {e['code'] for e in missing['errors']}
    criteria['fields'][1]['value'] = ['not-a-channel']
    assert not check(prepared, criteria)['valid']


@pytest.mark.parametrize('value,operator', [(201, 'EQUALS'), (-1, 'EQUALS'), ([50, 20], 'RANGE'), (True, 'EQUALS'), (float('nan'), 'EQUALS')])
def test_invalid_numbers_ranges_and_boolean(prepared, value, operator):
    assert not check(prepared, leaf('age', field('age', value, operator=operator)))['valid']


def test_currency_precision_and_units(prepared):
    result = check(prepared, leaf('storedBalance', field('storedBalance', 12.34, operator='GREATER_THAN')))
    assert result['valid'] and result['criteria']['fields'][0]['value'] == 12.34
    assert not check(prepared, leaf('storedBalance', field('storedBalance', 12.345, operator='GREATER_THAN')))['valid']
    baby = leaf('babyAgeStage', field('diyBabyAgeStage', {'unit': 1, 'amount': 30}, operator='EQUALS'))
    assert check(prepared, baby)['valid']
    baby['fields'][0]['value']['amount'] = 181
    assert not check(prepared, baby)['valid']


def test_dates_and_birthday_alternatives(prepared):
    assert check(prepared, leaf('birthday', field('birthday', {'start': '02-29', 'end': '03-01'}, 'time')))['valid']
    assert not check(prepared, leaf('birthday', field('birthday', {'start': '02-30', 'end': '03-01'}, 'time')))['valid']
    both = leaf('birthday', field('birthday', {'start': '01-01', 'end': '02-01'}, 'time'),
                field('birthday_with_year', {'start': '2000-01-01', 'end': '2000-02-01'}, 'time'))
    result = check(prepared, both)
    assert not result['valid'] and any(e['code'] == 'conflicting_field_group' for e in result['errors'])
    # Captured estimate_v2 accepted static future dates even when the date picker
    # labels its mode no-future. Enforce the explicit validator bounds, not a UI hint.
    assert check(prepared, leaf('createdAt', field('createdAt', {'start': '2026-11-28', 'end': '2026-11-29'}, 'time')))['valid']
    assert not check(prepared, leaf('createdAt', field('createdAt', {'start': '2026-11-28', 'end': '2099-11-29'}, 'time')))['valid']
    unlimited = check(prepared, leaf('createdAt', field('createdAt', {'unlimited': True}, 'time')))
    assert unlimited['input_valid'] and not unlimited['valid'] and not unlimited['execution_supported']


def test_unresolved_values_and_specialized_adapters_are_not_valid(prepared):
    assert not check(prepared, leaf('srcChannel', field('srcChannel', ['made-up'])))['valid']
    assert not check(prepared, leaf('cartGoods', field('cartGoods', ['123'])))['valid']
    result = check(prepared, leaf('GUIDECB_76400', field('total_count', 1, 'measure')))
    assert not result['valid'] and any(e['code'] == 'open_feature_adapter_required' for e in result['errors'])
    assert check(prepared, leaf('not-real', field('value', 1)))['errors'][0]['code'] == 'unknown_feature'


def test_cascader_disabled_parent_and_paths():
    rows = option_rows([{'text': 'parent', 'value': 'p', 'disabled': True, 'children': [{'text': 'child', 'value': 'c'}]}])
    assert rows[1]['path'] == ['p', 'c'] and rows[1]['disabled']


@pytest.mark.parametrize('arguments', [{}, {'action': 'create'}, {'action': 'prepare', 'feature_key': 'gender'},
    {'action': 'prepare', 'url': 'https://outside.invalid'}, {'action': 'prepare', 'sid': 'secret'},
    {'action': 'validate'}, {'action': 'validate', 'criteria': []}])
def test_writes_url_credentials_and_per_component_drilling_rejected(arguments):
    with pytest.raises(ToolError):
        normalize(arguments)


def test_real_cli_handler_fixed_get_endpoints_and_secret_redaction(monkeypatch, capsys):
    requests = []
    page_csrf = 'fixture-fresh-page-csrf-123456'
    class Opener:
        def open(self, request, **_):
            requests.append(request)
            url = urlsplit(request.full_url)
            assert url.hostname == 'crm.youzan.com'
            if request.full_url == CUSTOMER_PAGE:
                assert request.get_method() == 'GET'
                return io.BytesIO(('<script>window._global={"csrf_token":' + json.dumps(page_csrf) + '}</script>').encode())
            if url.path == EXPORT_FIELDS:
                assert request.get_method() == 'POST' and json.loads(request.data) == {}
                assert request.headers['Csrf-token'] == page_csrf
                return io.BytesIO(json.dumps({'code': 0, 'data': FIXTURE['export_fields']}).encode())
            assert request.get_method() == 'GET' and request.headers['Csrf-token'] == CREDS['csrf']
            if url.path == FEATURES:
                data = FIXTURE['native']
            elif url.path == OPEN_FEATURES:
                data = FIXTURE['open']
            else:
                assert url.path == DICTIONARY
                data = FIXTURE['dictionaries'].get(parse_qs(url.query)['bizType'][0], [])
            return io.BytesIO(json.dumps({'code': 0, 'data': data}).encode())
    monkeypatch.setattr('urllib.request.build_opener', lambda *_: Opener())
    context = FRAME.set({'categories': {'youzan': CREDS}})
    try:
        assert main(['youzan', 'customer-segment', '--input', '{"action":"prepare"}']) == 0
    finally:
        FRAME.reset(context)
    output = capsys.readouterr().out
    data = json.loads(output)['data']
    assert data['total'] == 150 and len(requests) == 22
    assert data['export_fields']['total'] == 69
    assert CREDS['csrf'] == 'fixture-private-csrf-123456'
    for secret in [CREDS['sid'], CREDS['csrf'], page_csrf]:
        assert secret not in output
    definition = load_registry().get('youzan.customer-segment').describe()
    assert definition['input_schema'] == INPUT and 'HAR' not in definition['description']


def test_expired_context_cannot_be_empty_success(monkeypatch):
    class Opener:
        def open(self, *_args, **_kwargs):
            return io.BytesIO(b'{"code":401,"msg":"expired","data":[]}')
    monkeypatch.setattr('urllib.request.build_opener', lambda *_: Opener())
    with pytest.raises(ToolError):
        run(SegmentClient(CREDS), {'action': 'prepare'})


def test_dynamic_export_fields_and_ai_subset_only_add_mandatory_columns():
    options = normalize_export_options(FIXTURE['export_fields'])
    assert options['total'] == 69 and options['required_codes'] == ['customerName', 'nickName', 'mobile']
    assert [len(c['fields']) for c in options['categories']] == [37, 14, 15, 3]
    assert choose_export_columns(options, ['points']) == ['customerName', 'nickName', 'mobile', 'points']
    assert choose_export_columns(options, []) == options['required_codes']
    with pytest.raises(ToolError):
        choose_export_columns(options, ['客户积分'])
    Draft202012Validator.check_schema(options['selection_schema'])
    assert not Draft202012Validator(options['selection_schema']).is_valid(['points'])
    small = normalize_export_options({'categoryMapping': {'custom': '其他店铺'}, 'fieldInfo': {'custom': [
        {'categoryCode': 'custom', 'code': 'differentField', 'desc': '另一字段'}]}})
    assert small['total'] == 1 and small['required_codes'] == []
    Draft202012Validator.check_schema(small['selection_schema'])


def test_validate_ai_export_columns_and_unavailable_metadata_are_explicit():
    client = Client()
    criteria = leaf('gender', field('gender', ['1']))
    result = run(client, {'action': 'validate', 'criteria': criteria, 'export_columns': ['points']})['data']
    assert result['valid'] and result['export_columns'] == ['customerName', 'nickName', 'mobile', 'points']
    result = run(client, {'action': 'validate', 'criteria': criteria, 'export_columns': ['not-real']})['data']
    assert not result['valid'] and 'criteria' not in result
    assert result['errors'][-1]['code'] == 'invalid_export_columns'
    def failed():
        raise ToolError('page_context_required', '页面上下文不可用')
    client.export_fields = failed
    result = run(client, {'action': 'prepare'})['data']
    assert result['total'] == 150 and result['export_fields']['status'] == 'unavailable'
    assert 'required_codes' not in result['export_fields']
