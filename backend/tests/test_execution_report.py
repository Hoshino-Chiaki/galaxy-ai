import asyncio
import json
import time
import tempfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

from xingxu.auth import AuthFailure
from xingxu.dsh_runtime import DshTurn
from xingxu.execution_report import failed, evidence, fallback
from xingxu.tool_context import ExecutionContext


def turn(event=None, minutes=30):
    dispatcher=SimpleNamespace(execute=AsyncMock(return_value=event), _principal=Mock(return_value={'permissions':['ai:chat']}))
    ai=SimpleNamespace(dispatcher=dispatcher,advanced_settings={'task_execution_minutes':minutes},
                       _model_message=AsyncMock(return_value=({'content':'已完成五个月；其他月份未完成，等待中的导出不算完成。'}, {'total_tokens':15},'')))
    return DshTurn(ai,ExecutionContext('u','w',(),'c','s'),{'model':'deepseek-flash'},
                   run=None,progress={},thinking=True,reasoning_effort='high')


def error_event():
    return {'command':'galaxy-cli youzan custom-report','status':'error','result':{
        'shops':[{'data':{'error':{'code':'invalid_report_download','message':'平台未返回允许的下载地址。'}}}]}}


@pytest.mark.parametrize('status,code', [('error','invalid_report_download'),('denied','command_denied'),
                                       ('denied','permission_denied'),('denied','invalid_input')])
def test_tool_failures_do_not_latch_or_limit_followup_attempts(status,code):
    async def check():
        event={'command':'galaxy-cli fixture','status':status,'result':{'error':{'code':code,'message':'fixture'}}}
        t=turn(event)
        for _ in range(5):
            result=await t.cli({'args':['fixture']})
            assert t.report_reason is None
            assert result['execution_policy']['continue_allowed'] is True
            assert result['execution_policy']['stop_business_operations'] is False
        t.ai.dispatcher.execute.return_value={'command':'galaxy-cli help','status':'success','result':{'data':[]}}
        result=await t.cli({'args':['help']})
        assert t.ai.dispatcher.execute.await_count==6 and len(t.events)==6
        assert t.tool_failure is None and t.report_reason is None
        assert 'execution_policy' not in result
        assert t.report_content('本次已完成。')=='本次已完成。'
    asyncio.run(check())


@pytest.mark.parametrize('status',['processing','exporting','verification_required'])
def test_normal_pending_states_do_not_latch_or_block_resume(status):
    async def check():
        t=turn({'command':'galaxy-cli youzan custom-report','status':'success',
                'result':{'data':{'status':status,'complete':False,'job_id':'x'}}})
        for _ in range(2):await t.cli({'args':['youzan','custom-report']})
        assert t.report_reason is None and t.ai.dispatcher.execute.await_count==2
    asyncio.run(check())


def test_report_policy_removes_tools_disables_thinking_and_retains_original_input():
    t=turn();t.system_prompt='当前账号规则';t.tool_failure=failed(error_event());t.begin_report('time_budget')
    original={'messages':[{'role':'user','content':'统计全年销售额'}],
              'tools':[{'name':'bash'}],'tool_choice':{'type':'auto'},'max_tokens':64000}
    value=t.with_system_policy(original)
    assert 'tools' not in value and 'tool_choice' not in value
    assert value['max_tokens']==2048 and value['thinking']=={'type':'disabled'}
    assert 'invalid_report_download' in value['system'] and 'chiaki' in value['system']
    assert 'tools' in original and value['messages']==original['messages']


def test_elapsed_budget_blocks_business_before_dispatch_and_does_not_need_tool_error():
    async def check():
        t=turn();t.deadline=time.monotonic()-1
        result=await t.cli({'args':['time','now']})
        assert t.report_reason=='time_budget' and result['retry_allowed'] is False
        t.ai.dispatcher.execute.assert_not_awaited()
        value=t.with_system_policy({'messages':[]})
        assert '30分钟' in value['system']
    asyncio.run(check())


def test_receipts_do_not_treat_pending_export_as_complete_or_include_customer_rows():
    events=[{'command':'galaxy-cli youzan custom-report','status':'success','result':{
        'data':{'status':'exporting','job_id':'pending','complete':False,
                'rows':[{'mobile':'private-customer'}],'token':'private-secret'}}}]
    result=json.dumps(evidence(events),ensure_ascii=False)
    assert 'exporting' in result and 'false' in result and 'pending' in result
    assert 'private-customer' not in result and 'private-secret' not in result
    text=fallback(events,reason='time_budget',minutes=30)
    assert '不代表整个业务任务已经完成' in text and '未完成' in text


def test_fallback_reports_error_and_asks_but_never_sends():
    async def check():
        t=turn();t.events=[error_event()];t.tool_failure=failed(t.events[0]);t.report_reason='time_budget'
        t.ai._model_message.side_effect=AuthFailure('provider_error','模型故障',502)
        result=await t.status_report([{'role':'user','content':'统计营养品'}])
        assert 'invalid_report_download' in result[0] and '是否把这次问题发送给chiaki' in result[0]
        assert result[-1] is None
        t.ai.dispatcher.execute.assert_not_awaited()
    asyncio.run(check())


