import json

from galaxy_cli.douyin import INPUTS, normalize
from galaxy_cli.registry import ToolError
from ..tool_context import DispatchDenied, strict_json


def arguments(args):
    if args[0].startswith('douyin.'):
        args = ['douyin', args[0].split('.', 1)[1], *args[1:]]
    if args[0] != 'douyin':
        return None
    if len(args) < 2 or args[1] not in INPUTS:
        raise DispatchDenied('command_denied', '抖音工具不存在，请查看douyin分类。')
    if len(args) == 2:
        body = {}
    elif len(args) in (4, 6) and args[2] == '--input' and (len(args) == 4 or args[4:] == ['--format', 'json']):
        try:
            body = strict_json(args[3])
        except (ValueError, TypeError):
            raise DispatchDenied('invalid_arguments', '抖音参数必须是有效JSON。') from None
    else:
        raise DispatchDenied('invalid_arguments', '请使用douyin 工具名 --input JSON。')
    try:
        body = normalize(args[1], body)
    except ToolError as error:
        raise DispatchDenied(error.code, error.message) from None
    return ['douyin', args[1], '--input', json.dumps(body, ensure_ascii=False), '--format', 'json']
