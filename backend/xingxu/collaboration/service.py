import time
import uuid
from contextlib import contextmanager

from ..auth import AuthFailure
from ..database import database

READ = 'collaboration:read'
DISCUSS = 'collaboration:comment:create'
EDIT = 'collaboration:update'


def allowed(user, *permissions):
    if not set(permissions) <= set(user['permissions']):
        raise AuthFailure('forbidden', '当前账号没有该画板的操作权限。', 403)


@contextmanager
def board_db(user, permission=READ, *, rank=False):
    allowed(user, READ, permission)
    with database().connection() as connection, connection.cursor() as cursor:
        if rank:
            cursor.execute("SELECT name FROM repository_locks WHERE name='collaboration-board' FOR UPDATE")
            if not cursor.fetchone():
                raise RuntimeError('Collaboration migration incomplete')
        yield cursor, user['workspace_id']


def missing():
    return AuthFailure('not_found', '画板中找不到这条记录。', 404)


def stale():
    return AuthFailure('revision_conflict', '这条记录已被更新，请刷新后再修改。', 409)


def author(user):
    return user.get('name') or user['username']


def timestamp():
    return time.time_ns() // 1_000_000


def requirements(cursor, workspace, identifier):
    cursor.execute("SELECT * FROM collaboration_requirements WHERE workspace_id=%s AND id=%s",
                   (workspace, identifier))
    row = cursor.fetchone()
    if row is None:
        raise missing()
    return row


def overview(user, offset=0):
    with board_db(user, DISCUSS) as (cursor, workspace):
        cursor.execute("""SELECT id,title,priority,status,revision
            FROM collaboration_requirements WHERE workspace_id=%s
            ORDER BY priority,position,id""", (workspace,))
        needs = cursor.fetchall()
        cursor.execute("""SELECT m.id,m.title,m.description,m.status,m.planned_date,m.actual_date,
            m.revision,m.requirement_id,m.author,m.owner,r.title AS requirement_title,
            t.id AS task_id,t.progress_note,t.updated_at,c.id AS conversation_id,c.recipient_id
            FROM collaboration_milestones m
            LEFT JOIN collaboration_requirements r ON r.id=m.requirement_id AND r.workspace_id=m.workspace_id
            LEFT JOIN collaboration_conversation_tasks t ON t.milestone_id=m.id
            LEFT JOIN collaboration_conversations c ON c.id=t.conversation_id
            WHERE m.workspace_id=%s AND (t.id IS NULL OR
                (c.workspace_id=%s AND (c.requester_id=%s OR c.recipient_id=%s)))
            ORDER BY m.date_on_axis DESC,m.id DESC LIMIT 51 OFFSET %s""", (workspace, workspace, user['id'], user['id'], offset))
        nodes = cursor.fetchall()
    return {'requirements': needs, 'milestones': nodes[:50], 'more_milestones': len(nodes) > 50}


def next_position(cursor, workspace, priority):
    cursor.execute("""SELECT COALESCE(MAX(position),0) + 1 AS next_position
        FROM collaboration_requirements WHERE workspace_id=%s AND priority=%s""", (workspace, priority))
    return cursor.fetchone()['next_position']


