import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from cryptography.fernet import Fernet

from xingxu.auth import AuthFailure
from xingxu.dsh_failures import diagnostic, provider_diagnostic, provider_message
from xingxu.dsh_runtime import DshTurn
from xingxu.tool_context import ExecutionContext
from xingxu.dsh_stream import NativeEvents


def test_provider_error_records_status_and_classification_without_prompt_or_key():
    secret = 'fixture-private-key'
    raw = json.dumps({'error': {'type': 'invalid_request_error', 'code': 'context_length_exceeded',
        'message': 'Maximum context length exceeded. Private prompt and ' + secret}}).encode()
    info = provider_diagnostic(400, raw, 5110429, secret)
    assert info == {'provider_http_status': 400, 'provider_request_bytes': 5110429,
        'provider_error_type': 'invalid_request_error', 'provider_error_code': 'context_length_exceeded',
        'provider_error_kind': 'input_too_large'}
    assert diagnostic(info) == info
    assert 'HTTP 400' in provider_message(info) and '过大' in provider_message(info)
    assert 'Private prompt' not in json.dumps(info) and secret not in provider_message(info)


def test_untrusted_error_atoms_and_non_json_body_are_not_logged():
    info = provider_diagnostic(500, b'<html>private server text</html>', 123)
    assert info == {'provider_http_status': 500, 'provider_request_bytes': 123}
    info = provider_diagnostic(400, json.dumps({'error': {'type': 'has whitespace/private data',
        'code': 'fixture-secret-key'}}).encode(), 10, 'fixture-secret-key')
    assert info == {'provider_http_status': 400, 'provider_request_bytes': 10}


@pytest.mark.parametrize('status,word', [(401, 'Key'), (402, '余额'), (403, '无权'), (429, '过多'), (503, '异常')])
def test_status_messages_remain_specific(status, word):
    assert word in provider_message({'provider_http_status': status})


def test_native_error_carries_diagnostic_before_writing_stream_response():
    async def exercise():
        cipher = Fernet(Fernet.generate_key()); secret = 'fixture-private-api-key'
        def respond(request):
            assert request.headers['x-api-key'] == secret
            return httpx.Response(400, json={'error': {'type': 'invalid_request_error',
                'code': 'context_length_exceeded', 'message': 'Maximum context length exceeded ' + secret}})
        ai = SimpleNamespace(cipher=cipher, transport=httpx.MockTransport(respond))
        provider = {'base_url': 'https://api.deepseek.com', 'model': 'fixture-model',
                    'encrypted_api_key': cipher.encrypt(secret.encode()).decode()}
        turn = DshTurn(ai, ExecutionContext('u', 'w', (), 'c', 's'), provider,
                       run=None, progress={}, thinking=False, reasoning_effort=None)
        class Writer:
            def write(self, _): pytest.fail('An upstream rejection cannot start a successful response stream')
        with pytest.raises(AuthFailure) as caught:
            await turn.native_model({'messages': [{'role': 'user', 'content': 'continue'}], 'max_tokens': 16}, Writer())
        assert caught.value.code == 'provider_error'
        assert caught.value.upstream['provider_http_status'] == 400
        assert caught.value.upstream['provider_error_kind'] == 'input_too_large'
        assert secret not in caught.value.message
    asyncio.run(exercise())


def test_sse_error_under_http_200_keeps_reason_without_private_text():
    parser=NativeEvents(123,'fixture-key')
    raw=json.dumps({'type':'error','error':{'type':'overloaded_error','message':'private prompt fixture-key'}})
    assert list(parser.feed('event: error\ndata: '+raw[:20]))==[]
    with pytest.raises(AuthFailure) as caught:list(parser.feed(raw[20:]+'\n\n'))
    assert caught.value.code=='provider_stream_error'
    assert caught.value.upstream['provider_error_kind']=='overloaded'
    assert '繁忙' in caught.value.message
    assert 'private prompt' not in str(caught.value.upstream) and 'fixture-key' not in caught.value.message


@pytest.mark.parametrize('final,stop',[(False,False),(True,False),(False,True)])
def test_unfinished_stream_is_not_reported_as_a_complete_model_response(final,stop):
    parser=NativeEvents(50,'key')
    if final:list(parser.feed('data: {"type":"message_delta","usage":{"output_tokens":2}}\n'))
    if stop:list(parser.feed('data: {"type":"message_stop"}\n'))
    with pytest.raises(AuthFailure) as caught:list(parser.feed('',final=True))
    assert caught.value.code=='provider_stream_incomplete'
    assert diagnostic(caught.value.upstream)['provider_got_final']==int(final)
    assert diagnostic(caught.value.upstream)['provider_got_stop']==int(stop)


