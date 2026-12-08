"""Resumable official customer export, with owner-scoped temporary crowds."""
import csv
import io
import json
import os
import re
import stat
import time
import urllib.parse
import urllib.request
import uuid
import zipfile

from ..file_scope import root_directory, child_directory, source_file, regular_file
from ..registry import ToolError
from ..request_cache import CachedDataset, QUOTA
from ..youzan_catalog import write_lock
from ..youzan_http import NoRedirect
from .compiler import request_for
from .export_options import normalize_export_options, choose_export_columns


class Jobs:
    def __init__(self, frame, shop):
        if (not isinstance(frame.get('cache_directory'), str) or not isinstance(frame.get('cache_identity'), dict)
                or not all(isinstance(frame['cache_identity'].get(k), str) and frame['cache_identity'][k] for k in ('user_id', 'workspace_id'))
                or not re.fullmatch(r'[1-9][0-9]{0,19}', shop)):
            raise ToolError('invalid_context', '需使用当前账号的服务端缓存上下文。')
        self.frame, self.shop = frame, shop
        self.parts = ['youzan', 'customer-segment-jobs', shop]

    def save(self, job):
        value = json.dumps(job, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
        if len(value) > 2 * 1024 * 1024:
            raise ToolError('job_size', '客户筛选任务记录过大。')
        with root_directory(self.frame['cache_directory']) as root, child_directory(root, self.parts, create=True) as folder:
            tmp = uuid.uuid4().hex + '.tmp'
            try:
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=folder)
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(value); stream.flush(); os.fsync(stream.fileno())
                os.replace(tmp, job['job_id'] + '.json', src_dir_fd=folder, dst_dir_fd=folder)
                os.fsync(folder)
            finally:
                try: os.unlink(tmp, dir_fd=folder)
                except FileNotFoundError: pass

    def load(self, identifier):
        try:
            if not re.fullmatch('[0-9a-f]{32}', identifier):
                raise ValueError()
            with source_file(self.frame['cache_directory'], '/'.join([*self.parts, identifier + '.json'])) as fd:
                if regular_file(fd).st_size > 2 * 1024 * 1024:
                    raise ValueError()
                with os.fdopen(os.dup(fd), 'rb') as stream: job = json.load(stream)
            if (job.get('job_id') != identifier or job.get('shop_id') != self.shop
                    or job.get('kind') != 'galaxy_customer_segment'
                    or any(job.get(k) != v for k, v in self.frame['cache_identity'].items())):
                raise ValueError()
            return job
        except (OSError, ValueError, TypeError, KeyError, ToolError):
            raise ToolError('job_not_found', '任务不属于当前账号、工作区和店铺，或记录已不可用。') from None


def estimate(client, payload):
    count = client.api('estimate', body=payload)
    if type(count) is not int or count < 0:
        raise ToolError('invalid_estimate', '平台未返回有效估算人数，不能按 0 人处理。')
    return count


def owned_crowd(client, job):
    row = client.api('crowd', params={'crowdId': job['crowd_id']})
    if (not isinstance(row, dict) or str(row.get('crowdId')) != str(job['crowd_id'])
            or str(row.get('kdtId')) != job['shop_id'] or row.get('crowdName') != job['crowd_name']):
        raise ToolError('crowd_scope_mismatch', '平台分群与本任务创建的临时分群不一致，未导出或删除。')
    return row


def cleanup(client, store, job):
    if not job.get('crowd_id') or job.get('cleanup') == 'deleted':
        return
    row = owned_crowd(client, job)
    if not row.get('hasDeleted'):
        if client.api('remove', body={'crowdId': job['crowd_id']}) is not True:
            raise ToolError('cleanup_failed', '平台没有确认删除本任务临时分群，请使用同一 job_id 重试 cleanup。')
    job['cleanup'] = 'deleted'
    store.save(job)


