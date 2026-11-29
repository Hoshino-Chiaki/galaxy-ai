import copy
import io
import json
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest

from galaxy_cli.registry import ToolError, load_registry
from galaxy_cli.youzan_custom_report.catalog import compact_catalog, snapshot
from galaxy_cli.youzan_custom_report.client import ReportClient, PAGE, BASE
from galaxy_cli.youzan_custom_report.report import normalize, run, METRICS

META = json.loads((Path(__file__).parent / 'fixtures/custom_report_meta.json').read_text())
SELECTION = {'start_date': '2026-11-22', 'end_date': '2026-11-28',
             'dimension_ids': [426, 572], 'metric_ids': [1439]}
PREVIEW = {'dataValues': {'currentRange': {'startDay': 20261122, 'endDay': 20261128},
                         'data': [{'par': {'currentValue': '20261122'},
                                   'hq_goods_id': {'currentValue': 1},
                                   'goods_visit_uv': {'currentValue': 5}}]},
           'indexMetaResult': {'dimensionDisplayMetas': [], 'indexDisplayMetas': []}}


class Client:
    def __init__(self):
        self.calls = []
        self.meta = copy.deepcopy(META)
        self.allowed_shops = [111, 222]
        self.preview = copy.deepcopy(PREVIEW)

    def api(self, action, **kwargs):
        self.calls.append((action, kwargs))
        if action == 'meta': return copy.deepcopy(self.meta)
        if action == 'shops':
            return {'hasNext': False, 'items': [{'kdtId': i, 'shopName': '测试店铺' + str(i)} for i in self.allowed_shops]}
        assert action == 'preview'
        return copy.deepcopy(self.preview)

    def redact(self, value): return value


def call(client, action, **overrides):
    args = {'action': action, **SELECTION}
    if action in ('validate', 'preview'): args['filters'] = []
    args.update(overrides)
    return run(client, args)['data']


def test_pinned_catalog_and_manual_are_discoverable_without_credentials_or_network():
    registry = load_registry()
    result = registry.invoke('youzan.custom-report', {'action': 'catalog'})['data']
    assert len(result['dimensions']) == 77 and len(result['metrics']) == 396
    assert len({m['id'] for m in result['metrics']}) == 396
    assert next(m['name'] for m in result['metrics'] if m['id'] == 1439) == '商品访客数'
    assert 'youzan.custom-report' in {r['tool'] for r in registry.invoke('help', {})['data']}
    manual = registry.invoke('help', {'tool': 'youzan.custom-report'})['data'][0]['description']
    for text in ['available_filters', 'supported=false', 'complete=false', '最多10行', '不必额外调用 validate', '不能为了通过校验删掉']:
        assert text in manual
    raw = json.dumps(snapshot(), ensure_ascii=False)
    assert all(secret not in raw.lower() for secret in ['csrf_token', 'cookie', 'access_token', '199367', '186073'])
    result['dimensions'].clear()
    assert len(compact_catalog()['dimensions']) == 77


def test_prepare_uses_actual_four_filters_and_live_authorized_shop_choices():
    client = Client()
    result = call(client, 'prepare')
    assert result['valid'] and result['status'] == 'prepared'
    assert len(result['compatible_dimension_ids']) == 14
    assert len(result['compatible_metric_ids']) == 69
    assert len(result['available_filters']) == 4
    assert 557 not in {f['dimension_id'] for f in result['available_filters']}
    shop = next(f for f in result['available_filters'] if f['dimension_id'] == 426)
    assert shop['supported'] and [v['value'] for v in shop['values']] == ['111', '222']
    assert next(m['indexDescOuter'] for m in result['selected_metrics'] if m['id'] == 1439)
    assert result['execution']['full_export_supported'] is True
    assert client.calls[0][1]['body']['id'] == client.calls[0][1]['body']['reportTemplateId'] == 18


