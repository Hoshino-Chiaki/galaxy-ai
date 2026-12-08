"""Message permissions and row ownership are enforced in the SQL transaction."""
import hashlib
import json
import time
import uuid

from ..auth import AuthFailure
from ..database import database
from ..mysql_store import load_json
from ..permission_policy import require_live

PERMISSIONS = {'notice': 'notice:read', 'private': 'message:read'}
SEND = {'notice': 'notice:create', 'private': 'message:create'}
JOINS = ''' FROM galaxy_messages m
 LEFT JOIN galaxy_message_recipients r ON r.message_id=m.id AND r.workspace_id=m.workspace_id AND r.user_id=%s
 JOIN users su ON su.id=m.sender_user_id AND su.workspace_id=m.workspace_id
 LEFT JOIN employees se ON se.user_id=su.id AND se.workspace_id=su.workspace_id
 LEFT JOIN users tu ON tu.id=m.recipient_user_id AND tu.workspace_id=m.workspace_id
 LEFT JOIN employees te ON te.user_id=tu.id AND te.workspace_id=tu.workspace_id '''
PROFILES = '''su.username sender_account,se.name sender_name,se.avatar sender_avatar,se.department sender_department,
 tu.username recipient_account,te.name recipient_name,te.avatar recipient_avatar,te.department recipient_department,
 r.user_id addressed_user_id,r.read_revision,r.read_at_ms'''


def person(row, prefix, identifier):
    return {'user_id': identifier, 'name': row.get(prefix + '_name') or row[prefix + '_account'],
            'account': row[prefix + '_account'], 'avatar': row.get(prefix + '_avatar'),
            'department': row.get(prefix + '_department') or ''}


def current(cursor, actor, permission):
    return require_live(cursor, actor, permission)


def write_actor(cursor, actor, permission):
    # Personnel changes and permission updates use this same transaction lock.
    cursor.execute("SELECT name FROM repository_locks WHERE name='auth' FOR UPDATE")
    return current(cursor, actor, permission)


