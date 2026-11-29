import copy
import http.cookiejar
import io
import json
from urllib.parse import urlsplit

import pytest

from galaxy_cli.registry import ToolError
from galaxy_cli.youzan_segment.client import SegmentClient, CUSTOMER_PAGE
from test_customer_segment import CREDS


def credentials():
    value = copy.deepcopy(CREDS)
    value['customer_export'] = {'status': 'captured', 'shop_id': CREDS['kdt_id'], 'source_page': CUSTOMER_PAGE,
        'csrf': 'fixture-page-csrf-123456', 'cookies': [
            {'name': 'context_cookie', 'value': 'fixture-page-cookie-123456', 'domain': 'crm.youzan.com',
             'domain_specified': False, 'domain_initial_dot': False, 'path': '/crm/', 'path_specified': True,
             'secure': True, 'expires': None},
            {'name': 'kdt_id', 'value': CREDS['kdt_id'], 'domain': '.youzan.com',
             'domain_specified': True, 'domain_initial_dot': True, 'path': '/', 'path_specified': True,
             'secure': True, 'expires': None},
            {'name': 'small_marker', 'value': '1', 'domain': '.youzan.com',
             'domain_specified': True, 'domain_initial_dot': True, 'path': '/', 'path_specified': True,
             'secure': True, 'expires': None}]}
    return value


def mock_transport(monkeypatch, *, stale=False, failure=None):
    calls, jars = [], []
    def build(*handlers):
        jar = next(h.cookiejar for h in handlers if isinstance(h, __import__('urllib.request', fromlist=['HTTPCookieProcessor']).HTTPCookieProcessor))
        jars.append(jar)
        class Opener:
            def open(self, request, **_):
                calls.append(request)
                if request.full_url == CUSTOMER_PAGE:
                    return io.BytesIO(b'{"csrf_token":"fixture-fresh-page-csrf"}')
                if failure == 'timeout': raise TimeoutError()
                if failure == 'malformed': return io.BytesIO(b'{}')
                if stale and request.headers['Csrf-token'] != 'fixture-fresh-page-csrf':
                    return io.BytesIO(b'{"code":10100,"msg":"expired"}')
                return io.BytesIO(b'{"code":0,"data":41}')
        return Opener()
    monkeypatch.setattr('urllib.request.build_opener', build)
    return calls, jars


def test_saved_login_page_context_is_used_with_cookie_scope_and_secrets_hidden(monkeypatch):
    calls, jars = mock_transport(monkeypatch)
    original = credentials()
    client = SegmentClient(original)
    assert client.api('estimate', body={'condition': {}}) == 41
    assert len(calls) == 1 and calls[0].get_method() == 'POST'
    assert calls[0].headers['Csrf-token'] == original['customer_export']['csrf']
    cookie = next(c for c in jars[0] if c.name == 'context_cookie')
    assert cookie.domain == 'crm.youzan.com' and cookie.path == '/crm/' and not cookie.domain_specified
    result = client.redact({'token': original['customer_export']['csrf'], 'cookie': cookie.value,
                            'shop_id': CREDS['kdt_id'], 'number': '1'})
    assert result == {'token': '[已隐藏凭证]', 'cookie': '[已隐藏凭证]', 'shop_id': CREDS['kdt_id'], 'number': '1'}
    assert original == credentials()


def test_explicit_expiry_rejection_refreshes_page_once_then_retries(monkeypatch):
    calls, _ = mock_transport(monkeypatch, stale=True)
    original = credentials()
    client = SegmentClient(original)
    assert client.api('estimate', body={'condition': {}}) == 41
    assert [r.get_method() for r in calls] == ['POST', 'GET', 'POST']
    assert calls[1].full_url == CUSTOMER_PAGE
    assert calls[2].headers['Csrf-token'] == 'fixture-fresh-page-csrf'
    assert original == credentials()


@pytest.mark.parametrize('operation', ['create', 'export'])
@pytest.mark.parametrize('failure', ['timeout', 'malformed'])
def test_unknown_write_result_is_never_retried(monkeypatch, operation, failure):
    calls, _ = mock_transport(monkeypatch, failure=failure)
    with pytest.raises(ToolError) as error:
        SegmentClient(credentials()).api(operation, body={})
    assert error.value.code == 'submit_unconfirmed' and len(calls) == 1


def test_wrong_shop_snapshot_is_not_reused(monkeypatch):
    calls, _ = mock_transport(monkeypatch)
    original = credentials(); original['customer_export']['shop_id'] = '999'
    client = SegmentClient(original)
    assert client.page_csrf is None
    assert client.api('estimate', body={}) == 41
    assert [r.get_method() for r in calls] == ['GET', 'POST']
