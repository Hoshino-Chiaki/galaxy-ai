import asyncio
import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from test_ai import setup, PROVIDER, SECRET
from test_skills import TEXT, package
from xingxu.ai import ProviderInput
from xingxu.auth import AuthFailure
from xingxu.provider_presets import KIMI_ID, ensure_presets
from xingxu.skill_policy import SkillPolicy
from xingxu.tool_context import ExecutionContext
from xingxu.dsh_runtime import DshTurn


def test_authenticated_skill_api_upload_identity_and_owner_isolation(setup):
    app, client, admin, employee, _ = setup
    data = package(**{'assets/example.csv': b'a,b\n1,2'})
    ticket = client.post('/api/v1/skills/uploads', headers=admin,
                         json={'filename': 'financial.zip', 'size': len(data)})
    assert ticket.status_code == 200
    identifier = ticket.json()['id']
    uploaded = client.put(f'/api/v1/skills/uploads/{identifier}/content', content=data,
                          headers={**admin, 'Content-Type': 'application/octet-stream'})
    assert uploaded.status_code == 200, uploaded.text
    value = uploaded.json()
    assert value['uploaded_by']['account'] == 'admin' and value['readonly']
    assert client.get('/api/v1/skills', headers=employee).json()['skills'] == []
    assert client.get(f'/api/v1/skills/{identifier}', headers=employee).status_code == 404
    preview = client.get(f'/api/v1/skills/{identifier}', headers=admin)
    assert preview.json()['instructions'].startswith('---')
    resource = client.get(f'/api/v1/skills/{identifier}/files/assets/example.csv', headers=admin)
    assert resource.status_code == 200 and resource.content == b'a,b\n1,2'
    assert client.patch(f'/api/v1/skills/{identifier}', headers=admin, json={'enabled': 'false'}).status_code == 422
    assert client.patch(f'/api/v1/skills/{identifier}', headers=admin, json={'enabled': False}).json()['enabled'] is False
    assert client.delete(f'/api/v1/skills/{identifier}', headers=employee).status_code == 404
    assert client.delete(f'/api/v1/skills/{identifier}', headers=admin).status_code == 200
    assert client.get('/api/v1/skills').status_code == 401


def test_chat_explicit_skill_keeps_catalog_lazy_and_restores_active_instructions(setup):
    app, client, admin, _, requests = setup
    client.post('/api/v1/admin/ai/providers', headers=admin, json=PROVIDER)
    ticket = client.post('/api/v1/skills/uploads', headers=admin, json={'filename': 'SKILL.md', 'size': len(TEXT)}).json()
    assert client.put(f"/api/v1/skills/uploads/{ticket['id']}/content", content=TEXT,
                      headers={**admin, 'Content-Type': 'application/octet-stream'}).status_code == 200
    plain = client.post('/api/v1/chat/send', headers=admin, json={'message': 'hello'})
    assert plain.status_code == 200, plain.text
    system = '\n'.join(m['content'] for m in requests[-1][2]['messages'] if m['role'] == 'system')
    assert 'Weekly financial workflow' in system and 'Follow actual current-week' not in system
    selected = client.post('/api/v1/chat/send', headers=admin,
                           json={'message': '完成一下这个', 'skill_ids': [ticket['id']]})
    assert selected.status_code == 200, selected.text
    cid = selected.json()['conversation']['id']
    system = '\n'.join(m['content'] for m in requests[-1][2]['messages'] if m['role'] == 'system')
    assert 'Follow actual current-week' in system
    current = [m for m in requests[-1][2]['messages'] if m['role'] == 'user'][-1]['content']
    assert 'Weekly incentive' in current and ticket['id'] in current and '完成一下这个' in current
    assert selected.json()['conversation']['messages'][-2]['selected_skills'] == [
        {'id':ticket['id'],'name':'weekly-incentive','display_name':'Weekly incentive'}]
    assert 'model_content' not in selected.json()['conversation']['messages'][-2]
    assert client.post('/api/v1/chat/send', headers=admin, json={'message': 'continue', 'conversation_id': cid}).status_code == 200
    system = '\n'.join(m['content'] for m in requests[-1][2]['messages'] if m['role'] == 'system')
    assert 'Follow actual current-week' in system
    user_history = [m['content'] for m in requests[-1][2]['messages'] if m['role'] == 'user']
    assert any('Weekly incentive' in m and '完成一下这个' in m for m in user_history)
    assert user_history[-1] == 'continue'


