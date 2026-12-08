"""Native Youzan goods incentive-detail export, using the captured merchant flow."""
import copy
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from jsonschema import Draft202012Validator
from .contracts.tabular import ERROR, TABLE_FILE
from .file_scope import root_directory, child_directory, source_file, regular_file
from .native_tabular import validate_file
from .registry import ToolError
from .request_cache import CachedDataset, expired
from .tools.youzan.order_search import timestamp
from .youzan_catalog import object_schema, invalid, write_lock
from .youzan_http import NoRedirect

BASE = '/v4/guide/shopping-guide/incentive/detail/'
ROUTES = {'create': BASE + 'infoSubmitExport.json', 'status': BASE + 'infoExportListPaged.json'}
WAIT = {'type': 'integer', 'minimum': 0, 'maximum': 20}
STAMP = {'oneOf': [{'type': 'string', 'minLength': 10, 'maxLength': 19}, {'type': 'integer', 'minimum': 1000000000000, 'maximum': 9999999999999}]}
IDENTIFIER = {'type': 'string', 'pattern': r'^[0-9a-f]{32}$'}
INCENTIVE_COLUMNS = (
    '商品名称', '商品编码', '规格编码', '商品规格', '商品数量', '商品品牌', '商品分类',
    '单据号', '单据类型', '源单号', '销售渠道', '推广方式', '成交金额(元)',
    '销售导购昵称', '销售导购手机号', '销售导购员工编号', '销售导购所属部门',
    '销售导购所属店铺名称', '销售导购所属门店编码', '销售业绩(元)',
    '专属导购昵称', '专属导购手机号', '专属导购员工编号', '专属导购所属部门',
    '专属导购所属店铺名称', '专属导购所属门店编码', '专属业绩(元)', '订单所属店铺',
    '发生时间', '订单来源',
)
INPUT = {'type': 'object', 'oneOf': [
    object_schema({'action': {'const': 'create'}, 'start_time': STAMP, 'end_time': STAMP, 'wait_seconds': WAIT}, ['action', 'start_time', 'end_time']),
    object_schema({'action': {'enum': ['status', 'download']}, 'export_id': IDENTIFIER, 'wait_seconds': WAIT}, ['action', 'export_id'])]}
OUTPUT = {'type': 'object', 'properties': {
    'code': {'type': 'integer'}, 'success': {'type': 'boolean'}, 'error': ERROR,
    'data': {'type': 'object', 'properties': {
        **TABLE_FILE['properties'], 'export_id': IDENTIFIER, 'native_task_id': {'type': 'string'},
        'shop_id': {'type': 'string'}, 'start_time': STAMP, 'end_time': STAMP,
        'status': {'enum': ['processing', 'ready', 'downloaded', 'failed']},
        'complete': {'type': 'boolean'}, 'ready': {'type': 'boolean'}, 'native': {'type': 'boolean'},
        'next_action': {'type': 'string'}, 'read_hint': {'type': 'string'}, 'schema_error': ERROR,
    }},
}, 'required': ['code', 'success', 'data']}


def normalize(value):
    if not isinstance(value, dict) or not Draft202012Validator(INPUT).is_valid(value):
        invalid('请使用 create(start_time/end_time) 或 status/download(export_id)；只接受日期、导出编号和 wait_seconds，不接受凭证、URL、任意任务编号。')
    value = copy.deepcopy(value)
    if value['action'] == 'create':
        value['start_time'] = timestamp(value['start_time'])
        value['end_time'] = timestamp(value['end_time'], True)
        if value['start_time'] > value['end_time']:invalid('开始时间不能晚于结束时间。')
    value.setdefault('wait_seconds', 10 if value['action'] == 'create' else 0)
    return value


def api(client, action, *, params=None, body=None):
    path = ROUTES[action]
    headers = {'Accept': 'application/json', 'User-Agent': 'Mozilla/5.0', 'Origin': 'https://store.youzan.com',
        'Referer': 'https://store.youzan.com/v4/guide/shopping-guide/incentive/detail/info',
        'csrf-token': client.credentials['csrf']}
    raw = None
    if body is not None:
        headers['Content-Type'] = 'application/json'
        raw = json.dumps({**body, 'csrf_token': client.credentials['csrf']}, ensure_ascii=False).encode()
    url = 'https://store.youzan.com' + path + ('?' + urllib.parse.urlencode(params) if params else '')
    try:
        with client.opener.open(urllib.request.Request(url, data=raw, headers=headers), timeout=25) as response:
            data = response.read(2 * 1024 * 1024 + 1)
        if len(data) > 2 * 1024 * 1024:raise ValueError()
        result = json.loads(data)
        if not isinstance(result, dict) or result.get('code') != 0 or 'error' in result:
            raise ToolError('incentive_export_rejected', '有赞未接受业绩明细导出请求，请检查当前店铺和本人平台权限。', 1)
        return client.redact(result)
    except urllib.error.HTTPError as error:
        raise ToolError('credential_expired' if error.code in (301, 302, 303, 307, 308, 401) else 'upstream_error',
            '有赞未通过当前请求，请检查本人店铺会话和导购业绩权限。', 1) from None
    except (urllib.error.URLError, OSError, TimeoutError, ValueError):
        raise ToolError('export_submit_unconfirmed' if action == 'create' else 'upstream_error',
            '导出提交结果未确认，请先在有赞导出记录核对，勿重复创建。' if action == 'create' else '未能读取有赞导出记录，请稍后用同一 export_id 重试。', 1) from None


