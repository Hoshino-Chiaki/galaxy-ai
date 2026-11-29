import asyncio
import copy
import json
import time
from unittest.mock import AsyncMock

import pytest

from xingxu.auth import AuthFailure
from xingxu.feishu.service import owner_key
from xingxu.feishu.meeting_replies import MeetingReplies,WAKE,utterances
from test_feishu_bot import env

MEETING='7712675433610939403'


@pytest.mark.parametrize('text,matched',[
    ('小挚，能听到我吗？',True),('那个小智，你。',True),('At小智，能够回复我说话吗？',True),
    ('小志帮我查一下',True),('挚 AI 你好',True),('会议讨论了小挚的能力',False),
    ('他刚刚说小智可以回答',False),('会议结束',False)])
def test_only_explicit_address_at_sentence_start_wakes_ai(text,matched):
    assert bool(WAKE.match(text)) is matched


def setup(env,monkeypatch):
    app,logged,config,_,_=env;bot=app.state.feishu_bot
    owner=logged[0]['user'];_,record=app.state.feishu._snapshot(owner)
    with app.state.feishu.repo.transaction() as state:
        state['connections'][owner_key(owner)]['meetings']={MEETING:{
            'open_id':record['identity']['open_id'],'grant_id':record['grant_id'],
            'joined_at':int(time.time()),'meeting_no':'200402426'}}
    listener=bot.meeting_replies
    source=next(iter(listener.sources().values()))
    monkeypatch.setattr(app.state.feishu.application,'token',AsyncMock(return_value={
        'access_token':'application-secret','scope_known':True,'scope':'vc:meeting.message:write'}))
    monkeypatch.setattr(app.state.feishu.application,'_request',AsyncMock(return_value=(200,{'code':0})))
    return app,logged,config,listener,source


def row(speaker='owner',text='小挚，回复我',key='sentence-1',at=None):
    return {'id':'ou_'+speaker+':'+key,'open_id':'ou_'+speaker,'name':speaker,'text':text,'at':at or time.time()}


def event(speaker='owner',text='小挚，回复我',key='sentence-1',at=None):
    return {'event_id':'evt-'+key,'event_type':'transcript_received','payload':{
        'transcript_received_items':[{'speaker':{'id':'ou_'+speaker,'user_type':1,'user_name':speaker},
            'sentence_id':key,'text':text,'end_time_ms':str(int((at or time.time())*1000))}]}}


async def drain(listener):
    while listener.turns:await asyncio.gather(*(t for t,_ in list(listener.turns.values())))


def test_actual_speaker_permissions_and_identity_are_used_not_inviter(env,monkeypatch):
    app,logged,_,listener,source=setup(env,monkeypatch)
    # Give the second employee only the capabilities needed to exercise the voice entry.
    original=app.state.auth._public
    monkeypatch.setattr(app.state.auth,'_public',lambda raw:{**original(raw),'permissions':list(set(original(raw)['permissions'])|
        {'feishu:write','feishu:create','feishu:read','feishu:chat'})})
    seen=[]
    async def send(user,body,**kwargs):
        seen.append((user,body,kwargs));assert app.state.auth.identity(kwargs['session_token'])['user']['id']==logged[1]['user']['id']
        return {'conversation':{'id':'meeting-user-conversation','messages':[{'content':'可以，我收到了你的发言。'}]}}
    monkeypatch.setattr(app.state.ai,'send',send)
    async def scenario():
        listener.enqueue(source,row('employee'),'回复我')
        await drain(listener)
        assert len(seen)==1 and seen[0][0]['id']==logged[1]['user']['id']
        assert seen[0][2]['entry_point']=='feishu'
        sent=app.state.feishu.application._request.call_args
        assert sent.args[0:2]==('POST','https://open.feishu.cn/open-apis/vc/v1/bots/message')
        assert sent.kwargs['json']['meeting_id']==MEETING
        assert sent.kwargs['json']['content']=='可以，我收到了你的发言。'
        with pytest.raises(AuthFailure):app.state.auth.identity(seen[0][2]['session_token'])
        await app.state.feishu_bot.close();await app.state.clawbot.close()
    asyncio.run(scenario())


