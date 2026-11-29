import asyncio
import json
import uuid
import threading
from dataclasses import replace
from unittest.mock import AsyncMock

import httpx
import pytest
from test_ai import setup
from xingxu.tools import ExecutionContext, help_visible, scoped_arguments, required_permissions
from xingxu.updates import release_manifest


def call(args):return {'id':str(uuid.uuid4()),'type':'function','function':{'name':'galaxy_cli','arguments':json.dumps({'args':args})}}


def test_version_uses_live_existing_manifest_without_duplicate_version_maintenance(setup,tmp_path,monkeypatch):
    app,_,admin,_,_=setup;auth=app.state.auth;token=admin['Authorization'][7:];user=auth.identity(token)['user']
    folder=tmp_path/'releases';folder.mkdir()
    def publish(version,notes):
        name='galaxy-ai-Setup-'+version+'.exe';(folder/name).write_bytes(b'MZ')
        (folder/'latest.json').write_text(json.dumps({'version':version,'filename':name,'size':2,'sha256':'a'*64,'notes':notes,'published_at':'2026-11-27'}))
    import xingxu.version_info as module
    monkeypatch.setattr(module,'release_manifest',lambda:release_manifest(folder))
    ctx=ExecutionContext(user['id'],user['workspace_id'],tuple(user['permissions']),str(uuid.uuid4()),token)
    publish('1.0.0','first')
    first=asyncio.run(app.state.ai.dispatcher.execute(ctx,call(['account','version','--input','{}'])))
    assert first['status']=='success' and first['result']['desktop_release']['version']=='1.0.0'
    publish('1.0.1','second')
    second=asyncio.run(app.state.ai.dispatcher.execute(ctx,call(['account.version'])))
    assert second['result']['desktop_release']['notes']=='second'
    assert 'galaxy_cli_version' in second['result']


def test_tool_permissions_filter_help_and_enforce_file_input_grants():
    assert help_visible('file.column-list',['excel:process'])
    assert help_visible('account.version',['workspace:read'])
    assert not help_visible('erp.employee-password',['users:manage'])
    assert help_visible('erp.employee-password',['users:password:update'])
    canonical,_=scoped_arguments(json.dumps({'args':['jushuitan','order-batch','--input','{"list_path":"/account-cache/file/list.json"}']}))
    assert required_permissions('jushuitan.order-batch',canonical)=={'jushuitan:order:read','file:read'}


def test_incomplete_bulk_with_saved_rows_displays_partial_in_execution_trace(tmp_path):
    from xingxu.executions import ExecutionJournal
    journal=ExecutionJournal(tmp_path);user={'id':'fixture','workspace_id':'one','username':'fixture'}
    request=uuid.uuid4();run=journal.begin(user,request,uuid.uuid4(),'desktop');identifier=run.queued('批量查询聚水潭订单')
    run.tool_finished(identifier,{'status':'error','result':{'partial':True,'success':False,'error':{'code':'jushuitan_incomplete'}}})
    run.finish('completed')
    detail=journal.detail(user,request)
    assert detail['counts']['partial']==1 and detail['partial_results'] and detail['has_tool_errors']


