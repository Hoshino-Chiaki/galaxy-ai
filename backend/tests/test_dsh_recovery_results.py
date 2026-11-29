import copy
import json
from pathlib import Path
from types import SimpleNamespace

from xingxu.agent_runtime import ContextPolicy
from xingxu.conversation_context import ConversationContext
from xingxu.dsh_history import cache_events, recovery_message


def example():
    events = [
        {'id': 'metadata', 'command': 'galaxy-cli youzan customer-segment', 'status': 'success',
         'result': {'code': 0, 'data': {'features': ['large-definition-' * 320000], 'total': 150}}},
        {'id': 'export', 'command': 'galaxy-cli youzan order-export', 'status': 'success',
         'result': {'status': 'downloaded', 'complete': True, 'sandbox_path': '/account-cache/orders.csv', 'rows': 90425,
                    'files': [{'sandbox_path': '/account-cache/goods.csv', 'rows': 90425}]}},
        {'id': 'write', 'command': 'galaxy-cli youzan customer-segment', 'status': 'error',
         'result': {'code': 0, 'data': {'status': 'export_unconfirmed', 'job_id': 'job-a', 'cleanup': 'pending'}}},
        {'id': 'cancelled', 'command': 'galaxy-cli youzan customer-get', 'status': 'cancelled',
         'result': {'error': {'code': 'interrupted', 'message': '已打断'}}}]
    item = {'id': 'assistant-a', 'role': 'assistant', 'content': '已停止回复。', 'interrupted': True, 'tool_events': events,
            'model_context': [{'role': 'assistant', 'content': '已记录的工具结果：' + json.dumps(events, ensure_ascii=False)}]}
    return [{'role': 'user', 'id': 'user-a', 'content': '只要人数。不要重复导出已成功取得的数据。' + '完整业务要求。' * 30000}, item]


def test_interrupted_restore_references_exact_data_without_cutting_user_instructions(tmp_path):
    history = example(); original = copy.deepcopy(history)
    cache = tmp_path / 'account-a-cache'; cache.mkdir()
    files = SimpleNamespace(cache=lambda user: cache)
    user = {'id': 'account-a', 'workspace_id': 'workspace-a'}
    reference = lambda item: cache_events(files, user, 'conversation-a', item)
    memory = ConversationContext(history, None, ContextPolicy(input_tokens=4096), deepseek=True)
    wire = [{'role': 'system', 'content': '服务器权限'}, {'role': 'user', 'content': '继续，不重跑'}]
    rebuilt = memory.restore_for_dsh(wire, tool_reference=reference)
    assert rebuilt[0] == wire[0] and rebuilt[-1] == wire[-1]
    assert rebuilt[1]['content'] == history[0]['content']
    restored = rebuilt[2]['content']
    assert len(restored) < 5000 and 'large-definition-' not in restored
    assert all(text in restored for text in ('90425', '/account-cache/orders.csv', '/account-cache/goods.csv',
                                              'export_unconfirmed', 'job-a', 'cancelled', '不能视为成功'))
    meta = json.loads(restored.split('\n')[-1])['full_results']
    path = cache / meta['sandbox_path'].removeprefix('/account-cache/')
    assert json.loads(path.read_text())['tool_events'] == history[1]['tool_events']
    assert history == original
    assert not any(m.get('tool_calls') or m['role'] == 'tool' for m in rebuilt)
    assert memory.restore_for_dsh(wire, tool_reference=reference) == rebuilt
    assert len(list(cache.rglob('*.meta.json'))) == 1, 'Retries must reuse the lossless snapshot'


def test_new_stop_message_stays_small_but_authoritative_events_are_unchanged():
    history = example(); events = history[1]['tool_events']; original = copy.deepcopy(events)
    message = recovery_message('已停止回复。', events)
    assert len(message['content']) < 5000 and 'large-definition-' not in message['content']
    assert '90425' in message['content'] and events == original


def test_completed_tool_turns_are_also_safe_when_later_cancellation_rebuilds_history(tmp_path):
    history = example(); history[1].pop('interrupted'); history[1]['content'] = '结果为 42 人，尚未提交新的导出。'
    cache = tmp_path / 'cache'; cache.mkdir()
    files = SimpleNamespace(cache=lambda user: cache)
    user = {'id': 'a', 'workspace_id': 'w'}
    memory = ConversationContext(history, None, ContextPolicy(input_tokens=4096))
    rebuilt = memory.restore_for_dsh([{'role': 'user', 'content': '继续'}],
        tool_reference=lambda item: cache_events(files, user, 'c', item))
    assert '结果为 42 人' in rebuilt[1]['content'] and len(rebuilt[1]['content']) < 5000


def test_history_snapshots_are_separate_for_each_account(tmp_path):
    _, item = example()
    paths = []
    def root(user):
        path = tmp_path / user['id']; path.mkdir(exist_ok=True); return path
    files = SimpleNamespace(cache=root)
    for identifier in ('a', 'b'):
        user = {'id': identifier, 'workspace_id': 'same-company'}
        ref = cache_events(files, user, 'same-conversation', item)
        paths.append(root(user) / ref['sandbox_path'].removeprefix('/account-cache/'))
    assert paths[0] != paths[1] and all(p.is_file() for p in paths)
