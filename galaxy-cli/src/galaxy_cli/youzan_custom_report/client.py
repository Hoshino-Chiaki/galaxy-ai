"""Fixed reporting endpoints using only the caller's existing shop session."""
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from ..registry import ToolError
from ..youzan_http import YouzanClient

BASE = 'https://store.youzan.com'
PAGE = BASE + '/v4/statcenter/custompeek/statistics'
ROUTES = {
    'meta': '/v4/statcenter/customreport/getQueryIndexAndDimensionMeta.json',
    'preview': '/v4/statcenter/customreport/previewReport.json',
    'shops': '/v4/ump/common/api/shop-list',
    'export': '/v4/statcenter/customreport/exportReportV2.json',
    'reports': '/v4/statcenter/customreport/queryReport.json',
    'export_logs': '/v4/statcenter/customreport/queryReportExportLog.json',
    'download_url': '/v4/statcenter/custompeek/api/getLogDownload.json',
    'delete_report': '/v4/statcenter/custompeek/api/deleteReport.json',
}
LIMIT = 4 * 1024 * 1024


class ReportClient:
    def __init__(self, credentials):
        self.credentials = credentials
        self.transport = YouzanClient({**credentials, 'origin': BASE})
        self.page_csrf = None

    def redact(self, value):
        value = self.transport.redact(value)
        secrets = [self.page_csrf, *[cookie.value for cookie in self.transport.jar
                   if cookie.name not in ('kdt_id', '_kdt_id_', 'wa_kdt_id')]]
        def visit(item):
            if isinstance(item, dict): return {k: visit(v) for k, v in item.items()}
            if isinstance(item, list): return [visit(v) for v in item]
            if isinstance(item, str):
                for secret in secrets:
                    if isinstance(secret, str) and len(secret) >= 8:
                        item = item.replace(secret, '[已隐藏凭证]')
            return item
        return visit(value)

    def _read(self, request):
        try:
            with self.transport.opener.open(request, timeout=25) as response:
                raw = response.read(LIMIT + 1)
            if len(raw) > LIMIT:
                raise ToolError('upstream_limit', '自助取数响应过大，未返回不完整结果。', 1)
            return raw
        except urllib.error.HTTPError as error:
            code = 'credential_expired' if error.code in (301, 302, 303, 307, 308, 401) else 'upstream_error'
            raise ToolError(code, '自助取数页面或接口未接受当前店铺会话（HTTP ' + str(error.code) + '）。', 1) from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise ToolError('upstream_error', '自助取数请求失败，请检查当前店铺连接。', 1) from None

    def _page(self):
        raw = self._read(urllib.request.Request(PAGE, headers={'Accept': 'text/html', 'User-Agent': 'Mozilla/5.0'}))
        try:
            match = re.search(r'"csrf_token"\s*:\s*("(?:[^"\\]|\\.)*")', raw.decode('utf-8'))
            token = json.loads(match.group(1)) if match else None
            if not isinstance(token, str) or not token or len(token) > 4096 or any(ord(c) < 32 for c in token):
                raise ValueError()
        except (ValueError, UnicodeError):
            raise ToolError('page_context_required', '自助取数页面未提供有效请求上下文；请核对当前店铺是否开通该页面。', 1) from None
        self.page_csrf = token

    def api(self, action, body=None, params=None):
        if action not in ROUTES:
            raise ToolError('endpoint_denied', '不允许的自助取数接口。')
        if self.page_csrf is None:
            self._page()
        for attempt in range(2):
            headers = {'Accept': 'application/json', 'Origin': BASE, 'Referer': PAGE,
                       'User-Agent': 'Mozilla/5.0', 'csrf-token': self.page_csrf}
            url = BASE + ROUTES[action]
            raw = None
            if action in ('shops', 'reports', 'export_logs'):
                url += '?' + urllib.parse.urlencode({**(params or {}), 'csrf_token': self.page_csrf})
            else:
                headers['Content-Type'] = 'application/json'
                raw = json.dumps({**(body or {}), 'csrf_token': self.page_csrf}, ensure_ascii=False, allow_nan=False).encode()
            try:
                result = json.loads(self._read(urllib.request.Request(url, data=raw, headers=headers)))
            except ToolError as error:
                if action == 'export' and error.code in ('upstream_error', 'upstream_limit'):
                    raise ToolError('submit_unconfirmed', '导出提交结果未确认，沿用同一任务 ID 续接，不要重复创建。', 1) from None
                raise
            except (ValueError, UnicodeError):
                raise ToolError('submit_unconfirmed' if action == 'export' else 'invalid_upstream_response',
                                '自助取数未返回有效 JSON；导出任务请沿用同一任务 ID 核对。', 1) from None
            if not isinstance(result, dict) or type(result.get('code')) is not int:
                raise ToolError('submit_unconfirmed' if action == 'export' else 'invalid_upstream_response', '自助取数响应缺少业务状态。', 1)
            if result['code'] == 10100 and attempt == 0:
                self._page()
                continue
            if result['code'] != 0:
                message = self.redact(str(result.get('msg', '平台未接受操作')))[:300]
                raise ToolError('youzan_report_rejected', '有赞业务码 ' + str(result['code']) + '：' + message, 1)
            return result.get('data')