def test_password_tool_uses_own_auth_and_does_not_echo_or_cache_password(setup,monkeypatch):
    app,client,admin,employee,_=setup;auth=app.state.auth;target=str(uuid.uuid4());password='fixture-sensitive-new-password'
    user=auth.identity(admin['Authorization'][7:])['user'];observed=[]
    from xingxu.employees import EmployeeService
    def reset(self,actor,identifier,body):
        observed.append((actor['id'],str(identifier),body.new_password))
        return {'action':'reset','changed':True,'employee_id':str(identifier),'account':'target','sessions_revoked':True}
    monkeypatch.setattr(EmployeeService,'reset_password',reset)
    assert client.put('/api/v1/erp/employees/'+target+'/password',headers=employee,json={'new_password':password}).status_code==403
    app.state.ai.dispatcher.erp_transport=httpx.ASGITransport(app=app)
    context=ExecutionContext(user['id'],user['workspace_id'],tuple(user['permissions']),str(uuid.uuid4()),admin['Authorization'][7:])
    event=asyncio.run(app.state.ai.dispatcher.execute(context,call(['erp','employee-password','--input',json.dumps({'employee_id':target,'new_password':password})])))
    assert event['status']=='success' and event['result']['sessions_revoked']
    assert observed==[(user['id'],target,password)] and password not in json.dumps(event)
    with app.state.ai.dispatcher.audit.transaction(write=False) as state:assert password not in json.dumps(state)
    bad=client.put('/api/v1/erp/employees/'+target+'/password',headers=admin,json={'new_password':'secret'})
    assert bad.status_code==422 and 'secret' not in bad.text


def test_bulk_runs_through_real_dispatcher_with_durable_progress(setup,tmp_path,monkeypatch):
    app,_,admin,_,_=setup;auth=app.state.auth;user=auth.identity(admin['Authorization'][7:])['user']
    dispatcher=app.state.ai.dispatcher;provider=app.state.jushuitan
    monkeypatch.setattr(provider,'credentials',lambda _: {'access_token':'private-fixture-token'})
    from galaxy_cli.jushuitan.orders import Client
    def post(self,body):
        if body['searchType']==2:return {'total':2,'data':[]}
        return {'data':[{'oid':1},{'oid':2}],'total':-1,'hasNext':True}
    monkeypatch.setattr(Client,'post',post)
    context=ExecutionContext(user['id'],user['workspace_id'],tuple(user['permissions']),str(uuid.uuid4()),admin['Authorization'][7:])
    request=uuid.uuid4();execution=app.state.ai.executions.begin(user,request,context.conversation_id,'desktop')
    result=asyncio.run(dispatcher.execute(replace(context,execution=execution),call(['jushuitan','order-batch','--input','{"online_order_nos":["test-order"]}'])))
    execution.finish('completed')
    assert result['status']=='success' and result['result']['complete'] and result['result']['count']==2
    detail=app.state.ai.executions.detail(user,request)
    assert detail['tools'][0]['progress']['rows']==2 and detail['counts']['success']==1
    assert 'private-fixture-token' not in json.dumps(result)


def test_repeated_cancel_waits_for_worker_before_releasing_channel_lock(setup,monkeypatch):
    app,_,admin,_,_=setup;user=app.state.auth.identity(admin['Authorization'][7:])['user']
    dispatcher=app.state.ai.dispatcher;provider=app.state.jushuitan
    monkeypatch.setattr(provider,'credentials',lambda _: {'access_token':'private-fixture-token'})
    from xingxu.jushuitan import batch
    from galaxy_cli.registry import ToolError
    entered=threading.Event();release=threading.Event()
    def blocked(body,frame,*,cancel,**kwargs):
        entered.set();assert release.wait(5)
        assert cancel.is_set();raise ToolError('cache_cancelled','cancelled')
    monkeypatch.setattr(batch,'collect',blocked)
    context=ExecutionContext(user['id'],user['workspace_id'],tuple(user['permissions']),str(uuid.uuid4()),admin['Authorization'][7:])
    async def scenario():
        task=asyncio.create_task(dispatcher.execute(context,call(['jushuitan','order-batch','--input','{"online_order_nos":["x"]}'])))
        assert await asyncio.to_thread(entered.wait,3)
        task.cancel();await asyncio.sleep(.03)
        assert not task.done() and provider.operation_guard(user).locked()
        task.cancel();await asyncio.sleep(.03)
        assert not task.done() and provider.operation_guard(user).locked()
        release.set()
        with pytest.raises(asyncio.CancelledError):await task
        assert not provider.operation_guard(user).locked()
    try:asyncio.run(scenario())
    finally:release.set()
