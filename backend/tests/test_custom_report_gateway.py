import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from xingxu.tools import GalaxyDispatcher, command_allowed, help_arguments, help_visible
from xingxu.tool_context import DispatchDenied, ExecutionContext
from xingxu.tool_cache import cacheable
from xingxu.tool_manual import ToolManual
from xingxu.youzan.tool_runtime import readonly_youzan, tool_failed
from xingxu.skill_policy import allowed, visible


def canonical(body):
    return help_arguments(json.dumps({'args': ['youzan', 'custom-report', '--input', json.dumps(body)]}))


def test_alias_permissions_manual_and_skill_readonly_policy():
    args = canonical({'action': 'catalog'})
    dotted = help_arguments(json.dumps({'args': ['youzan.custom-report', '--input', '{"action":"catalog"}']}))
    assert args == dotted
    assert readonly_youzan(args) and allowed('youzan.custom-report', args) and visible('youzan.custom-report')
    assert not cacheable('youzan.custom-report', args)
    assert command_allowed('youzan.custom-report', args, ['youzan:report:read'])
    assert not command_allowed('youzan.custom-report', args, ['youzan:order:read'])
    assert help_visible('youzan.custom-report', ['youzan:report:read'])
    user = {'permissions': ['tools:galaxy_cli', 'galaxy:help', 'youzan:report:read']}
    assert 'available_filters' in ToolManual().get(user, 'youzan.custom-report')['markdown']
    with pytest.raises(DispatchDenied): canonical({'action': 'export'})


def test_invalid_conditions_are_tool_failures_but_preview_is_not_a_full_dataset():
    args = canonical({'action': 'catalog'})
    assert tool_failed('youzan.custom-report', args, {'code': 0, 'data': {'valid': False, 'status': 'invalid_conditions'}})
    assert tool_failed('youzan.custom-report', args, {'error': {'code': 'credential_expired'}})
    assert not tool_failed('youzan.custom-report', args, {'code': 0, 'data': {
        'status': 'previewed', 'valid': True, 'complete': False, 'coverage': 'preview_only'}})


def test_gateway_checks_current_actor_permissions_before_any_channel_request(tmp_path):
    user = {'id': 'u', 'workspace_id': 'w', 'permissions': ['tools:galaxy_cli', 'galaxy:help', 'youzan:order:read']}
    resolver = AsyncMock()
    dispatcher = GalaxyDispatcher(tmp_path, authorize=lambda _: {'user': user})
    dispatcher.shop_resolver = resolver
    dispatcher._run = AsyncMock()
    context = ExecutionContext('u', 'w', tuple(user['permissions']), 'chat', 'session')
    result = asyncio.run(dispatcher.execute(context, {'id': 'custom-report-call', 'type': 'function',
        'function': {'name': 'galaxy_cli', 'arguments': json.dumps({
            'args': ['youzan', 'custom-report', '--input', '{"action":"catalog"}']})}}))
    assert result['status'] != 'success'
    assert result['result']['error']['code'] == 'permission_denied'
    resolver.assert_not_called()
    dispatcher._run.assert_not_called()


def test_gateway_passes_current_actor_session_and_returns_live_filters_inline(tmp_path):
    user = {'id': 'u', 'workspace_id': 'w', 'permissions': ['tools:galaxy_cli', 'galaxy:help', 'youzan:report:read']}
    credentials = {'sid': 'fixture-employee-session', 'csrf': 'fixture-employee-csrf', 'kdt_id': '111'}
    dispatcher = GalaxyDispatcher(tmp_path, authorize=lambda _: {'user': user},
                                  category_provider=lambda current: credentials if current['id'] == 'u' else None)
    dispatcher._run = AsyncMock(return_value={'code': 0, 'data': {
        'status': 'prepared', 'valid': True, 'available_filters': [{'dimension_id': 426}]}})
    context = ExecutionContext('u', 'w', tuple(user['permissions']), 'chat', 'session')
    body = {'action': 'prepare', 'start_date': '2026-11-22', 'end_date': '2026-11-28',
            'dimension_ids': [426, 572], 'metric_ids': [1439]}
    result = asyncio.run(dispatcher.execute(context, {'id': 'custom-report-allowed', 'type': 'function',
        'function': {'name': 'galaxy_cli', 'arguments': json.dumps({
            'args': ['youzan', 'custom-report', '--input', json.dumps(body)]})}}))
    assert result['status'] == 'success'
    assert result['result']['data']['available_filters'] == [{'dimension_id': 426}]
    assert dispatcher._run.await_args.kwargs['credentials'] is credentials
    assert dispatcher._run.await_args.args[1] is user


