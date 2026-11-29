import asyncio
import json
import uuid
from unittest.mock import AsyncMock

import pytest

from xingxu.auth import AuthFailure
from xingxu.executions import ExecutionJournal, CURRENT_TOOL, report_tool_progress
from xingxu.tools import ExecutionContext
from test_ai import setup, PROVIDER
from xingxu.ai import ChatInput, ProviderInput


def actor(name):return {'id':name,'workspace_id':'test','username':name,'permissions':['ai:chat']}

def cli_call():return {'id':str(uuid.uuid4()),'type':'function','function':{'name':'galaxy_cli','arguments':json.dumps({'args':['help']})}}


def test_journal_owner_isolation_restart_and_partial_results(tmp_path):
    journal=ExecutionJournal(tmp_path);user=actor('one');other=actor('two');request=uuid.uuid4()
    handle=journal.begin(user,request,uuid.uuid4(),'feishu')
    first=handle.queued('读取工具目录');handle.tool_state(first,'running',{'command':'galaxy-cli help'})
    handle.tool_finished(first,{'id':str(uuid.uuid4()),'command':'galaxy-cli help','status':'success','result':{'secret':'must-not-be-saved'}})
    second=handle.queued('处理聚水潭任务')
    assert journal.listing(other)['display']=='usage'
    with pytest.raises(AuthFailure):journal.detail(other,request)
    disk=(journal.directory(user)/(str(request)+'.jsonl')).read_text()
    assert 'must-not-be-saved' not in disk
    assert 'tool.finished' in disk # Written before the model completes or chat is saved.
    restarted=ExecutionJournal(tmp_path);detail=restarted.detail(user,request)
    assert detail['status']=='interrupted' and detail['partial_results'] is True
    assert detail['counts']['success']==1 and detail['counts']['interrupted']==1
    assert detail['error']['code']=='service_restarted'
    assert restarted.listing(user)['display']=='usage'
    assert restarted.detail(user,request)['seq']==detail['seq']


def test_progress_counters_are_scoped_parallel_and_events_are_pageable(tmp_path):
    journal=ExecutionJournal(tmp_path);user=actor('one');request=uuid.uuid4()
    handle=journal.begin(user,request,uuid.uuid4(),'desktop')
    a=handle.queued('first');b=handle.queued('second')
    token=CURRENT_TOOL.set((handle,a))
    try:report_tool_progress(page=2,total_pages=106,batch=1,total_batches=8,rows=100,unit='pages',secret='hidden',total=-1)
    finally:CURRENT_TOOL.reset(token)
    detail=journal.detail(user,request)
    assert len(detail['current_tools'])==2
    assert detail['tools'][0]['progress']=={'page':2,'total_pages':106,'batch':1,'total_batches':8,'rows':100,'unit':'pages'}
    assert detail['tools'][1]['progress'] is None
    page=journal.events(user,request,limit=2);assert page['has_more']
    next_page=journal.events(user,request,after=page['next_seq'],limit=20)
    assert all(e['seq']>page['next_seq'] for e in next_page['events'])
    handle.tool_finished(a,{'status':'success','result':{'partial':True,'error':{'code':'partial_response','message':'secret-password'}}})
    handle.tool_finished(b,{'status':'denied','result':{'error':{'code':'permission_denied','message':'other-secret'}}})
    handle.finish('completed')
    detail=journal.detail(user,request);assert detail['counts']['partial']==1 and detail['counts']['denied']==1
    assert detail['has_tool_errors'] and detail['partial_results']
    assert 'secret-password' not in json.dumps(journal.events(user,request))
    assert 'other-secret' not in json.dumps(detail)
    assert journal.listing(user)['display']=='usage'


def test_append_recovers_a_truncated_last_event_and_preserves_prior_attempt(tmp_path):
    journal=ExecutionJournal(tmp_path);user=actor('one');request=uuid.uuid4()
    handle=journal.begin(user,request,uuid.uuid4(),'desktop');handle.finish('completed')
    path=journal.directory(user)/(str(request)+'.jsonl')
    with path.open('ab') as stream:stream.write(b'{"truncated":')
    again=journal.begin(user,request,uuid.uuid4(),'clawbot')
    again.finish('completed')
    events=journal.events(user,request)['events']
    assert len([e for e in events if e['type']=='run.started'])==2
    assert journal.detail(user,request)['attempt']==2
    assert 'truncated' not in path.read_text()


def test_concurrent_tasks_keep_execution_display_until_all_end(tmp_path):
    journal=ExecutionJournal(tmp_path);user=actor('one')
    desktop=journal.begin(user,uuid.uuid4(),uuid.uuid4(),'desktop')
    wechat=journal.begin(user,uuid.uuid4(),uuid.uuid4(),'wechat')
    assert len(journal.listing(user)['active'])==2
    desktop.finish('completed')
    view=journal.listing(user)
    assert view['display']=='execution' and len(view['active'])==1
    assert view['active'][0]['entry_point']=='wechat'
    tool=wechat.queued('处理中');wechat.finish('interrupted','execution_interrupted',layer='service')
    assert journal.detail(user,wechat.state['request_id'])['counts']['interrupted']==1
    assert journal.listing(user)['display']=='usage'


