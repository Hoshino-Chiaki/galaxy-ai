"""Real SDK/jail and a private supervisor; only synthetic users and model responses."""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import uuid
from unittest.mock import patch

import httpx
import pytest

from xingxu.ai import AiService, ProviderInput
from xingxu.auth import AuthFailure
from xingxu.dsh_protocol import messages_request, messages_response
from xingxu.dsh_runtime import DshTurn
from xingxu.tool_context import ExecutionContext


@pytest.mark.skipif(not Path('/opt/galaxy-ai/dsh-runtime/venv/bin/python').exists(), reason='Requires installed Linux SDK/jail')
@pytest.mark.parametrize('outcome', ['recover_tool', 'stream_error', 'incomplete_stream', 'question'])
def test_real_sdk_error_handling_and_continuation_are_not_opaque(outcome):
    async def check():
        with tempfile.TemporaryDirectory(prefix='gx-stream-') as temporary:
            root=Path(temporary);source=Path(__file__).resolve().parents[2]
            spec=importlib.util.spec_from_file_location('isolated_worker_'+uuid.uuid4().hex,source/'dsh-runtime/worker.py')
            worker=importlib.util.module_from_spec(spec);spec.loader.exec_module(worker)
            worker.ROOT=root/'state';worker.JOBS=root/'jobs';worker.BROKERS=root/'brokers'
            for folder in (worker.ROOT,worker.JOBS,worker.BROKERS):folder.mkdir(mode=0o700)
            original_jail=worker.jail_arguments
            def jail(*args,**kwargs):
                values=original_jail(*args,**kwargs)
                # Mount the staged inner into this jail only. Shared production
                # executables, supervisor socket and account state are untouched.
                return values[:-3]+['--ro-bind',str(source/'dsh-runtime/inner.py'),str(worker.RUNTIME/'inner.py'),
                    '--ro-bind',str(source/'dsh-runtime/bin/galaxy-cli'),'/usr/local/bin/galaxy-cli']+values[-3:]
            socket=str(root/'worker.sock')
            server=await asyncio.start_unix_server(worker.client,socket,limit=8*1024*1024)
            user={'id':'synthetic-'+uuid.uuid4().hex,'workspace_id':'synthetic',
                'permissions':['ai:chat','tools:galaxy_cli','galaxy:help','workspace:read']}
            environment={'GALAXY_FILES_DIR':str(root/'files'),'GALAXY_DSH_BROKER_DIR':str(worker.BROKERS)}
            with patch.dict(os.environ,environment),patch.object(worker,'jail_arguments',jail),patch('xingxu.dsh_runtime.SOCKET',socket):
                ai=AiService(root/'private',authorize=lambda _: {'user':user})
                ai.dispatcher.executable=source/'galaxy-cli/.venv/bin/galaxy-cli'
                ai.save_provider(ProviderInput(name='Synthetic',base_url='https://api.deepseek.com',model='deepseek-flash',
                    api_key='synthetic-key-never-real',max_tokens=4096))
                provider,_=ai.snapshot();calls=[]
                def upstream(request):
                    body=json.loads(request.content);wire,_=messages_request(body);calls.append(wire)
                    if outcome=='stream_error':
                        data=b'event: error\ndata: {"type":"error","error":{"type":"overloaded_error","message":"private diagnostic"}}\n\n'
                    elif outcome=='incomplete_stream':
                        data=b'data: {"type":"message_start","message":{"usage":{"input_tokens":3}}}\n\n'
                    elif outcome=='question':
                        question={'questions':[{'id':'scope','title':'选择范围','options':[{'id':'one','label':'一店'},{'id':'all','label':'全部'}]}]}
                        if len(calls)==1:
                            command='galaxy-cli interaction ask --input '+__import__('shlex').quote(json.dumps(question,ensure_ascii=False))
                            response={'content':None,'tool_calls':[{'id':'ask-scope','type':'function',
                                'function':{'name':'bash','arguments':json.dumps({'command':command})}}]}
                        else:
                            assert '本轮选择框已收到的真实回答' in json.dumps(wire,ensure_ascii=False)
                            assert '一店' in json.dumps(wire,ensure_ascii=False)
                            response={'content':'收到选择后继续成功'}
                        _,data=messages_response(response,{'prompt_tokens':20,'completion_tokens':5},provider['model'])
                    else:
                        if len(calls)==1:command='galaxy-cli --version'
                        elif len(calls)==2:
                            assert 'command_denied' in json.dumps(wire)
                            command='galaxy-cli help --format json'
                        else:command=None
                        response=({'content':None,'tool_calls':[{'id':'step-'+str(len(calls)),'type':'function',
                            'function':{'name':'bash','arguments':json.dumps({'command':command})}}]} if command else {'content':'工具错误后继续成功'})
                        _,data=messages_response(response,{'prompt_tokens':20,'completion_tokens':5},provider['model'])
                    return httpx.Response(200,content=data,headers={'Content-Type':'text/event-stream'})
                ai.transport=httpx.MockTransport(upstream)
                context=ExecutionContext(user['id'],user['workspace_id'],tuple(user['permissions']),str(uuid.uuid4()),'synthetic-session')
                run=ai.runs.begin(user,uuid.uuid4()) if outcome=='question' else None
                if run:run.interactive_questions=True
                turn=DshTurn(ai,context,provider,run=run,progress={},thinking=False,reasoning_effort=None)
                async def prepare(messages):return messages
                try:
                    if outcome=='question':
                        task=asyncio.create_task(turn.execute([{'role':'user','content':'合成选择框测试'}],prepare=prepare))
                        for _ in range(400):
                            if run.interaction:break
                            if task.done():break
                            await asyncio.sleep(.05)
                        assert run.interaction is not None
                        await asyncio.sleep(.2)
                        assert len(calls)==1 and not task.done()
                        state=ai.runs.status(user,run.key[-1]);assert state['status']=='awaiting_input'
                        ai.runs.answer(user,run.key[-1],state['interaction']['id'],[{'question_id':'scope','option_id':'one'}])
                        result=await asyncio.wait_for(task,60)
                        assert result[0]=='收到选择后继续成功' and len(calls)==2
                        assert turn.events[-1]['result']['answers'][0]['answer']=='一店'
                    elif outcome=='recover_tool':
                        result=await asyncio.wait_for(turn.execute([{'role':'user','content':'合成工具纠错测试'}],prepare=prepare),90)
                        assert result[0]=='工具错误后继续成功' and len(calls)==3
                        assert [e['status'] for e in turn.events]==['denied','success']
                        assert turn.report_reason is None
                    else:
                        with pytest.raises(AuthFailure) as caught:
                            await asyncio.wait_for(turn.execute([{'role':'user','content':'合成模型失败测试'}],prepare=prepare),90)
                        expected='provider_stream_error' if outcome=='stream_error' else 'provider_stream_incomplete'
                        assert caught.value.code==expected and len(calls)==1
                        assert turn.failure['diagnostic']['provider_http_status']==200
                        assert 'private diagnostic' not in json.dumps(turn.failure)
                finally:
                    if run:ai.runs.finish(run)
                    server.close();await server.wait_closed()
                    for _ in range(50):
                        if not worker.active:break
                        await asyncio.sleep(.1)
                    assert not worker.active
    asyncio.run(check())
