"""Read the caller's Feishu meeting artifacts for collaboration tasks."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from galaxy_cli.file_scope import source_file
from galaxy_cli.registry import ToolError

from ..feishu.tools import arguments
from ..tool_context import DispatchDenied

TRANSCRIPT_LIMIT = 18_000


def minutes_arguments(token, **options):
    body = {'action': '+detail', 'options': {'minute-tokens': token, **options}}
    return arguments(['feishu', 'minutes', '--input', json.dumps(body)])


def transcript_text(workspace, directory, filename):
    if not isinstance(filename, str) or not filename:
        return '', False
    if not filename.startswith(directory + '/'):
        raise DispatchDenied('feishu_transcript_unavailable', '飞书返回的逐字稿不在本次读取目录内。')
    try:
        with source_file(workspace, filename) as fd, os.fdopen(os.dup(fd), encoding='utf-8-sig') as stream:
            text = stream.read(TRANSCRIPT_LIMIT + 1)
    except (ToolError, OSError, UnicodeError):
        raise DispatchDenied('feishu_transcript_unavailable', '本次未能读取飞书逐字稿。') from None
    return text[:TRANSCRIPT_LIMIT].strip(), len(text) > TRANSCRIPT_LIMIT


async def read(dispatcher, context, user, token):
    workspace = dispatcher.files.workspace(user)
    with TemporaryDirectory(prefix='feishu-task-', dir=workspace) as temporary:
        directory = Path(temporary).name
        canonical = minutes_arguments(token, summary=True, todo=True, transcript=True, **{'output-dir': directory})
        result = await dispatcher._feishu_run(context, 'feishu.minutes', canonical)
        if 'error' in result:
            return result
        data = result.get('data')
        records = data.get('minutes') if isinstance(data, dict) else None
        if (not isinstance(records, list) or len(records) != 1
                or not isinstance(records[0], dict) or records[0].get('minute_token') != token):
            raise DispatchDenied('feishu_invalid_response', '飞书未返回与该妙记对应的会议内容。')
        meeting = records[0]
        if meeting.get('status') == 'processing' or meeting.get('retryable') is True:
            raise DispatchDenied('feishu_meeting_processing', '飞书正在生成会议内容，请稍后再试。')
        if meeting.get('error'):
            raise DispatchDenied('feishu_meeting_unavailable', '飞书未能提供该妙记内容，请检查本人是否有查看权限，以及会议产物是否已生成。')
        artifacts = meeting.get('artifacts')
        if not isinstance(artifacts, dict):
            artifacts = {}
        summary = artifacts.get('summary')
        summary = summary.strip() if isinstance(summary, str) else ''
        todos = artifacts.get('todos')
        todos = todos if isinstance(todos, list) else []
        transcript, truncated = transcript_text(workspace, directory, artifacts.get('transcript_file'))
        if not (summary or todos or transcript):
            raise DispatchDenied('feishu_meeting_empty', '该妙记暂无可读取的会议总结、待办或逐字稿。')
    context.meeting_sources.add(token)
    return {'minute_token': token, 'title': meeting.get('title', ''), 'summary': summary, 'todos': todos,
            'transcript': transcript, 'transcript_truncated': truncated}