def test_lost_index_write_does_not_leave_a_running_task(tmp_path,monkeypatch):
    journal=ExecutionJournal(tmp_path);user=actor('one');request=uuid.uuid4()
    handle=journal.begin(user,request,uuid.uuid4(),'desktop')
    original=journal._index
    def failure(*args):raise OSError('fixture disk failure')
    monkeypatch.setattr(journal,'_index',failure)
    with pytest.raises(OSError):handle.finish('completed')
    assert not journal.active
    monkeypatch.setattr(journal,'_index',original)
    assert journal.detail(user,request)['status']=='completed'
    assert journal.listing(user)['display']=='usage'


@pytest.mark.parametrize('entry_point',['desktop','clawbot','feishu','schedule'])
def test_real_ai_tool_pipeline_reports_before_completion_and_links_history(setup,monkeypatch,entry_point):
    app,client,headers,other_headers,_=setup;ai=app.state.ai
    ai.save_provider(ProviderInput(**PROVIDER));user=app.state.auth.identity(headers['Authorization'][7:])['user']
    async def scenario():
        entered=asyncio.Event();release=asyncio.Event();call=cli_call()
        model=AsyncMock(side_effect=[({'role':'assistant','content':'','tool_calls':[call]}, {}, ''),({'role':'assistant','content':'完成'}, {}, '')])
        monkeypatch.setattr(ai,'_model_message',model)
        async def execute(*args,**kwargs):
            report_tool_progress(current=1,total=2,unit='items');entered.set();await release.wait()
            return {'data':[]}
        monkeypatch.setattr(ai.dispatcher,'_run',execute)
        request=uuid.uuid4();task=asyncio.create_task(ai.send(user,ChatInput(message='fixture-secret-prompt',request_id=request),
            session_token=headers['Authorization'][7:],entry_point=entry_point))
        await asyncio.wait_for(entered.wait(),3)
        listing=ai.executions.listing(user)
        assert listing['display']=='execution' and listing['active'][0]['entry_point']==entry_point
        current=listing['active'][0]['current_tools'][0]
        assert current['status']=='running' and current['command']=='galaxy-cli help'
        assert current['progress']['current']==1
        assert 'fixture-secret-prompt' not in json.dumps(ai.executions.events(user,request))
        release.set();result=await task
        assert result['conversation']['messages'][-1]['execution_id']==str(request)
        summary=ai.executions.detail(user,request)
        assert summary['status']=='completed' and summary['counts']['success']==1
        assert summary['model_calls']==2 and not summary['current_tools']
        assert ai.executions.listing(user)['display']=='usage'
    asyncio.run(scenario())
    assert client.get('/api/v1/chat/executions').status_code==401
    own=client.get('/api/v1/chat/executions',headers=headers).json()
    assert own['recent'][0]['entry_point']==entry_point
    identifier=own['recent'][0]['request_id']
    assert client.get('/api/v1/chat/executions/'+identifier,headers=other_headers).status_code==404
    assert client.get('/api/v1/chat/executions/'+identifier+'/events',headers=other_headers).status_code==404
    assert client.get('/api/v1/chat/executions',headers=other_headers).json()['recent']==[]
    replay=client.get('/api/v1/chat/executions/'+identifier+'/events?limit=2',headers=headers).json()
    assert len(replay['events'])==2 and replay['has_more']


def test_cancellation_marks_tools_and_restores_usage_mode(setup,monkeypatch):
    app,_,headers,_,_=setup;ai=app.state.ai;ai.save_provider(ProviderInput(**PROVIDER))
    user=app.state.auth.identity(headers['Authorization'][7:])['user']
    async def scenario():
        entered=asyncio.Event()
        monkeypatch.setattr(ai,'_model_message',AsyncMock(return_value=({'role':'assistant','tool_calls':[cli_call()]},{},'')))
        async def blocked(*args,**kwargs):entered.set();await asyncio.Event().wait()
        monkeypatch.setattr(ai.dispatcher,'_run',blocked)
        request=uuid.uuid4();task=asyncio.create_task(ai.send(user,ChatInput(message='cancel',request_id=request),session_token=headers['Authorization'][7:]))
        await asyncio.wait_for(entered.wait(),3);await ai.cancel(user,request);await task
        state=ai.executions.detail(user,request)
        assert state['status']=='cancelled' and state['counts']['cancelled']==1
        assert not state['current_tools'] and ai.executions.listing(user)['display']=='usage'
    asyncio.run(scenario())


