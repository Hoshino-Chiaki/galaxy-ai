import asyncio
import io
import json
import stat
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from xingxu.auth import AuthFailure
from xingxu.file_storage import MIB
from xingxu.files import FileService
from xingxu.personal_prompt import PersonalPrompt, PERMISSION
from xingxu.skills import Skills, unpack
from xingxu.skill_policy import SkillPolicy, allowed
from xingxu.store import JsonRepository
from xingxu.tool_context import ExecutionContext, DispatchDenied
from xingxu.tools import GalaxyDispatcher, help_arguments

TEXT = b'---\nname: weekly-incentive\ndescription: Weekly financial workflow\nmetadata:\n  display_name: Weekly incentive\n---\nFollow actual current-week data. Do not write business systems.\n'


def package(**extra):
    target = io.BytesIO()
    with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('weekly-incentive/SKILL.md', TEXT)
        for name, data in extra.items(): archive.writestr('weekly-incentive/' + name, data)
    return target.getvalue()


async def chunks(data): yield data


def upload(skills, user, data=TEXT, name='SKILL.md', reauthorize=None):
    ticket = skills.reserve(user, name, len(data))
    return asyncio.run(skills.receive(user, ticket['id'], len(data), chunks(data), reauthorize or (lambda: user)))


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv('GALAXY_ACCOUNT_STORAGE', 'files-v1')
    monkeypatch.delenv('GALAXY_DATABASE_CONFIG', raising=False)
    files = FileService(tmp_path)
    config = JsonRepository(tmp_path, 'ai', ('providers', 'settings'))
    prompts = PersonalPrompt(files, config)
    skills = Skills(files, config, prompts)
    user = {'id': str(uuid.uuid4()), 'workspace_id': 'default', 'username': 'alice',
            'display_name': 'Alice', 'permissions': ['ai:chat', PERMISSION, 'tools:galaxy_cli', 'galaxy:help', 'message:create']}
    other = {**user, 'id': str(uuid.uuid4()), 'username': 'bob'}
    return skills, prompts, files, user, other


def test_upload_owner_identity_preview_resources_and_no_cross_account_access(env):
    skills, prompts, files, user, other = env
    item = upload(skills, user, package(**{'assets/departments.csv': b'name,department\na,b'}), 'skill.zip')
    assert item['readonly'] and item['uploaded_by'] == {'user_id': user['id'], 'account': 'alice', 'name': 'Alice'}
    assert item['display_name'] == 'Weekly incentive' and item['enabled']
    assert len(item['files']) == 2 and skills.detail(user, item['id'])['instructions'].endswith('systems.\n')
    assert prompts.snapshot(user)['files'] == []
    assert skills.list(other)['skills'] == []
    for action in (lambda: skills.get(other, item['id']), lambda: skills.resource(other, item['id']),
                   lambda: skills.toggle(other, item['id'], False), lambda: skills.delete(other, item['id'])):
        with pytest.raises(AuthFailure): action()
    assert skills.resource(user, item['id'], 'assets/departments.csv')[2].startswith(b'name')
    skills.delete(user, item['id'])
    assert skills.list(user)['used_bytes'] == 0


def test_only_catalog_until_activation_then_stable_snapshot_and_restart_guard(env):
    skills, _, _, user, _ = env
    item = upload(skills, user, package(**{'assets/sample.txt': b'SAMPLE_NOT_CURRENT_DATA'}), 'skill.zip')
    cid = str(uuid.uuid4())
    message = skills.messages(user, cid)[0]['content']
    assert 'Weekly financial workflow' in message and 'Follow actual current-week' not in message
    assert 'SAMPLE_NOT_CURRENT_DATA' not in message
    first = skills.activate(user, cid, item['id'])
    assert first == skills.activate(user, cid, item['id'])
    assert first['resources'][0]['read_path'].startswith('/account-skills/')
    assert 'Follow actual current-week' in skills.messages(user, cid)[0]['content']
    policy = SkillPolicy(skills, user, cid)
    with pytest.raises(DispatchDenied, match='业务系统'): policy.check('message.send', ['message', 'send'])
    skills.toggle(user, item['id'], False)
    with pytest.raises(AuthFailure) as error: skills.activate(user, cid, item['id'])
    assert error.value.code == 'skill_disabled'
    assert SkillPolicy(skills, user, cid).active  # disabling cannot remove the restriction
    skills.delete_run(user, cid)


def test_permissions_cannot_be_elevated_by_uploaded_allowed_tools(env):
    skills, _, _, user, _ = env
    data = TEXT.replace(b'metadata:', b'allowed-tools: message.send erp.employee-password\nmetadata:')
    item = upload(skills, user, data)
    cid = str(uuid.uuid4()); skills.activate(user, cid, item['id'])
    policy = SkillPolicy(skills, user, cid)
    for command in ('message.send', 'erp.employee-password', 'clawbot.send', 'schedule.create', 'unknown.query'):
        with pytest.raises(DispatchDenied) as error: policy.check(command, [])
        assert error.value.code == 'skill_readonly'
    with pytest.raises(AuthFailure) as error: policy.network()
    assert error.value.code == 'skill_network_denied'


@pytest.mark.parametrize('command,body,expected', [
    ('excel.transform', {}, True), ('file.publish', {}, True), ('gjp.inventory-cost', {}, True),
    ('youzan.order-export', {}, True), ('youzan.customer-segment', {'action': 'estimate'}, True),
    ('youzan.customer-segment', {'action': 'export'}, False),
    ('youzan.customer-segment', {'action': 'cleanup'}, False),
    ('feishu.product-classify', {}, True), ('feishu.vc', {'action': 'meeting.get'}, True),
    ('feishu.meeting-join', {'dry_run': True}, False), ('message.send', {'action': 'targets'}, False),
    ('schedule.create', {}, False), ('erp.department-create', {}, False),
])
def test_exact_read_policy(command, body, expected):
    assert allowed(command, [*command.split('.', 1), '--input', json.dumps(body)]) is expected


