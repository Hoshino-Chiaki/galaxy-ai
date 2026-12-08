"""Publish internal announcements using the current Galaxy identity."""
from jsonschema import Draft202012Validator
from ...registry import ToolError


def obj(properties, required):
    return {'type': 'object', 'properties': properties, 'required': required, 'additionalProperties': False}


UUID = {'type': 'string', 'format': 'uuid', 'pattern': r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'}
IDS = {'type': 'array', 'items': UUID, 'minItems': 1, 'maxItems': 500, 'uniqueItems': True}
AUDIENCE = {'type': 'object', 'oneOf': [
    obj({'mode': {'const': 'all'}}, ['mode']),
    obj({'mode': {'const': 'departments'}, 'department_ids': IDS}, ['mode', 'department_ids']),
    obj({'mode': {'const': 'users'}, 'user_ids': IDS}, ['mode', 'user_ids'])]}
INPUT = {'type': 'object', 'oneOf': [
    obj({'action': {'const': 'departments'}}, ['action']),
    obj({'action': {'const': 'targets'}, 'query': {'type': 'string', 'maxLength': 160},
         'department_id': UUID, 'page': {'type': 'integer', 'minimum': 1},
         'page_size': {'type': 'integer', 'minimum': 1, 'maximum': 100}}, ['action']),
    obj({'action': {'const': 'publish'}, 'request_key': {'type': 'string', 'minLength': 1, 'maxLength': 100},
         'title': {'type': 'string', 'minLength': 1, 'maxLength': 160},
         'content': {'type': 'string', 'minLength': 1, 'maxLength': 20000}, 'audience': AUDIENCE},
        ['action', 'request_key', 'title', 'content', 'audience'])]}
DESCRIPTION = (
    '以当前账号发布 Galaxy 公司内部公告；galaxy-cli message notice --input JSON，沿用 notice:create 权限。'
    'action=departments 查询本公司部门及在职人数；action=targets 查询公告接收人，支持 query、department_id、page、page_size。'
    'action=publish 必填 title、content、request_key、audience。audience.mode=all 发送全公司，'
    'mode=departments 必填真实 department_ids，mode=users 必填真实 user_ids；先查询并匹配用户明确的范围，不能猜 ID 或擅自扩大为全公司。'
    '用户明确要求发布并指定正文/意图和接收范围即为授权；只要求起草时不能发布。范围不明确时先问清楚。'
    'request_key 由 AI 为本次发布生成，重试必须沿用；相同 key 不重复发布，变更正文、标题或范围不能复用。'
    '只能使用当前登录身份，不能指定发件人、跨公司发送或借用管理员权限；权限不足时明确失败。'
    'published=true 表示公告已保存并送达到 recipient_count 位同事的站内公告，不代表已经阅读；返回 notice_id、request_reused。'
    '公告为纯文本，支持换行；此工具不用于美团店铺公告，不自动发送短信、微信或飞书。')


def normalize(value):
    if not isinstance(value, dict) or not Draft202012Validator(INPUT).is_valid(value):
        raise ToolError('invalid_input', '请使用公告 departments、targets 或 publish，并提供有效的标题、正文和明确接收范围。')
    for key in ('request_key', 'title', 'content', 'query'):
        if key in value and (key != 'query' and not value[key].strip() or
                any(ord(c) < 32 and (key != 'content' or c not in '\r\n\t') for c in value[key])):
            raise ToolError('invalid_input', '公告标题、正文及发布标识不能仅为空白或包含无效控制字符。')
    return dict(value)


def register(registry):
    @registry.tool(name='message.notice', category='message', description=DESCRIPTION,
                   input_schema=INPUT, output_schema={'type': 'object'})
    def invoke(arguments):
        normalize(arguments)
        raise ToolError('server_context_required', '请在 Galaxy AI 登录会话中调用公告工具。')
