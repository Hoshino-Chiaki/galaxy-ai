import copy
import io
import json
import urllib.error
import zipfile
from pathlib import Path
from unittest.mock import Mock

import pytest

from galaxy_cli.registry import ToolError
from galaxy_cli.youzan_custom_report.client import ReportClient
from galaxy_cli.youzan_custom_report.report import run, normalize
from galaxy_cli.youzan_custom_report.jobs import Jobs, validate_csv, validate_file, report_name, verify_row
from test_custom_report import Client, SELECTION, CREDS


REQUEST = '0123456789abcdef0123456789abcdef'
CSV = '\ufeff日期,商品一级分类,商品销量\r\n20261122,童鞋,3.000\r\n20261123,童装,2.000\r\n'.encode()


class FlowClient(Client):
    def __init__(self):
        super().__init__()
        self.credentials = dict(CREDS)
        self.name = None
        self.status = 2
        self.logs_deleted = False
        self.error_on = None
        self.duplicate = False
        self.report_exists = True
        self.url = 'https://file-pr.yzcdn.cn/upload_files/yz-private-file/test.csv?signature=fixture-private-signature'

    def row(self, identifier):
        return {'id': identifier, 'dataType': 2, 'hqKdtId': 111,
                'reportName': self.name, 'status': self.status,
                'executeParam': json.dumps({'businessDay': False, 'dateType': 1, 'startDay': 20261122,
                    'endDay': 20261128, 'hqKdtId': 111, 'sessionKdtId': 111,
                    'dimensions': [{'fieldName': 'kdt_id'}, {'fieldName': 'hq_goods_id'}],
                    'indexs': [{'name': 'goods_visit_uv'}]})}

    def api(self, action, **kwargs):
        if action in ('meta', 'shops', 'preview'): return super().api(action, **kwargs)
        self.calls.append((action, copy.deepcopy(kwargs)))
        if action == self.error_on:
            if action == 'export': self.name = kwargs['body']['reportName']
            raise ToolError('submit_unconfirmed' if action == 'export' else 'fixture_error', 'fixture failure')
        if action == 'export':
            self.name = kwargs['body']['reportName']
            return 9001
        if action in ('reports', 'export_logs'):
            rows = [] if action == 'export_logs' and self.logs_deleted or action == 'reports' and not self.report_exists else [
                self.row(9001 if action == 'reports' else 123)]
            if self.duplicate: rows.append(self.row(124))
            return {'items': rows, 'paginator': {'page': 1, 'pageSize': 10, 'totalCount': len(rows)}}
        if action == 'download_url':
            assert kwargs['body'] == {'reportId': 123}
            return {'url': self.url, 'passwd': ''}
        if action == 'delete_report':
            assert kwargs['body'] == {'id': 9001}
            self.report_exists = False
            return True
        raise AssertionError(action)


@pytest.fixture
def frame(tmp_path):
    for name in ('cache', 'workspace', 'locks'): (tmp_path / name).mkdir()
    return {'cache_directory': str(tmp_path / 'cache'), 'workspace_directory': str(tmp_path / 'workspace'),
            'catalog_lock_directory': str(tmp_path / 'locks'),
            'cache_identity': {'user_id': 'employee-a', 'workspace_id': 'company-a'}}


@pytest.fixture
def cdn(monkeypatch):
    calls = []
    class Opener:
        def open(self, request, **kwargs):
            calls.append(request)
            assert not any(k.lower() in ('cookie', 'authorization', 'csrf-token', 'referer') for k in request.headers)
            response = io.BytesIO(CSV)
            response.headers = {'Content-Type': 'text/csv', 'Content-Length': str(len(CSV))}
            return response
    monkeypatch.setattr('urllib.request.build_opener', lambda *_: Opener())
    return calls


def export(client, frame, **overrides):
    return run(client, {'action': 'export', **SELECTION, 'filters': [], 'request_id': REQUEST,
                        'wait_seconds': 0, **overrides}, frame)['data']


def resume(client, frame, **overrides):
    return run(client, {'action': 'resume', 'job_id': REQUEST, 'wait_seconds': 0, **overrides}, frame)['data']


