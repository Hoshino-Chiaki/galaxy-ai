"""Private request conversations and their published progress."""
import hashlib
import json
import uuid
from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

from ..auth import AuthFailure
from ..database import database
from ..mysql_store import load_json
from ..permission_policy import require_live
from .service import READ, allowed, author, stale, timestamp

CREATE = 'collaboration:request:create'
PROGRESS_READ = 'collaboration:progress:read'


def missing():
    return AuthFailure('not_found', '找不到这条需求会话或任务。', 404)


@contextmanager
def session(user):
    allowed(user, READ)
    with database().connection() as connection, connection.cursor() as cursor:
        yield cursor


def room(cursor, user, identifier, *, lock=False):
    cursor.execute("""SELECT * FROM collaboration_conversations
        WHERE workspace_id=%s AND id=%s AND (requester_id=%s OR recipient_id=%s)"""
        + (' FOR UPDATE' if lock else ''), (user['workspace_id'], identifier, user['id'], user['id']))
    value = cursor.fetchone()
    if value is None:
        raise missing()
    return value


def member_names(cursor, ids):
    cursor.execute("""SELECT u.id,COALESCE(NULLIF(e.name,''),u.username) AS name
        FROM users u LEFT JOIN employees e ON e.user_id=u.id WHERE u.id IN (%s,%s)""", ids)
    return {row['id']: row['name'] for row in cursor.fetchall()}


def targets(user, query):
    allowed(user, READ, CREATE)
    with session(user) as cursor:
        cursor.execute("""SELECT u.id,u.username AS account,COALESCE(NULLIF(e.name,''),u.username) AS name,e.department
            FROM users u LEFT JOIN employees e ON e.user_id=u.id
            WHERE u.workspace_id=%s AND u.id<>%s AND u.active=1
            AND (e.user_id IS NULL OR e.employment_status='active')
            AND (u.username LIKE %s OR e.name LIKE %s) ORDER BY u.username LIMIT 30""",
            (user['workspace_id'], user['id'], '%' + query + '%', '%' + query + '%'))
        return {'users': cursor.fetchall()}


def verify_recipient(cursor, user, recipient):
    cursor.execute("""SELECT 1 FROM users u
        LEFT JOIN employees e ON e.user_id=u.id
        WHERE u.workspace_id=%s AND u.id=%s AND u.active=1
        AND (e.user_id IS NULL OR e.employment_status='active')""", (user['workspace_id'], recipient))
    if cursor.fetchone() is None:
        raise AuthFailure('recipient_unavailable', '接收人不存在或当前不可用。', 404)


def open_for_person(user, query):
    allowed(user, READ, CREATE)
    try:
        exact_id = str(uuid.UUID(query))
    except ValueError:
        exact_id = None
    with session(user) as cursor:
        require_live(cursor, user, READ)
        require_live(cursor, user, CREATE)
        cursor.execute("""SELECT u.id,u.username AS account,COALESCE(NULLIF(e.name,''),u.username) AS name
            FROM users u LEFT JOIN employees e ON e.user_id=u.id
            WHERE u.workspace_id=%s AND u.id<>%s AND u.active=1
            AND (e.user_id IS NULL OR e.employment_status='active')
            AND (u.id=%s OR LOWER(u.username)=LOWER(%s) OR LOWER(e.name)=LOWER(%s))
            ORDER BY CAST(u.username AS BINARY)=CAST(%s AS BINARY) DESC,LOWER(u.username)=LOWER(%s) DESC,u.username LIMIT 11""",
            (user['workspace_id'], user['id'], exact_id, query, query, query, query))
        matches = cursor.fetchall()
        if not matches:
            return '没找到这位同事。请提供准确的 Galaxy 账号或姓名。', None
        exact = next((row for row in matches if row['id'] == exact_id or row['account'] == query), None)
        accounts = [row for row in matches if row['account'].casefold() == query.casefold()]
        candidates = accounts or matches
        if exact is None and len(candidates) != 1:
            choices = '、'.join(row['account'] for row in candidates[:10])
            return f'找到了多位同事。请重新选择「发起需求讨论」，输入准确的 Galaxy 账号（区分大小写）。可选账号有 {choices}。', None
        recipient = exact or candidates[0]
        verify_recipient(cursor, user, recipient['id'])
        cursor.execute("""SELECT id,title FROM collaboration_conversations
            WHERE workspace_id=%s AND requester_id=%s AND recipient_id=%s ORDER BY updated_at DESC,id DESC LIMIT 1""",
            (user['workspace_id'], user['id'], recipient['id']))
        existing = cursor.fetchone()
        if not existing:
            identifier = str(uuid.uuid5(uuid.NAMESPACE_URL, json.dumps([
                'galaxy-discussion', user['workspace_id'], user['id'], recipient['id']])))
            now = timestamp()
            cursor.execute("""INSERT INTO collaboration_conversations
                (id,workspace_id,requester_id,recipient_id,title,input_hash,created_at,updated_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE id=id""",
                (identifier, user['workspace_id'], user['id'], recipient['id'], '需求讨论', hashlib.sha256(identifier.encode()).hexdigest(), now, now))
            existing = room(cursor, user, identifier, lock=True)
        return f'已打开与 {recipient["name"]} 的需求会话。', {
            'conversation_id': existing['id'], 'title': existing['title'], 'opened': True}


