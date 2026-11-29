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
