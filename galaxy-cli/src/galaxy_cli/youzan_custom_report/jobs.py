"""Durable, account-owned official CSV exports; never accept native report IDs."""
import csv
import hashlib
import io
import json
import os
import re
import stat
import time
import tempfile
import urllib.parse
import urllib.request
import uuid
import zipfile

from ..file_scope import root_directory, child_directory, source_file, regular_file
from ..registry import ToolError
from ..request_cache import CachedDataset, QUOTA
from ..youzan_catalog import write_lock
from ..youzan_http import NoRedirect
from .report import DIMENSIONS, METRICS, SELECTION


def report_name(identifier):
    # Keep a short display name without making IDs that share a prefix collide.
    return 'gai-' + hashlib.sha256(identifier.encode()).hexdigest()[:24]


class Jobs:
    def __init__(self, frame, shop):
        if (not isinstance(frame.get('cache_directory'), str) or not isinstance(frame.get('cache_identity'), dict)
                or not all(isinstance(frame['cache_identity'].get(k), str) and frame['cache_identity'][k]
                           for k in ('user_id', 'workspace_id'))
                or not isinstance(shop, str) or not re.fullmatch(r'[1-9][0-9]{0,19}', shop)):
            raise ToolError('invalid_context', '自助取数导出需要当前账号的服务端缓存上下文。')
        self.frame, self.shop = frame, shop
        self.parts = ['youzan', 'custom-report-jobs', shop]

    def exists(self, identifier):
        with root_directory(self.frame['cache_directory']) as root, child_directory(root, self.parts, create=True) as folder:
            try: info = os.stat(identifier + '.json', dir_fd=folder, follow_symlinks=False)
            except FileNotFoundError: return False
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ToolError('invalid_storage', '自助取数任务记录不能使用链接或特殊文件。')
            return True

    def save(self, job):
        value = json.dumps(job, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
        if len(value) > 256 * 1024:
            raise ToolError('job_size', '自助取数任务记录过大。')
        with root_directory(self.frame['cache_directory']) as root, child_directory(root, self.parts, create=True) as folder:
            temporary = uuid.uuid4().hex + '.tmp'
            try:
                fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                             0o600, dir_fd=folder)
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(value); stream.flush(); os.fsync(stream.fileno())
                os.replace(temporary, job['job_id'] + '.json', src_dir_fd=folder, dst_dir_fd=folder)
                os.fsync(folder)
            finally:
                try: os.unlink(temporary, dir_fd=folder)
                except FileNotFoundError: pass

    def load(self, identifier):
        try:
            if not re.fullmatch(r'[0-9a-f]{32}', identifier): raise ValueError()
            with source_file(self.frame['cache_directory'], '/'.join([*self.parts, identifier + '.json'])) as fd:
                if regular_file(fd).st_size > 256 * 1024: raise ValueError()
                with os.fdopen(os.dup(fd), 'rb') as stream: job = json.load(stream)
            if (job.get('job_id') != identifier or job.get('shop_id') != self.shop
                    or job.get('kind') != 'galaxy_custom_report'
                    or job.get('report_name') != report_name(identifier)
                    or job.get('query_hash') != query_hash(job.get('query'))
                    or any(job.get(k) != v for k, v in self.frame['cache_identity'].items())):
                raise ValueError()
            return job
        except (OSError, TypeError, ValueError, KeyError, ToolError):
            raise ToolError('job_not_found', '任务不属于当前账号、工作区及店铺，或记录已不可用。') from None


def query_for(args):
    return {k: args[k] for k in (*SELECTION, 'filters')}