def test_status_report_is_tool_free_and_user_cancel_is_not_swallowed():
    async def check():
        t=turn();t.report_reason='time_budget'
        result=await t.status_report([{'role':'user','content':'统计全年'}])
        assert result[0].startswith('已完成五个月')
        kwargs=t.ai._model_message.call_args.kwargs
        assert kwargs['tools']==[] and kwargs['thinking'] is False
        assert result[1]['total_tokens']==15
        t.ai._model_message.side_effect=asyncio.CancelledError()
        with pytest.raises(asyncio.CancelledError):await t.status_report([])
    asyncio.run(check())


def test_budget_notification_finishes_in_agent_and_keeps_checkpoint(tmp_path):
    async def check():
        import os
        async def worker(reader,writer):
            body=json.loads(await reader.readline())
            assert body['execution_minutes']==30 and body['input']['execution_seconds']==1800
            for value in ({'type':'budget_reached'},
                          {'type':'result','run_id':body['run_id'],'content':'目前没有完整结果，已取得五个月文件。'}):
                writer.write(json.dumps(value).encode()+b'\n');await writer.drain()
            await reader.read();writer.close();await writer.wait_closed()
        server=await asyncio.start_unix_server(worker,str(tmp_path/'worker.sock'))
        t=turn();t.ai.dispatcher.files=SimpleNamespace(root=tmp_path)
        t.ai.dispatcher.directory=tmp_path;t.ai.context_policy=SimpleNamespace(input_tokens=4096)
        t.context=ExecutionContext('u','w',(),'c','s')
        async def prepare(messages):return messages
        try:
            with tempfile.TemporaryDirectory(prefix='dsh-policy-') as broker, \
                    patch('xingxu.dsh_runtime.SOCKET',str(tmp_path/'worker.sock')), \
                    patch.dict(os.environ,{'GALAXY_DSH_BROKER_DIR':broker}), \
                    patch.object(t,'principal',return_value={'permissions':[]}):
                result=await t.execute([{'role':'user','content':'查询全年'}],prepare=prepare)
            assert result[0]=='目前没有完整结果，已取得五个月文件。'
            assert result[-1]=={'run_id':t.identifier} and t.report_reason=='time_budget'
            t.ai._model_message.assert_not_awaited()
        finally:server.close();await server.wait_closed()
    asyncio.run(check())


def test_worker_hard_guard_yields_report_instead_of_error(tmp_path):
    async def check():
        import os
        async def worker(reader,writer):
            await reader.readline()
            writer.write(b'{"type":"budget_reached"}\n{"type":"error","code":"dsh_worker_timeout"}\n')
            await writer.drain();await reader.read();writer.close();await writer.wait_closed()
        server=await asyncio.start_unix_server(worker,str(tmp_path/'worker.sock'))
        t=turn();t.ai.dispatcher.files=SimpleNamespace(root=tmp_path)
        t.ai.dispatcher.directory=tmp_path;t.ai.context_policy=SimpleNamespace(input_tokens=4096)
        async def prepare(messages):return messages
        try:
            with tempfile.TemporaryDirectory(prefix='dsh-policy-') as broker, \
                    patch('xingxu.dsh_runtime.SOCKET',str(tmp_path/'worker.sock')), \
                    patch.dict(os.environ,{'GALAXY_DSH_BROKER_DIR':broker}), \
                    patch.object(t,'principal',return_value={'permissions':[]}):
                result=await t.execute([{'role':'user','content':'查询全年'}],prepare=prepare)
            assert result[0].startswith('已完成五个月') and result[-1] is None
            assert t.failure is None
            t.ai._model_message.assert_awaited_once()
        finally:server.close();await server.wait_closed()
    asyncio.run(check())


def test_ai_accepts_budget_report_without_new_checkpoint(tmp_path):
    from xingxu.ai import AiService
    ai=AiService(tmp_path,authorize=lambda _: {'user':{}});ai.runtime_name='dsh'
    with patch.object(DshTurn,'execute',AsyncMock(return_value=('已汇报',{},'',[],[],None))):
        committed={}
        result=asyncio.run(ai.complete({'model':'deepseek-flash'},[{'role':'user','content':'查询'}],
            context=ExecutionContext('u','w',(),'c','s'),dsh_commit=committed))
    assert result[0]=='已汇报' and committed=={}


def test_error_report_always_names_error_and_offers_feedback():
    t=turn();t.tool_failure=failed(error_event());t.begin_report('time_budget')
    result=t.report_content('目前没有完整结果。')
    assert 'invalid_report_download' in result and 'chiaki' in result
    assert '目前没有完整结果' in result
