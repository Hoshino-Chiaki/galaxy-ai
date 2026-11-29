"""Exercise actual SQL, live permission policies, routes and participant isolation."""
import contextlib
import json
import sqlite3
import uuid
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic import ValidationError

from xingxu.auth import AuthFailure, ROLES
from xingxu.messaging.routes import create_router
from xingxu.messaging.schemas import Audience, NoticeInput, NoticeUpdate, PrivateInput
from xingxu.messaging.service import MessageService
from xingxu.permission_policy import catalog, resolve


@pytest.fixture
def state(monkeypatch):
    raw = sqlite3.connect(':memory:', check_same_thread=False)
    raw.row_factory = sqlite3.Row
    raw.create_collation('utf8mb4_bin', lambda a, b: (a > b) - (a < b))
    raw.create_function('LEFT_TEXT', 2, lambda value, count: value[:count])
    raw.executescript('''
    CREATE TABLE users(id TEXT PRIMARY KEY,workspace_id TEXT,username TEXT,role TEXT,active INTEGER);
    CREATE TABLE employees(id TEXT PRIMARY KEY,user_id TEXT UNIQUE,workspace_id TEXT,name TEXT,avatar TEXT,department TEXT,employment_status TEXT);
    CREATE TABLE departments(id TEXT PRIMARY KEY,workspace_id TEXT,name TEXT);
    CREATE TABLE repository_locks(name TEXT);INSERT INTO repository_locks VALUES('auth');
    CREATE TABLE permissions(code TEXT);
    CREATE TABLE user_roles(user_id TEXT,role_code TEXT);
    CREATE TABLE role_permissions(role_code TEXT,permission_code TEXT);
    CREATE TABLE permission_policies(workspace_id TEXT,subject_type TEXT,subject_id TEXT,payload TEXT);
    CREATE TABLE galaxy_messages(id TEXT PRIMARY KEY,workspace_id TEXT,kind TEXT,sender_user_id TEXT,recipient_user_id TEXT,
      request_id TEXT,payload_hash TEXT,title TEXT,content TEXT,audience TEXT,revision INTEGER,created_at_ms INTEGER,updated_at_ms INTEGER,deleted_at_ms INTEGER,
      UNIQUE(workspace_id,sender_user_id,request_id));
    CREATE TABLE galaxy_message_recipients(workspace_id TEXT,message_id TEXT,user_id TEXT,read_revision INTEGER,read_at_ms INTEGER,
      PRIMARY KEY(message_id,user_id));
    ''')
    for permission in set().union(*map(set, ROLES.values())):
        raw.execute('INSERT INTO permissions VALUES(?)', (permission,))
    for role, permissions in ROLES.items():
        raw.executemany('INSERT INTO role_permissions VALUES(?,?)', [(role, code) for code in permissions])
    users = {}
    dept_a, dept_b, foreign_dept = [str(uuid.uuid4()) for _ in range(3)]
    for identifier, company, name in [(dept_a, 'one', '新零售部'), (dept_b, 'one', '总裁办公室'), (foreign_dept, 'two', '外部部门')]:
        raw.execute('INSERT INTO departments VALUES(?,?,?)', (identifier, company, name))
    for account, role, company, department in [('admin', 'admin', 'one', '总裁办公室'), ('alice', 'employee', 'one', '新零售部'),
            ('bob', 'employee', 'one', '新零售部'), ('outsider', 'admin', 'one', '总裁办公室'),
            ('foreign', 'employee', 'two', '外部部门'), ('inactive', 'employee', 'one', '新零售部')]:
        identifier = str(uuid.uuid4())
        users[account] = {'id': identifier, 'workspace_id': company, 'username': account, 'role': role,
                          'permissions': resolve(ROLES[role], admin=role == 'admin')}
        raw.execute('INSERT INTO users VALUES(?,?,?,?,?)', (identifier, company, account, role, int(account != 'inactive')))
        raw.execute('INSERT INTO employees VALUES(?,?,?,?,?,?,?)', (str(uuid.uuid4()), identifier, company, account, None,
                    department, 'active' if account != 'inactive' else 'resigned'))
        raw.execute('INSERT INTO user_roles VALUES(?,?)', (identifier, role))
    raw.commit()

    class Cursor:
        def __enter__(self):
            self.cursor = raw.cursor()
            return self
        def __exit__(self, *args): self.cursor.close()
        def execute(self, sql, args=()):
            return self.cursor.execute(sql.replace(' FOR UPDATE', '').replace('%s', '?').replace('LEFT(m.content', 'LEFT_TEXT(m.content'), args)
        def executemany(self, sql, args): return self.cursor.executemany(sql.replace('%s', '?'), args)
        def fetchone(self):
            row = self.cursor.fetchone()
            return dict(row) if row else None
        def fetchall(self): return [dict(row) for row in self.cursor.fetchall()]

    class Database:
        @contextlib.contextmanager
        def connection(self):
            try:
                yield SimpleNamespace(cursor=Cursor)
                raw.commit()
            except BaseException:
                raw.rollback()
                raise
    monkeypatch.setattr('xingxu.messaging.service.database', lambda: Database())

    def grant(account, **effects):
        user = users[account]
        raw.execute('DELETE FROM permission_policies WHERE workspace_id=? AND subject_type=? AND subject_id=?',
                    (user['workspace_id'], 'user', user['id']))
        raw.execute('INSERT INTO permission_policies VALUES(?,?,?,?)',
                    (user['workspace_id'], 'user', user['id'], json.dumps(effects)))
        raw.commit()

    yield SimpleNamespace(raw=raw, users=users, service=MessageService(), dept_a=dept_a, dept_b=dept_b,
                          foreign_dept=foreign_dept, grant=grant)
    raw.close()


