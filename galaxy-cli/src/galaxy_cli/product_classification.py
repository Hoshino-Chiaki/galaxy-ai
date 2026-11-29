"""Account-authorized K/A lookup and exact per-sale C/B calculation."""
import hashlib
import json
import time
from collections import Counter, defaultdict
from decimal import Decimal, DecimalException, localcontext

from jsonschema import Draft202012Validator

from .excel.schema import SOURCE, normalize as normalize_source
from .registry import ToolError
from .request_cache import CachedDataset

SOURCE_OPTIONS = {'base-token': 'QekcbYJHdaQO4nsROcxcdgonnLg', 'table-id': 'tbltEpbWXVRw2oFl',
                  'view-id': 'vewiBxa296'}
SOURCE_URL = 'https://mamizhiai.feishu.cn/wiki/PHOmwKbN7i31eTk0qjpcfttinIc?table=tbltEpbWXVRw2oFl&view=vewiBxa296'
MONEY = {'type': ['number', 'string', 'null'], 'maxLength': 128}
ITEM = {'type': 'object', 'properties': {'barcode': {'type': 'string', 'maxLength': 200},
    'row_id': {'type': ['string', 'integer'], 'maxLength': 200}, 'revenue': MONEY, 'cost': MONEY},
    'required': ['barcode'], 'additionalProperties': False}
INPUT = {'type': 'object', 'properties': {
    'barcodes': {'type': 'array', 'minItems': 1, 'items': {'oneOf': [{'type': 'string', 'maxLength': 200}, ITEM]}},
    'source': SOURCE, 'barcode_column': {'type': 'string', 'minLength': 1},
    'revenue_column': {'type': 'string', 'minLength': 1}, 'cost_column': {'type': 'string', 'minLength': 1},
    'id_column': {'type': 'string', 'minLength': 1}},
    'additionalProperties': False,
    'oneOf': [{'required': ['barcodes'], 'not': {'required': ['source']}},
              {'required': ['source'], 'not': {'required': ['barcodes']}}]}
OUTPUT = {'type': 'object', 'properties': {'ok': {'const': True}, 'data': {'type': 'object'}},
          'required': ['ok', 'data'], 'additionalProperties': False}


def normalize(value):
    if not isinstance(value, dict) or not Draft202012Validator(INPUT).is_valid(value):
        raise ToolError('invalid_input', '需 barcodes 条码/明细数组，或 source={path} 表格引用，两种只选一种；金额为十进制值。')
    if 'source' in value:
        normalize_source({'source': value['source']}, 'inspect')
    elif any(k in value for k in ('barcode_column', 'revenue_column', 'cost_column', 'id_column')):
        raise ToolError('invalid_input', '列名映射只用于 source 文件；直接数组使用 barcode、revenue、cost、row_id。')
    return value


def read_items(arguments, frame):
    if 'barcodes' in arguments:
        return [dict(barcode=x) if isinstance(x, str) else dict(x) for x in arguments['barcodes']]
    from .excel.engine import read_table, require_columns
    df, _ = read_table(arguments['source'], frame)
    mapping = {'barcode': arguments.get('barcode_column', '规格编码'),
               'revenue': arguments.get('revenue_column', '成交金额'),
               'cost': arguments.get('cost_column', '成本价')}
    if arguments.get('id_column'):
        mapping['row_id'] = arguments['id_column']
    # Optional default money columns may be absent in a barcode-only file.
    require_columns(df, [mapping['barcode'], *[arguments[k] for k in
        ('barcode_column', 'revenue_column', 'cost_column', 'id_column') if k in arguments]])
    return [{key: raw[column] for key, column in mapping.items() if column in df.columns}
            for raw in df.to_dict(orient='records')]


def barcode_text(value):
    if isinstance(value, str):
        result = value.strip()
        return result if result and len(result) <= 200 and not result.startswith('=') and not any(ord(c) < 32 for c in result) else None
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float, Decimal)):
        try:
            number = Decimal(str(value))
            if number.is_finite() and number == number.to_integral_value():
                return format(number, 'f').split('.')[0]
        except DecimalException:
            pass
    return None