@pytest.mark.parametrize('name,data', [
    ('bad.md', b'not a skill'), ('empty.md', b'---\nname: a\ndescription: x\n---\n'),
    ('duplicate.md', b'---\nname: a\nname: b\ndescription: x\n---\nx'),
    ('alias.md', b'---\nname: a\ndescription: &a hello\nmetadata: *a\n---\nx'),
    ('bad.zip', b'not zip'), ('bad.exe', TEXT),
])
def test_invalid_upload_releases_all_reserved_and_ready_bytes(env, name, data):
    skills, _, _, user, _ = env
    with pytest.raises(AuthFailure): upload(skills, user, data, name)
    assert skills.list(user)['used_bytes'] == skills.list(user)['reserved_bytes'] == 0


def test_zip_traversal_links_duplicates_and_zip_bomb_rejected(env):
    skills, _, _, user, _ = env
    for name, data in [('../outside', b'bad'), ('/absolute', b'bad'), ('assets\\bad', b'bad')]:
        with pytest.raises(AuthFailure): upload(skills, user, package(**{name: data}), 'test.zip')
    target = io.BytesIO()
    with zipfile.ZipFile(target, 'w') as archive:
        archive.writestr('SKILL.md', TEXT)
        link = zipfile.ZipInfo('assets/link'); link.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(link, '/etc/passwd')
    with pytest.raises(AuthFailure): upload(skills, user, target.getvalue(), 'test.zip')
    with pytest.raises(AuthFailure): upload(skills, user, package(**{'assets/huge': b'0' * (25 * MIB)}), 'test.zip')
    assert skills.list(user)['used_bytes'] == 0


def test_quota_shared_with_personal_prompt_and_parallel_reservations(env):
    skills, prompts, _, user, _ = env
    def reserve(i):
        try:
            return (skills if i % 2 else prompts).reserve(user, str(i) + '.md', 10 * MIB)
        except AuthFailure as error: return error.code
    with ThreadPoolExecutor(max_workers=6) as pool: results = list(pool.map(reserve, range(6)))
    assert sum(isinstance(r, dict) for r in results) == 2
    assert results.count('storage_quota') == 4
    assert skills.list(user)['reserved_bytes'] == prompts.snapshot(user)['reserved_bytes'] == 20 * MIB


def test_expanded_quota_not_compressed_archive_and_revocation(env):
    skills, prompts, _, user, _ = env
    prompts.reserve(user, 'reserved.md', 24 * MIB)
    with pytest.raises(AuthFailure) as error:
        upload(skills, user, package(**{'assets/large.txt': b'0' * (2 * MIB)}), 'small.zip')
    assert error.value.code == 'storage_quota'
    assert skills.list(user)['used_bytes'] == 0
    with pytest.raises(AuthFailure):
        upload(skills, user, reauthorize=lambda: {**user, 'permissions': []})
    assert skills.list(user)['reserved_bytes'] == 24 * MIB


def test_gateway_activates_then_denies_real_write_before_adapter(env, tmp_path):
    skills, _, _, user, _ = env
    item = upload(skills, user)
    cid = str(uuid.uuid4()); policy = SkillPolicy(skills, user, cid)
    dispatcher = GalaxyDispatcher(tmp_path, lambda token: {'user': user}); dispatcher.skills = skills
    context = ExecutionContext(user['id'], user['workspace_id'], tuple(user['permissions']), cid, 'test', skill_policy=policy)
    def call(command, body):
        return {'id': str(uuid.uuid4()), 'type': 'function', 'function': {'name': 'galaxy_cli',
            'arguments': json.dumps({'args': [*command.split('.', 1), '--input', json.dumps(body)]})}}
    async def run():
        event = await dispatcher.execute(context, call('skill.use', {'skill_id': item['id']}))
        assert event['status'] == 'success' and event['result']['readonly']
        event = await dispatcher.execute(context, call('message.send', {'action': 'targets'}))
        assert event['status'] == 'denied' and event['result']['error']['code'] == 'skill_readonly'
    asyncio.run(run())


def test_read_queries_keep_parallelism_while_activation_and_mutations_are_exclusive(env, tmp_path):
    skills, _, _, user, _ = env
    policy = SkillPolicy(skills, user, str(uuid.uuid4()))
    context = ExecutionContext(user['id'], user['workspace_id'], (), policy.conversation, 'token', skill_policy=policy)
    dispatcher = GalaxyDispatcher(tmp_path)
    running = 0; peak = 0
    async def observe(*args, **kwargs):
        nonlocal running, peak
        running += 1; peak = max(peak, running)
        await asyncio.sleep(.01)
        running -= 1
        return {}
    dispatcher._execute_observed = observe
    def call(name, body):
        return {'function': {'arguments': json.dumps({'args': [*name.split('.', 1), '--input', json.dumps(body)]})}}
    async def run():
        nonlocal peak
        await asyncio.gather(*[dispatcher.execute(context, call('time.now', {})) for _ in range(3)])
        assert peak == 3
        peak = 0
        await asyncio.gather(dispatcher.execute(context, call('skill.use', {'skill_id': str(uuid.uuid4())})),
                             dispatcher.execute(context, call('message.send', {'action': 'targets'})))
        assert peak == 1
    asyncio.run(run())