def test_submit_wait_download_then_delete_only_owned_report(frame, cdn):
    client = FlowClient()
    result = export(client, frame)
    assert result['complete'] and result['status'] == 'downloaded'
    assert result['report_id'] == 9001 and result['export_log_id'] == 123
    assert result['cleanup'] == 'report_deleted' and not result['report_definition_retained']
    assert result['file']['format'] == 'csv' and result['file']['file_type'] == 'csv'
    assert result['file']['rows'] == 2 and result['file']['columns'] == ['日期', '商品一级分类', '商品销量']
    assert result['file']['coverage'] == 'official_custom_report_export'
    assert (Path(frame['cache_directory']) / result['file']['path']).read_bytes() == CSV
    actions = [a for a, _ in client.calls]
    assert actions.count('export') == actions.count('download_url') == actions.count('delete_report') == 1
    assert actions.index('download_url') < actions.index('delete_report')
    assert client.name == report_name(REQUEST) and len(client.name) == 28
    assert len(cdn) == 1 and not client.report_exists
    assert 'fixture-private-signature' not in json.dumps(result)
    assert not any('fixture-private' in p.read_text() for p in Path(frame['cache_directory']).rglob('*.json'))
    assert resume(client, frame)['complete'] and len(cdn) == 1
    assert [a for a, _ in client.calls].count('export') == 1


@pytest.mark.parametrize('status', [0, 1])
def test_pending_reuses_job_and_does_not_delete_or_resubmit(frame, cdn, status):
    client = FlowClient(); client.status = status
    result = export(client, frame)
    assert not result['complete'] and result['status'] == 'exporting'
    assert not cdn and client.report_exists
    client.status = 2
    assert resume(client, frame)['complete']
    assert [a for a, _ in client.calls].count('export') == 1


@pytest.mark.parametrize('status,code', [(3, 'report_export_failed'), (4, 'report_export_expired'), (77, 'invalid_export_status')])
def test_failed_expired_unknown_are_never_downloaded_or_deleted(frame, cdn, status, code):
    client = FlowClient(); client.status = status
    result = export(client, frame)
    assert not result['complete'] and result['error']['code'] == code
    assert not cdn and client.report_exists


def test_submit_timeout_is_reconciled_by_random_name_not_repeated(frame, cdn):
    client = FlowClient(); client.error_on = 'export'
    result = export(client, frame)
    assert result['status'] == 'submission_unconfirmed' and not result['complete']
    client.error_on = None
    assert resume(client, frame)['complete']
    assert [a for a, _ in client.calls].count('export') == 1


def test_uncertain_submit_without_matching_report_is_never_repeated(frame, cdn):
    client = FlowClient(); client.error_on = 'export'
    export(client, frame)
    client.error_on = None; client.report_exists = False
    assert resume(client, frame)['status'] == 'submission_unconfirmed'
    assert [a for a, _ in client.calls].count('export') == 1
    assert not cdn


def test_idempotency_conflict_and_cross_account_shop_jobs_are_rejected(frame, cdn):
    client = FlowClient(); client.status = 1
    export(client, frame)
    with pytest.raises(ToolError) as error: export(client, frame, start_date='2026-11-21')
    assert error.value.code == 'request_id_conflict'
    other = copy.deepcopy(frame); other['cache_identity']['user_id'] = 'employee-b'
    with pytest.raises(ToolError): resume(client, other)
    client.credentials['kdt_id'] = '222'
    with pytest.raises(ToolError): resume(client, frame)


def test_deleted_or_mismatched_export_log_never_uses_an_unrelated_record(frame, cdn):
    client = FlowClient(); client.status = 1
    export(client, frame)
    client.logs_deleted = True
    assert resume(client, frame)['error']['code'] == 'export_record_missing'
    assert not cdn
    client.logs_deleted = False
    original = client.row
    def wrong(identifier):
        row = original(identifier); row['executeParam'] = row['executeParam'].replace('20261122', '20260101'); return row
    client.row = wrong
    assert resume(client, frame)['error']['code'] == 'report_scope_mismatch'
    assert not cdn and client.report_exists


def test_duplicate_matching_logs_are_not_guessed(frame, cdn):
    client = FlowClient(); client.duplicate = True
    result = export(client, frame)
    assert result['error']['code'] == 'report_scope_ambiguous' and not cdn


def test_download_failure_retains_record_and_cleans_partial_cache(frame, monkeypatch):
    client = FlowClient()
    class Opener:
        def open(self, *_args, **_kwargs):
            response = io.BytesIO(CSV)
            response.headers = {'Content-Type': 'text/csv', 'Content-Length': str(len(CSV) + 1)}
            return response
    monkeypatch.setattr('urllib.request.build_opener', lambda *_: Opener())
    result = export(client, frame)
    assert not result['complete'] and result['error']['code'] == 'report_download_failed'
    assert client.report_exists and not list(Path(frame['cache_directory']).rglob('*.csv'))


