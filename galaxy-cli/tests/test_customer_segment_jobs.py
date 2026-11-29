import copy
import io
import json
import time
import zipfile
from pathlib import Path

import pytest

from galaxy_cli.registry import ToolError
from galaxy_cli.tools.youzan.customer_segment import run, DESCRIPTION
from galaxy_cli.youzan_segment.catalog import Catalog
from galaxy_cli.youzan_segment.compiler import request_for
from galaxy_cli.youzan_segment.conditions import validate
from galaxy_cli.youzan_segment.jobs import Jobs, validate_archive
from test_customer_segment import Client, CREDS, FIXTURE, leaf, field


CRITERIA = leaf('gender', field('gender', ['1']))


def csv_zip(rows=2, name='客户数据.csv'):
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, ('\ufeff客户姓名,客户昵称,客户手机号\n' + '测试,昵称,\n' * rows).encode())
    return output.getvalue()


class FlowClient(Client):
    def __init__(self):
        super().__init__()
        self.credentials = copy.deepcopy(CREDS)
        self.api_calls = []
        self.count = 2
        self.ready = True
        self.export_ready = True
        self.error_on = None
        self.deleted = False
        self.name = None
        self.mismatch = False
        self.url = 'https://file-pr.yzcdn.cn/upload_files/yz-private-file/test.zip?signature=fixture-private-signature'

    def api(self, action, *, body=None, params=None):
        self.api_calls.append((action, copy.deepcopy(body or params)))
        if self.error_on == action:
            raise ToolError('submit_unconfirmed' if action in ('create', 'export') else 'fixture_error', 'fixture failure')
        if action == 'estimate': return self.count
        if action == 'create':
            assert 1 <= len(body['crowdName']) <= 30, 'Platform crowd-name limit'
            self.name = body['crowdName']; return 555
        if action == 'crowd':
            return {'crowdId': 555, 'kdtId': int(self.credentials['kdt_id']),
                    'crowdName': 'existing-business-crowd' if self.mismatch else self.name, 'hasDeleted': self.deleted}
        if action == 'info':
            return {'crowdId': 555, 'customerNum': self.count, 'createdAt': 1000, 'refreshTime': 2000 if self.ready else 0}
        if action == 'check_export': return True
        if action == 'protocol': return '<p>平台客户数据导出须知</p>'
        if action == 'export': return {'exportRecordId': 777, 'totalCustomerNum': self.count}
        if action == 'record':
            return {'exportRecordId': 777, 'status': '1' if self.export_ready else '0', 'baseQueryRequest': {'crowdId': 555}}
        if action == 'download_url': return self.url
        if action == 'remove': self.deleted = True; return True
        raise AssertionError(action)


@pytest.fixture
def frame(tmp_path):
    for name in ('cache', 'workspace', 'locks'): (tmp_path / name).mkdir()
    return {'cache_directory': str(tmp_path / 'cache'), 'workspace_directory': str(tmp_path / 'workspace'),
            'catalog_lock_directory': str(tmp_path / 'locks'),
            'cache_identity': {'user_id': 'employee-a', 'workspace_id': 'company-a'}}


@pytest.fixture
def cdn(monkeypatch):
    requests = []
    class Opener:
        def open(self, request, **_):
            requests.append(request)
            assert 'Cookie' not in request.headers and 'Csrf-token' not in request.headers
            response = io.BytesIO(csv_zip())
            response.headers = {'Content-Type': 'application/zip'}
            return response
    monkeypatch.setattr('urllib.request.build_opener', lambda *_: Opener())
    return requests


def export(client, frame):
    return run(client, {'action': 'export', 'criteria': CRITERIA, 'export_columns': [], 'wait_seconds': 0}, frame)['data']


def test_estimate_stops_before_saving_crowd_or_reading_export_fields():
    client = FlowClient()
    client.export_fields = lambda: pytest.fail('Count-only request must not prepare export')
    result = run(client, {'action': 'estimate', 'criteria': CRITERIA})['data']
    assert result['estimated_count'] == 2 and result['estimate_only']
    assert not result['crowd_created'] and not result['export_submitted']
    assert [action for action, _ in client.api_calls] == ['estimate']


