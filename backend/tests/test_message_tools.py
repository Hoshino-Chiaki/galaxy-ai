import asyncio
import json
import threading
import uuid
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from test_messaging import state
from xingxu.auth import AuthFailure
from xingxu.ai import tool_label
from xingxu.messaging.tools import execute, run
from xingxu.tool_cache import cacheable
from xingxu.tool_context import DispatchDenied, ExecutionContext
from xingxu.tools import GalaxyDispatcher, help_arguments, command_allowed, help_visible


def body(**values):
    return {'action':'send','request_key':'direct-1','recipient_account':'bob','content':'明确发送的私信',**values}


def report(**values):
    return {'action':'report-missing','request_key':'report-1','user_confirmed':True,
        'scenario':'财务需要批量筛选客户','missing_capability':'某个实际筛选尚未接入',
        'impact':'无法直接统计指定客户人数','attempted_tools':['youzan.customer-segment'],
        'error_code':'condition_adapter_required',**values}


@pytest.fixture
def chiaki(state):
    user={'id':str(uuid.uuid4()),'workspace_id':'one','username':'chiaki','role':'employee','permissions':['message:read']}
    state.raw.execute('INSERT INTO users VALUES(?,?,?,?,?)',(user['id'],'one','chiaki','employee',1))
    state.raw.execute('INSERT INTO user_roles VALUES(?,?)',(user['id'],'employee'));state.raw.commit()
    return user


def test_account_lookup_is_exact_active_and_company_scoped(state):
    actor=state.users['admin'];service=state.service
    assert service.account_target(actor,'bob')['user_id']==state.users['bob']['id']
    for account in ['foreign','inactive','bo','BOB','不存在']:
        with pytest.raises(AuthFailure):service.account_target(actor,account)
    with pytest.raises(AuthFailure):service.account_target(state.users['alice'],'bob')


def test_real_sql_private_send_idempotency_and_recipient_visibility(state):
    service=state.service;actor=state.users['admin']
    first=execute(service,actor,body(),'chat-1');again=execute(service,actor,body(),'chat-1')
    assert first['sent'] and not first['request_reused'] and again['request_reused']
    assert first['message_id']==again['message_id']
    assert state.raw.execute('SELECT COUNT(*) FROM galaxy_messages').fetchone()[0]==1
    detail=service.detail(state.users['bob'],'private',first['message_id'])
    assert detail['content']==body()['content'] and detail['sender']['user_id']==actor['id']
    with pytest.raises(AuthFailure):service.detail(state.users['outsider'],'private',first['message_id'])
    with pytest.raises(AuthFailure):execute(service,actor,body(content='changed'),'chat-1')


def test_feedback_goes_only_to_chiaki_and_contains_verified_business_summary(state,chiaki):
    result=execute(state.service,state.users['admin'],report(),'source-chat')
    assert result['recipient']['account']=='chiaki' and result['feedback'] and result['sent']
    message=state.service.detail(chiaki,'private',result['message_id'])
    for value in ['【Galaxy AI 功能缺失反馈】','admin','财务需要批量筛选客户','condition_adapter_required','source-chat']:
        assert value in message['content']
    assert message['sender']['user_id']==state.users['admin']['id']
    assert state.service.listing(state.users['bob'],'private')['total']==0
    assert execute(state.service,state.users['admin'],report(),'source-chat')['request_reused']


@pytest.mark.parametrize('confirmed',[False,None,1,'true'])
def test_unconfirmed_feedback_does_not_write_a_message(state,chiaki,confirmed):
    from galaxy_cli.registry import ToolError
    with pytest.raises(ToolError):execute(state.service,state.users['admin'],report(user_confirmed=confirmed),'c')
    assert state.raw.execute('SELECT COUNT(*) FROM galaxy_messages').fetchone()[0]==0


def test_feedback_recipient_cannot_be_overridden_or_replaced_by_another_admin(state):
    from galaxy_cli.registry import ToolError
    with pytest.raises(AuthFailure):execute(state.service,state.users['admin'],report(),'c')
    with pytest.raises(ToolError):execute(state.service,state.users['admin'],report(recipient_account='outsider'),'c')
    assert state.raw.execute('SELECT COUNT(*) FROM galaxy_messages').fetchone()[0]==0


def test_department_personal_permission_revocation_and_target_scope_are_enforced(state):
    alice=state.users['alice'];service=state.service
    with pytest.raises(AuthFailure):execute(service,alice,body(),'c')
    state.grant('alice',**{'message:create':True})
    assert execute(service,alice,body(),'c')['sent']
    state.grant('alice',**{'message:create':False})
    with pytest.raises(AuthFailure):execute(service,alice,body(request_key='new'),'c')
    with pytest.raises(AuthFailure):execute(service,state.users['admin'],body(recipient_account='foreign'),'c')
    with pytest.raises(AuthFailure):execute(service,state.users['admin'],body(recipient_account='inactive'),'c')
    bad=body();bad.pop('recipient_account');bad['recipient_user_id']=state.users['foreign']['id']
    with pytest.raises(AuthFailure):execute(service,state.users['admin'],bad,'c')


def test_targets_uses_send_permission_and_exposes_only_existing_public_profile_fields(state):
    result=execute(state.service,state.users['admin'],{'action':'targets','query':'bob'},'c')
    assert result['total']==1 and result['users'][0]['account']=='bob'
    assert not set(result['users'][0]) & {'password','password_hash','access_token'}


