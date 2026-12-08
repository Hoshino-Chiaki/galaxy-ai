"""One return boundary for all authenticated business tools, including future ones."""
import asyncio
import hashlib
import json
import os
import re
import threading
from pathlib import PurePosixPath

from galaxy_cli.file_scope import source_file, regular_file, root_directory, child_directory, relative_parts, fingerprint
from galaxy_cli.registry import ToolError
from galaxy_cli.request_cache import CachedDataset

from .account_storage import enabled
from .auth import AuthFailure
from .tool_context import DispatchDenied, strict_json

# These are protocol/control responses consumed directly by the UI or agent.
# Business tools default to file receipts; new platforms do not need an allowlist.
INLINE = {'help', 'time.now', 'interaction.ask', 'task.request-upload', 'excel.create', 'excel.inspect', 'excel.transform', 'file.publish'}
INLINE.update({'youzan.order-export','interaction.verification','interaction.verification-submit'})
INLINE.add('feishu.meeting-join')  # Small control acknowledgement; meeting.id is needed immediately.
INLINE.update({'account.version','file.column-list','jushuitan.order-batch'})  # Small metadata or already-streamed datasets.
INLINE.add('erp.employee-password')  # Password reset returns only a safe acknowledgement.
INLINE.add('youzan.customer-segment')  # Full definitions or compact job receipts; customer rows stay in private files.
INLINE.add('youzan.custom-report')  # Fixed choices, live compatibility and bounded ten-row previews.
INLINE.add('youzan.incentive-export')  # Compact native file metadata with headers, never worksheet data.
INLINE.add('feishu.product-classify')  # Already writes per-row results to the caller's cache.
INLINE.update({'gjp.order-cost', 'gjp.order-profit'})  # Already-streamed owner-bound datasets and small summaries.
INLINE.add('skill.use')  # Instructions must be available immediately, resources stay in private files.
from galaxy_cli.douyin import PERMISSIONS as DOUYIN_CACHE_COMMANDS
INLINE.update(DOUYIN_CACHE_COMMANDS)  # Owner-bound streaming receipts, no duplicate cache.
INLINE.add('message.notice')
INLINE.update({'collaboration.request-create', 'collaboration.progress-update'})
INLINE.add('chat.history')  # Bounded personal chat reads.
INLINE.add('message.send')  # Recipient choices and durable idempotent message receipts are small.
MEITUAN_EXPORTS = {'meituan.trade-export', 'meituan.order-export'}
MEITUAN_FILE_EXTENSIONS = {'.csv', '.xls', '.xlsx', '.zip'}
PRIVATE = re.compile(r'password|secret|cookie|authorization|access_token|refresh_token|credential|csrf|^sid$|^headers$|^session', re.I)


def safe_input(value):
    if isinstance(value, dict):
        return {k: '[已隐藏凭证]' if PRIVATE.search(k) else safe_input(v) for k, v in value.items()}
    if isinstance(value, list):return [safe_input(v) for v in value]
    return value


def cacheable(command, arguments):
    if command in MEITUAN_EXPORTS:
        return body_action(arguments) == 'download'
    if command == 'excel.inspect' and '--input' in arguments and 'path' in strict_json(arguments[arguments.index('--input')+1]):
        return True
    if command in INLINE:
        return False
    if command.startswith('feishu.') and '--input' in arguments:
        body = strict_json(arguments[arguments.index('--input') + 1])
        if body.get('action') == 'help' or 'action' not in body and command.split('.', 1)[1] not in (
                'search', 'document-get', 'folder-list', 'file-download', 'authorized-users'):
            return False
    return True


def cache_failure(command, canonical, result, failed, code):
    # A successful remote mutation cannot be retried as though cache I/O failure
    # meant the business action never happened. Keep its small acknowledgement.
    from .tools import required_permissions, readonly_youzan
    mutation = (command.startswith(('erp.', 'clawbot.')) and 'options' != body_action(canonical)
                or command.startswith('schedule.') and command != 'schedule.list'
                or command.startswith('youzan.') and not readonly_youzan(canonical)
                or command.startswith('feishu.') and 'feishu:write' in required_permissions(command, canonical))
    if mutation and not failed:
        ack = {k: v for k, v in result.items() if k in ('id', 'action', 'created', 'deleted', 'sent', 'success', 'ok', 'code') and isinstance(v, (str, int, bool))}
        return {**ack, 'operation_completed': True, 'cached': False,
                'cache_error': {'code': code, 'message': '业务操作已完成，但结果缓存未保存；请回读核对，勿重复提交。'}}
    if command in MEITUAN_EXPORTS and body_action(canonical) == 'download':
        raise DispatchDenied(code, '美团报表未能写入本人可读取的缓存。请检查缓存空间，沿用原 task_key 重试 download。') from None
    raise DispatchDenied(code, '查询结果未能保存到本人缓存；请检查缓存空间或稍后重试。') from None


