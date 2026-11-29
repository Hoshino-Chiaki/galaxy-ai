"""Exercise the actual reset transaction against isolated SQL tables, never production users."""
import contextlib
import json
import sqlite3
import time
import uuid

import pytest
from argon2.exceptions import VerifyMismatchError
from xingxu.auth import AuthFailure,AuthService,HASHER,ROLES,digest
from xingxu.employees import EmployeeService,EmployeePasswordInput
from xingxu.permission_policy import resolve


@pytest.fixture
def db(monkeypatch):
    raw=sqlite3.connect(':memory:');raw.row_factory=sqlite3.Row
    raw.create_collation('utf8mb4_bin',lambda a,b:(a>b)-(a<b))
    raw.executescript('''CREATE TABLE users(id TEXT PRIMARY KEY,workspace_id TEXT,role TEXT,active INT,username TEXT,password_hash TEXT,auth_version INT,created_at INT);
    CREATE TABLE employees(id TEXT PRIMARY KEY,user_id TEXT,workspace_id TEXT,department TEXT);
    CREATE TABLE sessions(token_hash TEXT,user_id TEXT,created_at INT,expires_at INT,remember INT,auth_version INT);
    CREATE TABLE repository_locks(name TEXT);INSERT INTO repository_locks VALUES('auth');
    CREATE TABLE permissions(code TEXT);CREATE TABLE role_permissions(role_code TEXT,permission_code TEXT);
    CREATE TABLE user_roles(user_id TEXT,role_code TEXT);CREATE TABLE departments(id TEXT,workspace_id TEXT,name TEXT);
    CREATE TABLE permission_policies(workspace_id TEXT,subject_type TEXT,subject_id TEXT,payload TEXT);
    CREATE TABLE employee_audit(workspace_id TEXT,actor_user_id TEXT,employee_id TEXT,operation TEXT,changed_fields TEXT);''')
    for permission in set().union(*map(set,ROLES.values())):raw.execute('INSERT INTO permissions VALUES(?)',(permission,))
    for role,permissions in ROLES.items():
        raw.executemany('INSERT INTO role_permissions VALUES(?,?)',[(role,p) for p in permissions])
    admin={'id':'manager','workspace_id':'one','username':'manager','role':'admin','permissions':resolve([],admin=True)}
    target=str(uuid.uuid4());old=HASHER.hash('original-password')
    for user,role,company in [('manager','admin','one'),('staff','employee','one'),('other','employee','two')]:
        raw.execute('INSERT INTO users VALUES(?,?,?,?,?,?,?,?)',(user,company,role,1,user,old,1,int(time.time())))
        raw.execute('INSERT INTO user_roles VALUES(?,?)',(user,role))
    raw.execute('INSERT INTO employees VALUES(?,?,?,?)',(target,'staff','one',''))
    raw.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?)',(digest('staff-old-token'),'staff',time.time(),time.time()+3600,0,1));raw.commit()
    class Cursor:
        def __enter__(self):self.cursor=raw.cursor();return self
        def __exit__(self,*args):self.cursor.close()
        def execute(self,sql,args=()):return self.cursor.execute(sql.replace(' FOR UPDATE','').replace('%s','?'),args)
        def fetchone(self):
            row=self.cursor.fetchone();return dict(row) if row else None
        def fetchall(self):return [dict(row) for row in self.cursor.fetchall()]
    class Connection:
        def cursor(self):return Cursor()
    class Database:
        @contextlib.contextmanager
        def connection(self):
            try:yield Connection();raw.commit()
            except BaseException:raw.rollback();raise
    import xingxu.employees as module
    monkeypatch.setattr(module,'database',lambda:Database())
    yield raw,admin,target
    raw.close()


def test_reset_changes_only_password_revokes_actual_old_sessions_and_audits_no_secret(db):
    raw,actor,target=db
    class Repo:
        @contextlib.contextmanager
        def transaction(self,**kwargs):
            users={r['id']:dict(r) for r in raw.execute('SELECT * FROM users')}
            sessions={r['token_hash']:{k:r[k] for k in r.keys() if k!='token_hash'} for r in raw.execute('SELECT * FROM sessions')}
            yield {'users':users,'sessions':sessions}
    auth=AuthService(Repo());assert auth.identity('staff-old-token')['user']['id']=='staff'
    password='new-sensitive-password'
    result=EmployeeService().reset_password(actor,target,EmployeePasswordInput(new_password=password))
    assert result['changed'] and result['sessions_revoked']
    row=dict(raw.execute('SELECT * FROM users WHERE id=?',('staff',)).fetchone())
    assert HASHER.verify(row['password_hash'],password) and row['auth_version']==2
    with pytest.raises(VerifyMismatchError):HASHER.verify(row['password_hash'],'original-password')
    with pytest.raises(AuthFailure):auth.identity('staff-old-token')
    audit=[dict(r) for r in raw.execute('SELECT * FROM employee_audit')]
    assert audit[0]['operation']=='password_reset' and json.loads(audit[0]['changed_fields'])==['password']
    assert password not in json.dumps(result) and password not in json.dumps(audit)
    assert row['role']=='employee' and row['workspace_id']=='one' and row['username']=='staff'


@pytest.mark.parametrize('case',['permission','cross_workspace','self','higher_privilege','administrator'])
def test_forbidden_resets_make_no_changes(db,case):
    raw,actor,target=db
    if case in ('permission','higher_privilege','administrator'):
        raw.execute("UPDATE users SET role='employee' WHERE id='manager'")
        raw.execute("UPDATE user_roles SET role_code='employee' WHERE user_id='manager'")
        actor={**actor,'role':'employee','permissions':ROLES['employee']}
        if case!='permission':
            raw.execute('INSERT INTO permission_policies VALUES(?,?,?,?)',('one','user','manager',json.dumps({'users:password:update':True})))
    if case=='cross_workspace':raw.execute("UPDATE employees SET workspace_id='two' WHERE id=?",(target,))
    if case=='self':raw.execute("UPDATE employees SET user_id='manager' WHERE id=?",(target,))
    if case=='higher_privilege':
        raw.execute('INSERT INTO permission_policies VALUES(?,?,?,?)',('one','user','staff',json.dumps({'users:manage':True})))
    if case=='administrator':raw.execute("UPDATE users SET role='admin' WHERE id='staff'")
    raw.commit();before=[dict(r) for r in raw.execute('SELECT * FROM users')]
    with pytest.raises(AuthFailure):EmployeeService().reset_password(actor,target,EmployeePasswordInput(new_password='new-password'))
    assert before==[dict(r) for r in raw.execute('SELECT * FROM users')]
    assert not list(raw.execute('SELECT * FROM employee_audit'))
    assert len(list(raw.execute('SELECT * FROM sessions')))==1
