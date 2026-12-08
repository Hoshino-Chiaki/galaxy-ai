"""Fixed browser adapter using the same profile lease as Youzan."""
import asyncio
import fcntl
import os

from ..account_storage import atomic_json, read_json
from ..auth import AuthFailure
from ..browser import OutputLimitExceeded, VirtualDisplay, run_json_process
from .constants import MESSAGES


class MeituanLoginAdapter:
    def __init__(self, root):
        self.root = root

    async def __call__(self, account, password, profile, progress, *, interactive=None, accept_terms=False, login_method='password'):
        profile.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor = os.open(profile / '.galaxy-profile.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            async with asyncio.timeout(600):
                await progress('browser_waiting')
                while True:
                    try:
                        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        await asyncio.sleep(.1)
                return await self._run(account, password, profile, progress,
                                       interactive=interactive, accept_terms=accept_terms, login_method=login_method)
        except TimeoutError:
            raise AuthFailure('timeout', MESSAGES['timeout'], 504) from None
        finally:
            os.close(descriptor)

    async def _run(self, account, password, profile, progress, *, interactive, accept_terms, login_method='password'):
        display = VirtualDisplay(self.root / 'backend/runtime/xvfb/usr')
        try:
            prefix = display.prefix()
        except FileNotFoundError:
            raise AuthFailure('background_unavailable', MESSAGES['background_unavailable'], 503) from None
        script = self.root / 'backend/meituan/login.cjs'
        packages = [self.root / 'backend/browser/node_modules/playwright-core/package.json',
                    self.root / 'session_research/runtime/node_modules/playwright-core/package.json']
        if not script.is_file() or not any(package.is_file() for package in packages):
            raise AuthFailure('login_runtime_unavailable', MESSAGES['login_runtime_unavailable'], 503)
        bindings_file = profile / '.channel-bindings.json'
        bindings = read_json(bindings_file, {})
        runtime_file = profile / '.meituan-runtime.json'
        native_runtime = 'native-cdp-v1'
        runtime_changed = read_json(runtime_file, {}).get('version') != native_runtime
        final, secret = {}, None

        async def receive(event):
            nonlocal final, secret
            if event.get('event') == 'managed_credentials':
                secret = {key: event.get(key) for key in ('storage_state', 'session_storage', 'expires_at')}
            elif event.get('event') == 'channel_state_reset':
                # Bind after clearing, before submitting the new account. A failed
                # attempt must not let the previous account reuse a partial session.
                atomic_json(bindings_file, {**bindings, 'meituan': account})
                atomic_json(runtime_file, {'version': native_runtime})
            elif event.get('event'):
                await progress(event['event'])
            elif 'result' in event:
                final = event

        async def respond(event):
            if interactive is None:
                raise AuthFailure('verification_required', MESSAGES['verification_required'], 409)
            return await interactive(event)

        try:
            code = await run_json_process((*prefix, '/usr/bin/node', str(script)),
                {'account': account, 'password': password, 'profile': str(profile),
                 'accept_terms': accept_terms, 'login_method': login_method,
                 'reset_account': runtime_changed or bindings.get('meituan') != account},
                cwd=self.root, environment={**display.environment(), 'HOME': str(profile),
                    'XDG_CONFIG_HOME': str(profile / 'config'), 'XDG_CACHE_HOME': str(profile / 'cache')},
                on_event=receive, interactive=respond, timeout=480,
                output_limit=2 * 1024 * 1024, line_limit=2 * 1024 * 1024)
        except TimeoutError:
            raise AuthFailure('timeout', MESSAGES['timeout'], 504) from None
        except (OutputLimitExceeded, OSError):
            raise AuthFailure('browser_or_adapter_error', MESSAGES['browser_or_adapter_error'], 502) from None
        if code == 0 and secret and final.get('authenticated') is True:
            atomic_json(bindings_file, {**bindings, 'meituan': account})
            return {**secret, 'authenticated': True}
        result = final.get('result')
        failures = {'credentials_missing', 'terms_required', 'verification_expired', 'login_runtime_unavailable',
                    'browser_missing', 'official_sdk_unavailable', 'login_unconfirmed', 'slider_rejected', 'sms_send_failed',
                    'sms_code_rejected', 'login_rejected', 'timeout', 'browser_or_adapter_error'}
        result = result if result in failures else 'browser_or_adapter_error'
        raise AuthFailure(result, MESSAGES[result], 502)
