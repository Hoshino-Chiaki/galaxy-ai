from test_ai import PROVIDER, setup
from xingxu.store import JsonRepository


def test_category_editor_removed_and_legacy_overrides_never_reach_model(setup):
    app, client, admin, employee, requests = setup
    old = JsonRepository(app.state.ai.dispatcher.directory, 'tool-prompts', ('workspaces',))
    with old.transaction() as state:
        state['workspaces']['legacy'] = {'youzan': 'legacy-prompt-must-never-appear'}
    path = '/api/v1/admin/ai/tool-prompts'
    assert client.get(path, headers=admin).json()['categories'] == []
    assert client.get(path, headers=admin).json()['mode'] == 'manual'
    assert client.get(path, headers=employee).status_code == 403
    assert client.put(path + '/youzan', headers=admin, json={'prompt': 'new override'}).status_code == 410
    assert client.put(path + '/youzan', headers=employee, json={'prompt': 'new override'}).status_code == 403
    client.post('/api/v1/admin/ai/providers', headers=admin, json=PROVIDER)
    client.put('/api/v1/admin/ai/prompt', headers=admin, json={'prompt': '通用身份规则'})
    assert client.post('/api/v1/chat/send', headers=employee, json={'message': '测试'}).status_code == 200
    content = str(requests[-1][2]['messages'])
    assert 'legacy-prompt-must-never-appear' not in content and '【工具分类：' not in content
    assert '【Galaxy CLI 说明书】' in content and '通用身份规则' in content


def test_manual_api_is_authenticated_current_account_only_and_matches_cli(setup):
    app, client, admin, employee, _ = setup
    path = '/api/v1/galaxy-cli'
    assert client.get(path + '/manual').status_code == 401
    result = client.get(path + '/manual', headers=employee)
    assert result.status_code == 200 and result.headers['cache-control'] == 'no-store'
    catalog = result.json()
    assert catalog['editable'] is False and catalog['mode'] == 'manual'
    names = {t['tool'] for t in catalog['tools']}
    assert 'youzan.order-export' in names and 'erp.employee-password' not in names
    assert client.get(path + '/manual/erp.employee-password', headers=employee).status_code == 404
    detail = client.get(path + '/manual/youzan.customer-segment', headers=employee)
    assert detail.status_code == 200
    page = detail.json()
    from galaxy_cli.registry import load_registry
    assert page['input_schema'] == load_registry().get('youzan.customer-segment').input_schema
    assert client.get(path + '/manual/youzan.customer-segment.md', headers=employee).text == page['markdown']
    assert client.get(path + '/llms.txt', headers=employee).text == catalog['llms_txt']
    assert 'erp.employee-password' not in catalog['llms_txt']
    assert client.get(path + '/manual/not.real', headers=admin).status_code == 404