def fetch_fixed(invoke=None):
    """Read the entire fixed view, using only this caller's OAuth credentials."""
    if invoke is None:
        from .feishu_client import invoke
    index, ids = defaultdict(set), set()
    offset = pages = total = ignored = 0
    revision = None
    while True:
        result = invoke('base', {'action': '+record-list', 'options': {**SOURCE_OPTIONS,
            'field-id': ['商品条码', '商品全名', '归类'], 'limit': 200, 'offset': offset}})
        data = result.get('data')
        if result.get('ok') is not True or not isinstance(data, dict):
            raise ToolError('classification_source_failed', '飞书 K/A 名单读取失败，未使用空名单或其他账号缓存代替。')
        names, rows, record_ids = data.get('fields'), data.get('data'), data.get('record_id_list')
        if (not isinstance(names, list) or len(set(names)) != len(names)
                or not {'商品条码', '归类'} <= set(names) or not isinstance(rows, list)
                or not isinstance(record_ids, list) or len(record_ids) != len(rows)
                or any(not isinstance(i, str) for i in record_ids)
                or type(data.get('has_more')) is not bool
                or any(not isinstance(row, list) or len(row) != len(names) for row in rows)):
            raise ToolError('classification_source_invalid', '飞书 K/A 名单返回结构不完整，不能据此分类。')
        if len(set(record_ids)) != len(record_ids) or ids.intersection(record_ids):
            raise ToolError('classification_source_changed', '飞书分页出现重复记录，未用不完整名单计算。')
        if pages and data.get('rev') != revision:
            raise ToolError('classification_source_changed', '读取期间飞书名单已变化，请重试。')
        revision = data.get('rev')
        ids.update(record_ids); pages += 1; total += len(rows)
        for row in rows:
            fields = dict(zip(names, row))
            values = fields['归类'] or []
            if not isinstance(values, list) or any(not isinstance(v, str) for v in values):
                raise ToolError('classification_source_invalid', '飞书归类字段不是有效类别列表。')
            # KPP is the finance display name for K; keep the existing API
            # classification value K so consumers retain a stable contract.
            fixed = {('K' if v == 'KPP' else v) for v in values} & {'K', 'A'}
            if not fixed:
                ignored += 1
                continue
            code = barcode_text(fields['商品条码'])
            if not isinstance(fields['商品条码'], str) or code is None:
                raise ToolError('classification_source_invalid', '飞书固定 K/A 名单含空白或非文本条码，请核对原表。')
            index[code].update(fixed)
        if not data['has_more']:
            break
        if not rows:
            raise ToolError('classification_source_invalid', '飞书返回空页但声称尚有后续数据，未按完整名单处理。')
        offset += len(rows)
    if not total or not index:
        raise ToolError('classification_source_empty', '当前账号未读到固定 K/A 名单，不能把全部条码当作未命中。')
    canonical = sorted((k, sorted(v)) for k, v in index.items())
    return dict(index), {'url': SOURCE_URL, 'table_name': 'KAC商品列表', 'complete': True, 'rows': total,
        'pages': pages, 'revision': revision, 'read_at': time.time(), 'fixed_barcodes': len(index),
        'ignored_non_ka_rows': ignored, 'conflicting_ka_barcodes': sum(len(v)>1 for v in index.values()),
        'sha256': hashlib.sha256(json.dumps(canonical, ensure_ascii=False).encode()).hexdigest()}


def decimal_money(value):
    if value is None or isinstance(value, str) and not value.strip():
        raise ValueError('missing_financials')
    if isinstance(value, bool) or isinstance(value, str) and value.lstrip().startswith('='):
        raise ValueError('invalid_financials')
    try:
        number = Decimal(str(value).strip())
        if not number.is_finite():
            raise ValueError()
        return number
    except (ValueError, DecimalException):
        raise ValueError('invalid_financials') from None