def notice(**values):
    return NoticeInput.model_validate({'request_id': str(uuid.uuid4()), 'title': '部门通知', 'content': '请查收\n第二行',
        'audience': {'mode': 'all'}, **values})


def private(target, **values):
    return PrivateInput.model_validate({'request_id': str(uuid.uuid4()), 'content': '私密内容',
                                       'recipient_user_id': target['id'], **values})


def test_department_notice_snapshots_recipients_and_unread_is_explicit(state):
    s, u = state.service, state.users
    body = notice(audience={'mode': 'departments', 'department_ids': [state.dept_a]})
    message = s.send(u['admin'], 'notice', body)
    assert message['recipient_count'] == 2
    assert s.summary(u['alice'])['notice']['unread'] == 1
    detail = s.detail(u['alice'], 'notice', message['id'])
    assert detail['content'] == body.content and detail['read'] is False and 'audience' not in detail
    assert s.summary(u['alice'])['notice']['unread'] == 1  # GET never marks read.
    mark = s.mark_read(u['alice'], 'notice', message['id'], detail['revision'])
    assert s.mark_read(u['alice'], 'notice', message['id'], detail['revision']) == mark
    assert s.summary(u['alice'])['notice']['unread'] == 0
    assert s.summary(u['bob'])['notice']['unread'] == 1
    state.raw.execute("UPDATE employees SET department='新零售部' WHERE user_id=?", (u['outsider']['id'],))
    state.raw.commit()
    assert s.listing(u['outsider'], 'notice')['total'] == 0
    with pytest.raises(AuthFailure): s.detail(u['outsider'], 'notice', message['id'])
    assert s.detail(u['admin'], 'notice', message['id'])['audience']['department_ids'] == [state.dept_a]


def test_private_visibility_is_sender_and_recipient_only_even_for_admin(state):
    s, u = state.service, state.users
    state.grant('alice', **{'message:create': True})
    message = s.send(u['alice'], 'private', private(u['bob']))
    identifier = message['id']
    assert s.listing(u['alice'], 'private', 'sent')['total'] == 1
    assert s.listing(u['alice'], 'private')['total'] == 0
    assert s.detail(u['bob'], 'private', identifier)['sender']['user_id'] == u['alice']['id']
    assert s.detail(u['alice'], 'private', identifier)['recipient']['user_id'] == u['bob']['id']
    for account in ['admin', 'outsider', 'foreign']:
        assert s.listing(u[account], 'private')['total'] == 0
        with pytest.raises(AuthFailure) as error: s.detail(u[account], 'private', identifier)
        assert error.value.status == 404
        with pytest.raises(AuthFailure): s.mark_read(u[account], 'private', identifier, 1)
    with pytest.raises(AuthFailure): s.mark_read(u['alice'], 'private', identifier, 1)
    assert s.summary(u['bob'])['private']['unread'] == 1
    s.mark_read(u['bob'], 'private', identifier, 1)
    assert s.summary(u['bob'])['private']['unread'] == 0


