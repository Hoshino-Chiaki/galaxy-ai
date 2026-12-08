"""Bind customer download verification to the existing owner-scoped input flow."""
import asyncio
import copy
import hashlib
import json
import re
from contextlib import nullcontext

import httpx
from galaxy_cli.youzan_segment.jobs import Jobs
from galaxy_cli.registry import ToolError

from ..auth import AuthFailure
from .csrf import extract_csrf
from .customer_sms import CustomerSms
from .service import owner_key

ACCOUNT = 'https://account.youzan.com'
PAGE = 'https://crm.youzan.com/crm/member/customer/manage'


def challenge_job(result):
    value = result.get('data') if isinstance(result, dict) else None
    if not isinstance(value, dict):return None
    error = value.get('error') or {}
    if (error.get('code') == 'customer_export_verification_required' or
            error.get('code') == 'youzan_customer_rejected' and '19318131304' in str(error.get('message'))):
        identifier = value.get('job_id')
        if isinstance(identifier, str) and re.fullmatch('[0-9a-f]{32}', identifier):return identifier
    return None


class CustomerVerification:
    def __init__(self, youzan, files, verifications, *, transport=None, sms_sender=None):
        self.youzan, self.files, self.verifications = youzan, files, verifications
        self.transport, self.sms_sender = transport, sms_sender or CustomerSms()
        self.locks, self.pending, self.attempts = {}, {}, {}

    @staticmethod
    def stamp(credentials):
        return hashlib.sha256(json.dumps(credentials, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def load(self, user, shop, job_id):
        try:
            job = Jobs({'cache_directory': str(self.files.cache(user)),
                        'cache_identity': {'user_id': user['id'], 'workspace_id': user['workspace_id']}}, shop).load(job_id)
        except ToolError as e:
            raise AuthFailure(e.code, e.message, 404) from None
        if job.get('status') != 'exporting' or type(job.get('record_id')) is not int:
            raise AuthFailure('customer_export_not_ready', '原客户导出任务尚不可验证下载，不重新创建任务。', 409)
        return job

    def client(self, credentials):
        jar = httpx.Cookies()
        for key, value in {**credentials.get('cookies', {}), 'sid': credentials['sid'], 'kdt_id': credentials['kdt_id']}.items():
            jar.set(key, value, domain='.youzan.com', path='/')
        for c in credentials.get('customer_export', {}).get('cookies', []):
            jar.set(c['name'], c['value'], domain=c['domain'], path=c['path'])
        return httpx.AsyncClient(cookies=jar, transport=self.transport, trust_env=False,
            follow_redirects=False, timeout=httpx.Timeout(30, connect=10),
            headers={'User-Agent': 'Mozilla/5.0', 'Origin': 'https://crm.youzan.com', 'Referer': PAGE})

    @staticmethod
    def download_credentials(credentials, client, csrf):
        ephemeral = copy.deepcopy(credentials)
        ephemeral['customer_export'] = {
            'status': 'captured', 'source_page': PAGE, 'shop_id': credentials['kdt_id'],
            'csrf': csrf, 'user_agent': client.headers['User-Agent'],
            'cookies': [{'name': c.name, 'value': c.value, 'domain': c.domain, 'path': c.path,
                'domain_specified': c.domain_specified, 'domain_initial_dot': c.domain_initial_dot,
                'path_specified': c.path_specified, 'secure': c.secure, 'expires': c.expires}
                for c in client.cookies.jar if c.name != 'sid' and
                c.domain in ('.youzan.com', 'youzan.com', 'crm.youzan.com', '.crm.youzan.com')]}
        return ephemeral

    async def request(self, client, method, path, *, params=None, data=None):
        try:
            response = await client.request(method, ACCOUNT + path, params=params, data=data)
            value = response.json()
            if response.status_code != 200 or not isinstance(value, dict):raise ValueError()
            if value.get('code') != 0:
                raise AuthFailure('verification_invalid', '有赞未通过本次客户导出验证，请在剩余时间内重新填写。', 409)
            if not isinstance(value.get('data'), dict):raise ValueError()
            return value['data']
        except (httpx.HTTPError, ValueError):
            raise AuthFailure('customer_verification_unavailable', '客户导出验证接口未返回有效结果；原任务已保留。', 502) from None

    async def prepare(self, user, context, job_id, credentials, check, resume, *, interactive):
        shop = credentials['kdt_id'];stamp = self.stamp(credentials)
        def validate():
            check()
            if self.stamp(self.youzan.tool_credentials(user, shop)) != stamp:
                raise AuthFailure('connection_changed', '有赞账号或店铺会话已改变，请使用原账号重新续接。', 409)
        key = (context.workspace_id, context.user_id, shop, job_id)
        execution = getattr(getattr(context, 'execution', None), 'state', {}).get('request_id')
        attempt = (*key, context.conversation_id, execution or id(context))
        def status(name, **extra):return {'code': 0, 'data': {'status': name, 'job_id': job_id, 'shop_id': shop, 'complete': False, **extra}}
        async with self.locks.setdefault((user['id'], shop, job_id), asyncio.Lock()):
            validate();self.load(user, shop, job_id)
            now = self.verifications.monotonic()
            self.attempts = {k: at for k, at in self.attempts.items() if now-at < 86400}
            for pending_key, challenge_id in list(self.pending.items()):
                existing = self.verifications.entries.get(challenge_id)
                if existing is None or existing.state in ('verified', 'failed', 'expired', 'cancelled') or now >= existing.deadline:
                    self.pending.pop(pending_key, None)
            previous = self.pending.get(key)
            if previous:
                existing = self.verifications.entries.get(previous)
                if existing and existing.owner != (context.workspace_id, context.user_id, context.conversation_id):
                    raise AuthFailure('verification_busy', '同一客户导出正在另一对话等待验证，请先完成或取消原验证。', 409)
                try:
                    entry = self.verifications.get(context, previous)
                    if entry.state in ('sent', 'received'):return {'code': 0, 'data': {**self.verifications.required(entry), 'job_id': job_id, 'shop_id': shop, 'complete': False, 'sms_sent': True}}
                    if entry.state == 'checking':
                        return status('verification_submitted', next_action='原验证已提交，请继续提交引用或等待校验结果，不重发短信。')
                except AuthFailure:pass
                self.pending.pop(key, None)
            if attempt in self.attempts:
                return status('verification_wait_ended', sms_sent=False, next_action='本轮验证等待已结束，不自动重发；请等待用户重新发起续接。')
            if not interactive:
                return status('verification_client_required', sms_sent=False, error={'code': 'verification_client_required',
                    'message': '客户文件需要短信验证，请在支持验证码输入的桌面客户端续接同一job_id。'})
            async with self.youzan.operation_guard(user) if hasattr(self.youzan, 'operation_guard') else nullcontext():
                validate()
                async with self.client(credentials) as client:
                    try:
                        response = await client.get(PAGE, headers={'Accept': 'text/html'})
                    except httpx.HTTPError:
                        raise AuthFailure('customer_verification_unavailable', '无法读取客户验证页面；原任务已保留，未发送短信。', 502) from None
                    if response.status_code != 200 or len(response.content) > 2*1024*1024:
                        raise AuthFailure('customer_verification_session_required', '现有会话无法进入客户页面，未发送短信。', 409)
                    csrf = extract_csrf(response.text)
                    state = await self.request(client, 'GET', '/api/captcha/sms/cache.json',
                                               params={'operationType': 'CUSTOMER_EXPORT', 'csrf_token': csrf})
                    if state.get('method') == 'NO_CERT':return await resume(self.download_credentials(credentials, client, csrf))
                    if state.get('method') != 'SMS_CERT':
                        raise AuthFailure('verification_unsupported', '客户导出要求未支持的验证方式；原任务已保留。', 409)
                    with self.youzan.repo.transaction(write=False) as records:
                        mobile = records['connections'].get(owner_key(user), {}).get('account', '')
                    if not re.fullmatch(r'\d{11}', mobile):
                        raise AuthFailure('verification_mobile_required', '当前有赞绑定账号缺少可用的验证手机号。', 409)
                    self.attempts[attempt] = now
                    async with self.youzan.browser_slots if hasattr(self.youzan, 'browser_slots') else nullcontext():
                        sent = await self.sms_sender(client, credentials, mobile, validate)
                    if sent.get('status') in ('slider_required', 'challenge_required'):
                        return status(sent['status'], sms_sent=False, needs_processing=True,
                            error={'code': 'youzan_'+sent['status'], 'message': '客户导出验证待处理，短信未确认发送，原任务保留。'})
                    if sent.get('status') != 'sent':
                        raise AuthFailure('youzan_customer_sms_failed', '未确认客户导出短信发送成功，未开始倒计时。', 409)
                    csrf = sent['csrf'];cookies = httpx.Cookies(client.cookies);agent = client.headers['User-Agent']
            validate()
            async def submit(code, recheck):
                async with self.youzan.operation_guard(user) if hasattr(self.youzan, 'operation_guard') else nullcontext():
                    validate();recheck()
                    async with self.client(credentials) as client:
                        client.cookies = cookies;client.headers['User-Agent'] = agent
                        result = await self.request(client, 'POST', '/api/captcha/sms/check.json',
                            data={'biz': 'trade_export_double_check', 'mobile': '+86-'+mobile,
                                  'platform': 'pc', 'smsCaptcha': code, 'csrf_token': csrf})
                        if result.get('success') is not True:
                            raise AuthFailure('verification_invalid', '客户导出验证码错误，请在剩余时间内重新填写。', 409)
                        state = await self.request(client, 'GET', '/api/captcha/sms/cache.json',
                            params={'operationType': 'CUSTOMER_EXPORT', 'csrf_token': csrf})
                        if state.get('method') != 'NO_CERT':
                            raise AuthFailure('verification_invalid', '平台尚未确认客户下载验证通过。', 409)
                        ephemeral = self.download_credentials(credentials, client, csrf)
                        validate();recheck()
                        return await resume(ephemeral)
            challenge = self.verifications.issue(context, channel='youzan', purpose='有赞客户分群导出',
                destination=mobile[:3]+'****'+mobile[-4:], submitter=submit, validate=validate)
            self.pending[key] = challenge['challenge_id']
            return {'code': 0, 'data': {**challenge, 'job_id': job_id, 'shop_id': shop, 'complete': False, 'sms_sent': True}}

    async def handle(self, dispatcher, context, canonical, result, interaction):
        rows = result.get('shops')
        if rows is not None and (not isinstance(rows, list) or len(rows) != 1):return result
        wrapped = rows[0].get('data') if rows else result
        identifier = challenge_job(wrapped)
        if not identifier:return result
        shop = str(rows[0]['kdt_id']) if rows else str((wrapped.get('data') or {}).get('shop_id', ''))
        user = dispatcher._check_command(context, 'youzan.customer-segment', canonical)
        check = lambda: dispatcher._check_command(context, 'youzan.customer-segment', canonical)
        async def resume(ephemeral):
            check()
            args = ['youzan','customer-segment','--input',json.dumps({'action':'resume','job_id':identifier}),'--format','json']
            dispatcher._check_command(context, 'youzan.customer-segment', args)
            result = await dispatcher._run(args, user, credentials=ephemeral)
            check()
            # verification-submit is channel neutral: expose a failed continuation
            # at its normal error boundary as well as in the resumable job receipt.
            data = result.get('data', {})
            if data.get('error') or data.get('cleanup_error'):
                result = {**result, 'error': data.get('error') or data['cleanup_error']}
            return result
        try:
            credentials = self.youzan.tool_credentials(user, shop)
            answer = await self.prepare(user, context, identifier, credentials, check, resume,
                interactive=interaction is not None and not context.background_run and context.verification_inputs)
            data = answer.get('data', {})
            if data.get('status') == 'verification_required':
                entry = self.verifications.get(context, data['challenge_id'])
                received = await interaction({'kind':'verification','entry':entry})
                check()
                answer = {'code':0,'data':{**received,'job_id':identifier,'shop_id':shop,'complete':False}}
        except AuthFailure as error:
            answer = {'code':0,'data':{'status':'verification_send_failed','job_id':identifier,'complete':False,'sms_sent':False,
                'error':{'code':error.code,'message':error.message}}}
        if rows:
            from .tool_runtime import tool_failed
            return {**result,'shops':[{**rows[0],'data':answer}],
                    'partial':tool_failed('youzan.customer-segment',canonical,answer)}
        return answer
