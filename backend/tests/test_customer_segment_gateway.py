import asyncio
import json

import pytest

from xingxu.tools import GalaxyDispatcher, command_allowed, help_arguments, help_visible
from xingxu.tool_cache import cacheable
from xingxu.tool_context import DispatchDenied
from xingxu.youzan.tool_runtime import readonly_youzan, tool_failed, redact_category


def test_permission_and_full_bundle_is_inline():
    for args in [['youzan', 'customer-segment', '--input', '{"action":"prepare"}'],
                 ['youzan.customer-segment', '--input', '{"action":"prepare"}']]:
        canonical = help_arguments(json.dumps({'args': args}))
        assert canonical[:2] == ['youzan', 'customer-segment'] and readonly_youzan(canonical)
        assert help_visible('youzan.customer-segment', ['youzan:customer:read'])
        assert command_allowed('youzan.customer-segment', canonical, ['youzan:customer:read'])
        assert not command_allowed('youzan.customer-segment', canonical, ['youzan:report:read'])
        assert not cacheable('youzan.customer-segment', canonical)
    with pytest.raises(DispatchDenied):
        help_arguments(json.dumps({'args': ['youzan', 'customer-segment', '--input', '{"action":"create"}']}))


def test_large_complete_bundle_and_redaction(tmp_path):
    executable = tmp_path / 'metadata-cli'
    executable.write_text('#!/usr/bin/python3\nimport json,sys\nc=json.load(sys.stdin)["categories"]["youzan"]\nprint(json.dumps({"code":0,"data":{"full_definition":"x"*350000,"reflected":c["sid"]}}))\n')
    executable.chmod(0o700)
    dispatcher = GalaxyDispatcher(tmp_path)
    dispatcher.executable = executable
    user = {'id': 'fixture-user', 'workspace_id': 'fixture-company', 'permissions': ['youzan:customer:read']}
    credentials = {'sid': 'fixture-secret-sid-123456', 'csrf': 'fixture-secret-csrf-123456', 'kdt_id': '123456'}
    result = asyncio.run(dispatcher._run(['youzan', 'customer-segment', '--input', '{"action":"prepare"}'], user, credentials=credentials))
    assert len(result['data']['full_definition']) == 350000
    assert result['data']['reflected'] == '[已隐藏凭证]'


def test_count_is_read_only_but_export_and_cleanup_require_single_shop():
    for action in ('estimate', 'export', 'resume', 'cleanup'):
        body = {'action': action}
        if action in ('estimate', 'export'):
            body['criteria'] = {'feature_key': 'gender', 'fields': []}
        if action == 'export': body['export_columns'] = []
        if action in ('resume', 'cleanup'): body['job_id'] = 'a' * 32
        canonical = help_arguments(json.dumps({'args': ['youzan', 'customer-segment', '--input', json.dumps(body)]}))
        assert readonly_youzan(canonical) is (action == 'estimate')
    args = ['youzan', 'customer-segment', '--input', '{"action":"resume","job_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}']
    for data in ({'status': 'exporting'}, {'status': 'downloaded', 'complete': True}):
        assert not tool_failed('youzan.customer-segment', args, {'code': 0, 'data': data})
    for data in ({'status': 'create_unconfirmed'}, {'status': 'invalid_conditions'},
                 {'valid': False, 'execution_supported': False, 'execution_error': {'code': 'condition_adapter_required'}},
                 {'status': 'exporting', 'error': {'code': 'verification_required'}}):
        assert tool_failed('youzan.customer-segment', args, {'code': 0, 'data': data})


def test_extra_page_context_is_redacted_even_when_reflected_by_upstream():
    credentials = {'sid': 'fixture-sid', 'csrf': 'fixture-csrf', 'customer_export': {
        'csrf': 'fixture-page-token', 'cookies': [{'value': 'fixture-page-cookie'}]}}
    assert redact_category({'value': 'fixture-page-token fixture-page-cookie'}, credentials) == {
        'value': '[已隐藏凭证] [已隐藏凭证]'}