def test_duplicate_sentence_never_runs_twice_even_after_restart(env,monkeypatch):
    app,_,_,listener,source=setup(env,monkeypatch)
    monkeypatch.setattr(app.state.ai,'send',AsyncMock(return_value={'conversation':{'id':'meeting-chat','messages':[{'content':'回复完成'}]}}))
    async def scenario():
        listener.enqueue(source,row(),'回复我');listener.enqueue(source,row(),'回复我')
        await drain(listener)
        app.state.ai.send.assert_awaited_once()
        fresh=MeetingReplies(app.state.feishu_bot)
        fresh.enqueue(source,row(),'回复我');await drain(fresh)
        app.state.ai.send.assert_awaited_once()
        await fresh.close();await app.state.feishu_bot.close();await app.state.clawbot.close()
    asyncio.run(scenario())


def test_unbound_or_unprivileged_speaker_cannot_use_owners_permissions(env,monkeypatch):
    app,_,_,listener,source=setup(env,monkeypatch)
    monkeypatch.setattr(app.state.ai,'send',AsyncMock())
    async def scenario():
        listener.enqueue(source,row('unknown'),'查财务')
        original=app.state.auth._public
        monkeypatch.setattr(app.state.auth,'_public',lambda raw:{**original(raw),'permissions':[]})
        listener.enqueue(source,row(),'查财务')
        assert not listener.turns
        app.state.ai.send.assert_not_awaited()
        await app.state.feishu_bot.close();await app.state.clawbot.close()
    asyncio.run(scenario())


def test_revoked_binding_during_model_call_prevents_meeting_reply(env,monkeypatch):
    app,logged,_,listener,source=setup(env,monkeypatch)
    async def send(user,body,**kwargs):
        with app.state.feishu.repo.transaction() as state:state['connections'][owner_key(logged[0]['user'])]['grant_id']='changed'
        return {'conversation':{'id':'meeting-chat','messages':[{'content':'must not escape'}]}}
    monkeypatch.setattr(app.state.ai,'send',send)
    async def scenario():
        listener.enqueue(source,row(),'查询');await drain(listener)
        app.state.feishu.application._request.assert_not_awaited()
        with listener.bot.store.transaction(source['workspace'],source['app']['app_id'],False) as state:
            assert next(iter(state['meeting_replies'].values()))['status']=='failed'
        await app.state.feishu_bot.close();await app.state.clawbot.close()
    asyncio.run(scenario())


def test_missing_message_scope_does_not_spend_ai_tokens(env,monkeypatch):
    app,_,_,listener,source=setup(env,monkeypatch)
    app.state.feishu.application.token=AsyncMock(return_value={'access_token':'secret','scope_known':True,'scope':'vc:meeting.bot.join:write'})
    app.state.ai.send=AsyncMock()
    async def scenario():
        listener.enqueue(source,row(),'回复我');await drain(listener)
        app.state.ai.send.assert_not_awaited()
        assert app.state.feishu.application.token.await_count==2
        app.state.feishu.application._request.assert_not_awaited()
        await app.state.feishu_bot.close();await app.state.clawbot.close()
    asyncio.run(scenario())


def test_bot_echo_and_missing_speaker_never_become_user_requests():
    e=event();assert len(utterances({'events':[e]}))==1
    e['payload']['transcript_received_items'][0]['speaker']['user_type']=10
    assert utterances({'events':[e]})==[]
    e['payload']['transcript_received_items'][0]['speaker']={}
    assert utterances({'events':[e]})==[]


