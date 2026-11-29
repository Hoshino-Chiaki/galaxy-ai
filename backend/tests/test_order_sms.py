import asyncio
import base64
import json
import subprocess
from pathlib import Path

import httpx
import pytest

from xingxu.auth import AuthFailure
from xingxu.youzan.order_sms import OrderSms


@pytest.mark.parametrize('status', ['slider_required', 'challenge_required', 'ticket_missing', 'send_failed', 'session_unavailable', 'verification_rejected', 'verification_failed', 'verification_timeout', 'sent'])
def test_official_sdk_receipts_are_private_and_keep_sessions_isolated(monkeypatch, status):
    async def scenario():
        client = httpx.AsyncClient(headers={'User-Agent':'old-agent'})
        client.cookies.set('sid','saved-sid',domain='.youzan.com',path='/')
        called=[]
        async def process(argv, payload, **kwargs):
            assert argv[0]=='/usr/bin/node' and argv[1].endswith('/backend/youzan/order-sms.cjs')
            assert payload['shop_id']=='94598170' and payload['mobile']=='13800000000'
            assert payload['cookies'][0]['value']=='saved-sid'
            called.append(payload)
            await kwargs['on_event']({'status':status,'ticket_present':True,'user_agent':'official-browser-agent',
                'cookies':[{'name':'sid','value':'same-private-session','domain':'.youzan.com','path':'/'}]})
            return 0
        monkeypatch.setattr('xingxu.youzan.order_sms.run_json_process',process)
        adapter=OrderSms(Path('/fixture'))
        if status not in ('slider_required','challenge_required','sent'):
            with pytest.raises(AuthFailure):await adapter(client,{'kdt_id':'94598170'},{'created_at_label':'2026-11-26 18:32:12'},'13800000000',lambda:None)
        else:
            result=await adapter(client,{'kdt_id':'94598170'},{'created_at_label':'2026-11-26 18:32:12'},'13800000000',lambda:None)
            assert result=={'status':status}
            assert 'same-private-session' not in json.dumps(result) and '13800000000' not in json.dumps(result)
        if status=='sent':
            assert client.headers['User-Agent']=='official-browser-agent' and client.cookies.get('sid')=='same-private-session'
        else:
            assert client.headers['User-Agent']=='old-agent' and client.cookies.get('sid')=='saved-sid'
        assert len(called)==1
        await client.aclose()
    asyncio.run(scenario())


def test_sdk_rejects_foreign_cookie_context(monkeypatch):
    async def scenario():
        async def process(*args,**kwargs):
            await kwargs['on_event']({'status':'sent','ticket_present':True,'user_agent':'official-agent',
                'cookies':[{'name':'sid','value':'foreign','domain':'attacker.example','path':'/'}]})
            return 0
        monkeypatch.setattr('xingxu.youzan.order_sms.run_json_process',process)
        async with httpx.AsyncClient() as client:
            client.cookies.set('sid','saved',domain='.youzan.com',path='/')
            with pytest.raises(AuthFailure):await OrderSms(Path('/fixture'))(client,{'kdt_id':'94598170'},{'created_at_label':'2026-11-26 18:32:12'},'13800000000',lambda:None)
            assert client.cookies.get('sid')=='saved'
    asyncio.run(scenario())


def test_sdk_response_classification_and_native_slider_flow():
    script=Path(__file__).with_name('youzan-order-sms.test.cjs')
    result=subprocess.run(['node','--test',str(script)],capture_output=True,text=True,timeout=10)
    assert result.returncode==0,result.stderr


@pytest.mark.parametrize('mode', ['sent', 'encoder_failed', 'unsupported', 'session_changed'])
def test_export_slider_reuses_login_encoder_privately(tmp_path, monkeypatch, mode):
    encoder = tmp_path / 'session_research/encode_youzan_human_request.py'
    encoder.parent.mkdir(parents=True)
    encoder.touch()
    python = tmp_path / 'investigation/youzan-slider/.venv/bin/python'
    python.parent.mkdir(parents=True)
    python.touch()
    payload = {'background': base64.b64encode(b'fixture-background').decode(),
        'piece': base64.b64encode(b'fixture-piece').decode(), 'raw_cy': 100,
        'display_width': 280, 'start_x': 20, 'start_y': 50, 'random_string': 'private-random'}
    points = [{'x': 0, 'y': 0, 'ms': 0}, {'x': 150, 'y': 1, 'ms': 1000}]
    encoded = []
    valid = True

    async def encode(argv, body, **options):
        nonlocal valid
        assert argv == (str(python), str(encoder)) and body == payload
        encoded.append(body)
        if mode == 'encoder_failed':
            await options['on_event']({'error_type': 'private-failure'})
            return 1
        await options['on_event']({'pointer_points': points, 'summary': {'release_delay_ms': 20}})
        if mode == 'session_changed':
            valid = False
        return 0

    async def browser(argv, body, **options):
        assert body['mobile'] == '13800000000'
        action = await options['interactive']({'event': 'verification_input',
            'kind': 'code' if mode == 'unsupported' else 'slider', 'encoder_input': payload})
        assert action == {'kind': 'slider', 'points': points, 'release_delay_ms': 20}
        await options['on_event']({'status': 'sent', 'ticket_present': True, 'user_agent': 'official-agent',
            'cookies': [{'name': 'sid', 'value': 'new-private-session', 'domain': '.youzan.com', 'path': '/'}]})
        return 0

    def validate():
        if not valid:
            raise AuthFailure('session_changed', '会话已变化。', 409)

    monkeypatch.setattr('xingxu.youzan.login.run_json_process', encode)
    monkeypatch.setattr('xingxu.youzan.order_sms.run_json_process', browser)

    async def run():
        async with httpx.AsyncClient(headers={'User-Agent': 'old-agent'}) as client:
            client.cookies.set('sid', 'saved-private-session', domain='.youzan.com', path='/')
            operation = OrderSms(tmp_path)(client, {'kdt_id': '94598170'},
                {'created_at_label': '2026-11-26 18:32:12'}, '13800000000', validate)
            if mode == 'sent':
                result = await operation
                assert result == {'status': 'sent'}
                assert client.cookies.get('sid') == 'new-private-session'
            else:
                with pytest.raises(AuthFailure) as failure:
                    await operation
                assert failure.value.code == ('session_changed' if mode == 'session_changed' else 'youzan_sms_send_failed')
                assert 'private' not in failure.value.message
                assert client.cookies.get('sid') == 'saved-private-session'
                assert client.headers['User-Agent'] == 'old-agent'
    asyncio.run(run())
    assert len(encoded) == (0 if mode == 'unsupported' else 1)