def discard(root, receipt):
    """Delete only files allocated by this cache invocation, with no link traversal."""
    for relative in (receipt['path'], receipt['metadata_path'].removeprefix('/account-cache/')):
        parts = relative_parts(relative)
        with root_directory(root) as descriptor, child_directory(descriptor, parts[:-1]) as parent:
            try:os.unlink(parts[-1], dir_fd=parent)
            except FileNotFoundError:pass


def write_result(frame, command, canonical, context, scope, result, failed, cancel, files, user):
    body = strict_json(canonical[canonical.index('--input') + 1]) if '--input' in canonical else {}
    # Inputs can contain an ERP password or user-provided authorization material.
    # Bind the request by hash, not plaintext arguments, in the reusable manifest.
    query = {'command': command, 'action': body.get('action'), 'conversation_id': context.conversation_id,
             'arguments_sha256': hashlib.sha256(json.dumps([canonical, scope], ensure_ascii=False).encode()).hexdigest()}
    inputs = safe_input({'input': body, 'shops': scope})
    if len(json.dumps(inputs, ensure_ascii=False).encode()) <= 8192:
        query['request'] = inputs
    else:
        query['input_omitted'] = True
    category, name = command.split('.', 1)
    meituan_file = command in MEITUAN_EXPORTS and body.get('action') == 'download' and not failed
    binary = (command == 'feishu.file-download' and not failed) or meituan_file
    descriptor = result['file'] if meituan_file else result
    extension = '.bin'
    if meituan_file:
        extension = PurePosixPath(descriptor['filename']).suffix.lower()
        if extension not in MEITUAN_FILE_EXTENSIONS:
            raise ToolError('invalid_export', '美团导出文件格式无效。', 1)
    receipt = None
    with CachedDataset(frame, category + '/' + name, query, format='binary' if binary else 'json',
                       cancel=cancel, binary_extension=extension) as dataset:
        try:
            if binary:
                with source_file(files.workspace(user), descriptor['path']) as source:
                    info = regular_file(source)
                    if info.st_size != descriptor['size']:
                        raise ToolError('file_changed', '下载文件已变化，未缓存。', 1)
                    while chunk := os.read(source, 512 * 1024):
                        dataset.append(chunk)
                    if (dataset.metadata['size'] != descriptor['size']
                            or fingerprint(info) != fingerprint(regular_file(source))):
                        raise ToolError('file_changed', '下载文件已变化，未缓存。', 1)
                dataset.metadata['filename'] = descriptor['filename']
                if meituan_file:
                    dataset.metadata['file_type'] = extension[1:]
                    task = result.get('task', {})
                    dataset.metadata.update({key: task[key] for key in ('begin_date', 'end_date', 'report_type') if key in task})
            else:
                dataset.append(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode() + b'\n')
            dataset.metadata.update(complete=True, count=1, pages=1, coverage='downloaded_file' if binary else 'tool_response',
                                    business_success=not failed, command=command)
            if command == 'gjp.inventory-cost' and isinstance(result.get('data', {}).get('summary'), dict):
                summary = result['data']['summary']
                dataset.metadata.update(complete=summary['complete'], count=summary['processed'],
                                        total=summary['total'], pages=summary['batches'], coverage='requested_barcodes')
            dataset.save()
            receipt = dict(dataset.metadata)
            return receipt
        finally:
            if receipt is None:
                discard(frame['cache_directory'], dataset.metadata)


