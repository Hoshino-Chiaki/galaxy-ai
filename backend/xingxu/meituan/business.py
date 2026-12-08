"""Serialized native-browser requests and private, bounded export downloads."""
import asyncio
import fcntl
import os
import re
import uuid
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx
from galaxy_cli.file_scope import root_directory
from ..account_storage import read_json
from ..auth import AuthFailure
from ..browser import OutputLimitExceeded, VirtualDisplay, run_json_process


MESSAGES = {
    'meituan_login_required': '请先在“我的账号→美团闪购”重新登录。',
    'meituan_scope_unavailable': '无法确认美团当前账号范围，请重新登录后查询。',
    'meituan_request_failed': '美团数据请求未完成，请稍后重试。',
    'meituan_response_invalid': '美团返回的数据结构无法确认，请稍后重试。',
    'official_sdk_unavailable': '美团官方签名组件未就绪，请稍后重试。',
    'meituan_export_options_failed': '无法取得美团当前可导出的指标，请先查询导出选项。',
    'meituan_export_list_failed': '无法确认美团导出任务列表，请稍后重新查询。',
    'meituan_export_task_not_found': '当前页未找到本人该类型导出任务，请从任务列表取得真实标识并传入所在页。',
    'invalid_input': '美团参数或导出指标无效，请重新查询选项。',
}


def download_url(value):
    parts = urlsplit(value)
    if (parts.scheme != 'https' or parts.hostname != 's3plus.meituan.net' or parts.username or parts.password
            or parts.port not in (None, 443)):
        raise AuthFailure('meituan_download_denied', '美团返回了无法确认的下载地址，未下载。', 502)
    return value


async def download_export(download, files, user):
    url = download_url(download['url'])
    filename = str(download.get('filename') or '')
    suffix = Path(urlsplit(url).path).suffix.lower()
    if suffix not in ('.xlsx', '.xls', '.csv', '.zip'): suffix = Path(filename).suffix.lower()
    if suffix not in ('.xlsx', '.xls', '.csv', '.zip'): suffix = '.xlsx'
    name = 'meituan-' + uuid.uuid4().hex + suffix
    workspace = files.workspace(user)
    storage = getattr(files, 'storage', None)
    limit = min(20 * 1024 * 1024, storage.settings()['quota_bytes'] if storage is not None else 20 * 1024 * 1024)
    written = 0
    descriptor = None
    try:
        async with httpx.AsyncClient(timeout=60, follow_redirects=False, trust_env=False) as client:
            for attempt in range(4):
                async with client.stream('GET', url) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        url = download_url(urljoin(url, response.headers.get('location', '')))
                        continue
                    if response.status_code != 200:
                        raise AuthFailure('meituan_download_failed', '美团报表下载失败，请重新查询任务状态。', 502)
                    if int(response.headers.get('content-length', '0')) > limit:
                        raise AuthFailure('meituan_export_too_large', '导出文件超出当前文件大小限制，请缩小日期范围。', 422)
                    with root_directory(workspace) as parent:
                        descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
                        try:
                            async for chunk in response.aiter_bytes():
                                if not written and chunk.lstrip()[:1] in (b'<', b'{'):
                                    raise AuthFailure('meituan_download_failed', '美团返回了错误页面，未保存为报表。', 502)
                                written += len(chunk)
                                if written > limit:
                                    raise AuthFailure('meituan_export_too_large', '导出文件超出当前文件大小限制，请缩小日期范围。', 422)
                                view = memoryview(chunk)
                                while view:
                                    count = os.write(descriptor, view)
                                    view = view[count:]
                            os.fsync(descriptor)
                        finally: os.close(descriptor)
                    if not written: raise AuthFailure('meituan_download_failed', '美团返回了空文件。', 502)
                    return files.generated({'path': name, 'filename': name, 'size': written}, user)
        raise AuthFailure('meituan_download_failed', '美团下载跳转次数过多，未保存报表。', 502)
    except BaseException:
        if descriptor is not None:
            with root_directory(workspace) as parent:
                try: os.unlink(name, dir_fd=parent)
                except FileNotFoundError: pass
        raise


class MeituanBusinessAdapter:
    def __init__(self, root): self.root = root

    async def __call__(self, name, body, profile, account, session):
        if read_json(profile / '.channel-bindings.json', {}).get('meituan') != account:
            raise AuthFailure('meituan_login_required', MESSAGES['meituan_login_required'], 409)
        lock = os.open(profile / '.galaxy-profile.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        result, error = None, None
        try:
            async with asyncio.timeout(300):
                while True:
                    try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB); break
                    except BlockingIOError: await asyncio.sleep(.1)
                # A login may have changed the profile while this request waited.
                if read_json(profile / '.channel-bindings.json', {}).get('meituan') != account:
                    raise AuthFailure('meituan_login_required', MESSAGES['meituan_login_required'], 409)
                display = VirtualDisplay(self.root / 'backend/runtime/xvfb/usr')
                async def receive(event):
                    nonlocal result, error
                    if isinstance(event.get('result'), dict): result = event['result']
                    elif isinstance(event.get('error'), dict): error = event['error'].get('code')
                code = await run_json_process((*display.prefix(), '/usr/bin/node', str(self.root / 'backend/meituan/business.cjs')),
                    {'name': name, 'input': body, 'profile': str(profile), 'session': session}, cwd=self.root,
                    environment={**display.environment(), 'HOME': str(profile), 'XDG_CONFIG_HOME': str(profile / 'config'),
                                 'XDG_CACHE_HOME': str(profile / 'cache')}, on_event=receive,
                    timeout=240, output_limit=8 * 1024 * 1024, line_limit=8 * 1024 * 1024)
                if code == 0 and result is not None: return result
                error = error if error in MESSAGES else 'meituan_request_failed'
                raise AuthFailure(error, MESSAGES[error], 502)
        except (TimeoutError, OutputLimitExceeded, OSError, httpx.HTTPError):
            raise AuthFailure('meituan_request_failed', MESSAGES['meituan_request_failed'], 502) from None
        finally: os.close(lock)
