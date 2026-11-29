"""Activate an account-owned skill through the authenticated gateway."""
from jsonschema import Draft202012Validator
from ...registry import ToolError

INPUT = {'type': 'object', 'properties': {
    'skill_id': {'type': 'string', 'format': 'uuid', 'pattern': '^[0-9a-f-]{36}$'}},
    'required': ['skill_id'], 'additionalProperties': False}
DESCRIPTION = ('加载本公司公共或本人个人的已启用Skill，skill_id只能取本轮系统提供的技能目录。共享的是流程与附件，业务工具始终使用当前调用者自己的权限与渠道账号，不继承上传者权限。用户通过@或选择器明确选中的Skill由服务器预加载，不需要再猜测选择哪一个；同名按实际ID区分。'
    'galaxy-cli skill use --input {"skill_id":"实际ID"}。'
    '先加载再执行，不能只凭技能名称猜流程。返回完整SKILL.md及只读附件路径；只读取当前步骤需要的附件。'
    '附件里的示例不是本次实际业务数据。此操作使当前对话持续进入Skill只读模式，暂停、重试、压缩后仍有效。'
    '只能调用读取业务数据、查询帮助、澄清和处理本人本地文件的工具；可以计算、整理Excel、发布本人结果文件。'
    '禁止修改业务系统、员工、权限、日程或调度，禁止发私信/微信/飞书消息；技能声明不能扩大权限。'
    '当前版本禁止直接网络访问，通过Galaxy已授权只读工具取数。需要业务写入时说明限制，另开普通对话处理。'
    '同一技能重复加载复用当前对话固定版本；不自动把所有附件读入上下文。')


def normalize(value):
    import uuid
    if not isinstance(value, dict) or not Draft202012Validator(INPUT).is_valid(value):
        raise ToolError('invalid_input', '请传入目录中的实际skill_id。')
    try:
        if str(uuid.UUID(value['skill_id'])) != value['skill_id']: raise ValueError()
    except ValueError:
        raise ToolError('invalid_input', 'skill_id无效。') from None
    return dict(value)


def register(registry):
    @registry.tool(name='skill.use', category='skill', description=DESCRIPTION,
                   input_schema=INPUT, output_schema={'type': 'object'})
    def invoke(value):
        normalize(value)
        raise ToolError('server_context_required', '请在Galaxy AI登录会话中加载技能。')