def classify_item(item, index, position):
    code = barcode_text(item.get('barcode'))
    result = {'row_index': position, 'barcode': code, 'classification': None,
              'status': 'needs_review', 'reason': None, 'source': None,
              'revenue': None, 'cost': None, 'gross_profit': None, 'gross_margin': None}
    if 'row_id' in item:
        rid = item['row_id']
        if isinstance(rid, (str, int)) and not isinstance(rid, bool):result['row_id'] = rid
    if code is None:
        result['reason'] = 'invalid_barcode'
        return result
    fixed = index.get(code, set())
    if len(fixed) > 1:
        result.update(reason='conflicting_fixed_ka', fixed_candidates=sorted(fixed))
        return result
    if fixed:
        result.update(classification=next(iter(fixed)), status='classified', reason='fixed_ka', source='feishu_fixed_list')
        return result
    try:
        revenue, cost = decimal_money(item.get('revenue')), decimal_money(item.get('cost'))
        result.update(revenue=format(revenue, 'f'), cost=format(cost, 'f'))
        if revenue == 0:
            result['reason'] = 'zero_revenue'
            return result
        with localcontext() as ctx:
            # Preserve exact differences and threshold comparison before formatting.
            ctx.prec = max(50, len(revenue.as_tuple().digits) + len(cost.as_tuple().digits)
                           + abs(revenue.as_tuple().exponent - cost.as_tuple().exponent) + 10)
            profit = revenue - cost
            # Compare exactly to 1/10; reverse inequality for refund revenue.
            is_c = profit * 10 < revenue if revenue > 0 else profit * 10 > revenue
            margin = profit / revenue
        result.update(classification='C' if is_c else 'B', status='classified',
            reason='margin_below_10_percent' if is_c else 'margin_at_least_10_percent',
            source='calculated_margin', gross_profit=format(profit, 'f'), gross_margin=format(margin, 'f'))
    except (ValueError, DecimalException) as error:
        result['reason'] = str(error) if str(error) in ('missing_financials', 'invalid_financials') else 'invalid_financials'
    return result


def run(arguments, frame, *, fetcher=None):
    normalize(arguments)
    if not frame.get('categories', {}).get('feishu', {}).get('access_token'):
        raise ToolError('feishu_connection_required', '需使用本人绑定的飞书账号读取 K/A 名单。')
    items = read_items(arguments, frame)
    index, source = (fetcher or fetch_fixed)()
    summary = {'total': len(items), 'classified': 0, 'needs_review': 0, 'K': 0, 'A': 0, 'B': 0, 'C': 0}
    reasons = Counter()
    rules = {'fixed': '仅飞书表的K/A固定；表内C及其他标记忽略',
        'gross_margin': '(revenue-cost)/revenue', 'C': 'gross_margin < 0.10', 'B': 'gross_margin >= 0.10',
        'financial_scope': '每行实际成交金额与该行总成本；退款保持原有负号，不用库存数量或单位均价替代总成本'}
    query = {'command': 'feishu.product-classify', 'source_sha256': source['sha256']}
    with CachedDataset(frame, 'feishu/product-classify', query, format='jsonl') as dataset:
        for position, item in enumerate(items, 1):
            row = classify_item(item, index, position)
            if row['classification']:
                summary[row['classification']] += 1; summary['classified'] += 1
            else:
                summary['needs_review'] += 1; reasons[row['reason']] += 1
            dataset.append(json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()+b'\n')
        dataset.metadata.update(complete=True, count=len(items), total=len(items), coverage='input_rows',
            pages=1, classified=summary['classified'], needs_review=summary['needs_review'])
        dataset.save();receipt=dict(dataset.metadata)
    return {'ok': True, 'data': {'complete': True, 'all_classified': not summary['needs_review'],
        'summary': summary, 'review_reasons': dict(reasons), 'rules': rules, 'lookup_source': source, 'file': receipt,
        'read_hint': '结果为本人缓存JSONL，每个输入行对应一行，row_index从1开始；classification为null的需核对，不当作B。gross_margin为比例，0.1=10%。不自动生成Excel。'}}
