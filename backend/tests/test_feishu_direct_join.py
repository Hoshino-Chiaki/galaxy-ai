import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from xingxu.auth import AuthFailure
from xingxu.feishu.meeting_messages import invitation
from xingxu.feishu.tools import arguments,permissions
from xingxu.tool_context import ExecutionContext
from xingxu.tool_cache import cacheable
from test_feishu import fixture
from test_feishu_attendance import ready
from test_feishu_meetings import enable,owned
from test_feishu_bot import env,event,drain


def test_convenience_tool_has_fixed_write_permissions_and_inline_ack():
    command=arguments(['feishu','meeting-join','--input','{"meeting":"269 720 860"}'])
    assert permissions('feishu.meeting-join',command)=={'feishu:write','feishu:update'}
    assert not cacheable('feishu.meeting-join',command)
    preview=arguments(['feishu','meeting-join','--input','{"meeting":"269720860","dry_run":true}'])
    assert permissions('feishu.meeting-join',preview)=={'feishu:read'}


def test_gateway_joins_and_records_ownership_in_one_tool_call(fixture,monkeypatch):
    app,service,user,_=ready(fixture,index=0);enable(service)
    dispatcher=app.state.ai.dispatcher
    async def run(args,user,**kwargs):
        assert args[:2]==['feishu','meeting-join']
        assert kwargs['credentials']['identity']=='application'
        assert kwargs['credentials']['meeting_target']=='269720860'
        return {'ok':True,'data':{'meeting':{'id':'7712650387051908360'}}}
    monkeypatch.setattr(dispatcher,'_run',AsyncMock(side_effect=run))
    session=fixture[1][0]
    ctx=ExecutionContext(user['id'],user['workspace_id'],tuple(user['permissions']),'direct-join',session['access_token'])
    call={'id':'one','type':'function','function':{'name':'galaxy_cli','arguments':json.dumps({'args':['feishu','meeting-join','--input','{"meeting":"269720860"}']})}}
    result=asyncio.run(dispatcher.execute(ctx,call))
    assert result['status']=='success',result
    assert result['result']['data']['meeting']['id']=='7712650387051908360'
    assert owned(service,user,'7712650387051908360')
    dispatcher._run.assert_awaited_once()


def test_private_video_chat_card_bypasses_ai_and_deduplicates_redelivery(env,monkeypatch):
    app,logged,config,ai_calls,replies=env
    bot=app.state.feishu_bot
    seen=[]
    async def execute(ctx,call):
        assert app.state.auth.identity(ctx.session_token)['user']['id']==logged[0]['user']['id']
        body=json.loads(call['function']['arguments'])
        assert body['args'][:2]==['feishu','meeting-join']
        assert json.loads(body['args'][3])=={'meeting':'269720860'}
        seen.append(ctx.session_token)
        return {'status':'success','result':{'ok':True,'data':{'meeting':{'id':'7712650387051908360'}}}}
    monkeypatch.setattr(app.state.ai.dispatcher,'execute',AsyncMock(side_effect=execute))
    async def scenario():
        incoming=event(config,'owner',message_type='video_chat',content=json.dumps({'topic':'测试会议','meet_number':'269720860','end_time':None}))
        assert bot.accept('default',config,incoming)
        assert bot.accept('default',config,incoming)
        await drain(bot)
        assert len(seen)==1 and ai_calls==[]
        assert '入会接口已成功返回' in replies[0][1]['content']
        with pytest.raises(AuthFailure):app.state.auth.identity(seen[0])
        with bot.store.transaction('default',config['app_id'],False) as state:
            assert state['messages'][incoming['message_id']]['status']=='completed'
        await bot.close();await app.state.clawbot.close()
    asyncio.run(scenario())


def test_failed_join_reports_real_error_and_never_calls_model(env,monkeypatch):
    app,_,config,ai_calls,replies=env;bot=app.state.feishu_bot
    monkeypatch.setattr(app.state.ai.dispatcher,'execute',AsyncMock(return_value={
        'status':'error','result':{'error':{'code':'feishu_api_121003','upstream_code':121003,'message':'no permission'}}}))
    async def scenario():
        incoming=event(config,'owner',message_type='video_chat',content='{"meet_number":"269720860"}')
        bot.accept('default',config,incoming);await drain(bot)
        assert ai_calls==[] and '121003' in replies[0][1]['content']
        assert '成功返回' not in replies[0][1]['content']
        await bot.close();await app.state.clawbot.close()
    asyncio.run(scenario())


def test_ended_card_cannot_trigger_a_join():
    with pytest.raises(AuthFailure) as error:invitation({'content':'{"meet_number":"269720860","end_time":"1795745884000"}'})
    assert error.value.code=='feishu_meeting_ended'