def test_disconnect_cancels_inflight_model_and_never_sends_late_reply(env,monkeypatch):
    app,logged,_,listener,source=setup(env,monkeypatch)
    async def scenario():
        started=asyncio.Event()
        async def send(*args,**kwargs):started.set();await asyncio.Event().wait()
        monkeypatch.setattr(app.state.ai,'send',send)
        listener.enqueue(source,row(),'回复我')
        await asyncio.wait_for(started.wait(),3)
        await listener.disconnect(logged[0]['user'])
        app.state.feishu.application._request.assert_not_awaited()
        with listener.bot.store.transaction(source['workspace'],source['app']['app_id'],False) as state:
            assert next(iter(state['meeting_replies'].values()))['status']=='interrupted'
        await app.state.feishu_bot.close();await app.state.clawbot.close()
    asyncio.run(scenario())
def test_poll_skips_baseline_reads_new_split_question_and_stops_after_leave(env,monkeypatch):
    app,_,_,listener,source=setup(env,monkeypatch)
    now=time.time()
    baseline=event(text='小挚，历史请求不要执行',key='history',at=now-60)
    first=event(text='那个小智，你。',key='wake',at=now-5)
    follow=event(text='能够回复我说话吗？',key='question',at=now-3)
    def response(events,token):return {'ok':True,'data':{'meeting':{'id':MEETING,'status':'ongoing'},'events':events,'page_token':token,'has_more':False}}
    left={'event_type':'participant_left','payload':{'participant_left_items':[{'participant':{'id':'ou_fixture_bot'}}]}}
    app.state.ai.dispatcher._feishu_run=AsyncMock(side_effect=[response([baseline],'cursor1'),response([first,follow],'cursor2'),response([first,follow],'cursor3'),response([left],'cursor4')])
    calls=[];monkeypatch.setattr(listener,'enqueue',lambda src,r,q:calls.append((src,r,q)))
    sleep=asyncio.sleep
    async def fast_sleep(_):await sleep(0)
    monkeypatch.setattr('xingxu.feishu.meeting_replies.asyncio.sleep',fast_sleep)
    async def scenario():
        key=next(iter(listener.sources()))
        await listener.poll(key,source)
        assert len(calls)==1 and calls[0][2]=='你。能够回复我说话吗？'
        assert key in listener.closed
        args=app.state.ai.dispatcher._feishu_run.call_args_list[1].args[2]
        assert json.loads(args[3])['options']['page-token']=='cursor1'
        await app.state.feishu_bot.close();await app.state.clawbot.close()
    asyncio.run(scenario())


def test_idle_cursor_response_keeps_listener_alive_and_preserves_cursor(env,monkeypatch):
    app,_,_,listener,source=setup(env,monkeypatch)
    def response(events,token):return {'ok':True,'data':{'meeting':{'id':MEETING,'status':'ongoing'},'events':events,'page_token':token,'has_more':False}}
    idle={'ok':True,'data':{'meeting':{'status':'unknown'},'identity':None,'events':None,'has_more':False}}
    left={'event_type':'participant_left','payload':{'participant_left_items':[{'participant':{'id':'ou_fixture_bot'}}]}}
    app.state.ai.dispatcher._feishu_run=AsyncMock(side_effect=[response([],'cursor1'),idle,
        response([event(at=time.time()-3)],'cursor2'),response([left],'cursor3')])
    calls=[];monkeypatch.setattr(listener,'enqueue',lambda src,r,q:calls.append(q))
    sleep=asyncio.sleep
    async def fast_sleep(_):await sleep(0)
    monkeypatch.setattr('xingxu.feishu.meeting_replies.asyncio.sleep',fast_sleep)
    async def scenario():
        await listener.poll(next(iter(listener.sources())),source)
        assert calls==['回复我']
        assert app.state.ai.dispatcher._feishu_run.await_count==4
        for index in (1,2):
            args=app.state.ai.dispatcher._feishu_run.call_args_list[index].args[2]
            assert json.loads(args[3])['options']['page-token']=='cursor1'
        await app.state.feishu_bot.close();await app.state.clawbot.close()
    asyncio.run(scenario())


