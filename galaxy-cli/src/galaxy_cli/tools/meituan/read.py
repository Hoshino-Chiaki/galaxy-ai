from ...meituan import INPUTS, DESCRIPTIONS, normalize
from ...registry import ToolError


def register(registry):
    for name, schema in INPUTS.items():
        def invoke(arguments, name=name):
            normalize(name, arguments)
            raise ToolError('server_context_required', '请在 Galaxy AI 登录会话中调用美团闪购工具。')
        registry.register(name='meituan.' + name, category='meituan', description=DESCRIPTIONS[name],
                          input_schema=schema, output_schema={'type': 'object'}, handler=invoke)
