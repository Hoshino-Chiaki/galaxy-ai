"""User-owned encrypted credentials and an interactive, cancellable login task."""
import asyncio
import copy
import json
import math
import time
import uuid
from pathlib import Path

import httpx
from cryptography.fernet import InvalidToken

from ..account_storage import Accounts, enabled as account_files, owner_key, scoped
from ..auth import AuthFailure
from ..store import JsonRepository
from .constants import MESSAGES, ROOT
from .login import MeituanLoginAdapter
from .business import MeituanBusinessAdapter, download_export


class MeituanService:
    def __init__(self, directory, cipher, *, login_runner=None, authorize=None, business_runner=None):
        self.directory = Path(directory)
        self.repo = JsonRepository(directory, 'meituan', ('connections',))
        self.cipher = cipher
        self.login_runner = login_runner or MeituanLoginAdapter(ROOT)
        self.business_runner = business_runner or MeituanBusinessAdapter(ROOT)
        self.authorize = authorize
        self.tasks, self.verifications = {}, {}
        self.operations = set()
        self.browser_slots = asyncio.Semaphore(2)
        self.verification_seconds = 180
        with self.repo.transaction() as state:
            for record in state['connections'].values():
                if record.get('job', {}).get('status') == 'running':
                    self._finish(record, 'interrupted')

    def _seal(self, value):
        return self.cipher.encrypt(json.dumps(value, ensure_ascii=False, allow_nan=False).encode()).decode()

    def _open(self, value):
        try:
            return json.loads(self.cipher.decrypt(value.encode()))
        except (InvalidToken, ValueError, TypeError, AttributeError):
            raise AuthFailure('credential_unavailable', '美团凭证无法读取，请重新保存账号密码。', 503) from None

    def _authorize(self, user, token):
        if self.authorize is None:
            return
        current = self.authorize(token)['user']
        if owner_key(current) != owner_key(user) or 'meituan:configure' not in current['permissions']:
            raise AuthFailure('forbidden', MESSAGES['forbidden'], 403)

    @staticmethod
    def _finish(record, code, *, success=False):
        record['job'].update(status='success' if success else 'failed', code=code,
                             message=MESSAGES[code], finished_at=int(time.time()))

    def _public(self, record):
        record = record or {}
        session = record.get('session', {})
        expires = session.get('expires_at')
        expired = bool(expires and expires <= time.time())
        present = bool(session.get('secret'))
        return {'configured': bool(record), 'account': record.get('account', ''),
                'login_method': record.get('login_method', 'password'),
                'has_password': bool(record.get('password')), 'connected': present and not expired,
                'last_login_at': record.get('last_login_at'),
                'session': {'present': present, 'expired': expired, 'updated_at': session.get('updated_at'),
                            'expires_at': expires}, 'job': copy.deepcopy(record.get('job') or None),
                'verification': None}

    def summary(self, user, *, verification_token=None):
        with scoped(self.repo, user, write=False) as state:
            result = self._public(state['connections'].get(owner_key(user)))
        pending = self.verifications.get(owner_key(user))
        if (pending and pending['token'] == verification_token and not pending['future'].done()
                and pending['prompt']['expires_at'] > time.time()):
            result['verification'] = copy.deepcopy(pending['prompt'])
        return result

    def _busy(self, key, record):
        if key in self.tasks or key in self.operations or record.get('job', {}).get('status') == 'running':
            raise AuthFailure('busy', MESSAGES['busy'], 409)

    def save(self, user, body):
        key = owner_key(user)
        with scoped(self.repo, user) as state:
            old = state['connections'].get(key, {})
            self._busy(key, old)
            password = (body.password if 'password' in body.model_fields_set else
                        self._open(old['password']) if old.get('account') == body.account and old.get('password') else '')
            if body.login_method == 'password' and not password:
                raise AuthFailure('credentials_missing', MESSAGES['credentials_missing'], 422)
            record = {'id': old.get('id') or str(uuid.uuid4()), 'revision': str(uuid.uuid4()),
                      'account': body.account, 'login_method': body.login_method,
                      'password': self._seal(password) if password else None, 'updated_at': int(time.time()), 'job': {}}
            if old.get('account') == body.account:
                for field in ('session', 'last_login_at'):
                    if field in old:
                        record[field] = copy.deepcopy(old[field])
            state['connections'][key] = record
            return self._public(record)

    async def start(self, user, token=None, *, interactive_verification=True, accept_terms=False):
        self._authorize(user, token)
        key = owner_key(user)
        with scoped(self.repo, user) as state:
            record = state['connections'].get(key)
            if not record or (record.get('login_method', 'password') == 'password' and not record.get('password')):
                raise AuthFailure('credentials_missing', MESSAGES['credentials_missing'], 422)
            self._busy(key, record)
            record['job'] = {'id': str(uuid.uuid4()), 'status': 'running', 'code': 'starting',
                             'message': MESSAGES['starting'], 'started_at': int(time.time()), 'finished_at': None}
            snapshot = copy.deepcopy(record)
            result = self._public(record)
        task = asyncio.create_task(self._run(user, snapshot, token, interactive_verification, accept_terms))
        self.tasks[key] = task
        task.add_done_callback(lambda done: self.tasks.pop(key, None) if self.tasks.get(key) is done else None)
        return result

    def _update(self, user, snapshot, code, *, status='running', values=None):
        with scoped(self.repo, user) as state:
            record = state['connections'].get(owner_key(user))
            if (not record or record['revision'] != snapshot['revision']
                    or record.get('job', {}).get('id') != snapshot['job']['id']):
                raise AuthFailure('stale', '登录配置已变更，请重新连接。', 409)
            record.update(values or {})
            if status == 'running':
                record['job'].update(code=code, message=MESSAGES[code])
            else:
                self._finish(record, code, success=status == 'success')

    async def _ask(self, user, snapshot, token, event):
        self._authorize(user, token)
        if event.get('kind') not in ('send', 'code'):
            raise AuthFailure('login_unconfirmed', MESSAGES['login_unconfirmed'], 502)
        key = owner_key(user)
        prompt = {'id': str(uuid.uuid4()), 'kind': event['kind'], 'rejected': event.get('rejected') is True,
                  'expires_at': int(time.time()) + self.verification_seconds}
        future = asyncio.get_running_loop().create_future()
        pending = {'token': token, 'prompt': prompt, 'future': future}
        self.verifications[key] = pending
        try:
            self._update(user, snapshot, 'verification_pending')
            action = await asyncio.wait_for(future, timeout=self.verification_seconds)
            self._authorize(user, token)
            self._update(user, snapshot, 'verification_submitted')
            return action
        except TimeoutError:
            raise AuthFailure('verification_expired', MESSAGES['verification_expired'], 408) from None
        finally:
            if self.verifications.get(key) is pending:
                self.verifications.pop(key, None)

    def submit_verification(self, user, body, token):
        self._authorize(user, token)
        pending = self.verifications.get(owner_key(user))
        if (not pending or pending['token'] != token or pending['future'].done()
                or pending['prompt']['id'] != str(body.id) or pending['prompt']['expires_at'] <= time.time()):
            raise AuthFailure('verification_expired', MESSAGES['verification_expired'], 409)
        if body.kind != pending['prompt']['kind']:
            raise AuthFailure('invalid_verification', '请完成当前验证步骤。', 422)
        # Routes execute on a worker thread; wake the task on its own event loop.
        future = pending['future']
        action = body.model_dump(exclude={'id'})
        pending['prompt']['expires_at'] = 0  # Claim once before scheduling delivery.
        future.get_loop().call_soon_threadsafe(lambda: future.set_result(action) if not future.done() else None)
        return self.summary(user, verification_token=token)

    async def _run(self, user, snapshot, token, interactive_verification, accept_terms):
        async def progress(code):
            self._authorize(user, token)
            if code in {'browser_waiting', 'browser_ready', 'form_ready', 'slider_running', 'sms_sent', 'session_check'}:
                self._update(user, snapshot, code)

        async def interactive(event):
            return await self._ask(user, snapshot, token, event)

        try:
            profile = (Accounts(self.directory).browser(user) if account_files(self.directory) else
                       self.directory / 'meituan-profiles' / snapshot['id'])
            profile.mkdir(parents=True, exist_ok=True, mode=0o700)
            profile.chmod(0o700)
            async with self.browser_slots:
                self._authorize(user, token)
                options = {'interactive': interactive if interactive_verification else None, 'accept_terms': accept_terms}
                if snapshot.get('login_method') == 'sms':
                    options['login_method'] = 'sms'
                result = await self.login_runner(snapshot['account'],
                    self._open(snapshot['password']) if snapshot.get('password') else '', profile, progress, **options)
            state = result.get('storage_state') if isinstance(result, dict) else None
            if (not isinstance(result, dict) or result.get('authenticated') is not True or not isinstance(state, dict)
                    or not isinstance(state.get('cookies'), list) or not state['cookies']
                    or not isinstance(state.get('origins'), list)):
                raise AuthFailure('login_unconfirmed', MESSAGES['login_unconfirmed'], 502)
            secret = self._seal({'storage_state': state, 'session_storage': result.get('session_storage', [])})
            if len(secret) > 2 * 1024 * 1024:
                raise AuthFailure('login_unconfirmed', MESSAGES['login_unconfirmed'], 502)
            expires = result.get('expires_at')
            if expires is not None and (type(expires) not in (int, float) or not math.isfinite(expires) or expires <= time.time()):
                raise AuthFailure('login_unconfirmed', MESSAGES['login_unconfirmed'], 502)
            self._authorize(user, token)
            now = int(time.time())
            self._update(user, snapshot, 'success', status='success', values={
                'session': {'secret': secret, 'updated_at': now, 'expires_at': int(expires) if expires else None},
                'last_login_at': now})
        except asyncio.CancelledError:
            self._update(user, snapshot, 'cancelled', status='failed')
            raise
        except AuthFailure as error:
            code = error.code if error.code in MESSAGES else 'forbidden' if error.status in (401, 403) else 'failed'
            self._update(user, snapshot, code, status='failed')
        except Exception:
            self._update(user, snapshot, 'failed', status='failed')

    async def cancel(self, user):
        key = owner_key(user)
        task = self.tasks.get(key)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            if self.tasks.get(key) is task:
                self.tasks.pop(key, None)
            # A task cancelled before its coroutine starts cannot run its finally.
            with scoped(self.repo, user) as state:
                record = state['connections'].get(key)
                if record and record.get('job', {}).get('status') == 'running':
                    self._finish(record, 'cancelled')
        return self.summary(user)

    async def close(self):
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        with self.repo.transaction() as state:
            for record in state['connections'].values():
                if record.get('job', {}).get('status') == 'running':
                    self._finish(record, 'interrupted')

    async def run(self, user, name, body, files, check):
        from galaxy_cli.meituan import PERMISSIONS, normalize
        body = normalize(name, body)
        if PERMISSIONS['meituan.' + name] not in user.get('permissions', []):
            raise AuthFailure('forbidden', '没有读取该美团数据的权限。', 403)
        key = owner_key(user)
        with scoped(self.repo, user, write=False) as state:
            record = copy.deepcopy(state['connections'].get(key, {}))
        self._busy(key, record)
        if not self._public(record)['connected']:
            raise AuthFailure('meituan_login_required', '请先在“我的账号→美团闪购”登录。', 409)
        self.operations.add(key)
        try:
            return await self._business(user, name, body, files, check, record, key)
        finally:
            self.operations.discard(key)

    async def _business(self, user, name, body, files, check, record, key):
        profile = (Accounts(self.directory).browser(user) if account_files(self.directory) else
                   self.directory / 'meituan-profiles' / record['id'])
        async with self.browser_slots:
            check()
            result = await self.business_runner(name, body, profile, record['account'], self._open(record['session']['secret']))
            check()
            with scoped(self.repo, user, write=False) as state:
                current = state['connections'].get(key, {})
                if current.get('revision') != record['revision'] or current.get('session') != record.get('session'):
                    raise AuthFailure('connection_changed', '美团登录已变化，请重新查询。', 409)
            download = result.pop('_download', None)
            if download:
                try: result['file'] = await download_export(download, files, user)
                except (OSError, ValueError, TypeError, httpx.HTTPError):
                    raise AuthFailure('meituan_download_failed', '美团导出文件未能保存，请稍后重试下载。', 502) from None
                result['downloaded'] = True
                check()
            return result