def test_sending_is_idempotent_and_different_payload_conflicts(state):
    s, u = state.service, state.users
    body = notice(audience={'mode': 'users', 'user_ids': [u['alice']['id'], u['bob']['id']]})
    first = s.send(u['admin'], 'notice', body)
    second = s.send(u['admin'], 'notice', body)
    reordered = body.model_copy(update={'audience': Audience(mode='users', user_ids=[u['bob']['id'], u['alice']['id']])})
    assert s.send(u['admin'], 'notice', reordered)['id'] == first['id']
    assert first['request_reused'] is False and second['request_reused'] is True
    assert first['id'] == second['id']
    assert state.raw.execute('SELECT COUNT(*) FROM galaxy_messages').fetchone()[0] == 1
    with pytest.raises(AuthFailure) as error:
        s.send(u['admin'], 'notice', body.model_copy(update={'content': 'different'}))
    assert error.value.code == 'message_request_conflict'
    assert state.raw.execute('SELECT COUNT(*) FROM galaxy_message_recipients').fetchone()[0] == 2


def test_notice_update_revision_delete_and_ownership(state):
    s, u = state.service, state.users
    message = s.send(u['admin'], 'notice', notice())
    identifier = message['id']
    s.mark_read(u['alice'], 'notice', identifier, 1)
    with pytest.raises(AuthFailure) as error:
        s.change_notice(u['outsider'], identifier, 1, NoticeUpdate(title='偷改', content='x', revision=1))
    assert error.value.code == 'message_owner_required'
    s.change_notice(u['admin'], identifier, 1, NoticeUpdate(title='新标题', content='新内容', revision=1))
    assert s.summary(u['alice'])['notice']['unread'] == 1
    assert s.summary(u['admin'])['notice']['unread'] == 0
    with pytest.raises(AuthFailure) as error: s.mark_read(u['alice'], 'notice', identifier, 1)
    assert error.value.code == 'message_changed'
    with pytest.raises(AuthFailure): s.change_notice(u['admin'], identifier, 1)
    assert s.detail(u['alice'], 'notice', identifier)['content'] == '新内容'
    s.change_notice(u['admin'], identifier, 2)
    assert s.listing(u['alice'], 'notice')['total'] == 0 and s.summary(u['alice'])['notice']['unread'] == 0
    with pytest.raises(AuthFailure): s.detail(u['admin'], 'notice', identifier)
    assert state.raw.execute('SELECT deleted_at_ms FROM galaxy_messages WHERE id=?', (identifier,)).fetchone()[0]


@pytest.mark.parametrize('case', ['foreign_user', 'inactive_user', 'foreign_department', 'empty_department'])
def test_invalid_recipient_scope_is_atomic(state, case):
    if case == 'foreign_department':
        body = notice(audience={'mode': 'departments', 'department_ids': [state.foreign_dept]})
    elif case == 'empty_department':
        identifier = str(uuid.uuid4())
        state.raw.execute('INSERT INTO departments VALUES(?,?,?)', (identifier, 'one', '空部门'))
        state.raw.commit()
        body = notice(audience={'mode': 'departments', 'department_ids': [identifier]})
    else:
        body = notice(audience={'mode': 'users', 'user_ids': [state.users['alice']['id'], state.users['foreign' if case == 'foreign_user' else 'inactive']['id']]})
    with pytest.raises(AuthFailure): state.service.send(state.users['admin'], 'notice', body)
    assert state.raw.execute('SELECT COUNT(*) FROM galaxy_messages').fetchone()[0] == 0
    assert state.raw.execute('SELECT COUNT(*) FROM galaxy_message_recipients').fetchone()[0] == 0