def test_invalid_combinations_and_missing_parent_are_not_silently_changed():
    for dims, metrics in [([426, 557], [1439]), ([426, 572], [1397]), ([937], [1439])]:
        client = Client()
        result = call(client, 'preview', dimension_ids=dims, metric_ids=metrics)
        assert not result['valid'] and result['status'] == 'invalid_conditions'
        assert [action for action, _ in client.calls] == ['meta']
        assert result['selection']['dimension_ids'] == dims
        assert result['selection']['metric_ids'] == metrics


@pytest.mark.parametrize('filters,code', [
    ([{'dimension_id': 557, 'operator': 'EQUAL', 'values': ['28340177']}], 'filter_not_allowed'),
    ([{'dimension_id': 571, 'operator': 'EQUAL', 'values': ['0']}], 'filter_adapter_required'),
    ([{'dimension_id': 426, 'operator': 'EQUAL', 'values': ['999']}], 'filter_value_denied'),
])
def test_invalid_filters_prevent_execution_instead_of_broadening_scope(filters, code):
    client = Client()
    result = call(client, 'preview', filters=filters)
    assert not result['valid'] and result['errors'][0]['code'] == code
    assert not any(a == 'preview' for a, _ in client.calls)
    assert result['filters'] == filters


def test_allowed_shop_is_compiled_and_preview_is_never_full_export():
    client = Client()
    filters = [{'dimension_id': 426, 'operator': 'EQUAL', 'values': ['222', '111']}]
    result = call(client, 'preview', filters=filters)
    assert result['status'] == 'previewed' and result['complete'] is False
    assert result['coverage'] == 'preview_only' and result['preview_limit'] == 10
    assert result['rows'] == PREVIEW['dataValues']['data']
    body = client.calls[-1][1]['body']
    assert body['reportName'] and body['reportTitle']  # Captured empty reportName caused a real rejection.
    assert body['dimensionIdList'] == [426, 572] and body['indexIdList'] == [1439]
    assert body['summaryType'] == 1 and body['businessDay'] is False
    native = body['dimensionFilterList'][0]
    assert native['dimensionId'] == 426 and native['fieldCode'] == 'kdt_id'
    assert native['shop'] == [222, 111] and native['filterValue'] == '222,111'
    assert native['operator'] == 'EQUAL' and native['type'] == 'shop'
    assert 'csrf_token' not in body  # Only the HTTP client injects page credentials.


def test_rechecks_compatibility_and_shop_scope_after_prepare_without_cross_account_cache():
    client = Client()
    assert call(client, 'prepare')['valid']
    client.allowed_shops = [222]
    result = call(client, 'preview', filters=[{'dimension_id': 426, 'operator': 'EQUAL', 'values': ['111']}])
    assert not result['valid']
    assert [a for a, _ in client.calls].count('meta') == 2
    assert not any(a == 'preview' for a, _ in client.calls)
    other = Client()
    other.meta['dimensionFilterList'] = [f for f in other.meta['dimensionFilterList'] if f['dimensionId'] != 426]
    assert 426 not in {f['dimension_id'] for f in call(other, 'prepare')['available_filters']}


def test_validate_does_not_run_preview_and_catalog_drift_is_rejected():
    client = Client()
    assert call(client, 'validate')['status'] == 'validated'
    assert not any(a == 'preview' for a, _ in client.calls)
    next(m for m in client.meta['indexList'] if m['id'] == 1439)['indexName'] = 'different_metric'
    result = call(client, 'preview')
    assert result['errors'][0]['code'] == 'catalog_changed'


@pytest.mark.parametrize('change', [
    {'dimension_ids': [999999]}, {'dimension_ids': [426, 426]}, {'metric_ids': []},
    {'metric_ids': [True]}, {'start_date': '2026-02-30'}, {'end_date': '2026-01-01'},
    {'csrf_token': 'not-allowed'}, {'url': 'https://invalid.example'}, {'summaryType': 2},
    {'action': 'export'}, {'filters': [{'dimension_id': 426, 'operator': 'EQUAL', 'values': []}]},
    {'filters': [{'dimension_id': 426, 'operator': 'NOT_EQUAL', 'values': ['111']}]},
    {'filters': [{'dimension_id': 426, 'operator': 'EQUAL', 'values': ['01']}]},
    {'filters': [{'dimension_id': 426, 'operator': 'EQUAL', 'values': ['111\n']}]},
])
def test_input_rejects_unverified_controls_unknown_ids_credentials_and_unsafe_values(change):
    with pytest.raises(ToolError): normalize({'action': 'preview', **SELECTION, 'filters': [], **change})


