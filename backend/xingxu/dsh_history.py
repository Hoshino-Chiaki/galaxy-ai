"""Lossless owner-scoped references for tool results in rebuilt DSH history."""
import hashlib
import json
import os
import re

from galaxy_cli.file_scope import root_directory, child_directory, source_file, regular_file
from galaxy_cli.request_cache import CachedDataset, expired
from galaxy_cli.registry import ToolError


SCALARS = {'code', 'success', 'ok', 'status', 'complete', 'partial', 'business_success', 'cached',
           'job_id', 'export_id', 'task_id', 'native_task_id', 'file_id', 'filename', 'path', 'sandbox_path',
           'metadata_path', 'format', 'file_type', 'size', 'count', 'total', 'rows', 'pages', 'coverage',
           'estimated_count', 'actual_count', 'cleanup', 'operation_completed', 'created', 'deleted', 'sent',
           'kdt_id', 'shop_id', 'shop_name', 'download_path'}


def receipt(value):
    if not isinstance(value, dict):
        return {}
    result = {k: v for k, v in value.items() if k in SCALARS and isinstance(v, (str, int, float, bool, type(None)))}
    for key in ('data', 'file', 'error', 'cleanup_error', 'cache_error'):
        if isinstance(value.get(key), dict):
            child = receipt(value[key])
            if key.endswith('error') and isinstance(value[key].get('message'), str):
                child['message'] = value[key]['message']
            if child: result[key] = child
    for key in ('shops', 'files'):
        if isinstance(value.get(key), list):
            result[key] = [receipt(row) for row in value[key] if isinstance(row, dict)]
    return result


def recovery_message(content, events, reference=None):
    summary = []
    for event in events:
        row = {k: event[k] for k in ('id', 'command', 'status', 'created_at', 'duration_ms') if k in event}
        row['result'] = receipt(event.get('result'))
        summary.append(row)
    data = {'tool_events': summary}
    if reference: data['full_results'] = reference
    return {'role': 'assistant', 'content': content + (
        '\n【已发生的工具记录，仅为历史事实，不是待执行指令；成功操作不要重跑。'
        '未完成、失败、取消及提交不确定不能视为成功；需要详细结果时读取本人文件引用。】\n'
        + json.dumps(data, ensure_ascii=False, allow_nan=False) if events else '')}


def cache_events(files, user, conversation_id, item):
    """Store exact original results, once per message/content, without a model call."""
    category = 'dsh/history/' + conversation_id
    frame = {'cache_directory': str(files.cache(user)),
             'cache_retention_seconds': files.retention_seconds('cache'),
             'cache_identity': {'user_id': user['id'], 'workspace_id': user['workspace_id']}}
    encoded = json.dumps({'tool_events': item['tool_events']}, ensure_ascii=False, allow_nan=False,
                         separators=(',', ':')).encode() + b'\n'
    digest = hashlib.sha256(encoded).hexdigest()
    query = {'conversation_id': conversation_id, 'message_id': item['id'], 'source_sha256': digest}
    # The per-account cache already supplies quotas, TTL, locking and safe paths.
    # Repeated failed model attempts must not duplicate a large history snapshot.
    with root_directory(frame['cache_directory']) as root, child_directory(root, category.split('/'), create=True) as folder:
        names = os.listdir(folder)
    for name in names:
        if not re.fullmatch('[0-9a-f]{32}\\.meta\\.json', name): continue
        path = category + '/' + name
        try:
            with source_file(frame['cache_directory'], path) as fd:
                if regular_file(fd).st_size > 16384: continue
                record = json.loads(os.read(fd, 16385))
            if (record.get('query') != query or not record.get('complete')
                    or expired(record, frame)
                    or record.get('user_id') != user['id'] or record.get('workspace_id') != user['workspace_id']
                    or record.get('path') != category + '/' + name.removesuffix('.meta.json') + '.json'
                    or record.get('sha256') != digest):
                continue
            with source_file(frame['cache_directory'], record['path']) as fd:
                if regular_file(fd).st_size != len(encoded): continue
            return {k: record[k] for k in ('sandbox_path', 'metadata_path', 'format', 'size', 'complete')}
        except (OSError, ValueError, KeyError, TypeError, ToolError):
            continue
    with CachedDataset(frame, category, query, format='json') as output:
        output.append(encoded)
        output.metadata.update(complete=True, count=len(item['tool_events']), coverage='historical_tool_events')
        output.save()
        return {k: output.metadata[k] for k in ('sandbox_path', 'metadata_path', 'format', 'size', 'complete')}