class MessageService:
    def account_target(self, actor, account):
        """Exact account resolution never treats a display name as an account."""
        with database().connection() as connection, connection.cursor() as cursor:
            actor=current(cursor,actor,'message:create')
            cursor.execute('''SELECT u.id user_id,u.username account,e.name,e.avatar,e.department
                FROM users u LEFT JOIN employees e ON e.user_id=u.id AND e.workspace_id=u.workspace_id
                WHERE u.workspace_id=%s AND u.username COLLATE utf8mb4_bin=%s AND u.active=1
                AND (e.employment_status='active' OR e.user_id IS NULL)''',(actor['workspace_id'],account))
            rows=cursor.fetchall()
            if len(rows)!=1:
                raise AuthFailure('message_recipient_not_found','未找到本公司唯一且在职的目标账号，请核对Galaxy登录账号。',404)
            row=rows[0];row['name']=row['name'] or row['account'];row['department']=row.get('department') or ''
            return row

    def summary(self, actor):
        with database().connection() as connection, connection.cursor() as cursor:
            actor = current(cursor, actor, 'workspace:read')
            result = {}
            for kind, permission in PERMISSIONS.items():
                enabled = permission in actor['permissions']
                count = 0
                latest = None
                if enabled:
                    where = ''' FROM galaxy_messages m JOIN galaxy_message_recipients r
                        ON r.message_id=m.id AND r.workspace_id=m.workspace_id
                        WHERE m.workspace_id=%s AND r.user_id=%s AND m.kind=%s AND m.deleted_at_ms IS NULL
                        AND r.read_revision<m.revision'''
                    args = (actor['workspace_id'], actor['id'], kind)
                    cursor.execute('SELECT COUNT(*) total' + where, args)
                    count = cursor.fetchone()['total']
                    if count:
                        cursor.execute('SELECT m.id,m.revision,m.updated_at_ms' + where +
                                       ' AND m.sender_user_id<>%s ORDER BY m.updated_at_ms DESC,m.id DESC LIMIT 1', (*args, actor['id']))
                        latest = cursor.fetchone()
                result[kind] = {'enabled': enabled, 'unread': count, 'latest': latest}
            return {**result, 'server_now_ms': int(time.time() * 1000)}

    def targets(self, actor, kind, q='', department_id=None, page=1, page_size=50):
        with database().connection() as connection, connection.cursor() as cursor:
            actor = current(cursor, actor, SEND[kind])
            department = self._departments(cursor, actor, [str(department_id)])[0] if department_id else None
            where = "u.workspace_id=%s AND u.active=1 AND (e.employment_status='active' OR e.user_id IS NULL)"
            args = [actor['workspace_id']]
            if q:
                where += ' AND (u.username LIKE %s OR e.name LIKE %s)'
                args += ['%' + q + '%'] * 2
            if department:
                where += ' AND e.department COLLATE utf8mb4_bin=%s'
                args.append(department['name'])
            cursor.execute(f'''SELECT COUNT(*) total FROM users u LEFT JOIN employees e
                ON e.user_id=u.id AND e.workspace_id=u.workspace_id WHERE {where}''', args)
            total = cursor.fetchone()['total']
            cursor.execute(f'''SELECT u.id user_id,e.id employee_id,u.username account,e.name,e.avatar,e.department
                FROM users u LEFT JOIN employees e ON e.user_id=u.id AND e.workspace_id=u.workspace_id
                WHERE {where} ORDER BY u.username,u.id LIMIT %s OFFSET %s''', [*args, page_size, (page - 1) * page_size])
            rows = cursor.fetchall()
            for row in rows:
                row['name'] = row['name'] or row['account']
                row['department'] = row['department'] or ''
            return {'users': rows, 'total': total, 'page': page, 'page_size': page_size}

    def departments(self, actor):
        with database().connection() as connection, connection.cursor() as cursor:
            current(cursor, actor, 'notice:create')
            cursor.execute('''SELECT d.id,d.name,COUNT(u.id) employee_count FROM departments d
                LEFT JOIN employees e ON e.workspace_id=d.workspace_id AND e.department COLLATE utf8mb4_bin=d.name
                AND e.employment_status='active'
                LEFT JOIN users u ON u.id=e.user_id AND u.workspace_id=e.workspace_id AND u.active=1
                WHERE d.workspace_id=%s GROUP BY d.id,d.name ORDER BY d.name,d.id''', (actor['workspace_id'],))
            return {'departments': cursor.fetchall()}

    @staticmethod
    def _departments(cursor, actor, identifiers):
        cursor.execute('SELECT id,name FROM departments WHERE workspace_id=%s AND id IN (' + ','.join(['%s'] * len(identifiers)) + ')',
                       [actor['workspace_id'], *identifiers])
        rows = cursor.fetchall()
        if len(rows) != len(identifiers):
            raise AuthFailure('invalid_recipients', '所选部门不存在或不属于当前公司。', 422)
        return rows

    def _recipients(self, cursor, actor, audience):
        where = "u.workspace_id=%s AND u.active=1 AND (e.employment_status='active' OR e.user_id IS NULL)"
        args = [actor['workspace_id']]
        if audience['mode'] == 'departments':
            departments = self._departments(cursor, actor, audience['department_ids'])
            where += ' AND e.department COLLATE utf8mb4_bin IN (' + ','.join(['%s'] * len(departments)) + ')'
            args += [row['name'] for row in departments]
        elif audience['mode'] == 'users':
            where += ' AND u.id IN (' + ','.join(['%s'] * len(audience['user_ids'])) + ')'
            args += audience['user_ids']
        cursor.execute('''SELECT u.id FROM users u LEFT JOIN employees e ON e.user_id=u.id
            AND e.workspace_id=u.workspace_id WHERE ''' + where + ' ORDER BY u.id', args)
        identifiers = [row['id'] for row in cursor.fetchall()]
        if audience['mode'] == 'users' and set(identifiers) != set(audience['user_ids']):
            raise AuthFailure('invalid_recipients', '所选人员不存在、已停用或不属于当前公司。', 422)
        if not identifiers:
            raise AuthFailure('empty_recipients', '所选范围没有可接收消息的在职账号。', 422)
        return identifiers

    def send(self, actor, kind, body):
        audience = body.audience.model_dump(mode='json') if kind == 'notice' else {
            'mode': 'users', 'department_ids': [], 'user_ids': [str(body.recipient_user_id)]}
        title = body.title if kind == 'notice' else ''
        canonical_audience = {key: sorted(value) if isinstance(value, list) else value for key, value in audience.items()}
        signature = hashlib.sha256(json.dumps([kind, title, body.content, canonical_audience], sort_keys=True,
                                              ensure_ascii=False).encode()).hexdigest()
        with database().connection() as connection, connection.cursor() as cursor:
            actor = write_actor(cursor, actor, SEND[kind])
            cursor.execute('''SELECT id,kind,payload_hash,revision,created_at_ms,deleted_at_ms FROM galaxy_messages
                WHERE workspace_id=%s AND sender_user_id=%s AND request_id=%s''',
                (actor['workspace_id'], actor['id'], str(body.request_id)))
            previous = cursor.fetchone()
            if previous:
                if previous['payload_hash'] != signature:
                    raise AuthFailure('message_request_conflict', '此发送请求已用于不同内容，请重新发起。', 409)
                cursor.execute('SELECT COUNT(*) total FROM galaxy_message_recipients WHERE workspace_id=%s AND message_id=%s',
                               (actor['workspace_id'], previous['id']))
                return {'id': previous['id'], 'kind': previous['kind'], 'revision': previous['revision'],
                        'created_at_ms': previous['created_at_ms'], 'recipient_count': cursor.fetchone()['total'],
                        'request_reused': True, 'deleted': previous['deleted_at_ms'] is not None}
            recipients = self._recipients(cursor, actor, audience)
            identifier, now = str(uuid.uuid4()), int(time.time() * 1000)
            cursor.execute('''INSERT INTO galaxy_messages(id,workspace_id,kind,sender_user_id,recipient_user_id,
                request_id,payload_hash,title,content,audience,revision,created_at_ms,updated_at_ms)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,1,%s,%s)''',
                (identifier, actor['workspace_id'], kind, actor['id'], str(body.recipient_user_id) if kind == 'private' else None,
                 str(body.request_id), signature, title, body.content, json.dumps(audience, ensure_ascii=False), now, now))
            cursor.executemany('''INSERT INTO galaxy_message_recipients(workspace_id,message_id,user_id,read_revision,read_at_ms)
                VALUES(%s,%s,%s,%s,%s)''', [(actor['workspace_id'], identifier, user_id,
                    1 if user_id == actor['id'] else 0, now if user_id == actor['id'] else None) for user_id in recipients])
            return {'id': identifier, 'kind': kind, 'revision': 1, 'created_at_ms': now,
                    'recipient_count': len(recipients), 'request_reused': False, 'deleted': False}

    @staticmethod
    def _output(row, actor, detail=False):
        addressed = row['addressed_user_id'] is not None
        own = row['sender_user_id'] == actor['id']
        output = {key: row[key] for key in ('id', 'kind', 'title', 'revision', 'created_at_ms', 'updated_at_ms')}
        output.update(sender=person(row, 'sender', row['sender_user_id']),
                      read=row['read_revision'] >= row['revision'] if addressed else None,
                      read_at_ms=row['read_at_ms'] if addressed else None, is_recipient=addressed,
                      can_edit=own and row['kind'] == 'notice' and 'notice:update' in actor['permissions'],
                      can_delete=own and row['kind'] == 'notice' and 'notice:delete' in actor['permissions'])
        if row['kind'] == 'private':
            output['recipient'] = person(row, 'recipient', row['recipient_user_id'])
        if detail:
            output.update(content=row['content'], content_format='plain_text')
            if own and row['kind'] == 'notice':
                output['audience'] = load_json(row['audience'])
        else:
            output['preview'] = row['preview']
        return output

    def listing(self, actor, kind, box='inbox', unread=False, page=1, page_size=30):
        with database().connection() as connection, connection.cursor() as cursor:
            actor = current(cursor, actor, PERMISSIONS[kind])
            where = 'm.workspace_id=%s AND m.kind=%s AND m.deleted_at_ms IS NULL'
            args = [actor['id'], actor['workspace_id'], kind]
            if box == 'sent':
                where += ' AND m.sender_user_id=%s'
                args.append(actor['id'])
            else:
                where += ' AND r.user_id IS NOT NULL'
            if unread:
                where += ' AND r.user_id IS NOT NULL AND r.read_revision<m.revision'
            cursor.execute('SELECT COUNT(*) total' + JOINS + 'WHERE ' + where, args)
            total = cursor.fetchone()['total']
            cursor.execute('''SELECT m.id,m.kind,m.title,m.sender_user_id,m.recipient_user_id,m.revision,
                m.created_at_ms,m.updated_at_ms,LEFT(m.content,160) preview,''' + PROFILES + JOINS +
                'WHERE ' + where + ' ORDER BY m.created_at_ms DESC,m.id DESC LIMIT %s OFFSET %s',
                [*args, page_size, (page - 1) * page_size])
            return {'messages': [self._output(row, actor) for row in cursor.fetchall()],
                    'total': total, 'page': page, 'page_size': page_size}

    @staticmethod
    def _message(cursor, actor, identifier, kind):
        # Even a Galaxy administrator cannot inspect another pair's private message.
        cursor.execute('SELECT m.*,' + PROFILES + JOINS + '''WHERE m.workspace_id=%s AND m.id=%s AND m.kind=%s
            AND m.deleted_at_ms IS NULL AND (m.sender_user_id=%s OR r.user_id IS NOT NULL)''',
            (actor['id'], actor['workspace_id'], str(identifier), kind, actor['id']))
        row = cursor.fetchone()
        if not row:
            raise AuthFailure('message_not_found', '消息不存在或不在本人的接收范围。', 404)
        return row

    def detail(self, actor, kind, identifier):
        with database().connection() as connection, connection.cursor() as cursor:
            actor = current(cursor, actor, PERMISSIONS[kind])
            return self._output(self._message(cursor, actor, identifier, kind), actor, detail=True)

    def mark_read(self, actor, kind, identifier, revision):
        with database().connection() as connection, connection.cursor() as cursor:
            actor = write_actor(cursor, actor, PERMISSIONS[kind])
            row = self._message(cursor, actor, identifier, kind)
            if not row['addressed_user_id']:
                raise AuthFailure('message_not_found', '消息不在本人的收件箱。', 404)
            if row['revision'] != revision:
                raise AuthFailure('message_changed', '内容已更新，请重新读取后标记已读。', 409)
            now = row['read_at_ms'] if row['read_revision'] == revision else int(time.time() * 1000)
            cursor.execute('''UPDATE galaxy_message_recipients SET read_revision=%s,read_at_ms=%s
                WHERE workspace_id=%s AND message_id=%s AND user_id=%s''',
                (revision, now, actor['workspace_id'], str(identifier), actor['id']))
            return {'id': str(identifier), 'revision': revision, 'read': True, 'read_at_ms': now}

    def change_notice(self, actor, identifier, revision, body=None):
        permission = 'notice:update' if body is not None else 'notice:delete'
        with database().connection() as connection, connection.cursor() as cursor:
            actor = write_actor(cursor, actor, permission)
            row = self._message(cursor, actor, identifier, 'notice')
            if row['sender_user_id'] != actor['id']:
                raise AuthFailure('message_owner_required', '只能修改或删除本人发布的公告。', 403)
            if row['revision'] != revision:
                raise AuthFailure('message_changed', '公告已更新，请刷新后再操作。', 409)
            now = int(time.time() * 1000)
            if body is None:
                cursor.execute('''UPDATE galaxy_messages SET deleted_at_ms=%s,updated_at_ms=%s,revision=revision+1
                    WHERE workspace_id=%s AND id=%s''', (now, now, actor['workspace_id'], str(identifier)))
                return {'id': str(identifier), 'deleted': True}
            cursor.execute('''UPDATE galaxy_messages SET title=%s,content=%s,updated_at_ms=%s,revision=revision+1
                WHERE workspace_id=%s AND id=%s''', (body.title, body.content, now, actor['workspace_id'], str(identifier)))
            cursor.execute('''UPDATE galaxy_message_recipients SET read_revision=%s,read_at_ms=%s
                WHERE workspace_id=%s AND message_id=%s AND user_id=%s''',
                (revision + 1, now, actor['workspace_id'], str(identifier), actor['id']))
            return {'id': str(identifier), 'revision': revision + 1, 'updated_at_ms': now}
