"""Fixed CRM endpoints using the employee's shop-bound page context."""
import json
import http.cookiejar
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from ..registry import ToolError
from ..youzan_http import YouzanClient

BASE = 'https://crm.youzan.com'
FEATURES = '/crm/member/api/crowd/features/get'
OPEN_FEATURES = '/crm/member/api/crowd/open_features/get'
DICTIONARY = '/crm/member/crowd/api/getCommonFormAttributes'
EXPORT_FIELDS = '/crm/member/customer/api/export/getCustomizeExportFiledConfigInfo'
CUSTOMER_PAGE = BASE + '/crm/member/customer/manage'
ROUTES = {'estimate': ('POST', '/crm/member/api/crowd/estimate_v2'),
          'create': ('POST', '/crm/member/api/crowd/create_v2'),
          'crowd': ('GET', '/crm/member/api/crowd/get_v2'),
          'info': ('GET', '/crm/member/api/crowd/getCrowdInfo'),
          'remove': ('POST', '/crm/member/api/crowd/removeCrowd'),
          'check_export': ('GET', '/crm/member/customer/api/export/checkCustomerExport'),
          'protocol': ('GET', '/crm/member/customer/api/export/protocol'),
          'export': ('POST', '/crm/member/customer/api/export/exportCustomer'),
          'record': ('GET', '/crm/member/customer/api/export/getExportRecord'),
          'download_url': ('POST', '/crm/member/customer/api/export/getDownloadUrl')}