def test_zero_estimate_does_not_create_crowd_or_export(frame):
    client = FlowClient(); client.count = 0
    result = export(client, frame)
    assert result['status'] == 'empty' and result['complete']
    assert [action for action, _ in client.api_calls] == ['estimate']
    assert not list(Path(frame['cache_directory']).rglob('*.json'))


def test_official_export_download_verify_and_delete_only_owned_crowd(frame, cdn):
    client = FlowClient()
    result = export(client, frame)
    assert result['status'] == 'downloaded' and result['complete'] and result['cleanup'] == 'deleted'
    assert result['file']['file_type'] == 'zip' and result['file']['rows'] == 2
    assert result['export_columns'] == ['customerName', 'nickName', 'mobile']
    assert len(result['job_id']) == 32 and client.name == 'gai-' + result['job_id'][:24]
    assert len(client.name) == 28
    actions = [a for a, _ in client.api_calls]
    assert actions.count('estimate') == actions.count('create') == actions.count('export') == actions.count('remove') == 1
    assert actions.index('download_url') < actions.index('remove')
    assert cdn and 'fixture-private-signature' not in json.dumps(result)
    stored = Path(frame['cache_directory']) / result['file']['path']
    assert stored.read_bytes() == csv_zip()
    again = run(client, {'action': 'resume', 'job_id': result['job_id'], 'wait_seconds': 0}, frame)['data']
    assert again['complete'] and len(cdn) == 1
    assert [a for a, _ in client.api_calls].count('export') == 1


def test_pending_crowd_resume_reuses_created_group(frame, cdn):
    client = FlowClient(); client.ready = False
    result = export(client, frame)
    assert result['status'] == 'segmenting' and not result['complete']
    assert not any(a == 'export' for a, _ in client.api_calls)
    client.ready = True
    result = run(client, {'action': 'resume', 'job_id': result['job_id'], 'wait_seconds': 0}, frame)['data']
    assert result['complete'] and result['cleanup'] == 'deleted'
    assert [a for a, _ in client.api_calls].count('create') == 1


def test_pending_export_resume_does_not_recreate_or_delete_early(frame, cdn):
    client = FlowClient(); client.export_ready = False
    result = export(client, frame)
    assert result['status'] == 'exporting' and not client.deleted
    client.export_ready = True
    result = run(client, {'action': 'resume', 'job_id': result['job_id'], 'wait_seconds': 0}, frame)['data']
    assert result['complete'] and result['cleanup'] == 'deleted'
    assert [a for a, _ in client.api_calls].count('export') == 1


@pytest.mark.parametrize('operation,status', [('create', 'create_unconfirmed'), ('export', 'export_unconfirmed')])
def test_uncertain_writes_return_job_id_and_never_retry_automatically(frame, operation, status):
    client = FlowClient(); client.error_on = operation
    result = export(client, frame)
    assert result['status'] == status and not result['complete']
    client.error_on = None
    again = run(client, {'action': 'resume', 'job_id': result['job_id']}, frame)['data']
    assert again['status'] == status
    assert [a for a, _ in client.api_calls].count(operation) == 1
    cleaned = run(client, {'action': 'cleanup', 'job_id': result['job_id']}, frame)['data']
    if operation == 'create':
        assert cleaned['cleanup_error']['code'] == 'cleanup_unconfirmed' and not client.deleted
    else:
        assert cleaned['cleanup'] == 'deleted'


def test_cannot_resume_other_employee_or_other_shop_job(frame):
    client = FlowClient(); client.ready = False
    result = export(client, frame)
    other = {**frame, 'cache_identity': {'user_id': 'employee-b', 'workspace_id': 'company-a'}}
    with pytest.raises(ToolError, match='不属于'):
        run(client, {'action': 'resume', 'job_id': result['job_id']}, other)
    client.credentials['kdt_id'] = '222'
    with pytest.raises(ToolError, match='不属于'):
        run(client, {'action': 'cleanup', 'job_id': result['job_id']}, frame)


def test_crowd_identity_mismatch_must_never_delete_or_export(frame):
    client = FlowClient(); client.ready = False
    result = export(client, frame)
    client.mismatch = True
    result = run(client, {'action': 'cleanup', 'job_id': result['job_id']}, frame)['data']
    assert result['cleanup_error']['code'] == 'crowd_scope_mismatch'
    assert not any(a in ('remove', 'export') for a, _ in client.api_calls)