def record_for(client, job):
    row = client.api('record', params={'id': job['record_id']})
    if not isinstance(row, dict) or str(row.get('exportRecordId')) != str(job['record_id']):
        raise ToolError('export_scope_mismatch', '平台导出任务编号与本任务不一致。')
    query = row.get('baseQueryRequest')
    if isinstance(query, str):
        try: query = json.loads(query)
        except ValueError: query = None
    if not isinstance(query, dict) or str(query.get('crowdId')) != str(job['crowd_id']):
        raise ToolError('export_scope_mismatch', '平台导出范围与本任务临时分群不一致，未下载文件。')
    if str(row.get('status')) not in ('0', '1', '2', '4'):
        raise ToolError('invalid_export_status', '平台返回未知导出状态，不能当作已完成。')
    return row


def validate_archive(stream, expected):
    try:
        archive = zipfile.ZipFile(stream)
        with archive:
            files = archive.infolist()
            if not files or sum(f.file_size for f in files) > QUOTA:
                raise ValueError()
            total, columns, parts = 0, None, []
            for member in files:
                if (member.is_dir() or '/' in member.filename or '\\' in member.filename
                        or member.filename.startswith('.') or not member.filename.lower().endswith('.csv')
                        or member.flag_bits & 1 or stat.S_ISLNK(member.external_attr >> 16)):
                    raise ValueError()
                with archive.open(member) as raw, io.TextIOWrapper(raw, encoding='utf-8-sig', newline='') as text:
                    reader = csv.reader(text)
                    header = next(reader)
                    if not header or columns is not None and columns != header:
                        raise ValueError()
                    columns = header
                    rows = 0
                    for row in reader:
                        if not any(row): continue
                        if len(row) != len(header): raise ValueError()
                        rows += 1
                total += rows
                parts.append({'name': member.filename, 'file_type': 'csv', 'rows': rows})
            if type(expected) is not int or total != expected:
                raise ToolError('export_row_count_mismatch', '官方导出明细数与任务人数不一致，文件尚不能视为完整。')
            return {'rows': total, 'columns': columns, 'csv_files': [part['name'] for part in parts],
                    'encoding': 'utf-8-sig', 'parts': parts}
    except ToolError: raise
    except (ValueError, OSError, UnicodeError, csv.Error, zipfile.BadZipFile, RuntimeError, StopIteration, NotImplementedError):
        raise ToolError('invalid_customer_archive', '官方导出不是可完整验证的 CSV ZIP，未当作有效客户数据。') from None


def download(client, store, job):
    original = client.api('download_url', body={'id': job['record_id'], 'operationType': 'CUSTOMER_EXPORT'})
    try:
        if not isinstance(original, str) or any(c in original for c in '\\\r\n\0'):
            raise ValueError()
        url = urllib.parse.urlsplit(original)
        if (url.scheme != 'https' or url.hostname != 'file-pr.yzcdn.cn' or url.port not in (None, 443)
                or url.username or url.password or url.fragment or not url.path.startswith('/upload_files/yz-private-file/')
                or not url.path.lower().endswith('.zip')):
            raise ValueError()
    except ValueError:
        raise ToolError('invalid_customer_download', '平台未返回已验证的官方客户 ZIP 地址，未下载。') from None
    # Separate opener: signed CDN requests never carry SID, CSRF or merchant cookies.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(urllib.request.Request(original, headers={'User-Agent': 'Mozilla/5.0'}), timeout=60) as response:
            if response.headers.get('Content-Type', '').split(';')[0] in ('text/html', 'application/json'):
                raise ValueError()
            with CachedDataset(store.frame, 'youzan/customer-segment-files/' + job['shop_id'],
                               {'job_id': job['job_id']}, format='binary') as output:
                try:
                    while chunk := response.read(512 * 1024): output.append(chunk)
                    fd = os.open(output.identifier + '.bin', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=output.directory)
                    with os.fdopen(fd, 'rb') as stream: verified = validate_archive(stream, job['export_count'])
                    output.metadata.update(verified, complete=True, file_type='zip', native=True,
                        filename='有赞客户筛选_' + job['job_id'][:8] + '.zip', count=verified['rows'],
                        total=verified['rows'], coverage='official_customer_export')
                    output.save()
                    return dict(output.metadata)
                except BaseException:
                    for suffix in ('.bin', '.meta.json'):
                        try: os.unlink(output.identifier + suffix, dir_fd=output.directory)
                        except FileNotFoundError: pass
                    raise
    except (OSError, TimeoutError, ValueError):
        raise ToolError('customer_download_failed', '官方客户文件未下载完成，请沿用 job_id 续办，不重复创建。') from None


