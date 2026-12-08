"""AI announcement adapter; existing SQL service owns permissions and delivery."""
import asyncio
import json
import uuid

import pymysql
from galaxy_cli.registry import ToolError
from galaxy_cli.tools.message.notice import normalize
from ..auth import AuthFailure
from ..tool_context import DispatchDenied, strict_json
from .schemas import NoticeInput
from .service import MessageService


def arguments(args):
    if args[0] == 'message.notice': args = ['message', 'notice', *args[1:]]
    if args[:2] != ['message', 'notice']: return None
    if len(args) not in (4, 6) or args[2] != '--input' or len(args) == 6 and args[4:] != ['--format', 'json']:
        raise DispatchDenied('invalid_arguments', '请使用 message notice --input JSON。')
    try: body = normalize(strict_json(args[3]))
    except (ToolError, ValueError, TypeError) as error:
        raise DispatchDenied('invalid_arguments', error.message if isinstance(error, ToolError) else '公告参数必须是有效 JSON。') from None
    return ['message', 'notice', '--input', json.dumps(body, ensure_ascii=False), '--format', 'json']


def execute(service, actor, body):
    body = normalize(body)
    if body['action'] == 'departments': return service.departments(actor)
    if body['action'] == 'targets':
        return service.targets(actor, 'notice', q=body.get('query', ''), department_id=body.get('department_id'),
                               page=body.get('page', 1), page_size=body.get('page_size', 50))
    key = str(uuid.uuid5(uuid.NAMESPACE_URL, json.dumps(
        ['galaxy-notice-tool', actor['workspace_id'], actor['id'], body['request_key']])))
    response = service.send(actor, 'notice', NoticeInput(request_id=key, title=body['title'],
                            content=body['content'], audience=body['audience']))
    if response.get('deleted'):
        raise AuthFailure('message_deleted', '此发布标识对应的公告已删除，未重新发布。', 409)
    return {'published': True, 'notice_id': response['id'], 'kind': 'notice',
            'recipient_count': response['recipient_count'], 'request_key': body['request_key'],
            'request_reused': response['request_reused'], 'created_at_ms': response['created_at_ms'],
            'note': '公告已送达到同事的站内公告，不代表对方已读。'}


async def run(dispatcher, context, command, canonical):
    actor = dispatcher._check_command(context, command, canonical)
    body = normalize(strict_json(canonical[3]))
    task = asyncio.create_task(asyncio.to_thread(execute, MessageService(), actor, body))
    try: result = await asyncio.shield(task)
    except asyncio.CancelledError:
        try: await task
        except Exception: pass
        raise
    except AuthFailure as error:
        raise DispatchDenied(error.code, error.message) from None
    except pymysql.MySQLError:
        raise DispatchDenied('notice_result_unconfirmed', '公告结果未确认；发布重试必须沿用原 request_key，不能更换标识重复发布。') from None
    dispatcher._check_command(context, command, canonical)
    return result