def test_cleanup_failure_keeps_file_and_can_be_retried(frame, cdn):
    client = FlowClient(); client.error_on = 'remove'
    result = export(client, frame)
    assert result['complete'] and result['cleanup'] == 'pending' and result['error']
    client.error_on = None
    result = run(client, {'action': 'resume', 'job_id': result['job_id']}, frame)['data']
    assert result['complete'] and result['cleanup'] == 'deleted' and 'error' not in result


def test_invalid_condition_and_wrong_column_fail_before_any_platform_write(frame):
    client = FlowClient()
    result = run(client, {'action': 'estimate', 'criteria': leaf('gender', field('gender', ['不存在']))})
    assert result['data']['status'] == 'invalid_conditions' and not client.api_calls
    with pytest.raises(ToolError):
        run(client, {'action': 'export', 'criteria': CRITERIA, 'export_columns': ['不存在']}, frame)
    assert not client.api_calls


@pytest.mark.parametrize('url', ['http://file-pr.yzcdn.cn/upload_files/yz-private-file/a.zip',
    'https://other.example/a.zip', 'https://file-pr.yzcdn.cn.evil.test/upload_files/yz-private-file/a.zip',
    'https://127.0.0.1/a.zip'])
def test_download_url_is_fixed_cdn_only(frame, cdn, url):
    client = FlowClient(); client.url = url
    result = export(client, frame)
    assert not result['complete'] and result['error']['code'] == 'invalid_customer_download' and not cdn


def test_zip_rejects_traversal_incorrect_count_and_non_zip():
    with pytest.raises(ToolError): validate_archive(io.BytesIO(csv_zip(name='../escape.csv')), 2)
    with pytest.raises(ToolError) as error: validate_archive(io.BytesIO(csv_zip()), 3)
    assert error.value.code == 'export_row_count_mismatch'
    with pytest.raises(ToolError): validate_archive(io.BytesIO(b'<html>login</html>'), 2)


def test_compiler_matches_observed_nested_payload_and_scales_amount_once():
    catalog = Catalog(Client()); bundle = catalog.prepare()
    criteria = {'op': 'and', 'conditions': [{'op': 'or', 'conditions': [CRITERIA,
        leaf('payTradeCount', field('time', {'start': '2026-11-25', 'end': '2026-11-30'}, 'time'),
             field('sales_channel_id', ['0', '1', '709', '715', '717', '719']),
             field('total_count', 3, 'measure'))]}]}
    validated = validate(catalog, criteria, bundle)
    assert validated['valid']  # Actual capture allowed this explicit future end date.
    compiled = request_for(catalog, validated['criteria'])
    assert compiled['editorMode'] == 'advance_version'
    root = compiled['condition']
    assert root['operator'] == 'AND' and root['children'][0]['operator'] == 'OR'
    children = root['children'][0]['children']
    assert json.loads(children[0]['featureRule']['conditions'][0]['categoryDataStr']) == {
        'attributeKey': 'gender', 'operator': 'CONTAIN', 'metricValueList': ['1']}
    fields = [json.loads(p['categoryDataStr']) for p in children[1]['featureRule']['conditions']]
    assert fields[0] == {'mode': 'static', 'start': {'dateValue': '2026-11-25'}, 'end': {'dateValue': '2026-11-30'}, 'timeKey': 'time'}
    assert fields[2] == {'measureDimension': 'total_count', 'operator': 'GREATER_THAN', 'measureValue': [3]}
    money = validate(catalog, leaf('storedBalance', field('storedBalance', 12.34)), bundle)
    compiled = request_for(catalog, money['criteria'])
    item = compiled['condition']['children'][0]['children'][0]
    assert json.loads(item['featureRule']['conditions'][0]['categoryDataStr'])['metricValueList'] == [1234]


def test_tool_help_lists_human_readable_field_codes_and_count_only_rule():
    assert '客户积分=points' in DESCRIPTION and '累计消费金额=allChannelTradeAmount' in DESCRIPTION
    assert '只问人数' in DESCRIPTION or '仅需人数' in DESCRIPTION
    assert '不创建分群、不导出' in DESCRIPTION and '不自动生成 Excel' in DESCRIPTION
