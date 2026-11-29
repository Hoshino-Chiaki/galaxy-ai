"""Short discovery index; exact-tool help renders the shared manual."""
from .. import __name__ as _unused
from ..manual import detail, index
INPUT = {"type": "object", "properties": {
    "tool": {"type": "string", "minLength": 1},
    "category": {"type": "string", "pattern": "^[a-z][a-z0-9_-]{0,63}$"}}, "additionalProperties": False}
OUTPUT = {"type": "object", "properties": {"data": {"type": "array", "items": {
    "type": "object", "properties": {"tool": {"type": "string"}, "category": {"type": ["string", "null"]},
    "description": {"type": "string"}}, "required": ["tool", "category", "description"], "additionalProperties": False}}},
    "required": ["data"], "additionalProperties": False}


def register(registry):
    @registry.tool(name="help", description="查看简短工具目录；help 工具名读取完整说明书、参数、返回及示例。", input_schema=INPUT, output_schema=OUTPUT)
    def help_tool(arguments):
        target = arguments.get("tool")
        rows = index(registry, target, arguments.get('category'))
        if target is not None and target not in registry.categories():
            for row in rows:
                row['description'] = detail(registry, row['tool'])['markdown']
        return {'data': rows}