def test_duplicate_filter_and_invalid_upstream_shapes_fail_closed():
    f = {'dimension_id': 426, 'operator': 'EQUAL', 'values': ['111']}
    with pytest.raises(ToolError): normalize({'action': 'preview', **SELECTION, 'filters': [f, f]})
    for value in [{}, {'dataValues': {'data': None}}, {'dataValues': {'data': [{}] * 11}, 'indexMetaResult': {}}]:
        client = Client(); client.preview = value
        with pytest.raises(ToolError): call(client, 'preview')
    client = Client(); client.meta.pop('dimensionFilterList')
    with pytest.raises(ToolError): call(client, 'preview')


def test_shop_pagination_preserves_full_choices_and_detects_nonadvancing_pages():
    client = Client()
    original = client.api
    def paged(action, **kwargs):
        if action == 'shops':
            page = kwargs['params']['page_no']
            return {'hasNext': page == 1, 'items': [{'kdtId': page, 'shopName': '测试店'}]}
        return original(action, **kwargs)
    client.api = paged
    result = call(client, 'prepare')
    assert len(next(f['values'] for f in result['available_filters'] if f['dimension_id'] == 426)) == 2
    def stuck(action, **kwargs):
        if action == 'shops': return {'hasNext': True, 'items': [{'kdtId': 1, 'shopName': '测试店'}]}
        return original(action, **kwargs)
    client.api = stuck
    with pytest.raises(ToolError, match='未前进'): call(client, 'prepare')


CREDS = {'sid': 'fixture-private-sid', 'csrf': 'fixture-old-page-csrf', 'kdt_id': '111',
         'cookies': {'access_token': 'fixture-private-access'}}


def test_http_client_uses_report_page_token_fixed_routes_and_redacts_new_secrets():
    client = ReportClient(CREDS)
    response = lambda value: io.BytesIO(value)
    opener = Mock()
    opener.open.side_effect = [response(b'<script>{"csrf_token":"fixture-report-page-token"}</script>'),
                               response(b'{"code":0,"data":{"ok":true}}')]
    client.transport.opener = opener
    assert client.api('meta', body={'dimensionIdList': [572]}) == {'ok': True}
    first, second = [v.args[0] for v in opener.open.call_args_list]
    assert first.full_url == PAGE
    assert second.full_url == BASE + '/v4/statcenter/customreport/getQueryIndexAndDimensionMeta.json'
    body = json.loads(second.data)
    assert body['csrf_token'] == 'fixture-report-page-token'
    assert second.get_header('Referer') == PAGE
    assert 'fixture-old-page-csrf' not in second.data.decode()
    assert client.redact({'x': 'fixture-report-page-token fixture-private-access fixture-private-sid'}) == {
        'x': '[已隐藏凭证] [已隐藏凭证] [已隐藏凭证]'}
    with pytest.raises(ToolError): client.api('https://other.example')
    assert opener.open.call_count == 2


def test_http_rejects_business_error_instead_of_returning_empty_rows_and_refreshes_only_page():
    client = ReportClient(CREDS)
    client.page_csrf = 'fixture-existing-token'
    opener = Mock()
    opener.open.side_effect = [io.BytesIO(b'{"code":10100,"msg":"expired"}'),
                               io.BytesIO(b'{"csrf_token":"fixture-new-page-token"}'),
                               io.BytesIO(b'{"code":2120103,"msg":"fixture-new-page-token rejected"}')]
    client.transport.opener = opener
    with pytest.raises(ToolError) as error: client.api('preview', body={})
    assert error.value.code == 'youzan_report_rejected'
    assert '2120103' in error.value.message and 'fixture-new-page-token' not in error.value.message
    assert [v.args[0].full_url for v in opener.open.call_args_list][1] == PAGE
