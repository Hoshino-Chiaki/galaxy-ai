"""Capture an extra, private export context from an already fetched CRM page."""
import time
from urllib.parse import urlsplit

from .constants import CRM_URL


def capture_customer_export_context(client, page_url, csrf, shop_id):
    # Do not add requests, change login behaviour, or replace the legacy credentials.
    # A redirected overview/other product page is not proof of an export page context.
    source = urlsplit(page_url)
    target = urlsplit(CRM_URL)
    if (source.scheme, source.netloc, source.path) != (target.scheme, target.netloc, target.path):
        return {'status': 'unavailable', 'reason': 'customer_page_not_reached',
                'source_page': source._replace(query='', fragment='').geturl(), 'shop_id': shop_id}
    now = int(time.time())
    cookies = []
    for cookie in client.cookies.jar:
        domain = cookie.domain.lstrip('.').lower()
        if (cookie.name == 'sid' or domain not in ('youzan.com', 'crm.youzan.com')
                or cookie.expires is not None and cookie.expires <= now):
            continue
        # Preserve scope and duplicate names at different paths, rather than flattening
        # cookies into a dictionary and later rebuilding all of them at .youzan.com.
        cookies.append({'name': cookie.name, 'value': cookie.value, 'domain': cookie.domain,
                        'domain_specified': cookie.domain_specified,
                        'domain_initial_dot': cookie.domain_initial_dot,
                        'path': cookie.path, 'path_specified': cookie.path_specified,
                        'secure': cookie.secure, 'expires': cookie.expires})
    return {'status': 'captured', 'source_page': CRM_URL, 'shop_id': shop_id,
            'csrf': csrf, 'cookies': cookies, 'captured_at': now}