def test_dsh_failure_preserves_successful_tool_and_runtime_error_separately(setup,monkeypatch):
    app,_,headers,_,_=setup;ai=app.state.ai;ai.save_provider(ProviderInput(**PROVIDER));ai.runtime_name='dsh'
    user=app.state.auth.identity(headers['Authorization'][7:])['user']
    from xingxu.dsh_runtime import DshTurn
    async def broken(self,*args,**kwargs):
        self.events.append(await self.ai.dispatcher.execute(self.context,cli_call()))
        raise AuthFailure('dsh_turn_incomplete','fixture runtime error',502)
    monkeypatch.setattr(DshTurn,'execute',broken)
    monkeypatch.setattr(ai.dispatcher,'_run',AsyncMock(return_value={'data':[]}))
    request=uuid.uuid4()
    response=asyncio.run(ai.send(user,ChatInput(message='test runtime',request_id=request),session_token=headers['Authorization'][7:]))
    assert 'execution_error' in response['conversation']['messages'][-1]
    state=ai.executions.detail(user,request)
    assert state['status']=='failed' and state['counts']['success']==1
    assert state['error']['code']=='dsh_turn_incomplete' and state['error']['layer']=='runtime'
    assert state['partial_results']


def test_chat_storage_failure_keeps_durable_completed_tool_evidence(setup,monkeypatch):
    app,_,headers,_,_=setup;ai=app.state.ai;ai.save_provider(ProviderInput(**PROVIDER))
    user=app.state.auth.identity(headers['Authorization'][7:])['user']
    monkeypatch.setattr(ai,'_model_message',AsyncMock(side_effect=[({'role':'assistant','tool_calls':[cli_call()]},{},''),({'role':'assistant','content':'ok'},{},'')]))
    monkeypatch.setattr(ai.dispatcher,'_run',AsyncMock(return_value={'data':[]}))
    import xingxu.ai as module
    original=module.scoped
    def fail_save(repository,*args,**kwargs):
        if repository is ai.chats and kwargs.get('write',True):raise AuthFailure('database_unavailable','private SQL',503)
        return original(repository,*args,**kwargs)
    monkeypatch.setattr(module,'scoped',fail_save)
    request=uuid.uuid4()
    with pytest.raises(AuthFailure):asyncio.run(ai.send(user,ChatInput(message='save',request_id=request),session_token=headers['Authorization'][7:]))
    state=ai.executions.detail(user,request)
    assert state['status']=='failed' and state['error']['layer']=='storage' and state['counts']['success']==1
    assert 'private SQL' not in json.dumps(ai.executions.events(user,request))


def test_sse_starts_with_snapshot_and_closes_on_revoked_access(tmp_path,monkeypatch):
    from xingxu.execution_routes import create_router
    user=actor('one');journal=ExecutionJournal(tmp_path)
    class Auth:
        allowed=True
        def identity(self,token):
            if not self.allowed:raise AuthFailure('unauthorized','revoked',401)
            return {'user':user}
    auth=Auth();router=create_router(journal,auth,lambda:user,lambda:'fixture-token')
    endpoint=next(r.endpoint for r in router.routes if r.path.endswith('/stream'))
    class Request:
        async def is_disconnected(self):return False
    async def scenario():
        response=await endpoint(Request(),user,'fixture-token')
        first=await response.body_iterator.__anext__()
        assert first.startswith('event: snapshot') and '"display":"usage"' in first
        auth.allowed=False
        from xingxu import execution_routes
        sleep=asyncio.sleep
        async def fast(_):await sleep(0)
        monkeypatch.setattr(execution_routes.asyncio,'sleep',fast)
        second=await response.body_iterator.__anext__()
        assert second.startswith('event: auth_error')
        with pytest.raises(StopAsyncIteration):await response.body_iterator.__anext__()
    asyncio.run(scenario())


@pytest.mark.parametrize('result,expected', [
    ({'partial': True, 'shops': [{'data': {'code': 0, 'data': {
        'error': {'code': 'invalid_report_download', 'message': 'secret signed url'}}}}]}, 'invalid_report_download'),
    ({'partial': True, 'shops': [{'error': {'code': 'credential_expired'}}]}, 'credential_expired'),
    ({'partial': True, 'shops': [{'data': {'code': 0, 'data': {
        'cleanup_error': {'code': 'cleanup_unconfirmed'}}}}]}, 'cleanup_unconfirmed'),
    ({'code': 0, 'data': {'valid': False, 'errors': [{'code': 'filter_not_allowed'}]}}, 'filter_not_allowed'),
    ({'partial': True, 'shops': [{'data': {'data': {'error': {'code': 'secret unsafe value'}}}}]}, 'execution_failed'),
])
def test_nested_shop_business_errors_show_actual_safe_code_without_leaking_results(tmp_path, result, expected):
    journal = ExecutionJournal(tmp_path); user = actor('one'); request = uuid.uuid4()
    handle = journal.begin(user, request, uuid.uuid4(), 'desktop')
    identifier = handle.queued('有赞自助取数')
    handle.tool_finished(identifier, {'id': str(uuid.uuid4()), 'command': 'galaxy-cli youzan custom-report',
                                      'status': 'error', 'result': result})
    detail = journal.detail(user, request)
    assert detail['tools'][0]['error']['code'] == expected
    disk = (journal.directory(user) / (str(request) + '.jsonl')).read_text()
    assert 'secret signed url' not in disk and 'secret unsafe value' not in disk