def test_gateway_discovery_alias_permissions_and_progress_labels():
    args=['message','send','--input',json.dumps(body())]
    canonical=help_arguments(json.dumps({'args':args}))
    assert canonical==help_arguments(json.dumps({'args':['message.send',*args[2:]]}))
    assert help_visible('message.send',['message:create']) and not help_visible('message.send',['message:read'])
    assert command_allowed('message.send',canonical,['message:create'])
    assert not command_allowed('message.send',canonical,['message:read'])
    assert not cacheable('message.send',canonical)
    assert json.loads(help_arguments(json.dumps({'args':['message','help']}))[-1])=={'category':'message'}
    for action,label in [('targets','查找私信收件人'),('send','发送站内私信'),('report-missing','反馈功能缺失')]:
        call={'function':{'name':'galaxy_cli','arguments':json.dumps({'args':['message','send','--input',json.dumps({'action':action})]})}}
        assert tool_label(call)==label
    assert tool_label({'function':{'name':'galaxy_cli','arguments':json.dumps({'args':['message','send','--input']})}})=='处理工具请求'


def test_message_manual_requires_real_consent_without_category_injection(tmp_path):
    from xingxu.tool_prompts import ToolPrompts
    from xingxu.tool_manual import ToolManual
    actor = {'workspace_id': 'one', 'permissions': ['tools:galaxy_cli', 'galaxy:help', 'message:create']}
    assert ToolPrompts(tmp_path).messages(actor, {'message.send': 'message:create'}) == []
    content = ToolManual().get(actor, 'message.send')['markdown']
    assert '用户明确同意' in content and 'chiaki' in content and '不代表对方已读' in content


def test_cancelled_sender_waits_for_sql_thread_before_releasing_slot(tmp_path):
    actor={'id':'u','workspace_id':'w','username':'alice'}
    d=SimpleNamespace(_check_command=Mock(return_value=actor))
    context=ExecutionContext('u','w',('message:create',),'c','s')
    started,release=threading.Event(),threading.Event()
    def blocked(*args):started.set();release.wait(5);return {'sent':True}
    async def check():
        with patch('xingxu.messaging.tools.execute',side_effect=blocked):
            task=asyncio.create_task(run(d,context,'message.send',['message','send','--input',json.dumps(body())]))
            assert await asyncio.to_thread(started.wait,2)
            task.cancel();await asyncio.sleep(.02)
            assert not task.done()
            release.set()
            with pytest.raises(asyncio.CancelledError):await task
    asyncio.run(check())


def test_dispatcher_denies_unauthorized_sender_before_service_call(tmp_path):
    actor={'id':'u','workspace_id':'w','username':'alice','permissions':['tools:galaxy_cli','galaxy:help','message:read']}
    d=GalaxyDispatcher(tmp_path,authorize=lambda _:{'user':actor})
    context=ExecutionContext('u','w',tuple(actor['permissions']),'c','s')
    call={'id':'m','type':'function','function':{'name':'galaxy_cli','arguments':json.dumps({'args':['message','send','--input',json.dumps(body())]})}}
    with patch('xingxu.messaging.tools.execute') as sending:
        event=asyncio.run(d.execute(context,call))
    assert event['result']['error']['code']=='permission_denied';sending.assert_not_called()


def test_complete_dispatcher_routes_send_to_sql_and_keeps_content_out_of_audit(state,tmp_path):
    actor={**state.users['admin'],'permissions':[*state.users['admin']['permissions'],'tools:galaxy_cli','galaxy:help']}
    d=GalaxyDispatcher(tmp_path,authorize=lambda _:{'user':actor})
    context=ExecutionContext(actor['id'],'one',tuple(actor['permissions']),'source-chat','session')
    call={'id':'full-message','type':'function','function':{'name':'galaxy_cli',
        'arguments':json.dumps({'args':['message','send','--input',json.dumps(body(content='private-test-content'))]})}}
    first=asyncio.run(d.execute(context,call));second=asyncio.run(d.execute(context,call))
    assert first['status']=='success' and first['command']=='galaxy-cli message send'
    assert first['result']['sent'] and second['result']['request_reused']
    assert first['result']['message_id']==second['result']['message_id']
    assert state.service.detail(state.users['bob'],'private',first['result']['message_id'])['content']=='private-test-content'
    assert 'private-test-content' not in (tmp_path/'tool_audit.json').read_text()


def test_database_failure_reports_uncertain_send_without_raw_sql_or_secrets(tmp_path):
    import pymysql
    actor={'id':'u','workspace_id':'w','username':'alice','permissions':['tools:galaxy_cli','galaxy:help','message:create']}
    d=GalaxyDispatcher(tmp_path,authorize=lambda _:{'user':actor})
    context=ExecutionContext('u','w',tuple(actor['permissions']),'c','s')
    call={'id':'failure','type':'function','function':{'name':'galaxy_cli',
        'arguments':json.dumps({'args':['message','send','--input',json.dumps(body())]})}}
    with patch('xingxu.messaging.tools.execute',side_effect=pymysql.OperationalError(2013,'sensitive SQL content')) as sending:
        result=asyncio.run(d.execute(context,call))
    assert result['status']=='error' and result['result']['error']['code']=='message_result_unconfirmed'
    assert 'sensitive SQL content' not in json.dumps(result) and sending.call_count==1


def test_disabled_or_other_company_chiaki_is_not_used(state,chiaki):
    state.raw.execute('UPDATE users SET workspace_id=? WHERE id=?',('two',chiaki['id']));state.raw.commit()
    with pytest.raises(AuthFailure):execute(state.service,state.users['admin'],report(),'c')
    state.raw.execute('UPDATE users SET workspace_id=?,active=0 WHERE id=?',('one',chiaki['id']));state.raw.commit()
    with pytest.raises(AuthFailure):execute(state.service,state.users['admin'],report(),'c')
    assert state.raw.execute('SELECT COUNT(*) FROM galaxy_messages').fetchone()[0]==0
