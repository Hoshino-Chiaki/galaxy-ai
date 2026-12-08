from galaxy_cli.registry import ToolError

from .request import ITEM, PRIORITY, UUID

UPDATE_TIME = {'type': ['integer', 'null'], 'description': '最近一次进展更新的 Unix 毫秒时间戳，null 表示暂无记录。'}
STATUS = {'enum': ['pending', 'in_progress', 'done', 'frozen']}
INPUT = {'type': 'object', 'oneOf': [
    {'type': 'object', 'additionalProperties': False, 'required': ['action'], 'properties': {
        'action': {'const': 'list'}, 'scope': {'enum': ['received', 'requested', 'all']},
        'person': {'type': 'string', 'minLength': 1, 'maxLength': 160},
        'state': {'enum': ['active', 'done', 'all']}, 'query': {'type': 'string', 'maxLength': 160},
        'offset': {'type': 'integer', 'minimum': 0, 'maximum': 100000}}},
    {'type': 'object', 'additionalProperties': False, 'required': ['action', 'task_id', 'revision'],
     'anyOf': [{'required': ['priority']}, {'required': ['title']}, {'required': ['description']}, {'required': ['category']}],
     'properties': {'action': {'const': 'edit'}, 'task_id': UUID, 'revision': {'type': 'integer', 'minimum': 1},
                    **ITEM['properties'], 'priority': PRIORITY}},
    {'type': 'object', 'additionalProperties': False, 'required': ['action', 'task_id', 'revision', 'status'],
     'properties': {'action': {'const': 'update'}, 'task_id': UUID,
                    'revision': {'type': 'integer', 'minimum': 1}, 'status': STATUS,
                    'percent': {'type': 'integer', 'minimum': 0, 'maximum': 100}, 'note': {'type': 'string', 'maxLength': 1500}}},
]}
OUTPUT = {'type': 'object', 'oneOf': [
    {'type': 'object', 'required': ['tasks'], 'properties': {'tasks': {'type': 'array', 'items': {
        'type': 'object', 'required': ['id', 'title', 'revision', 'conversation_id', 'status', 'progress_percent'],
        'properties': {'id': UUID, 'conversation_id': UUID, 'title': {'type': 'string'}, 'revision': {'type': 'integer'},
                       'status': STATUS, 'progress_percent': {'type': 'integer'}, 'priority': {'enum': ['T0', 'T1', 'T2', 'T3']},
                       'description': {'type': 'string'}, 'progress_note': {'type': 'string'}, 'can_edit': {'type': 'boolean'},
                       'can_edit_priority': {'type': 'boolean'}, 'category': ITEM['properties']['category'],
                       'confirmed': {'type': 'boolean'}, 'requester_name': {'type': 'string'}, 'recipient_name': {'type': 'string'},
                       'progress_updated_at': UPDATE_TIME}},}, 'more': {'type': 'boolean'}, 'next_offset': {'type': ['integer', 'null']},
                        'active': {'type': 'integer'}, 'done': {'type': 'integer'}}},
    {'type': 'object', 'required': ['task'], 'properties': {'ok': {'const': True}, 'task': {'type': 'object'}}},
    {'type': 'object', 'required': ['people'], 'properties': {'people': {'type': 'array'}}},
    {'type': 'object', 'required': ['ok', 'task_id', 'conversation_id', 'revision', 'status', 'percent'],
     'properties': {'ok': {'const': True}, 'task_id': UUID, 'conversation_id': UUID, 'revision': {'type': 'integer'},
                    'status': STATUS, 'percent': {'type': 'integer'}, 'progress_updated_at': UPDATE_TIME}},
]}


def register(registry):
    @registry.tool(name='collaboration.progress-update',category='collaboration',
        description=('在普通 AI 聊天查询本人接收或发起的任务、对方任务的完成情况，并按明确要求更新任务。'
                     'action=list 可传 scope=all（同时看发起和接收，默认received）、requested（我发起的）、received；'
                     '可传接收人准确姓名或 Galaxy 账号 person、标题或分类关键词 query、state=active/done/all、offset。'
                     '返回任务正文、状态、进度、备注、优先级、task ID、revision，按 T0 到 T3 排序。more=true 时用 next_offset 继续。'
                     '若返回 people，先让用户确认人选。can_edit=true 可改标题和内容；can_edit_priority=true 可改优先级和分类，发起人与接收人均可操作。'
                     '只在用户明确要求时调用 action=edit，传 task_id、revision 和实际要改的字段；category 传空字符串可清除分类。'
                     'action=update 供接收人更新已确认任务进度，传 task_id、revision、status，可选 percent 和进展说明 note。'
                     '完成状态对应 100%，其余只能 0–99%。保存时由服务端记录进度更新时间；无需填时间。'
                     '任务不明确先询问，版本冲突时重新查询并核对。更新后会话保留变更记录，普通 AI 聊天直接报告实际操作结果。'),
        input_schema=INPUT, output_schema=OUTPUT,
        examples=['galaxy-cli collaboration progress-update --input \'{"action":"list"}\''])
    def invoke(_arguments):
        raise ToolError('server_context_required', '请在 Galaxy 客户端 AI 会话里使用此工具。')
