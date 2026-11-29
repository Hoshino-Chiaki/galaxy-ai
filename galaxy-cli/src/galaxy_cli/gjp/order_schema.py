"""Business inputs only: order references, private files and decimal sales rows."""
import datetime
import math
import re

from jsonschema import Draft202012Validator
from ..excel.schema import SOURCE, normalize as normalize_source
from ..file_scope import relative_parts
from ..registry import ToolError

ORDER = {'type': 'string', 'pattern': r'^E[0-9]{15,40}$'}
TEXT = {'type': 'string', 'minLength': 1, 'maxLength': 200}
MONEY = {'type': ['string', 'number', 'null'], 'maxLength': 128}
ROW = {'type': 'object', 'properties': {
    'order_number': {'type': ['string', 'null'], 'maxLength': 64},
    'barcode': {'type': ['string', 'null'], 'maxLength': 128},
    'quantity': MONEY, 'revenue': MONEY,
    'product_name': {'type': ['string', 'null'], 'maxLength': 1000},
    'row_id': {'type': ['string', 'integer'], 'maxLength': 200}},
    'required': ['order_number', 'barcode', 'quantity', 'revenue'], 'additionalProperties': False}
COST_INPUT = {'type': 'object', 'properties': {
    'order_numbers': {'type': 'array', 'minItems': 1, 'maxItems': 5000, 'items': ORDER},
    'source': SOURCE, 'order_column': TEXT},
    'oneOf': [{'required': ['order_numbers']}, {'required': ['source']}], 'additionalProperties': False}
PROFIT_INPUT = {'type': 'object', 'properties': {
    'cost_path': {'type': 'string', 'minLength': 1, 'maxLength': 2048},
    'rows': {'type': 'array', 'minItems': 1, 'maxItems': 5000, 'items': ROW}, 'source': SOURCE,
    **{k: TEXT for k in ('order_column', 'barcode_column', 'quantity_column', 'revenue_column', 'name_column', 'id_column')}},
    'required': ['cost_path'], 'oneOf': [{'required': ['rows']}, {'required': ['source']}],
    'additionalProperties': False}
OUTPUT = {'type': 'object', 'properties': {'data': {'type': 'object'}}, 'required': ['data'], 'additionalProperties': False}


def order_date(value):
    if not isinstance(value, str) or not re.fullmatch(ORDER['pattern'], value):
        return None
    try:
        return datetime.datetime.strptime(value[1:9], '%Y%m%d').date().isoformat()
    except ValueError:
        return None


def normalize(value, kind):
    schema = COST_INPUT if kind == 'order-cost' else PROFIT_INPUT
    if not isinstance(value, dict) or not Draft202012Validator(schema).is_valid(value):
        raise ToolError('invalid_input', '请按说明传订单号数组或本人表格引用；利润计算还必须提供真实 cost_path，不接受SQL、凭证或他人身份。')
    if any(isinstance(v, float) and not math.isfinite(v) for row in value.get('rows', []) for v in row.values()):
        raise ToolError('invalid_input', '金额与数量不能使用NaN或无穷值。')
    if 'source' in value:
        normalize_source({'source': value['source']}, 'inspect')
    elif any(k.endswith('_column') for k in value):
        raise ToolError('invalid_input', '列名映射仅用于 source 文件。')
    if 'cost_path' in value:
        path = value['cost_path']
        if not path.startswith('/account-cache/gjp/order-cost/') or not path.endswith('.jsonl'):
            raise ToolError('invalid_cost_path', 'cost_path必须是订单成本工具返回的本人缓存JSONL路径，不能传任意表格或他人目录。')
        relative_parts(path.removeprefix('/account-cache/'))
    if 'order_numbers' in value and any(order_date(x) is None for x in value['order_numbers']):
        raise ToolError('invalid_order_number', '有赞订单号格式或日期无效，请提供完整 E 开头订单号。')
    return dict(value)