def query_hash(query):
    return hashlib.sha256(json.dumps(query, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode()).hexdigest()


def listing(client, action):
    """Only internal reconciliation; do not return other report rows to the agent."""
    seen = set()
    for page in range(1, 101):
        params = {'page': page, 'pageSize': 10}
        if action == 'reports': params.update(sortType='desc', sortBy='updatedAt')
        data = client.api(action, params=params)
        if (not isinstance(data, dict) or not isinstance(data.get('items'), list)
                or not isinstance(data.get('paginator'), dict)):
            raise ToolError('invalid_report_list', '平台报表列表结构异常，无法定位本任务。')
        pager, rows = data['paginator'], data['items']
        total = pager.get('totalCount')
        if (type(total) is not int or total < 0 or pager.get('page') != page or pager.get('pageSize') != 10
                or len(rows) > 10 or any(not isinstance(r, dict) or type(r.get('id')) is not int for r in rows)):
            raise ToolError('invalid_report_list', '平台报表列表分页异常，未使用不完整结果。')
        for row in rows:
            if row['id'] in seen:
                raise ToolError('invalid_report_list', '平台报表列表分页重复，请沿用同一任务续接。')
            seen.add(row['id'])
            yield row
        if page * 10 >= total: return
        if not rows:
            raise ToolError('invalid_report_list', '平台报表列表提前结束，未使用不完整结果。')
    raise ToolError('report_lookup_limit', '查找本任务报表超过分页上限，请核对有赞导出记录。')


def verify_row(row, job):
    """Report ID and export-log ID are different; bind by our random name and query."""
    try:
        query = row.get('executeParam')
        query = json.loads(query) if isinstance(query, str) else query
        expected = job['query']
        if (not isinstance(query, dict) or row.get('reportName') != job['report_name'] or row.get('dataType') != 2
                or str(query.get('sessionKdtId')) != job['shop_id']
                or str(query.get('hqKdtId')) != str(row.get('hqKdtId'))
                or query.get('startDay') != int(expected['start_date'].replace('-', ''))
                or query.get('endDay') != int(expected['end_date'].replace('-', ''))
                or query.get('businessDay') is not False or query.get('dateType') != 1
                or sorted(d['fieldName'] for d in query['dimensions']) != sorted(DIMENSIONS[i]['fieldCode'] for i in expected['dimension_ids'])
                or sorted(m['name'] for m in query['indexs']) != sorted(METRICS[i]['indexName'] for i in expected['metric_ids'])
                or type(row.get('id')) is not int or row['id'] <= 0):
            raise ValueError()
    except (TypeError, ValueError, KeyError):
        raise ToolError('report_scope_mismatch', '平台报表的店铺、随机名称、日期或字段与本任务不符，未下载或删除。') from None


def find_row(client, job, action):
    matches = []
    key = 'report_id' if action == 'reports' else 'export_log_id'
    for row in listing(client, action):
        if row.get('reportName') != job['report_name']:
            if job.get(key) == row['id']:
                raise ToolError('report_scope_mismatch', '本任务的平台记录已改名，未下载或删除。')
            continue
        verify_row(row, job)
        matches.append(row)
    if len(matches) > 1:
        raise ToolError('report_scope_ambiguous', '本任务出现多条同名导出记录，不能猜测要下载或删除哪一条。')
    if not matches: return None
    row = matches[0]
    if job.get(key) and job[key] != row['id']:
        raise ToolError('report_scope_mismatch', '平台记录编号已变化，未下载或删除。')
    return row


def validate_csv(stream):
    sample = stream.read(4096)
    if not sample or sample.lstrip().lower().startswith((b'<!doctype', b'<html', b'{', b'[')):
        raise ToolError('invalid_report_file', '官方导出未返回有效 CSV，不能当作空报表。')
    encodings = ['utf-16'] if sample.startswith((b'\xff\xfe', b'\xfe\xff')) else ['utf-8-sig', 'gb18030']
    for encoding in encodings:
        stream.seek(0)
        text = io.TextIOWrapper(stream, encoding=encoding, newline='')
        try:
            reader = csv.reader(text, strict=True)
            header = next(reader)
            if not header or not any(header) or any('\x00' in v for v in header): raise ValueError()
            count = 0
            for row in reader:
                if not any(row): continue
                if len(row) != len(header) or any('\x00' in v for v in row): raise ValueError()
                count += 1
            return {'rows': count, 'columns': header, 'encoding': encoding}
        except UnicodeError:
            continue
        except (ValueError, csv.Error, StopIteration):
            raise ToolError('invalid_report_file', 'CSV 列结构异常，未当作完整报表。') from None
        finally:
            text.detach()
    raise ToolError('invalid_report_file', '官方 CSV 编码无法识别，未当作完整报表。')


def validate_file(stream, *, allow_archive=True):
    """The platform can serve XLSX bytes with a .csv URL and text/csv header."""
    signature = stream.read(4)
    stream.seek(0)
    if not signature.startswith(b'PK'):
        return {**validate_csv(stream), 'file_type': 'csv'}
    workbook = None
    try:
        with zipfile.ZipFile(stream) as archive:
            members = archive.infolist()
            names = {item.filename for item in members}
            if (len(members) > 10000 or sum(item.file_size for item in members) > QUOTA
                    or any(item.flag_bits & 1 for item in members)):
                raise ValueError()
            if not {'[Content_Types].xml', 'xl/workbook.xml'}.issubset(names):
                if not allow_archive: raise ValueError()
                return validate_archive(archive, members)
        stream.seek(0)
        from openpyxl import load_workbook
        workbook = load_workbook(stream, read_only=True, data_only=True, keep_links=False)
        sheets = []
        for sheet in workbook:
            # Some Youzan workbooks declare 1x1 dimensions despite containing many rows.
            sheet.reset_dimensions()
            rows = (row for row in sheet.iter_rows(values_only=True) if any(v is not None for v in row))
            header = next(rows, None)
            if header is None: continue
            sheets.append({'name': sheet.title, 'columns': ['' if v is None else str(v) for v in header],
                           'rows': sum(1 for _ in rows)})
        if not sheets: raise ValueError()
        return {'file_type': 'xlsx', 'rows': sum(s['rows'] for s in sheets),
                'columns': sheets[0]['columns'], 'sheets': sheets}
    except (OSError, ValueError, KeyError, SyntaxError, RuntimeError, NotImplementedError, zipfile.BadZipFile):
        raise ToolError('invalid_report_file', '官方文件不是可完整读取的 XLSX 工作簿，未当作完整报表。') from None
    finally:
        if workbook is not None: workbook.close()


def validate_archive(archive, members):
    """Large official reports contain multiple XLSX/CSV parts inside a ZIP folder."""
    parts, columns, seen = [], None, set()
    for member in members:
        name = member.filename
        path = name.rstrip('/').split('/')
        if (not name or '\\' in name or ':' in name or any(ord(c) < 32 for c in name)
                or any(not p or p in ('.', '..') for p in path) or name in seen
                or stat.S_ISLNK(member.external_attr >> 16)):
            raise ToolError('invalid_report_file', '官方压缩包含重复或异常文件路径，未当作完整报表。')
        seen.add(name)
        if member.is_dir(): continue
        if not name.lower().endswith(('.xlsx', '.csv')):
            raise ToolError('invalid_report_file', '官方压缩包包含未支持的文件类型，未当作完整报表。')
        # No filesystem extraction; large parts spill into a private temporary file.
        with archive.open(member) as source, tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as part:
            size = 0
            while chunk := source.read(512 * 1024):
                size += len(chunk)
                if size > member.file_size or size > QUOTA:
                    raise ToolError('invalid_report_file', '压缩包分卷大小异常，未当作完整报表。')
                part.write(chunk)
            if size != member.file_size:
                raise ToolError('invalid_report_file', '压缩包分卷未完整读取。')
            part.seek(0)
            checked = validate_file(part, allow_archive=False)
        if columns is not None and columns != checked['columns']:
            raise ToolError('invalid_report_file', '压缩包各分卷列结构不一致，不能当作同一份完整报表。')
        columns = checked['columns']
        parts.append({'name': name, **checked})
    if not parts:
        raise ToolError('invalid_report_file', '官方压缩包没有可读取的报表文件。')
    return {'file_type': 'zip', 'rows': sum(p['rows'] for p in parts), 'columns': columns, 'parts': parts}


def download(client, store, job):
    data = client.api('download_url', body={'reportId': job['export_log_id']})
    try:
        original = data.get('url') if isinstance(data, dict) else None
        if not isinstance(original, str) or any(c in original for c in '\\\r\n\0'): raise ValueError()
        url = urllib.parse.urlsplit(original)
        if (url.scheme != 'https' or url.hostname != 'file-pr.yzcdn.cn' or url.port not in (None, 443)
                or url.username or url.password or url.fragment
                or not url.path.startswith('/upload_files/yz-private-file/') or not url.path.lower().endswith(('.csv', '.xlsx', '.zip'))):
            raise ValueError()
        if data.get('passwd') not in ('', None):
            raise ToolError('report_file_password', '平台文件需要打开密码，当前报表下载适配未接受此格式。')
    except (ValueError, TypeError):
        raise ToolError('invalid_report_download', '平台未返回允许的官方CSV、XLSX或ZIP下载地址。') from None
    # Signed CDN URL is not saved or returned; merchant credentials never leave Youzan APIs.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(urllib.request.Request(original, headers={'User-Agent': 'Mozilla/5.0'}), timeout=60) as response:
            if response.headers.get('Content-Type', '').split(';')[0].lower() in ('text/html', 'application/json'):
                raise ValueError()
            prefix = response.read(4)
            format = 'binary' if prefix.startswith(b'PK') else 'csv'
            suffix = '.bin' if format == 'binary' else '.csv'
            with CachedDataset(store.frame, 'youzan/custom-report-files/' + job['shop_id'],
                               {'job_id': job['job_id']}, format=format) as output:
                try:
                    output.append(prefix)
                    while chunk := response.read(512 * 1024): output.append(chunk)
                    expected_size = response.headers.get('Content-Length')
                    if expected_size is not None and int(expected_size) != output.metadata['size']:
                        raise ValueError()
                    fd = os.open(output.identifier + suffix, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC,
                                 dir_fd=output.directory)
                    with os.fdopen(fd, 'rb') as stream: checked = validate_file(stream)
                    output.metadata.update(checked, complete=True, native=True,
                        filename='有赞自助取数_' + job['job_id'][:8] + '.' + checked['file_type'], count=checked['rows'],
                        total=checked['rows'], coverage='official_custom_report_export', pages=1)
                    output.save()
                    return dict(output.metadata)
                except BaseException:
                    for ending in (suffix, '.meta.json'):
                        try: os.unlink(output.identifier + ending, dir_fd=output.directory)
                        except FileNotFoundError: pass
                    raise
    except (OSError, TimeoutError, ValueError):
        raise ToolError('report_download_failed', '官方报表下载未完成，原报表保留，请沿用同一 job_id 续接。') from None


def cleanup(client, store, job):
    if job.get('cleanup') == 'report_deleted': return
    if not job.get('file'):
        raise ToolError('report_not_downloaded', '文件尚未完整保存，不提前删除本次报表。')
    receipt = job['file']
    try:
        with source_file(store.frame['cache_directory'], receipt['path']) as fd:
            if regular_file(fd).st_size != receipt['size']: raise ValueError()
            digest = hashlib.sha256()
            while chunk := os.read(fd, 512 * 1024): digest.update(chunk)
            if digest.hexdigest() != receipt['sha256']: raise ValueError()
    except (ToolError, OSError, KeyError, TypeError, ValueError):
        raise ToolError('cached_report_changed', '本地已下载文件缺失或发生变化，未删除远端报表。') from None
    if type(job.get('report_id')) is not int or job['report_id'] <= 0:
        raise ToolError('cleanup_unconfirmed', '本任务缺少已确认的报表ID，未执行删除。')
    row = find_row(client, job, 'reports')
    if row is not None:
        if client.api('delete_report', body={'id': job['report_id']}) is not True:
            raise ToolError('cleanup_unconfirmed', '平台未确认删除本次报表，请沿用 job_id 重试清理。')
        if find_row(client, job, 'reports') is not None:
            raise ToolError('cleanup_unconfirmed', '删除后仍能查到本次报表，请稍后用同一 job_id 复核。')
    job['cleanup'] = 'report_deleted'
    job.pop('cleanup_error', None)
    store.save(job)


def result(job):
    value = {key: job[key] for key in ('job_id', 'shop_id', 'status', 'cleanup', 'report_id', 'export_log_id') if key in job}
    value.update(complete=bool(job.get('file', {}).get('complete')), aggregation='daily',
                 selection=job['query'], report_definition_retained=bool(job.get('report_id')) and job.get('cleanup') != 'report_deleted')
    if job.get('file'):
        value['file'] = job['file']
        value['read_hint'] = ('官方原生文件已保存本人缓存，按file.file_type判断格式，不能按下载URL或缓存扩展名猜格式。'
            'xlsx使用openpyxl.load_workbook(open(sandbox_path,"rb"),read_only=True,data_only=True)，csv按file.encoding读取；'
            'zip用ZipFile打开文件句柄，按file.parts逐个读取分卷；XLSX分卷使用BytesIO交给openpyxl，'
            'CSV分卷按对应encoding读取。所有分卷都要处理，不能只取第一个；各分卷列结构已校验一致。'
            '条码保留文本。无需再逐页查订单；默认只分析并输出结果，用户要求文件时再发布。')
    for key in ('error', 'cleanup_error'):
        if job.get(key): value[key] = job[key]
    value['next_action'] = ('已下载，本次创建的报表已删除并回查确认。' if value['complete'] and job.get('cleanup') == 'report_deleted' else
                            '文件已下载，本次报表尚待清理。' if value['complete'] else
                            '沿用同一job_id调用resume，不能重复创建导出。')
    value['warnings'] = ['按自然日和所选维度分别汇总；多天、多商品、多门店的UV不能直接相加当作统一去重人数。']
    if job.get('cleanup_error'): value['next_action'] = '沿用job_id调用cleanup重试报表清理；尚未下载时先resume，不重新导出。'
    return {'code': 0, 'data': value}


def run_job(client, args, frame, body=None):
    store = Jobs(frame, client.credentials['kdt_id'])
    identifier = args.get('request_id', args.get('job_id'))
    with write_lock(frame, 'custom-report:' + identifier):
        if args['action'] == 'export' and not store.exists(identifier):
            query = query_for(args)
            job = {**frame['cache_identity'], 'kind': 'galaxy_custom_report', 'job_id': identifier,
                   'shop_id': store.shop, 'query': query, 'query_hash': query_hash(query),
                   'report_name': report_name(identifier), 'created_at': time.time(),
                   'status': 'submitting', 'cleanup': 'pending'}
            # Save before the network write so cancellation cannot cause automatic resubmission.
            store.save(job)
            try:
                submitted = {**body, 'reportName': job['report_name'], 'reportTitle': job['report_name']}
                report_id = client.api('export', body=submitted)
                if type(report_id) is not int or report_id <= 0:
                    raise ToolError('submit_unconfirmed', '导出提交没有返回可确认的报表 ID，不能重复创建。')
                job.update(report_id=report_id, status='exporting')
                store.save(job)
            except ToolError as error:
                job.update(status='submission_unconfirmed' if error.code == 'submit_unconfirmed' else 'failed',
                           error={'code': error.code, 'message': error.message})
                store.save(job)
                return result(job)
        else:
            job = store.load(identifier)
            if args['action'] == 'export' and job['query_hash'] != query_hash(query_for(args)):
                raise ToolError('request_id_conflict', '此 request_id 已用于另一组条件，未创建或覆盖原任务。')
        if args['action'] == 'cleanup':
            try: cleanup(client, store, job)
            except ToolError as error: job['cleanup_error'] = {'code': error.code, 'message': error.message}
            store.save(job)
            return result(job)
        deadline = time.monotonic() + args.get('wait_seconds', 10)
        try:
            if job['status'] in ('submitting', 'submission_unconfirmed'):
                job['status'] = 'submission_unconfirmed'
                store.save(job)
                row = find_row(client, job, 'reports')
                if row is None: return result(job)
                job.update(report_id=row['id'], status='exporting')
                job.pop('error', None)
                store.save(job)
            if job['status'] == 'failed': return result(job)
            while not job.get('file'):
                row = find_row(client, job, 'export_logs')
                if row is not None:
                    status = row.get('status')
                    if type(status) is not int or status not in (0, 1, 2, 3, 4):
                        raise ToolError('invalid_export_status', '导出状态未知，不能当作成功。')
                    job['export_log_id'] = row['id']
                    store.save(job)
                    if status in (3, 4):
                        job['status'] = 'failed'
                        raise ToolError('report_export_failed' if status == 3 else 'report_export_expired',
                                        '平台导出失败。' if status == 3 else '平台导出文件已过期，未重复创建。')
                    if status == 2:
                        job['file'] = download(client, store, job)
                        job['status'] = 'downloaded'
                        job.pop('error', None)
                        store.save(job)
                        break
                elif job.get('export_log_id'):
                    raise ToolError('export_record_missing', '本任务导出记录已消失，不能另选其他记录下载。')
                job.pop('error', None)
                store.save(job)
                if time.monotonic() >= deadline: return result(job)
                time.sleep(min(2, max(0, deadline - time.monotonic())))
            try: cleanup(client, store, job)
            except ToolError as error: job['cleanup_error'] = {'code': error.code, 'message': error.message}
            store.save(job)
        except ToolError as error:
            job['error'] = {'code': error.code, 'message': error.message}
            store.save(job)
        return result(job)