class SegmentClient:
    def __init__(self, credentials):
        self.transport = YouzanClient(credentials, customer_search_only=True)
        self.credentials = credentials
        self.page_secrets = []
        self.page_csrf = None
        self.user_agent = 'Mozilla/5.0'
        self._use_saved_context()

    def _use_saved_context(self):
        saved = self.credentials.get('customer_export')
        if (not isinstance(saved, dict) or saved.get('status') != 'captured'
                or saved.get('shop_id') != self.credentials['kdt_id'] or saved.get('source_page') != CUSTOMER_PAGE
                or not isinstance(saved.get('csrf'), str) or not saved['csrf'] or len(saved['csrf']) > 4096
                or any(ord(c) < 32 for c in saved['csrf']) or not isinstance(saved.get('cookies'), list)):
            return
        parsed = []
        for c in saved['cookies']:
            if (not isinstance(c, dict) or not all(isinstance(c.get(k), str) for k in ('name', 'value', 'domain', 'path'))
                    or c['name'] == 'sid' or c['domain'] not in ('.youzan.com', 'youzan.com', 'crm.youzan.com', '.crm.youzan.com')
                    or any(ch in c['name'] + c['value'] for ch in '\r\n;\0') or not c['path'].startswith('/')
                    or any(type(c.get(k)) is not bool for k in ('domain_specified', 'domain_initial_dot', 'path_specified', 'secure'))
                    or c.get('expires') is not None and type(c['expires']) not in (int, float)
                    or c['name'] == 'kdt_id' and c['value'] != self.credentials['kdt_id']):
                return
            if c.get('expires') is not None and c['expires'] <= time.time():
                return
            parsed.append(http.cookiejar.Cookie(0, c['name'], c['value'], None, False, c['domain'],
                c['domain_specified'], c['domain_initial_dot'], c['path'], c['path_specified'], c['secure'],
                c.get('expires'), c.get('expires') is None, None, None, {}))
        for cookie in parsed:
            self.transport.jar.set_cookie(cookie)
            if cookie.name not in ('kdt_id', '_kdt_id_', 'wa_kdt_id') and len(cookie.value) >= 8:
                self.page_secrets.append(cookie.value)
        self.page_csrf = saved['csrf']
        self.page_secrets.append(self.page_csrf)
        agent = saved.get('user_agent')
        if isinstance(agent, str) and 1 <= len(agent) <= 1000 and not any(ord(c) < 32 for c in agent):
            self.user_agent = agent

    def get(self, path, params=None):
        if path not in (FEATURES, OPEN_FEATURES, DICTIONARY):
            raise ToolError('endpoint_denied', '客户分群基础工具只允许读取筛选配置和字典。')
        url = BASE + path
        if params:
            url += '?' + urllib.parse.urlencode(params)
        request = urllib.request.Request(url, headers={
            'Accept': 'application/json', 'Origin': BASE,
            'Referer': BASE + '/crm/member/crowd/manage/',
            'csrf-token': self.credentials['csrf'], 'User-Agent': self.user_agent,
        }, method='GET')
        try:
            with self.transport.opener.open(request, timeout=15) as response:
                raw = response.read(2 * 1024 * 1024 + 1)
            if len(raw) > 2 * 1024 * 1024:
                raise ToolError('invalid_upstream_response', '筛选配置响应超出可读取大小。', 1)
            result = json.loads(raw)
        except urllib.error.HTTPError as error:
            code = 'credential_expired' if error.code in (301, 302, 303, 307, 308, 401) else 'upstream_error'
            raise ToolError(code, '无法读取当前店铺的客户筛选配置，请检查有赞连接。', 1) from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            raise ToolError('upstream_error', '客户筛选配置请求失败。', 1) from None
        if not isinstance(result, dict) or type(result.get('code')) is not int or result['code'] != 0 or not isinstance(result.get('data'), list):
            raise ToolError('invalid_upstream_response', '有赞未返回成功的筛选配置或字典，不能当作空选项。', 1)
        return result['data']

    def refresh_page(self):
        # The read-only metadata POST requires its target page's current context.
        # Keep page cookies and CSRF in this invocation; never update saved login data.
        request = urllib.request.Request(CUSTOMER_PAGE, headers={'Accept': 'text/html', 'User-Agent': self.user_agent})
        try:
            with self.transport.opener.open(request, timeout=15) as response:
                raw = response.read(2 * 1024 * 1024 + 1)
            if len(raw) > 2 * 1024 * 1024:
                raise ToolError('invalid_upstream_response', 'CRM 页面响应过大。', 1)
            match = re.search(r'"csrf_token"\s*:\s*("(?:[^"\\]|\\.)*")', raw.decode('utf-8'))
            if not match:
                raise ToolError('page_context_required', 'CRM 页面未提供有效请求上下文，不能读取导出字段。', 1)
            token = json.loads(match.group(1))
            if not isinstance(token, str) or not token or len(token) > 4096 or any(ord(c) < 32 for c in token):
                raise ToolError('page_context_required', 'CRM 页面请求上下文格式无效。', 1)
            self.page_secrets.append(token)
            self.page_csrf = token
            self.page_secrets.extend(cookie.value for cookie in self.transport.jar
                if cookie.name not in ('kdt_id', '_kdt_id_', 'wa_kdt_id') and len(cookie.value) >= 8)
        except urllib.error.HTTPError as error:
            code = 'credential_expired' if error.code in (301, 302, 303, 307, 308, 401) else 'upstream_error'
            raise ToolError(code, '无法读取当前店铺的导出字段，请检查有赞连接。', 1) from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            raise ToolError('upstream_error', '导出字段配置请求失败。', 1) from None

    def export_fields(self):
        result = self._api('POST', EXPORT_FIELDS, body={})
        if not isinstance(result, dict):
            raise ToolError('invalid_upstream_response', '导出字段配置不是有效对象。', 1)
        return result

    def api(self, action, *, params=None, body=None):
        if action not in ROUTES:
            raise ToolError('endpoint_denied', '不允许的客户分群操作。')
        method, path = ROUTES[action]
        return self._api(method, path, params=params, body=body)

    def _api(self, method, path, *, params=None, body=None, full_response=False):
        if not self.page_csrf:
            self.refresh_page()
        for attempt in range(2):
            writing = path in (ROUTES['create'][1], ROUTES['export'][1])
            url = BASE + path + ('?' + urllib.parse.urlencode(params) if params else '')
            headers = {'Accept': 'application/json', 'Origin': BASE, 'Referer': CUSTOMER_PAGE,
                       'csrf-token': self.page_csrf, 'User-Agent': self.user_agent}
            raw = None
            if method == 'POST':
                headers['Content-Type'] = 'application/json'
                raw = json.dumps(body, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
            try:
                with self.transport.opener.open(urllib.request.Request(url, data=raw, method=method, headers=headers), timeout=25) as response:
                    encoded = response.read(2 * 1024 * 1024 + 1)
                if len(encoded) > 2 * 1024 * 1024:
                    raise ValueError()
                result = json.loads(encoded)
            except urllib.error.HTTPError as error:
                raise ToolError('submit_unconfirmed' if writing and error.code >= 500 else
                                'credential_expired' if error.code in (301, 302, 303, 307, 308, 401) else 'upstream_error',
                                '客户分群请求未通过，请检查本人店铺会话及平台权限。', 1) from None
            except (urllib.error.URLError, OSError, TimeoutError, ValueError):
                raise ToolError('submit_unconfirmed' if writing else 'upstream_error',
                                '请求结果未确认，请用本次 job_id 续办，不要重复提交创建。', 1) from None
            if not isinstance(result, dict) or type(result.get('code')) is not int:
                raise ToolError('submit_unconfirmed' if writing else 'invalid_upstream_response', '客户分群响应格式异常。', 1)
            if result['code'] == 10100 and attempt == 0:
                # Explicit rejection only. Never automatically repeat an uncertain write.
                self.refresh_page()
                continue
            if full_response:
                return self.redact(result)
            if result['code'] != 0:
                if result['code'] == 19318131304 and path == ROUTES['download_url'][1]:
                    raise ToolError('customer_export_verification_required',
                                    '客户文件已生成，需要短信验证；沿用原 job_id，由服务端接入验证码等待，不重复创建导出。', 1)
                message = self.redact(str(result.get('msg', '平台未接受操作')))[:300]
                raise ToolError('youzan_customer_rejected', '有赞业务码 ' + str(result['code']) + '：' + message, 1)
            return self.redact(result.get('data'))

    def redact(self, value):
        value = self.transport.redact(value)
        def visit(item):
            if isinstance(item, dict):
                return {key: visit(v) for key, v in item.items()}
            if isinstance(item, list):
                return [visit(v) for v in item]
            if isinstance(item, str):
                for secret in self.page_secrets:
                    item = item.replace(secret, '[已隐藏凭证]')
            return item
        return visit(value)