def test_cleanup_failure_does_not_hide_file_and_retries_without_redownload(frame, cdn):
    client = FlowClient(); client.error_on = 'delete_report'
    result = export(client, frame)
    assert result['complete'] and result['cleanup_error']['code'] == 'fixture_error'
    client.error_on = None
    result = run(client, {'action': 'cleanup', 'job_id': REQUEST}, frame)['data']
    assert result['complete'] and result['cleanup'] == 'report_deleted'
    assert 'cleanup_error' not in result and len(cdn) == 1


def test_cleanup_does_not_delete_before_download_or_after_cached_file_changed(frame, cdn):
    client = FlowClient(); client.status = 1
    export(client, frame)
    result = run(client, {'action': 'cleanup', 'job_id': REQUEST}, frame)['data']
    assert result['cleanup_error']['code'] == 'report_not_downloaded' and client.report_exists
    client.status = 2; client.error_on = 'delete_report'
    result = resume(client, frame)
    cached = Path(frame['cache_directory']) / result['file']['path']
    cached.write_bytes(b'changed')
    client.error_on = None
    result = run(client, {'action': 'cleanup', 'job_id': REQUEST}, frame)['data']
    assert result['cleanup_error']['code'] == 'cached_report_changed' and client.report_exists


@pytest.mark.parametrize('url', ['http://file-pr.yzcdn.cn/upload_files/yz-private-file/a.csv',
    'https://other.example/a.csv', 'https://file-pr.yzcdn.cn@other.example/a.csv',
    'https://file-pr.yzcdn.cn/upload_files/yz-private-file/a.exe'])
def test_download_uses_only_platform_returned_fixed_cdn_csv(frame, cdn, url):
    client = FlowClient(); client.url = url
    result = export(client, frame)
    assert result['error']['code'] == 'invalid_report_download' and not cdn and client.report_exists


def test_csv_native_encodings_and_malformed_content():
    for encoding in ['utf-8-sig', 'gb18030', 'utf-16']:
        data = '日期,商品分类\n20261122,童鞋\n'.encode(encoding)
        checked = validate_csv(io.BytesIO(data))
        assert checked['rows'] == 1 and checked['columns'] == ['日期', '商品分类']
    for raw in [b'', b'<html>login</html>', b'{"error":1}', b'a,b\n1,2,3\n', b'a,b\n"unfinished']:
        with pytest.raises(ToolError): validate_csv(io.BytesIO(raw))


def test_http_export_timeout_is_uncertain_and_never_retries_post():
    client = ReportClient(CREDS); client.page_csrf = 'fixture-page-token'
    opener = Mock(); opener.open.side_effect = urllib.error.URLError('fixture')
    client.transport.opener = opener
    with pytest.raises(ToolError) as error: client.api('export', body={})
    assert error.value.code == 'submit_unconfirmed' and opener.open.call_count == 1


def test_new_actions_do_not_accept_native_ids_credentials_or_invalid_job_ids():
    for args in [
        {'action': 'cleanup', 'job_id': REQUEST, 'reportId': 123},
        {'action': 'resume', 'job_id': '../other'},
        {'action': 'export', **SELECTION, 'filters': [], 'request_id': REQUEST, 'wait_seconds': 31},
    ]:
        with pytest.raises(ToolError): normalize(args)


def test_corrupt_job_cannot_be_treated_as_missing_and_resubmitted(frame, cdn):
    client = FlowClient(); client.status = 1
    export(client, frame)
    store = Jobs(frame, '111'); job = store.load(REQUEST)
    job['report_name'] = 'unrelated-business-report'; store.save(job)
    with pytest.raises(ToolError): export(client, frame)
    assert [a for a, _ in client.calls].count('export') == 1