def result(job):
    value = {k: job[k] for k in ('job_id', 'shop_id', 'status', 'estimated_count', 'export_columns', 'cleanup') if k in job}
    value['complete'] = job['status'] in ('downloaded', 'empty')
    if job.get('file'):
        value['file'] = job['file']
        value['read_hint'] = '原生 ZIP 内为 CSV，不是 XLSX；缓存扩展名为 .bin，按 file_type=zip 用 ZipFile 打开文件句柄读取 CSV，不按扩展名猜格式；文件留在本人缓存供分析，只有用户要求交付时再生成并发布附件。'
    if job.get('error'): value['error'] = job['error']
    if job.get('cleanup_error'): value['cleanup_error'] = job['cleanup_error']
    value['next_action'] = ('已完成，无需重复导出。' if value['complete'] else
        '同一 job_id 调用 resume；不要重复 export。')
    if job.get('error', {}).get('code') == 'customer_export_verification_required':
        value['next_action'] = '客户下载需要短信验证，由服务端发送并弹出验证码输入；等待期间保留同一 job_id，不重复 export 或循环 resume。'
    if job['status'] in ('create_unconfirmed', 'export_unconfirmed'):
        value['next_action'] = '提交结果不确定，不会自动重复提交；请先在有赞核对任务，已知临时分群可用 cleanup 清理。'
    return {'code': 0, 'data': value}