def paths(shop, export_id=None):
    return 'youzan/incentive-export-jobs/' + shop + ('/' + export_id + '.json' if export_id else '')


def load_job(client, context, export_id):
    try:
        with source_file(context['cache_directory'], paths(client.credentials['kdt_id'], export_id)) as source:
            if regular_file(source).st_size > 16384:raise ValueError()
            record = json.loads(os.read(source, 16385))
        identity = context['cache_identity']
        if (record.get('user_id') != identity['user_id'] or record.get('workspace_id') != identity['workspace_id']
                or record.get('shop_id') != client.credentials['kdt_id'] or record.get('kind') != 'incentive_goods_detail'
                or record.get('export_id') != export_id or expired(record, context)):
            raise ValueError()
        return record
    except (ToolError, OSError, ValueError, KeyError, TypeError):
        raise ToolError('export_not_found', '导出编号不属于当前账号和店铺，或本地记录已过期。不能读取其他账号的导出任务。', 1) from None


def find_task(client, record):
    for page in range(1, 21):
        data = api(client, 'status', params={'type': 1, 'salesmanType': 1, 'pageSize': 6, 'page': page, 'pageNum': page}).get('data', {})
        rows = data.get('list') if isinstance(data, dict) else None
        if not isinstance(rows, list):raise ToolError('invalid_export_status', '有赞导出记录格式异常，未选择任何文件。', 1)
        for row in rows:
            if not isinstance(row, dict):
                raise ToolError('invalid_export_status', '有赞导出记录格式异常，未选择任何文件。', 1)
            if str(row.get('id')) == record['task_id']:
                # A task ID alone is not sufficient: also bind the report window.
                if (row.get('startTime'), row.get('endTime')) != (record['start_time'], record['end_time']):
                    raise ToolError('export_scope_mismatch', '导出任务的时间范围与本次请求不一致，未下载文件。', 1)
                return row
        if len(rows) < 6 or isinstance(data.get('totalItems'), int) and page * 6 >= data['totalItems']:break
    return None


def cached_file(client, context, record):
    directory = 'youzan/incentive-export-files/' + client.credentials['kdt_id'] + '/' + record['export_id']
    try:
        with root_directory(context['cache_directory']) as root, child_directory(root, directory.split('/')) as folder:
            names = os.listdir(folder)
        for name in names:
            if not re.fullmatch(r'[0-9a-f]{32}\.meta\.json', name):continue
            with source_file(context['cache_directory'], directory + '/' + name) as source:
                if regular_file(source).st_size > 16384:continue
                value = json.loads(os.read(source, 16385))
            if (value.get('user_id'), value.get('workspace_id')) != (record['user_id'], record['workspace_id']):continue
            if (value.get('export_id') != record['export_id'] or value.get('native_task_id') != record['task_id']
                    or value.get('format') != 'binary' or value.get('path') != directory + '/' + name.removesuffix('.meta.json') + '.bin'):continue
            if not value.get('complete') or expired(value, context):continue
            with source_file(context['cache_directory'], value['path']) as source:
                if regular_file(source).st_size != value['size']:continue
                if 'columns' not in value:
                    with os.fdopen(os.dup(source), 'rb') as stream:
                        try:
                            value.update(validate_file(stream, allow_xls=True))
                        except (ToolError, ImportError):
                            value['schema_error'] = {'code': 'table_metadata_unavailable',
                                'message': '已保留原文件，但未能读取表头，请按实际文件格式核对。'}
            return {key: value[key] for key in value if key not in ('user_id', 'workspace_id', 'query', 'schema_version')}
    except (ToolError, OSError, ValueError, KeyError, TypeError):pass
    return None