def test_real_har_contract_distinguishes_saved_report_from_export_log_and_categories_from_uv():
    fixture = json.loads((Path(__file__).parent / 'fixtures/custom_report_export.json').read_text())
    client = Client(); client.meta = fixture['metadata']
    args = {'action': 'prepare', **SELECTION, 'dimension_ids': [557], 'metric_ids': [727]}
    prepared = run(client, args)['data']
    assert prepared['valid']
    assert len(prepared['available_filters']) == 8
    assert 1439 not in prepared['compatible_metric_ids']  # Category sales and visitor events have different capabilities.
    assert fixture['submitted_report_id'] != fixture['ready_log']['id']
    assert fixture['running_log']['id'] == fixture['ready_log']['id']
    assert fixture['running_log']['status'] == 1 and fixture['ready_log']['status'] == 2
    job = {'shop_id': str(fixture['ready_log']['hqKdtId']), 'report_name': fixture['ready_log']['reportName'],
           'query': {**SELECTION, 'dimension_ids': [557], 'metric_ids': [727], 'filters': []}}
    verify_row(fixture['running_log'], job)
    verify_row(fixture['ready_log'], job)
    assert fixture['delete_confirmed'] is True and fixture['after_delete']['items'] == []
    assert fixture['report_delete_request']['id'] == fixture['submitted_report_id']
    assert fixture['report_delete_request']['id'] != fixture['ready_log']['id']
    assert fixture['report_delete_confirmed'] is True and fixture['reports_after_delete']['items'] == []


def test_short_report_names_do_not_collide_when_ai_request_ids_share_a_prefix():
    a, b = 'a' * 31 + '1', 'a' * 31 + '2'
    assert a[:24] == b[:24]
    assert report_name(a) != report_name(b)


def test_renamed_report_is_not_deleted_or_falsely_reported_as_absent(frame, cdn):
    client = FlowClient(); client.error_on = 'delete_report'
    result = export(client, frame)
    assert result['complete'] and client.report_exists
    client.error_on = None
    original = client.row
    def renamed(identifier):
        row = original(identifier)
        if identifier == 9001: row['reportName'] = '用户改名后的报表'
        return row
    client.row = renamed
    before = sum(a == 'delete_report' for a, _ in client.calls)
    result = run(client, {'action': 'cleanup', 'job_id': REQUEST}, frame)['data']
    assert result['cleanup_error']['code'] == 'report_scope_mismatch'
    assert result['report_definition_retained'] and client.report_exists
    assert sum(a == 'delete_report' for a, _ in client.calls) == before


def test_delete_report_requires_readback_disappearance(frame, cdn):
    client = FlowClient()
    original = client.api
    def no_delete(action, **kwargs):
        if action == 'delete_report':
            client.calls.append((action, kwargs)); return True
        return original(action, **kwargs)
    client.api = no_delete
    result = export(client, frame)
    assert result['complete'] and result['cleanup_error']['code'] == 'cleanup_unconfirmed'
    assert result['report_definition_retained'] and result['cleanup'] == 'pending'


def test_delete_report_response_loss_is_reconciled_without_repeating_delete(frame, cdn):
    client = FlowClient()
    original = client.api
    def lost_response(action, **kwargs):
        result = original(action, **kwargs)
        if action == 'delete_report': raise ToolError('upstream_error', 'fixture response lost')
        return result
    client.api = lost_response
    first = export(client, frame)
    assert first['complete'] and first['cleanup_error']['code'] == 'upstream_error'
    client.api = original
    result = run(client, {'action': 'cleanup', 'job_id': REQUEST}, frame)['data']
    assert result['cleanup'] == 'report_deleted' and not result['report_definition_retained']
    assert [a for a, _ in client.calls].count('delete_report') == 1
    assert len(cdn) == 1


def test_http_report_delete_uses_saved_report_id_under_id_not_export_log_report_id():
    client = ReportClient(CREDS); client.page_csrf = 'fixture-page-token'
    opener = Mock(); opener.open.return_value = io.BytesIO(b'{"code":0,"msg":"success","data":true}')
    client.transport.opener = opener
    assert client.api('delete_report', body={'id': 9001}) is True
    request = opener.open.call_args.args[0]
    assert request.full_url.endswith('/v4/statcenter/custompeek/api/deleteReport.json')
    assert json.loads(request.data) == {'id': 9001, 'csrf_token': 'fixture-page-token'}


def workbook_bytes():
    from openpyxl import Workbook
    out = io.BytesIO(); workbook = Workbook(); sheet = workbook.active
    sheet.append(['日期', '商品一级分类', '商品销量'])
    sheet.append(['20261122', '童鞋', 3]); sheet.append(['20261123', '童装', 2])
    workbook.save(out); workbook.close()
    return out.getvalue()


