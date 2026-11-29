import asyncio
import copy
import json

import pytest

from xingxu.auth import AuthFailure
from xingxu.feishu.meetings import completed, owned
from xingxu.feishu.service import owner_key
from xingxu.tools import ExecutionContext
from test_feishu import fixture
from test_feishu_attendance import ready

MEETING='7712650387051908360'
JOIN={'action':'+meeting-join','options':{'meeting-number':'225576598'}}


def enable(service):
    for token in service.application.tokens.values():
        token['scope']+=' vc:meeting.bot.join:write vc:meeting.meetingevent:read'


def join(service,user,body=JOIN):
    credentials=asyncio.run(service.credentials(user,domain='vc',action='+meeting-join',arguments=body))
    completed(service,user,body,{'ok':True,'data':{'meeting':{'id':MEETING}}},credentials)
    return credentials


def test_join_events_leave_are_application_owned_and_personal_events_still_work(fixture):
    _,service,user,_=ready(fixture,index=0);enable(service)
    creds=join(service,user)
    assert creds['identity']=='application' and owned(service,user,MEETING)
    events={'action':'+meeting-events','options':{'meeting-id':MEETING}}
    current=asyncio.run(service.credentials(user,domain='vc',action='+meeting-events',arguments=events))
    assert current['identity']=='application' and current['meeting_target']==MEETING
    other=copy.deepcopy(events);other['options']['meeting-id']='7712650387051908361'
    with pytest.raises(AuthFailure) as denied:
        asyncio.run(service.credentials(user,domain='vc',action='+meeting-events',arguments=other))
    assert denied.value.code=='feishu_scope_required'  # No application fallback for an unowned meeting.
    leave={'action':'+meeting-leave','options':{'meeting-id':MEETING}}
    current=asyncio.run(service.credentials(user,domain='vc',action='+meeting-leave',arguments=leave))
    completed(service,user,leave,{'ok':True,'data':{}},current)
    assert not owned(service,user,MEETING)


def test_employee_cannot_control_another_accounts_bot_meeting(fixture):
    _,service,user,_=ready(fixture,index=0);enable(service);join(service,user)
    other={**fixture[1][1]['user'],'permissions':user['permissions']}
    with pytest.raises(AuthFailure) as denied:
        asyncio.run(service.credentials(other,domain='vc',action='+meeting-leave',arguments={'options':{'meeting-id':MEETING}}))
    assert denied.value.code=='feishu_meeting_forbidden'


@pytest.mark.parametrize('permissions',[[],['feishu:read'],['feishu:write']])
def test_write_permissions_are_required_before_remote_calls(fixture,permissions):
    _,service,user,_=ready(fixture,index=0)
    user={**user,'permissions':permissions}
    with pytest.raises(AuthFailure) as error:
        asyncio.run(service.credentials(user,domain='vc',action='+meeting-join',arguments=JOIN))
    assert error.value.code=='permission_denied'


def test_missing_application_scope_reports_application_not_personal_oauth(fixture):
    _,service,user,_=ready(fixture,index=0)
    with pytest.raises(AuthFailure) as error:
        asyncio.run(service.credentials(user,domain='vc',action='+meeting-join',arguments=JOIN))
    assert error.value.code=='feishu_application_scope_required'
    assert 'vc:meeting.bot.join:write' in error.value.message


def test_unverified_employee_does_not_receive_meeting_application_token(fixture):
    _,service,user,_=ready(fixture,index=0);enable(service)
    from unittest.mock import AsyncMock
    unknown={**service.summary(user)['management'],'identity_verified':False,
             'status':'unknown','reason':'contact_permission_required'}
    service.application.inspect=AsyncMock(return_value=unknown)
    with pytest.raises(AuthFailure) as error:
        asyncio.run(service.credentials(user,domain='vc',action='+meeting-join',arguments=JOIN))
    assert error.value.code=='feishu_identity_unavailable'


@pytest.mark.parametrize('result,dry_run',[
    ({'error':{'code':'failed'}},False),({'ok':True,'data':{'meeting':{'id':MEETING}}},True)])
def test_failure_and_preview_never_record_successful_join(fixture,result,dry_run):
    _,service,user,_=ready(fixture,index=0);enable(service)
    body={**JOIN,'dry_run':dry_run}
    credentials=asyncio.run(service.credentials(user,domain='vc',action='+meeting-join',arguments=body))
    completed(service,user,body,result,credentials)
    assert not owned(service,user,MEETING)


def test_disconnect_invalidates_participation_and_cannot_commit_stale_success(fixture):
    _,service,user,_=ready(fixture,index=0);enable(service);credentials=join(service,user)
    asyncio.run(service.disconnect(user))
    assert not owned(service,user,MEETING)
    with pytest.raises(AuthFailure):completed(service,user,JOIN,{'ok':True,'data':{'meeting':{'id':MEETING}}},credentials)


def test_reauthorization_does_not_reuse_old_meeting_grant(fixture):
    _,service,user,_=ready(fixture,index=0);enable(service);join(service,user)
    with service.repo.transaction() as state:state['connections'][owner_key(user)]['grant_id']='new-grant'
    assert not owned(service,user,MEETING)


def test_gateway_preserves_identity_from_join_through_events_and_leave(fixture,monkeypatch):
    app,service,user,_=ready(fixture,index=0);enable(service)
    dispatcher=app.state.ai.dispatcher
    seen=[]
    async def run(arguments,user,**kwargs):
        body=json.loads(arguments[arguments.index('--input')+1]);credentials=kwargs['credentials']
        assert credentials['identity']=='application'
        seen.append(body['action'])
        return {'ok':True,'data':{'meeting':{'id':MEETING}}} if body['action']=='+meeting-join' else {'ok':True,'data':{'events':[]}}
    monkeypatch.setattr(dispatcher,'_run',run)
    session=fixture[1][0]
    context=ExecutionContext(user['id'],user['workspace_id'],tuple(user['permissions']),'meeting-test',session['access_token'])
    for body in (JOIN,{'action':'+meeting-events','options':{'meeting-id':MEETING}},
                 {'action':'+meeting-leave','options':{'meeting-id':MEETING}}):
        call={'id':'meeting-test','type':'function','function':{'name':'galaxy_cli','arguments':json.dumps({'args':['feishu','vc','--input',json.dumps(body)]})}}
        event=asyncio.run(dispatcher.execute(context,call))
        assert event['status']=='success',event
        assert 'fixture-private-application' not in json.dumps(event)
    assert seen==['+meeting-join','+meeting-events','+meeting-leave']
    assert not owned(service,user,MEETING)