def test_selected_skill_context_reaches_dsh_resumed_current_turn(setup):
    app, client, admin, _, _ = setup
    client.post('/api/v1/admin/ai/providers', headers=admin, json=PROVIDER)
    ticket=client.post('/api/v1/skills/uploads',headers=admin,json={'filename':'SKILL.md','size':len(TEXT)}).json()
    assert client.put(f"/api/v1/skills/uploads/{ticket['id']}/content",content=TEXT,
        headers={**admin,'Content-Type':'application/octet-stream'}).status_code==200
    captured=[]
    async def complete(provider,messages,**kwargs):
        captured.append((messages,kwargs.get('dsh_checkpoint')))
        kwargs['dsh_commit'].update(run_id='fixture-checkpoint')
        return '已按所选技能执行',{},'',[],[{'role':'assistant','content':'已按所选技能执行'}]
    app.state.ai.runtime_name='dsh'
    app.state.ai.complete=complete
    first=client.post('/api/v1/chat/send',headers=admin,json={'message':'你好'})
    assert first.status_code==200,first.text
    cid=first.json()['conversation']['id']
    chosen=client.post('/api/v1/chat/send',headers=admin,json={'message':'完成一下这个','conversation_id':cid,'skill_ids':[ticket['id']]})
    assert chosen.status_code==200,chosen.text
    messages,checkpoint=captured[-1]
    assert checkpoint['run_id']=='fixture-checkpoint'
    assert 'Weekly incentive' in messages[-1]['content'] and ticket['id'] in messages[-1]['content']
    assert 'Follow actual current-week' in '\n'.join(m['content'] for m in messages if m['role']=='system')


def test_kimi_draft_no_placeholder_key_no_default_switch_and_can_be_enabled(setup):
    app, client, admin, _, _ = setup
    first = client.get('/api/v1/admin/ai', headers=admin).json()
    kimi = next(p for p in first['providers'] if p['id'] == KIMI_ID)
    assert kimi['model'] == 'kimi-k3.1-pro' and kimi['base_url'] == 'https://api.moonshot.cn/v1'
    assert not kimi['has_api_key'] and not kimi['enabled'] and first['default_provider_id'] is None
    ensure_presets(app.state.ai.config)
    assert sum(p['id'] == KIMI_ID for p in app.state.ai.settings()['providers']) == 1
    real = client.post('/api/v1/admin/ai/providers', headers=admin, json=PROVIDER).json()
    body = {k: kimi[k] for k in ('name','base_url','model','max_tokens','enabled')}
    body['enabled'] = True
    assert client.put(f'/api/v1/admin/ai/providers/{KIMI_ID}', headers=admin, json=body).status_code == 422
    assert client.put(f'/api/v1/admin/ai/providers/{KIMI_ID}', headers=admin,
                      json={**body, 'api_key': SECRET}).json()['has_api_key']
    assert app.state.ai.settings()['default_provider_id'] == real['id']