def test_wrong_meeting_id_is_still_rejected(env,monkeypatch):
    app,_,_,listener,source=setup(env,monkeypatch)
    app.state.ai.dispatcher._feishu_run=AsyncMock(return_value={'ok':True,'data':{
        'meeting':{'id':'other-meeting'},'events':[event()],'has_more':False}})
    calls=[];monkeypatch.setattr(listener,'enqueue',lambda *args:calls.append(args))
    async def scenario():
        await listener.poll(next(iter(listener.sources())),source)
        assert calls==[]
        assert app.state.ai.dispatcher._feishu_run.await_count==1
        await app.state.feishu_bot.close();await app.state.clawbot.close()
    asyncio.run(scenario())


def chat_event(text='@小挚 我是谁',key='message-1',at=None,speaker='owner'):
    return {'event_id':'evt-'+key,'event_type':'chat_received','payload':{'chat_received_items':[{
        'message_id':key,'message_type':1,'content':text,'send_time':str(int((at or time.time())*1000)),
        'operator':{'id':'ou_'+speaker,'user_name':speaker,'user_type':1}}]}}


@pytest.mark.parametrize('text,expected',[
    ('@小挚 我是谁',['我是谁']),('@小挚我是谁',['我是谁']),('@小挚，查一下',['查一下']),
    ('小挚 我是谁',[]),('@小智 我是谁',[]),('at小挚 我是谁',[]),
    ('讨论一下@小挚的功能',[]),('@小挚',[])])
def test_meeting_text_requires_exact_mention_and_does_not_replay_or_duplicate(env,monkeypatch,text,expected):
    app,_,_,listener,source=setup(env,monkeypatch)
    def response(events,token):return {'ok':True,'data':{'meeting':{'id':MEETING,'status':'ongoing'},'events':events,'page_token':token,'has_more':False}}
    history=chat_event(key='historical')
    current=chat_event(text=text)
    ordinary=chat_event(text='这是普通消息，不应拼到上个问题',key='ordinary')
    echo=chat_event(text='@小挚 机器人自己的消息',key='bot-echo')
    echo['payload']['chat_received_items'][0]['operator']['user_type']=10
    left={'event_type':'participant_left','payload':{'participant_left_items':[{'participant':{'id':'ou_fixture_bot'}}]}}
    app.state.ai.dispatcher._feishu_run=AsyncMock(side_effect=[response([history],'cursor1'),
        response([current,ordinary,echo],'cursor2'),response([current],'cursor3'),response([left],'cursor4')])
    calls=[];monkeypatch.setattr(listener,'enqueue',lambda src,r,q:calls.append((r,q)))
    sleep=asyncio.sleep
    async def fast_sleep(_):await sleep(0)
    monkeypatch.setattr('xingxu.feishu.meeting_replies.asyncio.sleep',fast_sleep)
    async def scenario():
        await listener.poll(next(iter(listener.sources())),source)
        assert [q for _,q in calls]==expected
        if calls:assert calls[0][0]['open_id']=='ou_owner' and calls[0][0]['kind']=='chat'
        await app.state.feishu_bot.close();await app.state.clawbot.close()
    asyncio.run(scenario())


def test_chat_message_runs_existing_ai_and_sends_back_to_same_meeting(env,monkeypatch):
    app,_,_,listener,source=setup(env,monkeypatch)
    app.state.ai.send=AsyncMock(return_value={'conversation':{'id':'meeting-chat','messages':[{'content':'你是当前账号对应的员工。'}]}})
    async def scenario():
        actual=utterances({'events':[chat_event()]})[0]
        listener.enqueue(source,actual,'我是谁');await drain(listener)
        body=app.state.ai.send.call_args.args[1]
        assert '@小挚 发送的会议文字' in body.message
        assert '语音转写' not in body.message
        assert app.state.feishu.application._request.call_args.kwargs['json']['meeting_id']==MEETING
        await app.state.feishu_bot.close();await app.state.clawbot.close()
    asyncio.run(scenario())