def download(client, context, record, row):
    original = row.get('downloadUrl', '')
    try:
        url = urllib.parse.urlsplit(original)
        if (url.scheme not in ('http', 'https') or url.hostname != 'file.yzcdn.cn' or url.username or url.password
                or url.port not in (None, 80, 443) or url.fragment or not url.path.startswith('/upload_files/yz-file/')
                or any(c in original for c in ('\\', '\r', '\n', '\0'))):raise ValueError()
        extension = os.path.splitext(url.path)[1].lower()
        if extension not in ('.xls', '.xlsx', '.csv', '.zip'):raise ValueError()
        filename = row.get('fileName') or '有赞业绩明细'
        if not isinstance(filename, str) or len(filename) > 180 or any(c in filename for c in '/\\\r\n\0'):raise ValueError()
        if not filename.lower().endswith(extension):filename += extension
    except (ValueError, TypeError):
        raise ToolError('invalid_native_file', '有赞未返回可信的原生报表地址，未下载任何文件。', 1) from None
    # CDN receives no account cookies or platform headers. Redirects are denied.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    target = urllib.parse.urlunsplit(('https', url.netloc, url.path, url.query, ''))
    category = 'youzan/incentive-export-files/' + record['shop_id'] + '/' + record['export_id']
    try:
        with opener.open(urllib.request.Request(target, headers={'User-Agent': 'Mozilla/5.0'}), timeout=60) as response:
            content_type = response.headers.get('Content-Type', '').split(';')[0].lower()
            if content_type in ('text/html', 'application/json'):raise ValueError()
            with CachedDataset(context, category, {'export_id': record['export_id'], 'task_id': record['task_id']}, format='binary') as output:
                try:
                    while chunk := response.read(512 * 1024):
                        output.append(chunk)
                    expected_size = response.headers.get('Content-Length')
                    if expected_size is not None and int(expected_size) != output.metadata['size']:
                        raise ValueError()
                    fd = os.open(output.identifier + '.bin', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC,
                                 dir_fd=output.directory)
                    with os.fdopen(fd, 'rb') as stream:
                        table = validate_file(stream, allow_xls=True)
                    output.metadata.update(table, filename=filename, complete=True, native=True,
                        count=table['rows'], total=table['rows'], coverage='native_report',
                        export_id=record['export_id'], native_task_id=record['task_id'],
                        report_type='incentive_goods_detail', source='youzan_native_export')
                    output.save()
                    return dict(output.metadata)
                except BaseException:
                    # Unlike paged datasets, a truncated native workbook is unusable.
                    # Remove only this generated pair while holding its cache lock.
                    for suffix in ('.bin', '.meta.json'):
                        try:os.unlink(output.identifier + suffix, dir_fd=output.directory)
                        except FileNotFoundError:pass
                    raise
    except (urllib.error.URLError, OSError, TimeoutError, ValueError):
        raise ToolError('native_download_failed', '有赞原生报表未下载完成。请用同一 export_id 重试 download，不要重新创建导出。', 1) from None


def result_for(record, row=None, receipt=None):
    data = {'export_id': record['export_id'], 'native_task_id': record['task_id'], 'shop_id': record['shop_id'],
        'start_time': record['start_time'], 'end_time': record['end_time'], 'native': True,
        'report_type': 'incentive_goods_detail', 'status': 'processing', 'ready': False,
        'next_action': '使用同一 export_id 调用 status 或 download，不要重复 create。'}
    if row:
        state = row.get('status')
        data.update(status='ready' if state == 2 else 'failed' if state == 3 else 'processing', ready=state == 2, native_status=state)
        if state == 3:return {'code': 502, 'success': False, 'error': {'code': 'native_export_failed', 'message': '有赞原生导出失败，请到有赞导出记录核对。'}, 'data': data}
    if receipt:
        data.update(receipt, status='downloaded', ready=True, native_status=2,
            next_action='已下载，无需重复导出。',
            read_hint='先看 data.columns 和 data.sheets/parts 的实际字段及行数，按 data.file_type 读取所需列。')
    return {'code': 0, 'success': True, 'data': data}


def run(client, arguments, context):
    args = normalize(arguments)
    shop = str(client.credentials['kdt_id'])
    if not re.fullmatch(r'[1-9][0-9]{0,19}', shop):invalid('当前店铺标识无效。')
    if args['action'] == 'create':
        query = {'shop_id': shop, 'start_time': args['start_time'], 'end_time': args['end_time'], 'type': 2}
        with CachedDataset(context, paths(shop), query, format='json') as job:
            value = api(client, 'create', body={'paramJson': json.dumps({'promotionSources': []}, separators=(',', ':')),
                'startAt': args['start_time'], 'endAt': args['end_time'], 'type': 2}).get('data', {})
            if not isinstance(value, dict):
                raise ToolError('native_export_rejected', '有赞没有返回有效导出任务编号，未声称已创建报表。', 1)
            task_id = str(value.get('taskId', ''))
            if value.get('success') is not True or not re.fullmatch(r'[1-9][0-9]{0,19}', task_id):
                raise ToolError('native_export_rejected', '有赞没有返回有效导出任务编号，未声称已创建报表。', 1)
            record = {**context['cache_identity'], 'kind': 'incentive_goods_detail', 'export_id': job.identifier,
                'task_id': task_id, 'shop_id': shop, 'start_time': args['start_time'], 'end_time': args['end_time'],
                'expires_at': job.metadata['expires_at']}
            job.append(json.dumps(record, ensure_ascii=False).encode())
            job.metadata.update(complete=True, coverage='native_export_job');job.save()
    else:
        record = load_job(client, context, args['export_id'])
    with write_lock(context, 'incentive-export:' + record['export_id']):
        receipt = cached_file(client, context, record)
        if receipt:return result_for(record, receipt=receipt)
        deadline = time.monotonic() + args['wait_seconds']
        while True:
            row = find_task(client, record)
            if row and row.get('status') in (2, 3):break
            if time.monotonic() >= deadline:break
            time.sleep(min(1, max(0, deadline - time.monotonic())))
        if row and row.get('status') == 2 and args['action'] != 'status':
            return result_for(record, row, download(client, context, record, row))
        return result_for(record, row)
