"""Bounded, owner-scoped DSH failure records; never persist prompts or stderr."""
import fcntl
import json
import logging
import os
import re
import time

from galaxy_cli.file_scope import root_directory, regular_file
from .account_storage import Accounts, enabled

LOG = logging.getLogger(__name__)
ATOM = re.compile(r'[A-Za-z_][A-Za-z0-9_.-]{0,79}')
FLAGS = {'heap_oom', 'no_space', 'too_many_files', 'permission_denied', 'timed_out', 'transport_closed'}


def provider_diagnostic(status, raw, request_bytes, secret=''):
    """Classify rejection metadata without logging provider text or model input."""
    facts = {'provider_http_status': status, 'provider_request_bytes': request_bytes}
    try:
        body = json.loads(raw)
        error = body.get('error', {}) if isinstance(body, dict) else {}
        if not isinstance(error, dict): error = {}
        for field in ('type', 'code'):
            value = error.get(field)
            if isinstance(value, str) and ATOM.fullmatch(value) and not (secret and secret in value):
                facts['provider_error_' + field] = value
        message = str(error.get('message', '')).lower()
        if status == 413 or any(term in message for term in ('maximum context', 'context length', 'context window', 'input too long', 'request too large', 'request body too large')):
            facts['provider_error_kind'] = 'input_too_large'
        elif error.get('type') in ('overloaded_error', 'overloaded'):
            facts['provider_error_kind'] = 'overloaded'
        elif error.get('type') == 'rate_limit_error':
            facts['provider_error_kind'] = 'rate_limited'
    except (ValueError, TypeError):
        pass
    return facts


def provider_message(facts):
    status = facts['provider_http_status']
    if status == 200:
        message = {'overloaded': 'DeepSeek 服务繁忙，本轮响应中断，请稍后重试。',
                   'rate_limited': 'DeepSeek 请求受到限流，本轮响应中断，请稍后重试。',
                   'input_too_large': 'DeepSeek 拒绝了过大的会话输入。'}.get(
                       facts.get('provider_error_kind'), 'DeepSeek 在响应流中返回错误，本轮已停止。')
        return message + ('（' + facts['provider_error_type'] + '）' if facts.get('provider_error_type') else '')
    message = {401: 'API Key 无效，请检查配置。', 403: 'API Key 无权访问当前模型。',
               402: 'DeepSeek 余额不足，请检查服务商余额。',
               429: 'AI 服务请求过多或额度不足，请稍后重试。'}.get(status)
    if not message:
        message = ('DeepSeek 拒绝了过大的会话输入。' if facts.get('provider_error_kind') == 'input_too_large' else
                   'DeepSeek 拒绝当前请求，请检查会话上下文或请求参数。' if status in (400, 422) else
                   'DeepSeek 原生接口返回异常，本轮已停止。')
    return message + '（HTTP ' + str(status) + ('，' + facts['provider_error_type'] if facts.get('provider_error_type') else '') + '）'


def diagnostic(value):
    """Only fixed metadata crosses from the sandbox into trusted logs."""
    if not isinstance(value, dict):return {}
    result = {}
    for key in ('code', 'stage', 'exception_type', 'finish_reason', 'detail', 'provider_error_type', 'provider_error_code', 'provider_error_kind',
                'sdk_event_type', 'sdk_error_type', 'sdk_error_code'):
        item = value.get(key)
        if isinstance(item, str) and ATOM.fullmatch(item):result[key] = item
    for key in ('returncode', 'runtime_exit_code', 'rpc_code', 'stderr_bytes', 'provider_http_status', 'provider_request_bytes',
                'limit_bytes', 'actual_bytes', 'file_count', 'provider_got_final', 'provider_got_stop', 'sdk_error_events'):
        item = value.get(key)
        if type(item) is int and abs(item) <= 2**53:result[key] = item
    if isinstance(value.get('stderr_flags'), list):
        result['stderr_flags'] = sorted(set(x for x in value['stderr_flags'] if isinstance(x, str) and x in FLAGS))
    return result


def record(turn, error):
    if turn.failure is not None:return turn.failure
    context = turn.context
    value = {'created_at': time.time(), 'run_id': turn.identifier, 'user_id': context.user_id,
        'workspace_id': context.workspace_id, 'conversation_id': context.conversation_id,
        'error_code': error.code if isinstance(error.code, str) and ATOM.fullmatch(error.code) else 'dsh_failed',
        'completed_tool_calls': len(turn.events), 'model_calls': turn.model_calls,
        'diagnostic': {**diagnostic(turn.failure_diagnostic), **diagnostic(getattr(error, 'upstream', {}))},
        'broker_errors': [{key: row[key] for key in ('route', 'code', 'at', 'file_id', 'provider_http_status',
                           'provider_request_bytes', 'provider_error_type', 'provider_error_code', 'provider_error_kind') if key in row}
            for row in getattr(turn, 'gateway_failures', [])[-8:]]}
    turn.failure = value
    # Always log, including partial successes and when debug mode is disabled.
    LOG.error('dsh_turn_failed %s', json.dumps(value, ensure_ascii=False, separators=(',', ':')))
    try:
        directory = turn.ai.dispatcher.directory
        if enabled(directory):
            folder = Accounts(directory).path({'id': context.user_id, 'workspace_id': context.workspace_id}, 'logs')
            with root_directory(folder) as root:
                fd = os.open('.dsh-errors.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=root)
                try:
                    regular_file(fd);fcntl.flock(fd, fcntl.LOCK_EX)
                    name = 'dsh-errors.jsonl'
                    fd_data = os.open(name, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=root)
                    try:
                        if regular_file(fd_data).st_size >= 1024 * 1024:
                            os.close(fd_data);fd_data = None
                            os.replace(name, 'dsh-errors.previous.jsonl', src_dir_fd=root, dst_dir_fd=root)
                            fd_data = os.open(name, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=root)
                        with os.fdopen(fd_data, 'ab') as stream:
                            fd_data = None
                            stream.write(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode() + b'\n')
                            stream.flush();os.fsync(stream.fileno())
                    finally:
                        if fd_data is not None:os.close(fd_data)
                finally:os.close(fd)
    except (OSError, RuntimeError, ValueError, AttributeError) as failure:
        # Logging must never replace the original execution failure.
        LOG.warning('dsh_failure_log_unavailable run_id=%s exception_type=%s', turn.identifier, type(failure).__name__)
    return value
