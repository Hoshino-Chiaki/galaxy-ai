import asyncio
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pytest

from test_skills import env, TEXT, package, chunks, upload
from test_ai import setup, PROVIDER
from xingxu.auth import AuthFailure
from xingxu.skill_policy import SkillPolicy
from xingxu.tool_context import DispatchDenied


def shared_upload(skills, user, data=TEXT, name='SKILL.md'):
    ticket = skills.reserve(user, name, len(data), scope='shared')
    return asyncio.run(skills.receive(user, ticket['id'], len(data), chunks(data), lambda: user))


def test_shared_visible_to_workspace_but_private_never_auto_published(env):
    skills, _, files, alice, bob = env
    private = upload(skills, alice)
    public = shared_upload(skills, alice, package(**{'assets/data.csv': b'barcode,qty\n0123,1'}), 'report.zip')
    listing = skills.list(bob)
    assert len(listing['shared_skills']) == 1 and listing['personal_skills'] == []
    assert listing['skills'][0]['id'] == public['id'] and listing['used_bytes'] == 0
    assert listing['skills'][0]['uploaded_by']['account'] == 'alice'
    assert listing['skills'][0]['can_manage'] is False
    assert skills.list(alice)['used_bytes'] == private['size'] + public['size']
    assert skills.list(alice, 'personal')['skills'][0]['id'] == private['id']
    assert skills.list(bob, 'personal')['skills'] == []
    assert skills.resource(bob, public['id'], 'assets/data.csv')[2].startswith(b'barcode')
    with pytest.raises(AuthFailure): skills.detail(bob, private['id'])
    outsider = {**bob, 'workspace_id': 'different-company'}
    assert skills.list(outsider)['skills'] == []
    for f in (lambda: skills.get(outsider, public['id']), lambda: skills.resource(outsider, public['id'])):
        with pytest.raises(AuthFailure): f()


def test_shared_management_owner_or_admin_and_no_admin_access_to_private(env):
    skills, _, _, alice, bob = env
    public = shared_upload(skills, alice); private = upload(skills, alice)
    admin = {**bob, 'role': 'admin'}
    assert skills.detail(alice, public['id'])['can_manage']
    assert skills.detail(admin, public['id'])['can_manage']
    for action in (lambda: skills.toggle(bob, public['id'], False), lambda: skills.delete(bob, public['id'])):
        with pytest.raises(AuthFailure) as error: action()
        assert error.value.status == 403
    assert skills.toggle(admin, public['id'], False)['enabled'] is False
    with pytest.raises(AuthFailure): skills.activate(bob, str(uuid.uuid4()), public['id'])
    skills.toggle(alice, public['id'], True)
    with pytest.raises(AuthFailure): skills.detail(admin, private['id'])
    with pytest.raises(AuthFailure): skills.delete(admin, private['id'])
    skills.delete(admin, public['id'])
    assert skills.list(bob)['shared_skills'] == []
    assert skills.list(alice)['used_bytes'] == private['size']


def test_shared_activation_uses_reader_snapshot_and_keeps_only_read_permissions(env):
    skills, _, files, alice, bob = env
    item = shared_upload(skills, alice, package(**{'assets/sample.txt': b'shared reference'}), 'rule.zip')
    cid = str(uuid.uuid4())
    result = skills.activate(bob, cid, item['id'], source='user')
    assert result['skill']['scope'] == 'shared' and not result['skill']['can_manage']
    assert result['skill']['activation_source'] == 'user'
    assert skills.active(alice, cid) == {}
    assert (skills.run_root(bob, cid) / item['id'] / 'assets/sample.txt').read_bytes() == b'shared reference'
    assert '"user_selected": ["' + item['id'] in skills.messages(bob, cid)[0]['content']
    with patch.object(skills, '_resource', side_effect=AssertionError('must reuse private snapshot')):
        assert skills.activate(bob, cid, item['id'])['instructions'] == result['instructions']
    with pytest.raises(DispatchDenied): SkillPolicy(skills, bob, cid).check('message.send', [])
    assert '同名技能按真实ID区分' in skills.messages(bob, cid)[0]['content']
    assert files.account_root(alice) != files.account_root(bob)