def save_requirement(user, body, identifier=None):
    with board_db(user, EDIT, rank=True) as (cursor, workspace):
        if identifier is None:
            identifier = str(uuid.uuid4())
            cursor.execute("""INSERT INTO collaboration_requirements
                (id,workspace_id,title,description,priority,status,position,author,created_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (identifier, workspace, body.title, body.description, body.priority, body.status,
                 next_position(cursor, workspace, body.priority), author(user), timestamp()))
        else:
            existing = requirements(cursor, workspace, identifier)
            if existing['revision'] != body.revision:
                raise stale()
            position = existing['position'] if existing['priority'] == body.priority else next_position(cursor, workspace, body.priority)
            cursor.execute("""UPDATE collaboration_requirements
                SET title=%s,description=%s,priority=%s,status=%s,position=%s,revision=revision+1
                WHERE workspace_id=%s AND id=%s""",
                (body.title, body.description, body.priority, body.status, position, workspace, identifier))
        return {'id': identifier}


def move_requirement(user, identifier, body):
    with board_db(user, EDIT, rank=True) as (cursor, workspace):
        current = requirements(cursor, workspace, identifier)
        if current['revision'] != body.revision:
            raise stale()
        # Query text varies only by the validated direction, never by user text.
        compare, ordering = ('<', 'DESC') if body.direction == 'up' else ('>', 'ASC')
        cursor.execute(f"""SELECT id,position FROM collaboration_requirements
            WHERE workspace_id=%s AND priority=%s AND position {compare} %s
            ORDER BY position {ordering} LIMIT 1""", (workspace, current['priority'], current['position']))
        other = cursor.fetchone()
        if other is not None:
            cursor.executemany("""UPDATE collaboration_requirements SET position=%s,revision=revision+1
                WHERE workspace_id=%s AND id=%s""",
                [(other['position'], workspace, identifier), (current['position'], workspace, other['id'])])
    return {'ok': True}


def save_milestone(user, body, identifier=None):
    with board_db(user, EDIT) as (cursor, workspace):
        linked = str(body.requirement_id) if body.requirement_id else None
        if linked:
            requirements(cursor, workspace, linked)
        fields = (body.title, body.description, body.status, body.planned_date, body.actual_date, body.owner, linked)
        if identifier is None:
            identifier = str(uuid.uuid4())
            cursor.execute("""INSERT INTO collaboration_milestones
                (title,description,status,planned_date,actual_date,owner,requirement_id,id,workspace_id,author)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", (*fields, identifier, workspace, author(user)))
        else:
            cursor.execute("""UPDATE collaboration_milestones
                SET title=%s,description=%s,status=%s,planned_date=%s,actual_date=%s,owner=%s,requirement_id=%s,revision=revision+1
                WHERE id=%s AND workspace_id=%s AND revision=%s
                AND NOT EXISTS (SELECT 1 FROM collaboration_conversation_tasks WHERE milestone_id=%s)""",
                (*fields, identifier, workspace, body.revision, identifier))
            if cursor.rowcount != 1:
                raise stale()
    return {'id': identifier}


def delete_milestone(user, identifier, revision):
    with board_db(user, EDIT) as (cursor, workspace):
        cursor.execute('''DELETE FROM collaboration_milestones WHERE workspace_id=%s AND id=%s AND revision=%s
            AND NOT EXISTS (SELECT 1 FROM collaboration_conversation_tasks WHERE milestone_id=%s)''',
            (workspace, identifier, revision, identifier))
        if cursor.rowcount != 1:
            raise stale()
    return {'ok': True}


def recent_comments(cursor, identifier, count, before=None):
    if before is None:
        cursor.execute("""SELECT id,author,author_id,content,created_at,reply_to FROM collaboration_comments
            WHERE requirement_id=%s ORDER BY created_at DESC,id DESC LIMIT %s""", (identifier, count))
    else:
        cursor.execute("""SELECT id,author,author_id,content,created_at,reply_to FROM collaboration_comments
            WHERE requirement_id=%s AND (created_at < %s OR (created_at=%s AND id < %s))
            ORDER BY created_at DESC,id DESC LIMIT %s""",
            (identifier, before['created_at'], before['created_at'], before['id'], count))
    return list(reversed(cursor.fetchall()))


def thread(user, identifier, before=None):
    with board_db(user, DISCUSS) as (cursor, workspace):
        detail = requirements(cursor, workspace, identifier)
        if before is not None:
            cursor.execute('SELECT id,created_at FROM collaboration_comments WHERE requirement_id=%s AND id=%s',
                           (identifier, before))
            before = cursor.fetchone()
            if not before:
                raise missing()
        comments = recent_comments(cursor, identifier, 51, before)
    detail.pop('workspace_id')
    detail.pop('position')
    return {'requirement': detail, 'comments': comments[-50:], 'more_comments': len(comments) > 50}


def comment(user, identifier, body):
    with board_db(user, DISCUSS) as (cursor, workspace):
        requirements(cursor, workspace, identifier)
        comment_id = str(uuid.uuid4())
        cursor.execute("""INSERT INTO collaboration_comments
            (id,requirement_id,author_id,author,content,created_at) VALUES (%s,%s,%s,%s,%s,%s)""",
            (comment_id, identifier, user['id'], author(user), body.content, timestamp()))
    return {'id': comment_id}


def ai_context(user, identifier, comment_id):
    allowed(user, 'ai:chat')
    with board_db(user, DISCUSS) as (cursor, workspace):
        detail = requirements(cursor, workspace, identifier)
        cursor.execute("""SELECT id,content,author,created_at FROM collaboration_comments
            WHERE requirement_id=%s AND id=%s AND author_id=%s AND reply_to IS NULL""",
            (identifier, comment_id, user['id']))
        question = cursor.fetchone()
        if not question or not question['content'].startswith('@小挚'):
            raise missing()
        cursor.execute("SELECT id FROM collaboration_comments WHERE requirement_id=%s AND reply_to=%s",
                       (identifier, comment_id))
        existing = cursor.fetchone()
        if existing:
            return existing['id'], None
        earlier = recent_comments(cursor, identifier, 16, question)
        cursor.execute("""SELECT title,status,planned_date,actual_date,owner FROM collaboration_milestones
            WHERE workspace_id=%s AND requirement_id=%s ORDER BY date_on_axis DESC,id DESC LIMIT 8""",
            (workspace, identifier))
        milestones = cursor.fetchall()
    return None, {
        '需求': {key: detail[key] for key in ('title', 'description', 'status', 'priority')},
        '相关节点': milestones,
        '最近讨论': [{'作者': row['author'], '内容': row['content'][:1000]} for row in earlier],
        '当前问题': question['content'],
    }


def ai_reply(user, identifier, comment_id, content):
    allowed(user, 'ai:chat')
    with board_db(user, DISCUSS) as (cursor, workspace):
        requirements(cursor, workspace, identifier)
        reply_id = str(uuid.uuid5(uuid.NAMESPACE_URL, 'galaxy-board-reply:' + comment_id))
        cursor.execute("""INSERT INTO collaboration_comments
            (id,requirement_id,author_id,author,content,created_at,reply_to)
            VALUES (%s,%s,%s,'小挚',%s,%s,%s) ON DUPLICATE KEY UPDATE id=id""",
            (reply_id, identifier, user['id'], content, timestamp(), comment_id))
    return {'id': reply_id}
