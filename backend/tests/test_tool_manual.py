import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from jsonschema import Draft202012Validator
from galaxy_cli.registry import load_registry
from galaxy_cli.manual import detail
from xingxu.auth import AuthFailure
from xingxu.tools import GalaxyDispatcher, feishu_permissions
from xingxu.tool_context import ExecutionContext
from xingxu.tool_manual import ToolManual


def actor(*permissions):
    return {'id': 'u', 'workspace_id': 'w', 'username': 'employee',
            'permissions': ['tools:galaxy_cli', 'galaxy:help', *permissions]}


def test_index_is_short_and_every_manual_uses_actual_contract_without_business_calls():
    registry = load_registry()
    rows = registry.invoke('help', {})['data']
    assert len(json.dumps(rows, ensure_ascii=False)) < 15000
    assert all(len(row['description']) <= 160 for row in rows)
    for row in rows:
        tool = registry.get(row['tool'])
        page = detail(registry, tool.name)
        assert page['input_schema'] == tool.input_schema
        assert page['output_schema'] == tool.result_schema  # no invented version wrapper
        assert tool.description in page['markdown']
        for heading in ['输入参数与默认值', '返回结构', '结果与完成条件', '调用示例', '失败时如何处理']:
            assert '## ' + heading in page['markdown']
        result = registry.invoke('help', {'tool': tool.name})
        assert result['data'][0]['description'] == page['markdown']
        Draft202012Validator(registry.get('help').result_schema).validate(result)


def test_manual_hides_ungranted_tools_and_filters_feishu_actions():
    manual = ToolManual()
    user = actor('youzan:order:read', 'feishu:read')
    names = {r['tool'] for r in manual.rows(user)}
    assert 'youzan.order-export' in names and 'erp.employee-password' not in names
    with pytest.raises(AuthFailure) as error:
        manual.get(user, 'erp.employee-password')
    assert error.value.status == 404
    for action in manual.get(user, 'feishu.docs')['actions']:
        assert feishu_permissions('feishu.docs', ['feishu', 'docs', '--input', json.dumps(
            {'action': action['action']})]).issubset(user['permissions'])
        assert action['risk'] == 'read'
    with pytest.raises(AuthFailure):
        manual.catalog({'permissions': []})
    user['permissions'].remove('youzan:order:read')
    assert 'youzan.order-export' not in {r['tool'] for r in manual.rows(user)}


def test_customer_count_manual_has_short_flow_and_no_probe_instruction():
    page = ToolManual().get(actor('youzan:customer:read'), 'youzan.customer-segment')
    for text in ['内部会校验条件，无需另调 validate', '成功', '估算值小或为0也不是失败',
                 '只是某个可选字段未适配', '不自行试7/30/90/365天', '不创建分群、不导出']:
        assert text in page['markdown']


def test_gateway_manual_retains_skill_readonly_filter(tmp_path):
    user = actor('users:password:update', 'excel:process')
    dispatcher = GalaxyDispatcher(tmp_path, authorize=lambda _: {'user': user})
    class Policy:
        active = True
        def check(self, *args):
            assert args[0] == 'help'
    context = ExecutionContext('u', 'w', tuple(user['permissions']), 'chat', 'session', skill_policy=Policy())
    dispatcher._run = AsyncMock(return_value={'data': [
        {'tool': 'erp.employee-password', 'category': 'erp', 'description': 'private write'},
        {'tool': 'excel.transform', 'category': 'excel', 'description': 'local files'}]})
    event = asyncio.run(dispatcher.execute(context, {'id': 'm', 'type': 'function', 'function': {
        'name': 'galaxy_cli', 'arguments': json.dumps({'args': ['help']})}}))
    assert event['status'] == 'success'
    assert [r['tool'] for r in event['result']['data']] == ['excel.transform']
