import asyncio
import json

from jsonschema import Draft202012Validator
from pydantic import ValidationError

from galaxy_cli.tools.collaboration.progress import INPUT as PROGRESS_INPUT
from galaxy_cli.tools.collaboration.request import INPUT as REQUEST_INPUT
from ..auth import AuthFailure
from ..tool_context import DispatchDenied, strict_json
from . import conversations, meeting_tasks
from .conversation_schemas import Progress, RequestList, TaskEdit

PERMISSIONS = {'collaboration.request-create': {conversations.READ, conversations.CREATE},
               'collaboration.progress-update': {conversations.READ}}


def arguments(args):
    if args[0] in PERMISSIONS:
        args = [*args[0].split('.', 1), *args[1:]]
    if args[0] != 'collaboration':
        return None
    command = '.'.join(args[:2])
    if (command not in PERMISSIONS or len(args) not in (4, 6) or args[2] != '--input'
            or len(args) == 6 and args[4:] != ['--format', 'json']):
        raise DispatchDenied('invalid_arguments', '请使用 collaboration request-create 或 progress-update --input JSON。')
    try:
        body = strict_json(args[3])
        schema = REQUEST_INPUT if command == 'collaboration.request-create' else PROGRESS_INPUT
        if not Draft202012Validator(schema).is_valid(body):
            raise ValueError('Invalid arguments')
    except (ValueError, TypeError):
        raise DispatchDenied('invalid_arguments', '请按协作工具说明填写操作和参数。') from None
    return [*args[:2], '--input', json.dumps(body, ensure_ascii=False), '--format', 'json']


async def run(dispatcher, context, user, command, canonical):
    value = strict_json(canonical[3])
    action = value.pop('action')
    try:
        if command == 'collaboration.request-create':
            if action == 'targets':
                return await asyncio.to_thread(conversations.targets, user, value['query'].strip())
            if action == 'meeting-read':
                return await meeting_tasks.read(dispatcher, context, user, value['minute_token'])
            if action == 'meeting-create':
                minute_token = value.pop('minute_token')
                if minute_token not in context.meeting_sources:
                    raise DispatchDenied('meeting_source_required', '请在本轮先读取该飞书妙记的会议内容，再创建任务。')
                dispatcher._check_command(context, 'feishu.minutes', meeting_tasks.minutes_arguments(minute_token))
                body = RequestList.model_validate({**value, 'request_key': 'meeting'})
                return await asyncio.to_thread(conversations.create, user, body, meeting_token=minute_token)
            return await asyncio.to_thread(conversations.create, user, RequestList.model_validate(value))
        if action == 'list':
            return await asyncio.to_thread(conversations.my_progress, user, **value)
        task_id = value.pop('task_id')
        if action == 'edit':
            return await asyncio.to_thread(conversations.edit_task, user, task_id, TaskEdit.model_validate(value))
        return await asyncio.to_thread(conversations.update_progress, user, task_id, Progress.model_validate(value))
    except ValidationError:
        raise DispatchDenied('invalid_arguments', '请检查需求、日期、状态或进度参数。') from None
    except AuthFailure as error:
        raise DispatchDenied(error.code, error.message) from None