def test_kimi_uses_reasoning_effort_without_thinking_and_preserves_tool_reasoning(setup):
    app, _, _, _, _ = setup
    requests = []
    def reply(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={'choices': [{'message': {'content': None, 'reasoning_content': 'Plan',
            'tool_calls': [{'id': 'k1', 'type': 'function', 'function': {'name': 'galaxy_cli', 'arguments': '{"args":["help"]}'}}]}}],
            'usage': {'prompt_tokens': 7, 'completion_tokens': 11, 'total_tokens': 18}})
    app.state.ai.transport = httpx.MockTransport(reply)
    saved = app.state.ai.save_provider(ProviderInput(**{**PROVIDER, 'model': 'kimi-k3.1-pro',
                                                       'base_url': 'https://api.moonshot.cn/v1'}))
    provider = app.state.ai.snapshot(saved['id'])[0]
    assistant, usage, reason = asyncio.run(app.state.ai._model_message(provider, [{'role': 'user', 'content': 'x'}],
        thinking=False, reasoning_effort='low'))
    assert 'thinking' not in requests[0] and requests[0]['reasoning_effort'] == 'low'
    assert assistant['reasoning_content'] == 'Plan' and assistant['tool_calls'][0]['id'] == 'k1'


def test_skill_dsh_blocks_direct_http_and_connect_without_network(setup):
    app, _, _, _, _ = setup
    user = {'id': str(uuid.uuid4()), 'username': 'tester', 'workspace_id': 'default', 'permissions': ['ai:chat']}
    cid = str(uuid.uuid4())
    policy = SkillPolicy(app.state.ai.skills, user, cid); policy.active = True
    obj = object.__new__(DshTurn)
    obj.context = ExecutionContext(user['id'], user['workspace_id'], (), cid, 'token', skill_policy=policy)
    async def run():
        with pytest.raises(AuthFailure) as error: await obj.tunnel('example.com:443', None, None)
        assert error.value.code == 'skill_network_denied'
        with pytest.raises(AuthFailure): await obj.public_http('POST', 'http://example.com', {}, b'bad', None)
    asyncio.run(run())


def test_dsh_skill_mount_is_only_current_account_and_conversation(setup, monkeypatch):
    import importlib.util
    from pathlib import Path
    app, _, _, _, _ = setup
    user = {'id': str(uuid.uuid4()), 'username': 'tester', 'workspace_id': 'default', 'permissions': ['ai:chat']}
    cid = str(uuid.uuid4())
    root = app.state.ai.skills.run_root(user, cid)
    spec = importlib.util.spec_from_file_location('skill_worker', Path(__file__).resolve().parents[2] / 'dsh-runtime/worker.py')
    worker = importlib.util.module_from_spec(spec); spec.loader.exec_module(worker)
    source = app.state.ai.dispatcher.files.account_root(user) / 'tasks/dsh'
    source.mkdir(parents=True)
    monkeypatch.setattr(worker, 'scope_root', lambda owner: source)
    assert worker.account_skills('a' * 64, cid) == root
    args = worker.jail_arguments(Path('/stage'), Path('/broker'), 'token', skills=root)
    index = args.index('/account-skills')
    assert args[index-2:index+1] == ['--ro-bind', str(root), '/account-skills']
    with pytest.raises(FileNotFoundError): worker.account_skills('a' * 64, str(uuid.uuid4()))


def test_dsh_reinjects_activated_skill_after_compaction(setup):
    app, _, _, _, _ = setup
    from test_skills import upload
    user = {'id': str(uuid.uuid4()), 'username': 'tester', 'workspace_id': 'default', 'permissions': ['ai:chat']}
    cid = str(uuid.uuid4()); item = upload(app.state.ai.skills, user)
    policy = SkillPolicy(app.state.ai.skills, user, cid)
    obj = object.__new__(DshTurn); obj.ai = app.state.ai
    obj.context = ExecutionContext(user['id'], user['workspace_id'], (), cid, 'token', skill_policy=policy)
    obj.principal = lambda: user; obj.system_prompt = 'current policy'
    before = obj.with_system_policy({'system': 'compacted history'})
    assert 'Follow actual current-week' not in before['system']
    app.state.ai.skills.activate(user, cid, item['id'])
    after = obj.with_system_policy({'system': 'compacted history'})
    assert 'Follow actual current-week' in after['system'] and 'current policy' in after['system']
