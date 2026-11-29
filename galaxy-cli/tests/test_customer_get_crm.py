import copy
import io
import json
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from galaxy_cli.cli import main
from galaxy_cli.context import FRAME
from galaxy_cli.tools.youzan.customer_get import DESCRIPTION
from galaxy_cli.tools.youzan.customer_search import DESCRIPTION as SEARCH_DESCRIPTION
from galaxy_cli.youzan_customer_detail import PATHS
from galaxy_cli.youzan_segment.client import CUSTOMER_PAGE


CREDS = {'sid': 'fixture-private-sid-123456', 'csrf': 'fixture-old-csrf-123456', 'kdt_id': '94598170',
         'origin': 'https://crm.youzan.com', 'cookies': {}}
PAGE_CSRF = 'fixture-customer-page-csrf-123456'
CUSTOMER = {'code': 0, 'msg': 'ok', 'trace_id': 'fixture-trace', 'data': {
    'baseInfo': {'userId': 'fixture-user', 'name': 'test', 'optional': None},
    'customerInfo': {'custom': [None, False, 0, '']}, 'newField': {'keep': True}}}
RELATIONS = {'code': 0, 'msg': 'ok', 'data': [{'name': '关系人1'}, {'name': '关系人2'}]}
BEHAVIOR = {'code': 0, 'msg': 'ok', 'data': {'recommendSwitch': False, 'allBehavior': [
    {'type': 1, 'name': '购买', 'time': 100, 'amount': 0},
    {'type': 2, 'name': '加购', 'time': 200, 'extra': None},
    {'type': 3, 'name': '浏览', 'time': 300, 'num': 1}]}}


class Opener:
    def __init__(self):
        self.calls = []
        self.customer = copy.deepcopy(CUSTOMER)
        self.fail = None
        self.expire_once = False

    def open(self, request, **_):
        self.calls.append(request)
        parts = urlsplit(request.full_url)
        assert parts.hostname == 'crm.youzan.com' and request.get_method() == 'GET' and request.data is None
        if request.full_url == CUSTOMER_PAGE:
            return io.BytesIO(json.dumps({'csrf_token': PAGE_CSRF}).encode())
        if parts.path == self.fail:
            raise URLError('sensitive ' + CREDS['sid'])
        assert request.headers['Csrf-token'] == PAGE_CSRF
        if parts.path == PATHS['customer']:
            if self.expire_once:
                self.expire_once = False
                return io.BytesIO(b'{"code":10100,"msg":"page expired"}')
            data = self.customer
        elif parts.path == PATHS['relations']: data = RELATIONS
        elif parts.path == PATHS['behavior']: data = BEHAVIOR
        else: raise AssertionError('Unexpected endpoint ' + parts.path)
        return io.BytesIO(json.dumps(data).encode())


def invoke(monkeypatch, capsys, adapter, arguments=None, credentials=None):
    monkeypatch.setattr('urllib.request.build_opener', lambda *_: adapter)
    token = FRAME.set({'categories': {'youzan': credentials or CREDS}})
    try:
        code = main(['youzan', 'customer-get', '--input', json.dumps(arguments or {'account_id': 'fixture-account', 'account_type': 1})])
    finally:
        FRAME.reset(token)
    raw = capsys.readouterr().out
    for secret in (CREDS['sid'], CREDS['csrf'], PAGE_CSRF):
        assert secret not in raw
    return code, json.loads(raw)


def test_crm_cli_returns_full_native_envelopes_and_actual_behavior(monkeypatch, capsys):
    adapter = Opener()
    code, result = invoke(monkeypatch, capsys, adapter)
    assert code == 0 and result == {'customer': CUSTOMER, 'relations': RELATIONS, 'behavior': BEHAVIOR}
    assert len(adapter.calls) == 4  # customer page, base block, relations, behaviour
    for request in adapter.calls[1:]:
        assert request.headers['Origin'] == 'https://crm.youzan.com'
        assert request.headers['Referer'] == CUSTOMER_PAGE
    assert parse_qs(urlsplit(adapter.calls[1].full_url).query) == {'accountId': ['fixture-account'], 'accountType': ['1']}
    assert parse_qs(urlsplit(adapter.calls[2].full_url).query) == {'userId': ['fixture-user']}
    assert parse_qs(urlsplit(adapter.calls[3].full_url).query) == {'accountId': ['fixture-account'], 'accountType': ['1']}
    assert CREDS['csrf'] == 'fixture-old-csrf-123456'


def test_crm_partial_failure_preserves_available_details(monkeypatch, capsys):
    adapter = Opener(); adapter.fail = PATHS['behavior']
    code, result = invoke(monkeypatch, capsys, adapter)
    assert code == 0 and result['customer'] == CUSTOMER and result['relations'] == RELATIONS
    assert result['behavior']['error']['code'] == 'upstream_error'
    assert '客户分群' not in result['behavior']['error']['message']


def test_crm_platform_permission_error_is_not_relabelled_as_unsupported_shop(monkeypatch, capsys):
    adapter = Opener(); adapter.customer = {'code': 40301, 'msg': '无客户查看权限', 'data': None, 'trace_id': 'keep-native-error'}
    code, result = invoke(monkeypatch, capsys, adapter)
    assert code == 0 and result == {'customer': adapter.customer}
    assert len(adapter.calls) == 2
    assert 'unsupported_shop' not in json.dumps(result)


def test_explicit_page_expiry_refreshes_only_page_then_retries_get(monkeypatch, capsys):
    adapter = Opener(); adapter.expire_once = True
    code, result = invoke(monkeypatch, capsys, adapter)
    assert code == 0 and result['customer'] == CUSTOMER
    assert sum(r.full_url == CUSTOMER_PAGE for r in adapter.calls) == 2
    assert len(adapter.calls) == 6


def test_crm_external_identity_without_user_id_does_not_guess_relation_owner(monkeypatch, capsys):
    adapter = Opener(); adapter.customer['data']['baseInfo'].pop('userId')
    code, result = invoke(monkeypatch, capsys, adapter, {'account_id': 'fixture-external', 'account_type': 2})
    assert code == 0 and result['behavior'] == BEHAVIOR
    assert result['relations']['error']['code'] == 'customer_id_unavailable'
    assert len(adapter.calls) == 3


def test_malformed_success_is_not_empty_customer(monkeypatch, capsys):
    adapter = Opener(); adapter.customer = {'code': 0, 'data': {}}
    code, result = invoke(monkeypatch, capsys, adapter)
    assert code != 0 and result['error']['code'] == 'invalid_customer_response'
    assert len(adapter.calls) == 2


def test_unverified_legacy_web_variant_reports_adapter_limit_without_network(monkeypatch, capsys):
    adapter = Opener()
    code, result = invoke(monkeypatch, capsys, adapter, credentials={**CREDS, 'origin': 'https://www.youzan.com'})
    assert code != 0 and result['error']['code'] == 'customer_adapter_required'
    assert not adapter.calls


def test_help_explains_versions_and_preserves_error_meaning():
    assert '当前 crm.youzan.com 客户页' in DESCRIPTION
    assert '不能把工具失败概括为平台不支持' in DESCRIPTION
    assert '仅适配零售 CRM' not in SEARCH_DESCRIPTION
