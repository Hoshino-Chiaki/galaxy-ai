"""Read saved conversations for the authenticated account."""
import json
from uuid import UUID

from galaxy_cli.registry import ToolError
from galaxy_cli.tools.chat import history

from .account_storage import scoped
from .auth import AuthFailure
from .tool_context import DispatchDenied, strict_json

CHAT_FIELDS = ('id', 'title', 'created_at', 'updated_at')
MESSAGE_LIMIT = 1500


def arguments(args):
    if args[0] == 'chat.history':
        args = ['chat', 'history', *args[1:]]
    if args[0] != 'chat':
        return None
    if (args[:2] != ['chat', 'history'] or len(args) not in (4, 6) or args[2] != '--input'
            or len(args) == 6 and args[4:] != ['--format', 'json']):
        raise DispatchDenied('invalid_arguments', '请使用 chat history --input JSON。')
    try:
        body = history.normalize(strict_json(args[3]))
    except (ValueError, TypeError, ToolError):
        raise DispatchDenied('invalid_arguments', '参数无效，请读取聊天记录工具说明。') from None
    return ['chat', 'history', '--input', json.dumps(body, ensure_ascii=False), '--format', 'json']


def _owned(conversation, user):
    return (conversation.get('user_id'), conversation.get('workspace_id')) == (user['id'], user['workspace_id'])


def _summary(conversation):
    return {key: conversation[key] for key in CHAT_FIELDS}


def _message(message, start=0):
    text = message.get('content') or ''
    end = start + MESSAGE_LIMIT
    return {key: message[key] for key in ('id', 'role', 'created_at')} | {
        'content': text[start:end], 'next_character_offset': end if end < len(text) else None,
    }


def _history(repository, user, body):
    action = body['action']
    identifier = str(UUID(body['conversation_id'])) if 'conversation_id' in body else None
    offset, limit = body.get('offset', 0), body.get('limit', 8)
    with scoped(repository, user, write=False, identifier=identifier) as state:
        conversations = state['conversations']
        if action == 'list':
            query = body.get('query', '').strip().casefold()
            records = sorted(
                (_summary(row) for row in conversations.values()
                 if _owned(row, user) and query in row['title'].casefold()),
                key=lambda row: (row['updated_at'], row['id']), reverse=True,
            )
            return {'conversations': records[offset:offset + limit],
                    'next_offset': offset + limit if offset + limit < len(records) else None}
        conversation = conversations.get(identifier)
        if conversation is None or not _owned(conversation, user):
            raise AuthFailure('not_found', '对话不存在。', 404)
        messages = [row for row in reversed(conversation['messages'])
                    if row.get('role') in ('user', 'assistant')]
        if action == 'message':
            message_id = str(UUID(body['message_id']))
            for row in messages:
                if row.get('id') == message_id:
                    return {'message': _message(row, body.get('character_offset', 0))}
            raise AuthFailure('not_found', '消息不存在。', 404)
        return {'conversation': _summary(conversation),
                'messages': [_message(row) for row in messages[offset:offset + limit]],
                'next_offset': offset + limit if offset + limit < len(messages) else None}


def run(dispatcher, context, command, canonical):
    user = dispatcher._check_command(context, command, canonical)
    if dispatcher.chat_history is None:
        raise DispatchDenied('chat_unavailable', '聊天记录暂不可用。')
    try:
        return _history(dispatcher.chat_history, user, strict_json(canonical[3]))
    except AuthFailure as error:
        raise DispatchDenied(error.code, error.message) from None