async def cache_result(dispatcher, context, command, canonical, scope, result, failed):
    if (command in ('meituan.today', 'meituan.history') and not failed and result.get('processing') is True
            and all(section.get('code') == 100 for section in result.get('sections', {}).values())):
        return {**result, 'pending': True, 'note': '美团数据仍在处理中，请稍后查询，不能视为零数据。'}
    if not enabled(dispatcher.directory) or not cacheable(command, canonical):
        return result
    meituan_file = command in MEITUAN_EXPORTS
    if meituan_file and (failed or result.get('downloaded') is not True):
        return result
    user = dispatcher._check_command(context, command, canonical)
    try:
        root = dispatcher.files.cache(user)
    except (AuthFailure, OSError, RuntimeError):
        return cache_failure(command, canonical, result, failed, 'cache_unavailable')
    # The bulk adapter has already streamed and validated its dataset. Reuse it.
    if command == 'gjp.stock-batch' and isinstance(result.get('data'),dict):
        receipt=result['data'].get('file',{})
        if isinstance(receipt.get('path'),str) and receipt.get('sandbox_path')=='/account-cache/'+receipt['path']:
            try:
                with source_file(root,receipt['path']) as descriptor:
                    if regular_file(descriptor).st_size!=receipt['size']:raise ValueError()
                return {**result,'cached':True,'sandbox_path':receipt['sandbox_path'],'format':receipt['format'],
                        'metadata_path':receipt['metadata_path'],'success':not failed}
            except (ToolError,KeyError,ValueError,OSError):
                raise DispatchDenied('invalid_cache_receipt','批量库存缓存回执无效，不能当作完整数据。') from None
    if command == 'youzan.order-search' and isinstance(result.get('data'), dict):
        receipt = result['data']
        if isinstance(receipt.get('path'), str) and receipt.get('sandbox_path') == '/account-cache/' + receipt['path']:
            try:
                with source_file(root, receipt['path']) as descriptor:
                    if regular_file(descriptor).st_size != receipt['size']:raise ValueError()
                return {**result, 'cached': True, 'sandbox_path': receipt['sandbox_path'], 'format': receipt['format'],
                        'metadata_path': receipt['metadata_path']}
            except (ToolError, KeyError, ValueError, OSError):
                raise DispatchDenied('invalid_cache_receipt', '批量数据缓存回执无效，请勿将其当作完整数据。') from None
    frame = {'cache_directory': str(root), 'cache_retention_seconds': dispatcher.files.retention_seconds('cache'),
             'cache_identity': {'user_id': user['id'], 'workspace_id': user['workspace_id']}}
    cancel = threading.Event()
    task = asyncio.create_task(asyncio.to_thread(write_result, frame, command, canonical, context, scope, result, failed, cancel, dispatcher.files, user))
    try:
        receipt = await asyncio.shield(task)
    except asyncio.CancelledError:
        cancel.set()
        try:
            receipt = await task
        except (ToolError, OSError):
            pass
        else:
            discard(root, receipt)
        raise
    except (ToolError, OSError, TypeError, KeyError, ValueError) as error:
        code = error.code if isinstance(error, ToolError) else 'cache_write_failed'
        return cache_failure(command, canonical, result, failed, code)
    try:
        dispatcher._check_command(context, command, canonical)
    except DispatchDenied:
        discard(root, receipt)
        raise
    if (command == 'feishu.file-download' or meituan_file) and not failed:
        # The complete source is now in cache; don't retain a redundant work copy.
        parts = relative_parts(result['file']['path'] if meituan_file else result['path'])
        try:
            with root_directory(dispatcher.files.workspace(user)) as descriptor, child_directory(descriptor, parts[:-1]) as parent:
                os.unlink(parts[-1], dir_fd=parent)
        except (ToolError, OSError):
            pass
    if meituan_file:
        return {**result, 'file': receipt, 'cached': True, 'sandbox_path': receipt['sandbox_path'],
                'metadata_path': receipt['metadata_path'], 'format': receipt['format'],
                'read_hint': '使用 file.sandbox_path 直接读取：CSV/XLS/XLSX 可传 excel.inspect，ZIP 用 zipfile。'
                             '如用户要求附件，再将原文件复制到 /workspace 后调用 file.publish。'}
    cost_summary = ({'summary': result['data']['summary'], 'resume_id': result['data']['resume_id']}
                    if command == 'gjp.inventory-cost' and isinstance(result.get('data', {}).get('summary'), dict) else {})
    return {**receipt, **cost_summary, 'cached': True, 'success': not failed,
            **({'processing': True, 'complete': False} if command.startswith('meituan.') and result.get('processing') is True else {}),
            **({'partial': True} if result.get('partial') is True else {}),
            **({'error': {'code': 'upstream_failed', 'message': '业务工具返回失败，完整错误见缓存；勿将其视为成功结果。'}} if failed else {}),
            'read_hint': ('二进制文件，按filename的扩展名选择解析库；如需发布，先复制到/workspace再file.publish。' if receipt['format'] == 'binary'
                          else '用json.load(open(sandbox_path))读取原始工具JSON。此路径仅代表本次调用结果，不代表已取得所有分页。')}


def body_action(canonical):
    return strict_json(canonical[canonical.index('--input') + 1]).get('action') if '--input' in canonical else None