def test_native_stream_keeps_split_events_and_handles_an_unterminated_final_line():
    parser=NativeEvents(50,'key');events=[]
    for part in ('data: {"type":"message_del','ta","usage":{"output_tokens":2}}\r\n\r\n',
                 'data: {"type":"message_stop"}'):
        events.extend(parser.feed(part))
    events.extend(parser.feed('',final=True))
    assert [e['type'] for e in events]==['message_delta','message_stop']
    assert parser.got_final and parser.got_stop


def test_native_gateway_surfaces_stream_error_and_truncation_after_success_headers():
    class Writer:
        def __init__(self):self.data=bytearray()
        def write(self,data):self.data.extend(data)
        async def drain(self):pass
    async def check():
        cipher=Fernet(Fernet.generate_key())
        for stream,code in ((b'data: {"type":"error","error":{"type":"rate_limit_error"}}\n\n','provider_stream_error'),
                            (b'data: {"type":"message_start","message":{"usage":{"input_tokens":4}}}\n\n','provider_stream_incomplete')):
            ai=SimpleNamespace(cipher=cipher,advanced_settings={'model_response_mb':2},
                transport=httpx.MockTransport(lambda _:httpx.Response(200,content=stream)))
            provider={'base_url':'https://api.deepseek.com','model':'fixture','encrypted_api_key':cipher.encrypt(b'private-key').decode()}
            turn=DshTurn(ai,ExecutionContext('u','w',(),'c','s'),provider,run=None,progress={},thinking=False,reasoning_effort=None)
            turn.principal=lambda: {}
            writer=Writer()
            with pytest.raises(AuthFailure) as caught:await turn.native_model({'messages':[]},writer)
            assert caught.value.code==code and caught.value.upstream['provider_http_status']==200
            assert writer.data.startswith(b'HTTP/1.1 200')
    asyncio.run(check())


def test_sdk_failure_details_are_categorical_and_survive_worker_sanitization():
    import importlib.util
    from pathlib import Path
    root=Path(__file__).resolve().parents[2]
    def load(name,path):
        spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
    inner=load('sdk_inner_diagnostic',root/'dsh-runtime/inner.py')
    worker=load('sdk_worker_diagnostic',root/'dsh-runtime/worker.py')
    result=SimpleNamespace(events=[{'type':'turn/error','error':{'type':'api_error','code':'rate_limit_error',
        'message':'private prompt and credential'}},{'type':'error','error':{'type':['not valid'],'code':{'private':'data'}}}],
        final_response='private prompt and credential')
    facts=inner.outcome_diagnostic(result)
    wire=worker.failure({},'dsh_turn_incomplete',**facts)
    assert diagnostic(wire)['sdk_error_code']=='rate_limit_error'
    assert wire['sdk_error_events']==2 and wire['sdk_error_type']=='api_error'
    assert 'private' not in json.dumps(wire) and 'credential' not in json.dumps(wire)


@pytest.mark.parametrize('exception,code',[(httpx.ReadTimeout,'provider_timeout'),(httpx.ReadError,'provider_transport_error')])
def test_model_transport_failure_is_not_misreported_as_request_denied(tmp_path,exception,code):
    async def check():
        cipher=Fernet(Fernet.generate_key())
        def upstream(_):raise exception('private transport diagnostic')
        ai=SimpleNamespace(cipher=cipher,advanced_settings={'model_response_mb':2},transport=httpx.MockTransport(upstream))
        provider={'base_url':'https://api.deepseek.com','model':'fixture','encrypted_api_key':cipher.encrypt(b'key').decode()}
        turn=DshTurn(ai,ExecutionContext('u','w',(),'c','s'),provider,run=None,progress={},thinking=False,reasoning_effort=None)
        turn.principal=lambda: {}
        socket=str(tmp_path/'broker.sock');server=await asyncio.start_unix_server(turn.handle,socket)
        try:
            reader,writer=await asyncio.open_unix_connection(socket)
            body=b'{"messages":[]}'
            writer.write(b'POST /v1/messages HTTP/1.1\r\nX-Galaxy-Run: '+turn.token.encode()+
                b'\r\nContent-Length: '+str(len(body)).encode()+b'\r\n\r\n'+body)
            await writer.drain();reply=await asyncio.wait_for(reader.read(),3)
            writer.close();await writer.wait_closed()
            assert b'502' in reply and code.encode() in reply
            assert b'private transport' not in reply and turn.gateway_error.code==code
            assert turn.gateway_error.upstream['exception_type']==exception.__name__
            assert turn.gateway_failures[-1]['code']==code
        finally:server.close();await server.wait_closed()
    asyncio.run(check())