def run(client, arguments, frame, catalog=None, normalized=None):
    action = arguments['action']
    if action == 'estimate':
        count = estimate(client, request_for(catalog, normalized))
        return {'code': 0, 'data': {'status': 'estimated', 'estimated_count': count, 'estimate_only': True,
                                  'crowd_created': False, 'export_submitted': False,
                                  'note': '平台估算人数，不是已导出客户明细；只问人数时到此停止。'}}
    store = Jobs(frame, client.credentials['kdt_id'])
    identifier = arguments.get('job_id', uuid.uuid4().hex)
    with write_lock(frame, 'customer-segment:' + identifier):
        if action == 'export':
            columns = choose_export_columns(normalize_export_options(client.export_fields()), arguments['export_columns'])
            # The platform limits crowd names to 30 characters. Keep the full
            # UUID in our task record; the temporary display name needs only a
            # random 96-bit suffix (28 ASCII characters including the prefix).
            payload = request_for(catalog, normalized, 'gai-' + identifier[:24])
            count = estimate(client, {**payload, 'crowdName': ''})
            if count == 0:
                return {'code': 0, 'data': {'status': 'empty', 'estimated_count': 0, 'estimate_only': False,
                    'crowd_created': False, 'export_submitted': False, 'export_columns': columns, 'complete': True}}
            job = {**frame['cache_identity'], 'kind': 'galaxy_customer_segment', 'job_id': identifier,
                   'shop_id': store.shop, 'crowd_name': payload['crowdName'], 'estimated_count': count,
                   'export_columns': columns, 'created_at': time.time(), 'status': 'creating', 'cleanup': 'not_created'}
            store.save(job)
            try:
                crowd = client.api('create', body=payload)
                if type(crowd) is not int or crowd <= 0:
                    raise ToolError('submit_unconfirmed', '平台没有返回可确认的临时分群 ID，不会重复创建。')
                job.update(crowd_id=crowd, status='segmenting', cleanup='pending')
                store.save(job)
            except ToolError as error:
                job.update(status='create_unconfirmed' if error.code == 'submit_unconfirmed' else 'failed',
                           error={'code': error.code, 'message': error.message})
                store.save(job)
                return result(job)
        else:
            job = store.load(identifier)
        if action == 'cleanup':
            try:
                if not job.get('crowd_id') and job['status'] in ('creating', 'create_unconfirmed'):
                    raise ToolError('cleanup_unconfirmed', '创建结果未确认且没有分群 ID，无法自动定位或宣称已清理，请到有赞核对。')
                cleanup(client, store, job)
                if job['status'] != 'downloaded': job['status'] = 'cancelled'
                job.pop('cleanup_error', None)
            except ToolError as error:
                job['cleanup_error'] = {'code': error.code, 'message': error.message}
            store.save(job)
            return result(job)
        if job['status'] in ('creating', 'export_submitting'):
            job['status'] = 'create_unconfirmed' if job['status'] == 'creating' else 'export_unconfirmed'
            store.save(job)
        if job['status'] in ('failed', 'cancelled', 'empty', 'create_unconfirmed', 'export_unconfirmed'):
            return result(job)
        deadline = time.monotonic() + arguments.get('wait_seconds', 10)
        try:
            while True:
                if job['status'] == 'downloaded':
                    cleanup(client, store, job)
                    job.pop('cleanup_error', None)
                    job.pop('error', None)
                    store.save(job)
                    return result(job)
                if job['status'] == 'segmenting':
                    owned_crowd(client, job)
                    info = client.api('info', params={'crowdId': job['crowd_id'], 'crowdType': 0})
                    if not isinstance(info, dict) or str(info.get('crowdId')) != str(job['crowd_id']):
                        raise ToolError('crowd_scope_mismatch', '人数结果与当前临时分群不一致。')
                    refreshed, created = info.get('refreshTime'), info.get('createdAt')
                    if type(refreshed) is int and type(created) is int and refreshed > 0 and refreshed >= created:
                        if type(info.get('customerNum')) is not int or info['customerNum'] < 0:
                            raise ToolError('invalid_crowd_count', '分群没有返回有效的人数。')
                        job.update(status='export_pending', actual_count=info['customerNum']); store.save(job)
                        if job['actual_count'] == 0:
                            cleanup(client, store, job)
                            job['status'] = 'empty'; store.save(job)
                            return result(job)
                if job['status'] == 'export_pending':
                    owned_crowd(client, job)
                    if client.api('check_export') is not True:
                        return result(job)
                    if not isinstance(client.api('protocol'), str):
                        raise ToolError('export_protocol_unavailable', '平台导出须知未能读取，未提交客户导出。')
                    job['status'] = 'export_submitting'; store.save(job)
                    try:
                        receipt = client.api('export', body={
                            'baseSearchDTO': {'crowdId': job['crowd_id'], 'crowdType': 0, 'current': 1, 'pageSize': 50,
                                              'isAuthMobile': None, 'aiTagIds': []},
                            'baseSearchDesc': json.dumps({'crowdNameKey': job['crowd_name']}, ensure_ascii=False),
                            'crowd': job['crowd_id'], 'needChange': False, 'codes': job['export_columns']})
                        if (not isinstance(receipt, dict) or type(receipt.get('exportRecordId')) is not int or receipt['exportRecordId'] <= 0
                                or type(receipt.get('totalCustomerNum')) is not int or receipt['totalCustomerNum'] < 0):
                            raise ToolError('submit_unconfirmed', '平台未返回有效导出回执，不能重复提交。')
                        job.update(record_id=receipt['exportRecordId'], export_count=receipt['totalCustomerNum'], status='exporting')
                        store.save(job)
                    except ToolError as error:
                        job['status'] = 'export_unconfirmed' if error.code == 'submit_unconfirmed' else 'export_pending'
                        store.save(job)
                        raise
                if job['status'] == 'exporting':
                    row = record_for(client, job)
                    if str(row['status']) == '1':
                        job['file'] = download(client, store, job)
                        job['status'] = 'downloaded'; job.pop('error', None); store.save(job)
                        continue
                    if str(row['status']) in ('2', '4'):
                        job['status'] = 'failed'; store.save(job)
                        raise ToolError('native_customer_export_failed', '平台客户导出失败或过期，未取得完整文件。')
                if time.monotonic() >= deadline:
                    return result(job)
                time.sleep(min(1, max(0, deadline - time.monotonic())))
        except ToolError as error:
            job['error'] = {'code': error.code, 'message': client.redact(error.message)}
            if job['status'] in ('failed', 'downloaded'):
                try: cleanup(client, store, job)
                except ToolError as failure: job['cleanup_error'] = {'code': failure.code, 'message': failure.message}
            store.save(job)
            return result(job)