def test_native_xlsx_served_as_csv_is_cached_as_workbook_then_report_deleted(frame, monkeypatch):
    client = FlowClient(); content = workbook_bytes()
    class Opener:
        def open(self, request, **kwargs):
            assert request.full_url.endswith('signature=fixture-private-signature')
            response = io.BytesIO(content)
            response.headers = {'Content-Type': 'text/csv', 'Content-Length': str(len(content))}
            return response
    monkeypatch.setattr('urllib.request.build_opener', lambda *_: Opener())
    result = export(client, frame)
    assert result['complete'] and result['cleanup'] == 'report_deleted'
    assert result['file']['file_type'] == 'xlsx' and result['file']['format'] == 'binary'
    assert result['file']['filename'].endswith('.xlsx') and result['file']['rows'] == 2
    assert result['file']['columns'] == ['日期', '商品一级分类', '商品销量']
    assert 'encoding' not in result['file']
    assert (Path(frame['cache_directory']) / result['file']['path']).read_bytes() == content
    assert 'file.file_type' in result['read_hint']


def test_xlsx_does_not_trust_wrong_declared_sheet_dimensions():
    original = io.BytesIO(workbook_bytes()); changed = io.BytesIO()
    with zipfile.ZipFile(original) as src, zipfile.ZipFile(changed, 'w', zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            raw = src.read(info.filename)
            if info.filename == 'xl/worksheets/sheet1.xml':
                raw = raw.replace(b'<dimension ref="A1:C3"/>', b'<dimension ref="A1:A1"/>')
            dst.writestr(info.filename, raw)
    checked = validate_file(io.BytesIO(changed.getvalue()))
    assert checked['file_type'] == 'xlsx' and checked['rows'] == 2


def test_unrecognized_zip_and_oversized_workbook_are_rejected(monkeypatch):
    unrelated = io.BytesIO()
    with zipfile.ZipFile(unrelated, 'w') as archive: archive.writestr('random.txt', 'not a report')
    for raw in [unrelated.getvalue(), b'PKmalformed']:
        with pytest.raises(ToolError): validate_file(io.BytesIO(raw))
    monkeypatch.setattr('galaxy_cli.youzan_custom_report.jobs.QUOTA', 1)
    with pytest.raises(ToolError): validate_file(io.BytesIO(workbook_bytes()))


def report_archive(members=None):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, content in (members or [('任务文件夹/part-0.xlsx', workbook_bytes()),
                                         ('任务文件夹/part-1.xlsx', workbook_bytes()), ('任务文件夹/', b'')]):
            archive.writestr(name, content)
    return out.getvalue()


def test_official_zip_with_multiple_xlsx_parts_is_fully_validated_and_downloaded(frame, monkeypatch):
    content = report_archive(); client = FlowClient()
    client.url = 'https://file-pr.yzcdn.cn/upload_files/yz-private-file/large.zip?signature=fixture'
    class Opener:
        def open(self, request, **kwargs):
            assert not any(k.lower() in ('cookie', 'csrf-token', 'authorization') for k in request.headers)
            response = io.BytesIO(content)
            response.headers = {'Content-Type': 'application/zip', 'Content-Length': str(len(content))}
            return response
    monkeypatch.setattr('urllib.request.build_opener', lambda *_: Opener())
    result = export(client, frame)
    assert result['complete'] and result['cleanup'] == 'report_deleted'
    f = result['file']
    assert f['file_type'] == 'zip' and f['format'] == 'binary' and f['filename'].endswith('.zip')
    assert f['rows'] == 4 and len(f['parts']) == 2
    assert all(p['file_type'] == 'xlsx' and p['rows'] == 2 for p in f['parts'])
    assert (Path(frame['cache_directory']) / f['path']).read_bytes() == content
    assert '所有分卷都要处理' in result['read_hint']


def test_zip_with_multiple_csv_parts_preserves_encoding_and_all_rows():
    result = validate_file(io.BytesIO(report_archive([('part-0.csv', CSV), ('part-1.csv', CSV)])))
    assert result['file_type'] == 'zip' and result['rows'] == 4
    assert all(p['encoding'] == 'utf-8-sig' for p in result['parts'])


@pytest.mark.parametrize('names', [('../part.xlsx',), ('/part.xlsx',), ('dir\\part.xlsx',),
    ('a.xlsx', 'a.xlsx'), ('other.zip',), ('dir/',)])
def test_zip_unsafe_duplicate_nested_and_empty_archives_fail_closed(names):
    content = report_archive([(name, workbook_bytes()) for name in names])
    with pytest.raises(ToolError): validate_file(io.BytesIO(content))


def test_zip_mismatched_part_headers_are_not_treated_as_complete():
    content = report_archive([('part-0.csv', CSV), ('part-1.csv', b'other,columns\na,b\n')])
    with pytest.raises(ToolError, match='列结构不一致'): validate_file(io.BytesIO(content))
