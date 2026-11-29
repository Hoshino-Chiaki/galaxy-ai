"""Official SDK export SMS with the existing login encoder bridge."""
import os
import re

from ..auth import AuthFailure
from ..browser import OutputLimitExceeded, run_json_process
from .constants import ROOT
from .login import YouzanLoginAdapter

DOMAINS = {'youzan.com', 'www.youzan.com', 'store.youzan.com', 'account.youzan.com', 'passport.youzan.com'}


class OrderSms:
    def __init__(self, root=ROOT):
        self.root = root
        self.login_adapter = YouzanLoginAdapter(root)

    async def __call__(self, client, credentials, download, mobile, validate):
        validate()
        cookies = [{'name': cookie.name, 'value': cookie.value, 'domain': cookie.domain, 'path': cookie.path, 'secure': True}
                   for cookie in client.cookies.jar if cookie.domain.lstrip('.') in DOMAINS]
        result = {}
        async def receive(event):
            result.update(event)
        async def respond(event):
            validate()
            if event.get('kind') != 'slider':
                raise AuthFailure('youzan_sms_send_failed', '订单导出验证类型暂不支持，原导出任务已保留。', 409)
            try:
                action = await self.login_adapter._slider_action(event)
            except AuthFailure:
                raise AuthFailure('youzan_sms_send_failed', '订单导出行为验证未完成，未确认发送短信；原导出任务已保留。', 409) from None
            validate()
            return action
        try:
            code = await run_json_process(('/usr/bin/node', str(self.root / 'backend/youzan/order-sms.cjs')),
                {'shop_id': credentials['kdt_id'], 'created_at_label': download['created_at_label'], 'mobile': mobile, 'cookies': cookies},
                cwd=self.root, environment=os.environ.copy(), on_event=receive, interactive=respond, timeout=180,
                output_limit=2 * 1024**2, line_limit=1024 * 1024)
        except (OSError, TimeoutError, OutputLimitExceeded):
            raise AuthFailure('youzan_ticket_unavailable', '订单导出验证SDK暂不可用；原导出任务已保留，未确认发送短信。', 502) from None
        validate()
        status = result.get('status')
        if status in ('slider_required', 'challenge_required'):
            return {'status': status}
        if code or status != 'sent' or result.get('ticket_present') is not True:
            messages = {
                'ticket_missing': '有赞SDK未取得本次ticket，未发送短信。',
                'account_mismatch': '有赞验证页面手机号与当前绑定账号不一致，未发送短信。',
                'task_ambiguous': '有赞导出页面无法唯一定位原任务，未发送短信；请检查该任务记录。',
                'session_unavailable': '现有会话无法进入有赞导出页面，未发送短信。',
                'verification_timeout': '有赞验证SDK响应超时，未确认发送短信。',
                'verification_rejected': '有赞未通过本次订单导出行为验证，未确认发送短信；原导出任务已保留。',
                'verification_failed': '订单导出行为验证处理失败，未确认发送短信；原导出任务已保留。',
                'send_failed': '有赞未接受本次带ticket的短信发送请求。',
            }
            raise AuthFailure('youzan_sms_send_failed', messages.get(status, '订单导出页面未完成验证流程，未确认发送短信。'), 409)
        agent = result.get('user_agent')
        if not isinstance(agent, str) or not 1 <= len(agent) <= 1000 or any(ord(c) < 32 for c in agent):
            raise AuthFailure('youzan_ticket_unavailable', '有赞验证会话返回格式异常。', 502)
        clean = []
        for cookie in result.get('cookies', []):
            if (not isinstance(cookie, dict) or not isinstance(cookie.get('domain'), str) or cookie['domain'].lstrip('.') not in DOMAINS
                    or not isinstance(cookie.get('name'), str) or not re.fullmatch(r'[!#$%&\'*+.^_`|~0-9A-Za-z-]+', cookie['name'])
                    or not isinstance(cookie.get('value'), str) or any(ord(c) < 32 for c in cookie['value'])
                    or not isinstance(cookie.get('path'), str) or not cookie['path'].startswith('/')):
                raise AuthFailure('youzan_ticket_unavailable', '有赞验证会话返回格式异常。', 502)
            clean.append(cookie)
        if not clean:
            raise AuthFailure('youzan_ticket_unavailable', '有赞验证会话缺少上下文。', 502)
        # Cookies remain private and ephemeral; no login configuration is overwritten.
        client.cookies.clear()
        for cookie in clean:
            client.cookies.set(cookie['name'], cookie['value'], domain=cookie['domain'], path=cookie['path'])
        client.headers['User-Agent'] = agent
        return {'status': 'sent'}