def create(user, body, *, meeting_token=None):
    allowed(user, READ, CREATE)
    recipient = str(body.recipient_id)
    key = (['galaxy-meeting-tasks', user['id'], meeting_token, recipient] if meeting_token
           else ['galaxy-requirement', user['id'], body.request_key])
    identifier = str(uuid.uuid5(uuid.NAMESPACE_URL, json.dumps(key)))
    payload = body.model_dump(mode='json', exclude={'request_key'})
    for item in payload['items']:
        if not item['category']:
            item.pop('category')
    digest = hashlib.sha256(json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    if meeting_token and len({item.title.casefold() for item in body.items}) != len(body.items):
        raise AuthFailure('invalid_input', '同一场会议的任务标题不能重复。', 422)
    if recipient == user['id'] and not meeting_token:
        raise AuthFailure('invalid_input', '请选择另一位同事。', 422)
    with session(user) as cursor:
        require_live(cursor, user, READ)
        require_live(cursor, user, CREATE)
        verify_recipient(cursor, user, recipient)
        now = timestamp()
        cursor.execute("""INSERT INTO collaboration_conversations
            (id,workspace_id,requester_id,recipient_id,title,input_hash,created_at,updated_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE id=id""",
            (identifier, user['workspace_id'], user['id'], recipient, body.title, digest, now, now))
        created = cursor.rowcount == 1
        existing = room(cursor, user, identifier, lock=True)
        if not meeting_token and existing['input_hash'] != digest:
            raise AuthFailure('request_conflict', '此发起标识已用于另一份需求。', 409)
        if created:
            if meeting_token:
                source = f'[飞书妙记](https://www.feishu.cn/minutes/{meeting_token})'
                items = [{**item.model_dump(), 'task_id': str(uuid.uuid4()), 'revision': 0,
                          'description': f'{item.description}\n\n来源：{source}'.strip()} for item in body.items]
                apply_summary_items(cursor, user, existing, items, {item['task_id']: None for item in items})
                append_message(cursor, existing, user['id'], str(uuid.uuid4()), 'system', f'已根据{source}创建任务清单。')
            else:
                cursor.executemany("""INSERT INTO collaboration_conversation_tasks
                    (id,conversation_id,title,description,priority,category,position) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                    [(str(uuid.uuid4()), identifier, item.title, item.description, item.priority, item.category, index)
                     for index, item in enumerate(body.items)])
                append_message(cursor, existing, user['id'], str(uuid.uuid4()), 'system', author(user) + ' 发起了需求清单。')
        result = {'conversation_id': identifier, 'title': existing['title'], 'sent': True, 'created': created}
        if meeting_token:
            result['tasks'] = [{**{key: row[key] for key in ('id', 'title', 'category', 'status', 'revision')},
                                'priority': f'T{row["priority"]}'} for row in tasks(cursor, identifier)]
            result['open_conversation'] = False
        return result


def receipt_column(current, user):
    return 'recipient_read' if current['recipient_id'] == user['id'] else 'requester_read'


def append_message(cursor, current, actor, identifier, kind, content, draft=None, reply_to=None, mention_mode=None):
    sequence = current['last_sequence'] + 1
    now = timestamp()
    cursor.execute("""INSERT INTO collaboration_conversation_messages
        (id,conversation_id,sequence_no,author_id,kind,content,draft,in_reply_to,created_at,mention_mode)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (identifier, current['id'], sequence, actor, kind, content,
         json.dumps(draft, ensure_ascii=False) if draft is not None else None, reply_to, now, mention_mode))
    if kind != 'assistant':
        column = 'recipient_read' if current['recipient_id'] == actor else 'requester_read'
        cursor.execute(f"""UPDATE collaboration_conversations SET last_sequence=%s,updated_at=%s,
            {column}=CASE WHEN {column}=%s THEN %s ELSE {column} END WHERE id=%s""",
            (sequence, now, current['last_sequence'], sequence, current['id']))
    else:
        cursor.execute("""UPDATE collaboration_conversations SET last_sequence=%s,updated_at=%s WHERE id=%s""",
                       (sequence, now, current['id']))
    return {'id': identifier, 'sequence_no': sequence}


def unread(user):
    with session(user) as cursor:
        where = """ FROM collaboration_conversations c WHERE c.workspace_id=%s AND
            ((c.requester_id=%s AND c.requester_id<>c.recipient_id AND c.last_sequence>c.requester_read)
            OR (c.recipient_id=%s AND c.last_sequence>c.recipient_read))"""
        params = (user['workspace_id'], user['id'], user['id'])
        cursor.execute('SELECT COUNT(*) AS total' + where, params)
        count = cursor.fetchone()['total']
        latest = None
        if count:
            cursor.execute("SELECT c.id,c.last_sequence,c.updated_at" + where + """ AND EXISTS (
                SELECT 1 FROM collaboration_conversation_messages m WHERE m.conversation_id=c.id
                AND m.sequence_no=c.last_sequence AND (m.author_id IS NULL OR m.author_id<>%s))
                ORDER BY c.updated_at DESC,c.id DESC LIMIT 1""", (*params, user['id']))
            latest = cursor.fetchone()
        return {'unread': count, 'latest': latest}


def listing(user, offset, query):
    with session(user) as cursor:
        cursor.execute("""SELECT c.id,c.title,c.updated_at,c.recipient_id,c.requester_id,
            COALESCE(NULLIF(e.name,''),u.username) AS partner_name,
            m.content AS latest_message,
            (c.last_sequence > CASE WHEN c.recipient_id=%s THEN c.recipient_read ELSE c.requester_read END) AS unread
            FROM collaboration_conversations c
            JOIN users u ON u.id=CASE WHEN c.requester_id=%s THEN c.recipient_id ELSE c.requester_id END
            LEFT JOIN employees e ON e.user_id=u.id
            LEFT JOIN collaboration_conversation_messages m ON m.conversation_id=c.id AND m.sequence_no=c.last_sequence
            WHERE c.workspace_id=%s AND (c.requester_id=%s OR c.recipient_id=%s)
            AND (c.title LIKE %s OR u.username LIKE %s OR e.name LIKE %s)
            ORDER BY c.updated_at DESC,c.id DESC LIMIT 51 OFFSET %s""",
            (user['id'], user['id'], user['workspace_id'], user['id'], user['id'],
             *(['%' + query + '%'] * 3), offset))
        rows = cursor.fetchall()
    return {'conversations': rows[:50], 'more': len(rows) > 50}


def tasks(cursor, identifier):
    cursor.execute("""SELECT t.id,t.title,t.description,t.priority,t.category,t.milestone_id,t.revision,t.progress_note,t.progress_percent,t.updated_at,t.progress_updated_at,
        m.status,m.planned_date,m.actual_date,m.description AS summary
        FROM collaboration_conversation_tasks t LEFT JOIN collaboration_milestones m ON m.id=t.milestone_id
        WHERE t.conversation_id=%s ORDER BY t.priority,t.position""", (identifier,))
    return cursor.fetchall()


def detail(user, identifier, before=None, after=None):
    with session(user) as cursor:
        current = room(cursor, user, identifier)
        people = member_names(cursor, (current['requester_id'], current['recipient_id']))
        cursor.execute("""SELECT id,sequence_no,author_id,kind,content,draft,applied_at,in_reply_to,created_at,mention_mode
            FROM collaboration_conversation_messages WHERE conversation_id=%s"""
            + (' AND sequence_no < %s' if before is not None else ' AND sequence_no > %s' if after is not None else '')
            + (' ORDER BY sequence_no ASC LIMIT 61' if after is not None else ' ORDER BY sequence_no DESC LIMIT 61'),
            (identifier, before if before is not None else after) if before is not None or after is not None else (identifier,))
        messages = cursor.fetchall()
        for message in messages:
            message['name'] = '小挚' if message['kind'] == 'assistant' else people.get(message['author_id'], '')
            message['draft'] = load_json(message['draft'])
        return {'id': identifier, 'title': current['title'], 'requester_id': current['requester_id'],
                'recipient_id': current['recipient_id'],
                'partner_name': people.get(current['requester_id'] if current['recipient_id'] == user['id'] else current['recipient_id'], ''),
                'tasks': tasks(cursor, identifier), 'messages': messages[:60] if after is not None else list(reversed(messages[:60])),
                'more': len(messages) > 60}


def mark_read(user, identifier, sequence):
    with session(user) as cursor:
        current = room(cursor, user, identifier, lock=True)
        column = receipt_column(current, user)
        cursor.execute(f'UPDATE collaboration_conversations SET {column}=GREATEST({column},%s) WHERE id=%s',
                       (min(sequence, current['last_sequence']), identifier))
    return {'ok': True}


def post(user, identifier, body):
    if body.mention_mode:
        allowed(user, 'ai:chat')
    with session(user) as cursor:
        current = room(cursor, user, identifier, lock=True)
        if body.mention_mode == 'progress':
            require_recipient(user, current)
        cursor.execute("""SELECT id,conversation_id,author_id,sequence_no,content,mention_mode FROM collaboration_conversation_messages
            WHERE id=%s""", (str(body.id),))
        existing = cursor.fetchone()
        if existing is not None:
            if (existing['conversation_id'], existing['author_id'], existing['content'], existing['mention_mode']) != (identifier, user['id'], body.content, body.mention_mode):
                raise AuthFailure('request_conflict', '此消息标识已用于其他内容。', 409)
            return {'id': existing['id'], 'sequence_no': existing['sequence_no']}
        return append_message(cursor, current, user['id'], str(body.id), 'human', body.content, mention_mode=body.mention_mode)


def mention_context(user, identifier, message_id):
    allowed(user, 'ai:chat')
    with session(user) as cursor:
        current = room(cursor, user, identifier)
        cursor.execute("""SELECT * FROM collaboration_conversation_messages
            WHERE conversation_id=%s AND id=%s AND author_id=%s AND kind='human'""",
            (identifier, message_id, user['id']))
        question = cursor.fetchone()
        if question is None or not question['mention_mode']:
            raise missing()
        cursor.execute('SELECT id,sequence_no FROM collaboration_conversation_messages WHERE in_reply_to=%s', (message_id,))
        existing = cursor.fetchone()
        if existing:
            return existing, None, None
        mode = question['mention_mode']
        if mode == 'progress':
            require_recipient(user, current)
        cursor.execute("""SELECT sequence_no,author_id,kind,content,created_at FROM collaboration_conversation_messages
            WHERE conversation_id=%s AND sequence_no<%s ORDER BY sequence_no DESC LIMIT 101""",
            (identifier, question['sequence_no']))
        previous = cursor.fetchall()
        people = member_names(cursor, (current['requester_id'], current['recipient_id']))
        history, size = [], 0
        for row in previous[:100]:
            size += len(row['content'])
            if size > 40000:
                break
            role = {'assistant': '小挚', 'system': '系统'}.get(row['kind'])
            if role is None:
                role = '发起人' if row['author_id'] == current['requester_id'] else '接收人'
            history.append({'作者': '小挚' if row['kind'] == 'assistant' else people.get(row['author_id'], ''),
                            '序号': row['sequence_no'], '参与方': role, '内容': row['content'],
                            '发送时间（北京时间）': datetime.fromtimestamp(row['created_at'] / 1000, ZoneInfo('Asia/Shanghai')).isoformat()})
        visible_tasks = [{key: value for key, value in task.items() if key not in ('planned_date', 'actual_date', 'updated_at')}
                         for task in tasks(cursor, identifier)]
        return None, mode, {'需求单': current['title'], '任务清单': visible_tasks,
                      '讨论': list(reversed(history)), '较早讨论未包含': len(history) < len(previous),
                      '提问时间（北京时间）': datetime.fromtimestamp(question['created_at'] / 1000, ZoneInfo('Asia/Shanghai')).isoformat(),
                      '当前问题': question['content'][4:]}


def reply(user, identifier, question_id, content, draft, *, publish=False):
    allowed(user, 'ai:chat')
    with session(user) as cursor:
        current = room(cursor, user, identifier, lock=True)
        cursor.execute('SELECT id,sequence_no FROM collaboration_conversation_messages WHERE in_reply_to=%s', (question_id,))
        existing = cursor.fetchone()
        if existing:
            return existing
        additions = [item for item in draft['items'] if 'title' in item] if publish and draft else []
        if additions:
            if current['recipient_id'] != user['id']:
                require_live(cursor, user, CREATE)
            dates = {item['task_id']: None for item in additions}
            apply_summary_items(cursor, user, current, additions, dates)
            content = f'已加入接收人的未完成列表，共 {len(additions)} 项。\n\n' + content
            remain = [item for item in draft['items'] if item['task_id'] not in dates]
            if remain:
                draft = {**draft, 'items': remain}
        message = append_message(cursor, current, user['id'], str(uuid.uuid4()), 'assistant', content, draft, question_id)
        if additions and not remain:
            cursor.execute('UPDATE collaboration_conversation_messages SET applied_at=%s WHERE id=%s', (timestamp(), message['id']))
        return message


def require_recipient(user, current):
    if current['recipient_id'] != user['id']:
        raise AuthFailure('forbidden', '只有需求接收人可以确认任务和更新进度。', 403)


def read_draft(cursor, identifier, message_id, kind):
    cursor.execute("""SELECT draft,applied_at FROM collaboration_conversation_messages
        WHERE conversation_id=%s AND id=%s AND kind='assistant'""", (identifier, message_id))
    message = cursor.fetchone()
    draft = load_json(message['draft']) if message else None
    if not draft or draft.get('type') != kind:
        raise missing()
    return message['applied_at'], draft


def apply_summary_items(cursor, user, current, items, dates):
    identifier = current['id']
    candidates = {item['task_id']: item for item in items}
    rows = {row['id']: row for row in tasks(cursor, identifier)}
    titles = {row['title'].strip().casefold() for row in rows.values()}
    receiver_id = current['recipient_id']
    owner = member_names(cursor, (current['requester_id'], receiver_id)).get(receiver_id, '')[:80]
    position = len(rows)
    for task_id, planned in dates.items():
        item = candidates[task_id]
        if 'title' in item:
            title = item['title'].strip().casefold()
            if title in titles:
                raise stale()
            cursor.execute("""INSERT INTO collaboration_conversation_tasks
                (id,conversation_id,title,description,priority,category,position) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                (task_id, identifier, item['title'], item['description'], item['priority'], item.get('category', ''), position))
            position += 1
            titles.add(title)
            row = {'title': item['title'], 'milestone_id': None, 'revision': 0}
        else:
            row = rows[task_id]
        if row['revision'] != item['revision']:
            raise stale()
        if row['milestone_id']:
            milestone = row['milestone_id']
            cursor.execute("""UPDATE collaboration_milestones SET description=%s,planned_date=COALESCE(%s,planned_date),revision=revision+1
                WHERE id=%s AND workspace_id=%s""", (item['description'], planned, milestone, user['workspace_id']))
        else:
            milestone = str(uuid.uuid4())
            cursor.execute("""INSERT INTO collaboration_milestones
                (id,workspace_id,title,description,status,planned_date,owner,author)
                VALUES (%s,%s,%s,%s,'pending',%s,%s,%s)""",
                (milestone, user['workspace_id'], row['title'], item['description'], planned, owner, author(user)))
        cursor.execute("""UPDATE collaboration_conversation_tasks SET milestone_id=%s,revision=revision+1,updated_at=%s
            WHERE id=%s""", (milestone, timestamp(), task_id))


def confirm_summary(user, identifier, message_id, dates):
    with session(user) as cursor:
        current = room(cursor, user, identifier, lock=True)
        require_recipient(user, current)
        applied, draft = read_draft(cursor, identifier, message_id, 'summary')
        if applied:
            return {'ok': True}
        if not dates.keys() <= {item['task_id'] for item in draft['items']}:
            raise AuthFailure('invalid_input', '只可确认这份草稿中的任务。', 422)
        apply_summary_items(cursor, user, current, draft['items'], dates)
        cursor.execute('UPDATE collaboration_conversation_messages SET applied_at=%s WHERE id=%s', (timestamp(), message_id))
        append_message(cursor, current, user['id'], str(uuid.uuid4()), 'system', f'{author(user)} 已确认 {len(dates)} 项任务加入任务进度。')
        return {'ok': True}


def update_progress(user, task_id, body, *, identifier=None, draft_id=None):
    with session(user) as cursor:
        if identifier is None:
            cursor.execute('SELECT conversation_id FROM collaboration_conversation_tasks WHERE id=%s', (task_id,))
            row = cursor.fetchone()
            if row is None:
                raise missing()
            identifier = row['conversation_id']
        current = room(cursor, user, identifier, lock=True)
        require_recipient(user, current)
        if draft_id:
            applied, draft = read_draft(cursor, identifier, draft_id, 'progress')
            if applied:
                return {'ok': True}
            from .conversation_schemas import Progress
            data = dict(draft['change'])
            task_id = data.pop('task_id')
            body = Progress.model_validate(data)
        row = next((item for item in tasks(cursor, identifier) if item['id'] == task_id), None)
        if not row or not row['milestone_id']:
            raise AuthFailure('task_not_confirmed', '这项任务还没有确认加入任务进度。', 409)
        if row['revision'] != body.revision:
            raise stale()
        planned = body.planned_date or row['planned_date']
        percent = body.percent if body.percent is not None else min(row['progress_percent'], 99)
        if body.status == 'done':
            percent = 100
        actual = None
        if body.status == 'done':
            actual = body.actual_date or row['actual_date'] or datetime.now(ZoneInfo('Asia/Shanghai')).date()
        cursor.execute("""UPDATE collaboration_milestones SET status=%s,planned_date=%s,actual_date=%s,revision=revision+1
            WHERE id=%s AND workspace_id=%s""", (body.status, planned, actual, row['milestone_id'], user['workspace_id']))
        now = timestamp()
        changed = (body.status, percent, body.note) != (row['status'], row['progress_percent'], row['progress_note'] or '')
        progress_updated_at = now if changed else row['progress_updated_at']
        cursor.execute("""UPDATE collaboration_conversation_tasks SET progress_note=%s,progress_percent=%s,updated_at=%s,
            progress_updated_at=%s,revision=revision+1 WHERE id=%s""", (body.note, percent, now, progress_updated_at, task_id))
        if draft_id:
            cursor.execute('UPDATE collaboration_conversation_messages SET applied_at=%s WHERE id=%s', (timestamp(), draft_id))
        label = {'pending': '待定', 'in_progress': '进行中', 'done': '完成', 'frozen': '冻结'}[body.status]
        text = f'{author(user)} 将「{row["title"]}」更新为{label}（{percent}%）。'
        if body.note:
            text += '\n\n' + body.note
        append_message(cursor, current, user['id'], str(uuid.uuid4()), 'system', text)
        return {'ok': True, 'conversation_id': identifier, 'task_id': task_id, 'revision': body.revision + 1,
                'status': body.status, 'percent': percent, 'progress_updated_at': progress_updated_at}


def set_priority(user, identifier, task_id, body):
    from .conversation_schemas import TaskEdit
    return edit_task(user, task_id, TaskEdit(revision=body.revision, priority=body.priority), identifier=identifier)


def edit_task(user, task_id, body, *, identifier=None):
    with session(user) as cursor:
        require_live(cursor, user, READ)
        if identifier is None:
            cursor.execute('SELECT conversation_id FROM collaboration_conversation_tasks WHERE id=%s', (task_id,))
            row = cursor.fetchone()
            if row is None:
                raise missing()
            identifier = row['conversation_id']
        current = room(cursor, user, identifier, lock=True)
        if current['requester_id'] != user['id'] and (body.title is not None or body.description is not None):
            raise AuthFailure('forbidden', '只有发起人能修改这项任务的标题或内容。', 403)
        row = next((item for item in tasks(cursor, identifier) if item['id'] == task_id), None)
        if row is None:
            raise missing()
        if row['revision'] != body.revision:
            raise stale()
        fields = {key: getattr(body, key) for key in ('title', 'description', 'priority', 'category') if getattr(body, key) is not None}
        values = {key: fields.get(key, row[key]) for key in ('title', 'description', 'priority', 'category')}
        cursor.execute("""UPDATE collaboration_conversation_tasks SET title=%s,description=%s,priority=%s,category=%s,updated_at=%s,revision=revision+1
            WHERE conversation_id=%s AND id=%s AND revision=%s""",
            (values['title'], values['description'], values['priority'], values['category'], timestamp(), identifier, task_id, body.revision))
        if cursor.rowcount != 1:
            raise stale()
        if row['milestone_id'] and fields.keys() & {'title', 'description'}:
            cursor.execute("""UPDATE collaboration_milestones SET title=COALESCE(%s,title),description=COALESCE(%s,description),revision=revision+1
                WHERE workspace_id=%s AND id=%s""", (fields.get('title'), fields.get('description'), user['workspace_id'], row['milestone_id']))
        labels = {'title': '标题', 'description': '内容', 'priority': f'优先级（T{values["priority"]}）',
                  'category': f'分类（{values["category"] or "未分类"}）'}
        append_message(cursor, current, user['id'], str(uuid.uuid4()), 'system',
                       f'{author(user)} 修改了任务「{values["title"]}」的' + '、'.join(labels[key] for key in fields) + '。')
        return {'ok': True, 'task': {'id': task_id, 'conversation_id': identifier, 'revision': body.revision + 1,
                                     **values, 'priority': f'T{values["priority"]}'}}


def my_progress(user, scope='received', person=None, state='all', query='', offset=0):
    selected = None
    if person:
        people = progress_people(user, person.strip())['people']
        accounts = [item for item in people if item['account'].casefold() == person.strip().casefold()]
        exact = accounts or [item for item in people if item['name'].casefold() == person.strip().casefold()]
        if len(exact) != 1:
            return {'people': exact or people, 'message': '请确认查询对象。' if people else '未找到可查看的接收人。'}
        selected = exact[0]['id']
    with session(user) as cursor:
        grants = require_live(cursor, user, READ)['permissions']
        where = ['c.workspace_id=%s']
        params = [user['workspace_id']]
        if selected is not None:
            where.append('c.recipient_id=%s')
            params.append(selected)
        if scope == 'requested' or selected is not None and selected != user['id'] and PROGRESS_READ not in grants:
            where.append('c.requester_id=%s')
            params.append(user['id'])
        elif selected is None:
            if scope == 'all':
                where.append('(c.requester_id=%s OR c.recipient_id=%s)')
                params.extend([user['id'], user['id']])
            else:
                where.append('c.recipient_id=%s')
                params.append(user['id'])
        if query:
            where.append('(t.title LIKE %s OR c.title LIKE %s OR t.category LIKE %s)')
            params.extend(['%' + query + '%'] * 3)
        joined = ''' FROM collaboration_conversations c JOIN collaboration_conversation_tasks t ON t.conversation_id=c.id
            LEFT JOIN collaboration_milestones m ON m.id=t.milestone_id
            JOIN users sender ON sender.id=c.requester_id JOIN users receiver ON receiver.id=c.recipient_id
            LEFT JOIN employees se ON se.user_id=sender.id LEFT JOIN employees employee_receiver ON employee_receiver.user_id=receiver.id
            WHERE ''' + ' AND '.join(where)
        cursor.execute("SELECT COUNT(*) AS total,COALESCE(SUM(m.status='done'),0) AS completed" + joined, params)
        counts = cursor.fetchone()
        status_filter = {'active': " AND (m.status IS NULL OR m.status<>'done')", 'done': " AND m.status='done'", 'all': ''}[state]
        cursor.execute("""SELECT c.id AS conversation_id,c.title AS conversation_title,t.id,t.title,t.description,t.priority,t.category,t.revision,
            COALESCE(m.status,'pending') AS status,t.progress_note,t.progress_percent,
            t.milestone_id IS NOT NULL AS confirmed,t.progress_updated_at,
            COALESCE(NULLIF(se.name,''),sender.username) AS requester_name,
            COALESCE(NULLIF(employee_receiver.name,''),receiver.username) AS recipient_name,c.requester_id=%s AS can_edit,
            %s IN (c.requester_id,c.recipient_id) AS can_edit_priority"""
            + joined + status_filter + ' ORDER BY t.priority,t.position,t.id LIMIT 51 OFFSET %s', [user['id'], user['id'], *params, offset])
        rows = cursor.fetchall()
        for row in rows:
            row['priority'] = f'T{row["priority"]}'
            row['confirmed'], row['can_edit'] = bool(row['confirmed']), bool(row['can_edit'])
            row['can_edit_priority'] = bool(row['can_edit_priority'])
        done = int(counts['completed'])
        return {'tasks': rows[:50], 'active': counts['total'] - done, 'done': done,
                'more': len(rows) > 50, 'next_offset': offset + 50 if len(rows) > 50 else None}


def progress_people(user, query):
    with session(user) as cursor:
        scope = ''
        args = [user['workspace_id'], '%' + query + '%', '%' + query + '%']
        if PROGRESS_READ not in user['permissions']:
            scope = """ AND (u.id=%s OR EXISTS (SELECT 1 FROM collaboration_conversations c
                WHERE c.workspace_id=u.workspace_id AND c.recipient_id=u.id AND c.requester_id=%s))"""
            args.extend([user['id'], user['id']])
        cursor.execute("""SELECT u.id, u.username AS account, COALESCE(NULLIF(e.name,''),u.username) AS name
            FROM users u LEFT JOIN employees e ON e.user_id=u.id
            WHERE u.workspace_id=%s AND (u.username LIKE %s OR e.name LIKE %s)""" + scope
            + ' ORDER BY u.username LIMIT 51', args)
        people = cursor.fetchall()
    return {'people': people[:50], 'more': len(people) > 50}


def progress_for(user, person, state, query, offset, category=None):
    with session(user) as cursor:
        cursor.execute('SELECT id FROM users WHERE workspace_id=%s AND id=%s', (user['workspace_id'], person))
        if cursor.fetchone() is None:
            raise missing()
        where = 'c.workspace_id=%s AND c.recipient_id=%s'
        args = [user['workspace_id'], person]
        if person != user['id'] and PROGRESS_READ not in user['permissions']:
            where += ' AND c.requester_id=%s'
            args.append(user['id'])
        joined = ''' FROM collaboration_conversations c
            JOIN collaboration_conversation_tasks t ON t.conversation_id=c.id
            JOIN collaboration_milestones m ON m.id=t.milestone_id WHERE ''' + where
        cursor.execute('SELECT MIN(t.category) AS category' + joined + ' GROUP BY CAST(t.category AS BINARY) ORDER BY category', args)
        categories = [row['category'] for row in cursor.fetchall()]
        if category is not None:
            joined += ' AND CAST(t.category AS BINARY)=CAST(%s AS BINARY)'
            args.append(category)
        cursor.execute("SELECT COUNT(*) AS total,COALESCE(SUM(m.status='done'),0) AS completed" + joined, args)
        counts = cursor.fetchone()
        clause, sort = ("m.status='done'", "t.priority,t.progress_updated_at DESC,t.id") if state == 'done' else (
            "m.status<>'done'", "t.priority,t.position,t.id")
        match = '%' + query + '%'
        cursor.execute("""SELECT t.id,t.title,t.priority,t.category,t.revision,t.progress_note,t.progress_percent,t.updated_at,t.progress_updated_at,
            m.status,m.planned_date,m.actual_date,m.description AS summary,c.title AS request_title,
            CASE WHEN c.requester_id=%s OR c.recipient_id=%s THEN c.id END AS conversation_id""" + joined
            + f""" AND {clause} AND (t.title LIKE %s OR c.title LIKE %s OR t.category LIKE %s)
            ORDER BY MIN(t.priority) OVER (PARTITION BY CAST(t.category AS BINARY)),
                CAST(t.category AS BINARY),{sort} LIMIT 26 OFFSET %s""",
            [user['id'], user['id'], *args, match, match, match, offset])
        rows = cursor.fetchall()
    return {'tasks': rows[:25], 'categories': categories, 'more': len(rows) > 25,
            'active': counts['total'] - int(counts['completed']), 'done': int(counts['completed'])}
