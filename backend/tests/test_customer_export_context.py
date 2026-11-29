"""Extra login-time capture must preserve cookie scope without extra traffic."""
import time
from http.cookiejar import Cookie

import httpx

from xingxu.youzan.customer_export_context import capture_customer_export_context
from xingxu.youzan.constants import CRM_URL


def test_capture_filters_other_domains_expired_cookies_and_preserves_duplicate_paths():
    with httpx.Client() as client:
        for domain, name, path, expires in [
            ('.youzan.com', 'shared', '/', None),
            ('crm.youzan.com', 'shared', '/crm/', None),
            ('.other.example', 'unrelated', '/', None),
            ('account.youzan.com', 'login_only', '/', None),
            ('crm.youzan.com', 'expired', '/', int(time.time()) - 1),
            ('.youzan.com', 'sid', '/', None),
        ]:
            client.cookies.jar.set_cookie(Cookie(
                0, name, 'fixture-' + name, None, False, domain, domain.startswith('.'),
                domain.startswith('.'), path, True, True, expires, expires is None, None, None, {}))
        result = capture_customer_export_context(client, CRM_URL, 'fixture-csrf', '111')
    assert result['status'] == 'captured'
    assert [(c['name'], c['domain'], c['path']) for c in result['cookies']] == [
        ('shared', '.youzan.com', '/'), ('shared', 'crm.youzan.com', '/crm/')]


def test_other_page_is_not_claimed_to_be_export_ready():
    with httpx.Client() as client:
        result = capture_customer_export_context(
            client, 'https://crm.youzan.com/v4/scrm/overview?private=value', 'fixture-csrf', '111')
    assert result == {'status': 'unavailable', 'reason': 'customer_page_not_reached',
                      'source_page': 'https://crm.youzan.com/v4/scrm/overview', 'shop_id': '111'}
