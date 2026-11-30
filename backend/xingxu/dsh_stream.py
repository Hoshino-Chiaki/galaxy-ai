"""Decode native SSE events and retain safe reasons for failed or truncated streams."""
import json

from .auth import AuthFailure
from .dsh_failures import provider_diagnostic, provider_message


class NativeEvents:
    def __init__(self, request_bytes, secret):
        self.request_bytes, self.secret = request_bytes, secret
        self.pending = ''
        self.got_final = self.got_stop = False

    def decode(self, line):
        if not line.startswith('data:'):
            return None
        try:
            value = json.loads(line[5:])
        except ValueError:
            return None
        if not isinstance(value, dict):
            return None
        if value.get('type') == 'error':
            facts = provider_diagnostic(200, json.dumps(value), self.request_bytes, self.secret)
            facts['provider_error_kind'] = facts.get('provider_error_kind', 'stream_error')
            error = AuthFailure('provider_stream_error', provider_message(facts), 502)
            error.upstream = facts
            raise error
        if value.get('type') == 'message_stop':
            self.got_stop = True
        if value.get('type') == 'message_delta' and isinstance(value.get('usage'), dict):
            self.got_final = True
        return value

    def feed(self, chunk, *, final=False):
        self.pending += chunk
        while '\n' in self.pending:
            line, self.pending = self.pending.split('\n', 1)
            value = self.decode(line.rstrip('\r'))
            if value is not None:
                yield value
        if final:
            if self.pending:
                value = self.decode(self.pending.rstrip('\r'))
                self.pending = ''
                if value is not None:
                    yield value
            if not self.got_final or not self.got_stop:
                error = AuthFailure('provider_stream_incomplete', '模型响应流提前结束，未取得完整回答。请稍后重试。', 502)
                error.upstream = {'provider_http_status': 200, 'provider_request_bytes': self.request_bytes,
                    'provider_error_kind': 'incomplete_stream', 'provider_got_final': int(self.got_final),
                    'provider_got_stop': int(self.got_stop)}
                raise error
