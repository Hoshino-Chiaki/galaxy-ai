"""Private-message tool adapter; no new sender or recipient permission model."""
import asyncio
import json
import uuid

import pymysql

from galaxy_cli.registry import ToolError
from galaxy_cli.tools.message.send import normalize
from ..auth import AuthFailure
from ..tool_context import DispatchDenied, strict_json
from .schemas import PrivateInput
from .service import MessageService


def arguments(args):
    if args[0]=='message.send':args=['message','send',*args[1:]]
    if args[0]!='message':return None
    if len(args) not in (4,6) or args[:3]!=['message','send','--input'] or len(args)==6 and args[4:]!=['--format','json']:
        raise DispatchDenied('invalid_arguments','请使用message send --input JSON。')
    try:body=normalize(strict_json(args[3]))
    except (ToolError,ValueError,TypeError) as error:
        raise DispatchDenied('invalid_arguments',error.message if isinstance(error,ToolError) else '私信输入必须是有效JSON。') from None
    return ['message','send','--input',json.dumps(body,ensure_ascii=False),'--format','json']


def feedback_content(actor, body, conversation_id):
    lines=['【Galaxy AI 功能缺失反馈】',
        '反馈账号：'+actor['username'], '业务场景：'+body['scenario'],
        '缺少能力：'+body['missing_capability'], '业务影响：'+body['impact']]
    if body.get('attempted_tools'):lines.append('已尝试工具：'+'、'.join(body['attempted_tools']))
    if body.get('error_code'):lines.append('实际错误码：'+body['error_code'])
    lines.extend(['来源会话：'+str(conversation_id),'用户已确认发送本条反馈。'])
    return '\n\n'.join(lines)


def execute(service, actor, body, conversation_id):
    normalize(body)
    if body['action']=='targets':
        return service.targets(actor,'private',q=body.get('query',''),page=body.get('page',1),page_size=body.get('page_size',50))
    feedback=body['action']=='report-missing'
    if feedback or 'recipient_account' in body:
        target=service.account_target(actor,'chiaki' if feedback else body['recipient_account'])
        recipient=target['user_id']
    else:
        recipient=body['recipient_user_id'];target={'user_id':recipient}
    content=feedback_content(actor,body,conversation_id) if feedback else body['content']
    key=str(uuid.uuid5(uuid.NAMESPACE_URL,json.dumps(['galaxy-private-tool',actor['workspace_id'],actor['id'],body['request_key']])))
    request=PrivateInput(request_id=key,recipient_user_id=recipient,content=content)
    response=service.send(actor,'private',request)
    if response.get('deleted'):
        raise AuthFailure('message_deleted','此发送标识对应的私信已删除，未重新发送。',409)
    return {'sent':True,'message_id':response['id'],'recipient':target,'kind':'private',
        'request_key':body['request_key'],'request_reused':response['request_reused'],
        'created_at_ms':response['created_at_ms'],'feedback':feedback,
        'note':'已保存到接收人的Galaxy站内私信，不代表对方已读。'}


async def run(dispatcher,context,command,canonical):
    actor=dispatcher._check_command(context,command,canonical)
    body=normalize(strict_json(canonical[3]))
    task=asyncio.create_task(asyncio.to_thread(execute,MessageService(),actor,body,context.conversation_id))
    try:
        result=await asyncio.shield(task)
    except asyncio.CancelledError:
        # A SQL write cannot be rolled back by cancelling its awaiting coroutine.
        # Reap it before releasing the tool slot; request_key protects later retries.
        try:await task
        except Exception:pass
        raise
    except AuthFailure as error:
        raise DispatchDenied(error.code,error.message) from None
    except pymysql.MySQLError:
        raise DispatchDenied('message_unavailable' if body['action']=='targets' else 'message_result_unconfirmed',
            '私信服务暂不可用。' if body['action']=='targets' else '私信发送结果未确认，请沿用原request_key重试，不要换标识重复发送。') from None
    dispatcher._check_command(context,command,canonical)
    return result
