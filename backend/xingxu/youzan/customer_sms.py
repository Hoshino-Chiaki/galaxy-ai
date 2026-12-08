"""Customer-export SMS sender using the merchant page's existing official SDK."""
import os
import re

from ..auth import AuthFailure
from ..browser import OutputLimitExceeded, run_json_process
from .constants import ROOT
from .login import YouzanLoginAdapter

DOMAINS = {'youzan.com', 'www.youzan.com', 'store.youzan.com', 'crm.youzan.com',
           'account.youzan.com', 'passport.youzan.com'}


class CustomerSms:
    def __init__(self, root=ROOT):
        self.root = root
        self.adapter = YouzanLoginAdapter(root)

    async def __call__(self, client, credentials, mobile, validate):
        validate()
        cookies = [{'name': c.name, 'value': c.value, 'domain': c.domain, 'path': c.path, 'secure': True}
                   for c in client.cookies.jar if c.domain.lstrip('.') in DOMAINS]
        result = {}
        async def receive(event):
            result.update(event)
        async def respond(event):
            validate()
            if event.get('kind') != 'slider':
                raise AuthFailure('youzan_customer_sms_failed', '客户导出要求额外验证，短信尚未确认发送。', 409)
            return await self.adapter._slider_action(event)
        try:
            code = await run_json_process(('/usr/bin/node', str(self.root / 'backend/youzan/customer-sms.cjs')),
                {'shop_id': credentials['kdt_id'], 'mobile': mobile, 'cookies': cookies},
                cwd=self.root, environment=os.environ.copy(), on_event=receive, interactive=respond,
                timeout=180, output_limit=2 * 1024**2, line_limit=1024 * 1024)
        except (OSError, TimeoutError, OutputLimitExceeded):
            raise AuthFailure('youzan_customer_sms_unavailable', '客户导出验证环境不可用；原任务保留，未确认发送短信。', 502) from None
        validate()
        status = result.get('status')
        if status in ('slider_required', 'challenge_required'):
            return {'status': status}
        if code or status != 'sent' or result.get('ticket_present') is not True:
            messages = {'account_mismatch': 'CRM页面账号与绑定手机号不一致，未发送短信。',
                        'session_unavailable': '无法用现有会话进入客户页面，未发送短信。',
                        'sdk_unavailable': 'CRM页面验证组件未能确认，未发送短信。',
                        'ticket_missing': '本次验证票据缺失，未确认发送短信。'}
            raise AuthFailure('youzan_customer_sms_failed', messages.get(status, '平台未确认客户导出短信发送成功；原任务保留。'), 409)
        agent, csrf = result.get('user_agent'), result.get('csrf')
        if (not isinstance(agent, str) or not 1 <= len(agent) <= 1000 or
                not isinstance(csrf, str) or not 1 <= len(csrf) <= 4096 or
                any(ord(c) < 32 for c in agent + csrf)):
            raise AuthFailure('youzan_customer_sms_failed', '客户验证会话格式异常，未进入验证码等待。', 502)
        clean = []
        for cookie in result.get('cookies', []):
            if (not isinstance(cookie, dict) or not isinstance(cookie.get('domain'), str) or cookie['domain'].lstrip('.') not in DOMAINS or
                    not isinstance(cookie.get('name'), str) or not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", cookie['name']) or
                    not isinstance(cookie.get('value'), str) or any(ord(c) < 32 for c in cookie['value']) or
                    not isinstance(cookie.get('path'), str) or not cookie['path'].startswith('/')):
                raise AuthFailure('youzan_customer_sms_failed', '客户验证会话格式异常。', 502)
            clean.append(cookie)
        if not clean:
            raise AuthFailure('youzan_customer_sms_failed', '客户验证会话缺少上下文。', 502)
        client.cookies.clear()
        for c in clean:client.cookies.set(c['name'], c['value'], domain=c['domain'], path=c['path'])
        client.headers['User-Agent'] = agent
        return {'status': 'sent', 'csrf': csrf}