def test_export_resume_cleanup_are_single_shop_mutations_and_blocked_in_readonly_skills():
    selection = {'start_date': '2026-11-22', 'end_date': '2026-11-28',
                 'dimension_ids': [426, 572], 'metric_ids': [1439], 'filters': []}
    bodies = [dict(action='export', request_id='a' * 32, **selection),
              {'action': 'resume', 'job_id': 'a' * 32}, {'action': 'cleanup', 'job_id': 'a' * 32}]
    for body in bodies:
        args = canonical(body)
        assert not readonly_youzan(args)
        assert not allowed('youzan.custom-report', args)
        assert command_allowed('youzan.custom-report', args, ['youzan:report:read'])
    assert visible('youzan.custom-report')


def test_new_job_failures_are_not_marked_as_success():
    args = canonical({'action': 'resume', 'job_id': 'a' * 32})
    for data in [{'status': 'failed'}, {'status': 'submission_unconfirmed'},
                 {'status': 'exporting', 'error': {'code': 'report_download_failed'}},
                 {'status': 'downloaded', 'complete': True, 'cleanup_error': {'code': 'cleanup_unconfirmed'}}]:
        assert tool_failed('youzan.custom-report', args, {'code': 0, 'data': data})
    assert not tool_failed('youzan.custom-report', args, {'code': 0, 'data': {'status': 'exporting', 'complete': False}})


def test_export_cannot_use_all_shop_scope_before_contacting_platform(tmp_path):
    user = {'id': 'u', 'workspace_id': 'w', 'permissions': ['tools:galaxy_cli', 'youzan:report:read']}
    dispatcher = GalaxyDispatcher(tmp_path, authorize=lambda _: {'user': user})
    dispatcher._run = AsyncMock()
    context = ExecutionContext('u', 'w', tuple(user['permissions']), 'chat', 'session')
    body = {'action': 'export', 'start_date': '2026-11-22', 'end_date': '2026-11-28',
            'dimension_ids': [426, 572], 'metric_ids': [1439], 'filters': [], 'request_id': 'a' * 32}
    result = asyncio.run(dispatcher.execute(context, {'id': 'scope-test', 'type': 'function', 'function': {
        'name': 'galaxy_cli', 'arguments': json.dumps({'args': ['youzan', 'custom-report', '--input', json.dumps(body)], 'shops': 'all'})}}))
    assert result['result']['error']['code'] == 'shop_scope_denied'
    dispatcher._run.assert_not_called()


def test_subprocess_receives_owner_cache_context_for_resume(tmp_path):
    executable = tmp_path / 'fixture-cli'
    executable.write_text('#!/usr/bin/python3\nimport json,sys\nf=json.load(sys.stdin)\nprint(json.dumps({"code":0,"data":{"identity":f["cache_identity"],"shop":f["categories"]["youzan"]["kdt_id"],"cache":f["cache_directory"]}}))\n')
    executable.chmod(0o700)
    dispatcher = GalaxyDispatcher(tmp_path)
    dispatcher.executable = executable
    user = {'id': 'employee-a', 'workspace_id': 'company-a', 'permissions': ['youzan:report:read']}
    creds = {'sid': 'fixture-private-sid', 'csrf': 'fixture-private-csrf', 'kdt_id': '111'}
    args = canonical({'action': 'resume', 'job_id': 'a' * 32})
    result = asyncio.run(dispatcher._run(args, user, credentials=creds))
    assert result['data']['identity'] == {'user_id': 'employee-a', 'workspace_id': 'company-a'}
    assert result['data']['shop'] == '111'
    assert str(tmp_path) in result['data']['cache']
