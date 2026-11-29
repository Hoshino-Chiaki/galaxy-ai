"""A private, platform-delivered meeting card invokes the fixed join tool without AI."""
import json
import uuid

from galaxy_cli.registry import ToolError
from galaxy_cli.tools.feishu.meeting_join import normalize
from ..auth import AuthFailure
from ..channel_identity import issue_session
from ..tool_context import ExecutionContext


def invitation(message):
    try:
        value=json.loads(message['content'])
        if not isinstance(value,dict) or not isinstance(value.get('meet_number'),str):raise ValueError()
        if value.get('end_time') not in (None,'',0,'0'):
            raise AuthFailure('feishu_meeting_ended','这张会议卡片标记为已结束，请分享正在进行的会议。',409)
        return normalize({'meeting':value['meet_number']})
    except (ValueError,KeyError,TypeError,ToolError):
        raise AuthFailure('feishu_meeting_number_required','会议卡片没有唯一有效的九位会议号，请重新分享会议或提供会议号。',422) from None


async def join_shared_meeting(bot, workspace, app, message, user, raw):
    arguments=invitation(message)
    def guard():
        principal, active=bot.principal(workspace,app,message)
        if principal['id']!=user['id'] or active['auth_version']!=raw['auth_version']:
            raise AuthFailure('forbidden','账号绑定或安全设置已变化，会议操作已停止。',403)
        return principal
    guard()
    token=issue_session(bot.auth,user,raw)
    try:
        context=ExecutionContext(user['id'],user['workspace_id'],tuple(user['permissions']),str(uuid.uuid4()),token)
        call={'id':'meeting-'+message['message_id'],'type':'function','function':{
            'name':'galaxy_cli','arguments':json.dumps({'args':['feishu','meeting-join','--input',json.dumps(arguments)]})}}
        event=await bot.ai.dispatcher.execute(context,call)
        guard()
        result=event.get('result',{})
        if event.get('status')!='success' or result.get('ok') is not True:
            error=result.get('error') or {}
            code=error.get('upstream_code') or error.get('code')
            detail=error.get('message') or '入会工具未返回成功结果。'
            raise AuthFailure('feishu_meeting_join_failed',detail+(f'（错误码：{code}）' if code else ''),409)
        meeting=(result.get('data') or {}).get('meeting') or {}
        if not meeting.get('id'):
            raise AuthFailure('feishu_meeting_result_unknown','入会请求已返回，但缺少会议ID，无法确认状态，请核对会议，勿盲目重试。',502)
        await bot.reply(workspace,app,message,
            '机器人入会接口已成功返回。会议号：'+arguments['meeting']+'。如会议设置了等候室，请主持人放行。',guard)
    finally:
        bot.auth.logout(token)