def test_legacy_scope_defaults_to_personal_and_dangling_shared_index_does_not_expose_private(env):
    skills, _, _, alice, bob = env
    item = upload(skills, alice)
    with skills.state(alice) as records: records[item['id']].pop('scope', None)
    assert skills.detail(alice, item['id'])['scope'] == 'personal'
    # Even an obsolete/corrupt public pointer cannot make a private item public.
    with skills.shared_index(alice) as index:
        index[item['id']] = {k: alice[k] for k in ('id', 'username', 'workspace_id')}
    assert skills.list(bob)['skills'] == []
    with pytest.raises(AuthFailure): skills.get(bob, item['id'])


def test_failed_shared_upload_is_not_registered_and_releases_quota(env):
    skills, _, _, alice, bob = env
    for data in (b'bad', b'---\nname: invalid\n---\nbody'):
        with pytest.raises(AuthFailure): shared_upload(skills, alice, data)
    assert skills.list(alice)['used_bytes'] == skills.list(alice)['reserved_bytes'] == 0
    assert skills.list(bob)['skills'] == []


def test_cross_activation_of_public_skills_does_not_hold_two_account_locks(env):
    skills, _, _, alice, bob = env
    a = shared_upload(skills, alice); b = shared_upload(skills, bob)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(skills.activate, alice, str(uuid.uuid4()), b['id'])
        second = pool.submit(skills.activate, bob, str(uuid.uuid4()), a['id'])
        assert first.result(5)['skill']['id'] == b['id']
        assert second.result(5)['skill']['id'] == a['id']


def test_same_name_public_and_personal_are_selected_by_id(env):
    skills, _, _, alice, bob = env
    public = shared_upload(skills, alice)
    private = upload(skills, bob, TEXT.replace(b'Follow actual current-week data.', b'PRIVATE WORKFLOW.'))
    assert len(skills.list(bob)['skills']) == 2
    cid = str(uuid.uuid4())
    result = skills.activate(bob, cid, private['id'], source='user')
    assert 'PRIVATE WORKFLOW' in result['instructions'] and result['skill']['scope'] == 'personal'
    assert public['id'] not in skills.active(bob, cid)


def test_http_shared_scope_validation_and_selected_skill_reaches_prompt(setup):
    app, client, admin, employee, requests = setup
    client.post('/api/v1/admin/ai/providers', headers=admin, json=PROVIDER)
    bad = client.post('/api/v1/skills/uploads', headers=admin,
        json={'filename': 'SKILL.md', 'size': len(TEXT), 'scope': 'company-other'})
    assert bad.status_code == 422
    forged = client.post('/api/v1/skills/uploads', headers=admin,
        json={'filename': 'SKILL.md', 'size': len(TEXT), 'scope': 'shared', 'uploaded_by': {'account': 'employee'}})
    assert forged.status_code == 422
    ticket = client.post('/api/v1/skills/uploads', headers=admin,
        json={'filename': 'SKILL.md', 'size': len(TEXT), 'scope': 'shared'}).json()
    done = client.put(f"/api/v1/skills/uploads/{ticket['id']}/content", content=TEXT,
        headers={**admin, 'Content-Type': 'application/octet-stream'})
    assert done.status_code == 200 and done.json()['scope'] == 'shared'
    listing = client.get('/api/v1/skills?scope=shared', headers=employee).json()
    assert listing['shared_skills'][0]['id'] == ticket['id'] and not listing['skills'][0]['can_manage']
    assert client.patch(f"/api/v1/skills/{ticket['id']}", headers=employee, json={'enabled': False}).status_code == 403
    response = client.post('/api/v1/chat/send', headers=employee,
        json={'message': '@Weekly incentive 请执行财务任务', 'skill_ids': [ticket['id']]})
    assert response.status_code == 200, response.text
    state = response.json()['conversation']
    assert state['skill_readonly'] and state['active_skills'][0]['scope'] == 'shared'
    assert state['active_skills'][0]['activation_source'] == 'user'
    system = '\n'.join(m['content'] for m in requests[-1][2]['messages'] if m['role'] == 'system')
    assert 'Follow actual current-week' in system and '"user_selected": ["' + ticket['id'] in system
    assert '【本轮用户通过@或技能选择器明确指定的Skill】' in system
    # A literal @name alone is not resolved to a potentially ambiguous ID.
    plain = client.post('/api/v1/chat/send', headers=employee, json={'message': '@Weekly incentive'}).json()
    assert plain['conversation']['active_skills'] == []