def test_current_department_and_personal_permissions_revoke_stale_session(state):
    s, u = state.service, state.users
    with pytest.raises(AuthFailure): s.send(u['alice'], 'private', private(u['bob']))
    state.raw.execute('INSERT INTO permission_policies VALUES(?,?,?,?)', ('one', 'department', state.dept_a, json.dumps({'message:create': True})))
    state.raw.commit()
    s.send(u['alice'], 'private', private(u['bob']))
    message = s.send(u['admin'], 'notice', notice())
    state.grant('alice', **{'message:create': False, 'notice:read': False})
    with pytest.raises(AuthFailure): s.send(u['alice'], 'private', private(u['bob']))
    with pytest.raises(AuthFailure): s.detail(u['alice'], 'notice', message['id'])
    assert s.summary(u['alice'])['notice'] == {'enabled': False, 'unread': 0}
    assert s.summary(u['alice'])['private']['enabled'] is True


def test_target_picker_does_not_require_personnel_management_or_expose_credentials(state):
    s, u = state.service, state.users
    state.grant('alice', **{'message:create': True, 'notice:create': True})
    targets = s.targets(u['alice'], 'private', department_id=state.dept_a)
    assert {row['account'] for row in targets['users']} == {'alice', 'bob'}
    assert targets['total'] == 2
    assert set(targets['users'][0]) == {'user_id', 'employee_id', 'account', 'name', 'avatar', 'department'}
    assert {row['name'] for row in s.departments(u['alice'])['departments']} == {'新零售部', '总裁办公室'}
    with pytest.raises(AuthFailure): s.targets(u['bob'], 'private')
    with pytest.raises(AuthFailure): s.targets(u['alice'], 'private', department_id=state.foreign_dept)


def test_routes_authorization_validation_and_id_contract(state):
    session = {'user': state.users['admin']}
    app = FastAPI()
    app.include_router(create_router(lambda: session))
    @app.exception_handler(AuthFailure)
    async def failure(_, error): return JSONResponse({'error': {'code': error.code}}, status_code=error.status)
    with TestClient(app) as client:
        body = notice(audience={'mode': 'users', 'user_ids': [state.users['alice']['id']]})
        response = client.post('/api/v1/messages/notice', json=body.model_dump(mode='json'))
        assert response.status_code == 200
        identifier = response.json()['id']
        session['user'] = state.users['alice']
        assert client.get('/api/v1/messages/summary').json()['notice']['unread'] == 1
        assert client.get('/api/v1/messages/notice').json()['total'] == 1
        assert client.get('/api/v1/messages/notice/' + identifier).json()['revision'] == 1
        assert client.post('/api/v1/messages/notice/' + identifier + '/read', json={'revision': 1}).status_code == 200
        assert client.post('/api/v1/messages/private', json=private(state.users['bob']).model_dump(mode='json')).status_code == 403
        assert client.get('/api/v1/messages/targets?kind=private').status_code == 403
        assert client.get('/api/v1/messages/unknown').status_code == 422
        assert client.get('/api/v1/messages/notice?page_size=1000').status_code == 422
        assert client.post('/api/v1/messages/notice', json={**body.model_dump(mode='json'), 'sender_user_id': state.users['admin']['id']}).status_code == 422
        session['user'] = state.users['admin']
        # There is intentionally no private-message edit/delete API.
        assert client.delete('/api/v1/messages/private/' + identifier + '?revision=1').status_code == 405
        assert client.delete('/api/v1/messages/notice/' + identifier + '?revision=1').status_code == 200


@pytest.mark.parametrize('value', [
    {'mode': 'users', 'user_ids': []}, {'mode': 'all', 'user_ids': [str(uuid.uuid4())]},
    {'mode': 'departments', 'department_ids': []}, {'mode': 'users', 'user_ids': ['bad-id']},
])
def test_audience_shape_rejected(value):
    with pytest.raises(ValidationError): Audience.model_validate(value)


def test_permission_catalog_follows_existing_crud_and_role_defaults():
    group = next(category for category in catalog() if category['id'] == 'messages')
    assert {p['action'] for p in group['permissions']} == {'新增', '查询', '修改', '删除'}
    assert {'notice:read', 'message:read'} <= set(ROLES['employee'])
    assert 'message:create' not in ROLES['employee'] and 'notice:create' not in ROLES['employee']
    assert next(category for category in catalog() if category['id'] == 'schedule')['name'] == '任务调度'
