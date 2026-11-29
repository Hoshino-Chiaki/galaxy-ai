"""One output per finance row, calculated from an owner-bound order cost snapshot."""
import hashlib
import json
import os
import time
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP, localcontext

from .inventory_cost import number, clean_name, text_code
from .order_cost import context, decimal_text
from .order_schema import normalize, order_date
from ..excel.engine import read_table, require_columns, scalar
from ..file_scope import source_file, regular_file, fingerprint
from ..registry import ToolError
from ..request_cache import CachedDataset


def read_costs(path, frame, credentials):
    relative = path.removeprefix('/account-cache/')
    metadata_path = relative.removesuffix('.jsonl') + '.meta.json'
    try:
        with source_file(frame['cache_directory'], metadata_path) as fd, os.fdopen(os.dup(fd), 'rb') as stream:
            if regular_file(fd).st_size > 16384: raise ValueError()
            metadata = json.load(stream)
        if (any(metadata.get(k) != v for k, v in frame['cache_identity'].items())
                or metadata.get('path') != relative or metadata.get('format') != 'jsonl'
                or not metadata.get('complete') or metadata.get('business_success') is not True
                or metadata.get('expires_at', 0) < time.time()
                or metadata.get('query', {}).get('tool') != 'gjp.order-cost'
                or metadata['query'].get('database') != credentials['database']
                or metadata['query'].get('source_revision') != credentials['source_revision']):
            raise ValueError()
        rows, digest = {}, hashlib.sha256()
        with source_file(frame['cache_directory'], relative) as fd, os.fdopen(os.dup(fd), 'rb') as stream:
            before = regular_file(fd)
            if before.st_size != metadata['size'] or before.st_size > frame.get('source_limit_bytes', 512*1024*1024):
                raise ValueError()
            for line in stream:
                digest.update(line)
                record = json.loads(line)
                order = record['order_number']
                if order in rows or record.get('cost_basis') != 'posted_bill': raise ValueError()
                rows[order] = record
            if fingerprint(before) != fingerprint(regular_file(fd)): raise ValueError()
        if digest.hexdigest() != metadata['sha256'] or len(rows) != metadata['count']:
            raise ValueError()
        return rows, metadata
    except (OSError, ValueError, KeyError, TypeError, ToolError):
        raise ToolError('invalid_cost_snapshot', '订单成本缓存不完整、过期、被修改或不属于本人当前账套；请先重新批量调用gjp.order-cost。') from None


def read_sales(arguments, frame):
    if 'rows' in arguments: return [dict(row) for row in arguments['rows']]
    df, _ = read_table(arguments['source'], frame)
    mapping = {'order_number': arguments.get('order_column', '源单号'),
        'barcode': arguments.get('barcode_column', '规格编码'),
        'quantity': arguments.get('quantity_column', '实际数量'),
        'revenue': arguments.get('revenue_column', '成交金额')}
    for field, option in (('product_name', 'name_column'), ('row_id', 'id_column')):
        if arguments.get(option): mapping[field] = arguments[option]
    require_columns(df, list(mapping.values()))
    return [{field: raw[column] for field, column in mapping.items()} for raw in df.to_dict(orient='records')]


def review(row, status):
    return {**row, 'status': status, 'unit_cost': None, 'cost_total': None,
            'gross_profit': None, 'gross_margin': None, 'gross_margin_percent': None}


def calculate(raw, index, costs):
    row = {'row_index': index, **{k: scalar(v) for k, v in raw.items()}, 'cost_basis': 'original_posted_sale'}
    order = row.get('order_number')
    if order_date(order) is None: return review(row, 'invalid_order_number')
    try: barcode = text_code(row.get('barcode'))
    except ToolError: return review(row, 'invalid_barcode')
    row['barcode'] = barcode
    if not barcode: return review(row, 'missing_barcode')
    qty, revenue = number(row.get('quantity')), number(row.get('revenue'))
    if qty is None or abs(qty) > Decimal('1e12'): return review(row, 'quantity_required')
    if revenue is None or abs(revenue) > Decimal('1e18'): return review(row, 'invalid_revenue')
    row.update(quantity=decimal_text(qty), revenue=decimal_text(revenue))
    order_data = costs.get(order)
    if not order_data: return review(row, 'order_not_in_snapshot')
    if order_data['status'] != 'matched': return review(row, 'order_cost_needs_review')
    candidates = []
    for bill in order_data['bills']:
        if bill['status'] != 'matched': return review(row, 'bill_needs_review')
        for line in bill['lines']:
            if line['barcode'] == barcode and number(line['sales_quantity']) > 0:
                candidates.append({**line, 'bill_number': bill['bill_number'], 'bill_id': bill['bill_id'],
                                   'bill_kind': bill['bill_kind']})
    if not candidates: return review(row, 'original_sale_item_not_found')
    products = {x['product_id'] for x in candidates}
    if len(products) > 1 and row.get('product_name'):
        candidates = [x for x in candidates if clean_name(x['product_name']) == clean_name(row['product_name'])]
        products = {x['product_id'] for x in candidates}
    if not candidates or len(products) != 1: return review(row, 'ambiguous_product')
    with localcontext() as ctx:
        ctx.prec = 50
        sold = sum((number(x['sales_quantity']) for x in candidates), Decimal(0))
        actual_cost = sum((number(x['sales_cost']) for x in candidates), Decimal(0))
        prices = {number(x['unit_cost']) for x in candidates}
        if abs(qty) > sold: return review(row, 'quantity_exceeds_posted_sale')
        if qty and abs(qty) == sold:
            # Preserve the ledger's actual total, including its cent rounding.
            unit = next(iter(prices)) if len(prices) == 1 else actual_cost / sold
            total = (actual_cost if qty > 0 else -actual_cost).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
            allocation = 'whole_item_actual_cost'
        elif len(prices) == 1:
            unit = next(iter(prices))
            total = (qty * unit).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
            allocation = 'same_unit_cost'
        elif qty == 0:
            return review(row, 'ambiguous_unit_cost')
        else:
            return review(row, 'ambiguous_cost_allocation')
        profit = (revenue - total).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
        margin = profit / revenue if revenue else None
        percent = (margin * 100).quantize(Decimal('.01'), rounding=ROUND_HALF_UP) if margin is not None else None
    return {**row, 'status': 'matched_zero_revenue' if revenue == 0 else 'matched',
        'unit_cost': decimal_text(unit), 'cost_total': format(total, '.2f'),
        'gross_profit': format(profit, '.2f'), 'gross_margin': decimal_text(margin),
        'gross_margin_percent': decimal_text(percent), 'allocation': allocation,
        'product_id': next(iter(products)), 'matched_sales_quantity': decimal_text(sold),
        'bill_numbers': list(dict.fromkeys(x['bill_number'] for x in candidates)),
        'cost_lines': [{k: x[k] for k in ('bill_kind', 'bill_id', 'bill_number', 'line_id')} for x in candidates]}


def prevent_overallocation(rows):
    groups = defaultdict(list)
    for row in rows:
        if row['status'].startswith('matched'):
            qty = number(row['quantity'])
            groups[(row['order_number'], row['product_id'], qty < 0)].append(row)
    for group in groups.values():
        if sum((abs(number(x['quantity'])) for x in group), Decimal(0)) > number(group[0]['matched_sales_quantity']):
            for row in group: row.update(review(row, 'rows_exceed_posted_quantity'))
        elif len(group) > 1 and any(x['allocation'] == 'whole_item_actual_cost' for x in group):
            for row in group: row.update(review(row, 'ambiguous_cost_allocation'))


def totals(rows):
    result = {'row_count': len(rows)}
    for source, target in (('revenue', 'revenue_total'), ('cost_total', 'cost_total'), ('gross_profit', 'gross_profit')):
        result[target] = decimal_text(sum((number(x[source]) for x in rows), Decimal(0)))
    rev, profit = number(result['revenue_total']), number(result['gross_profit'])
    with localcontext() as ctx:
        ctx.prec = 50
        result['gross_margin'] = decimal_text(profit / rev) if rev else None
        result['gross_margin_percent'] = format((profit / rev * 100).quantize(Decimal('.01'), rounding=ROUND_HALF_UP), '.2f') if rev else None
    return result


def run(arguments, frame):
    arguments = normalize(arguments, 'order-profit')
    credentials = context(frame)
    costs, manifest = read_costs(arguments['cost_path'], frame, credentials)
    sales = read_sales(arguments, frame)
    if not sales: raise ToolError('empty_sales', '财务输入没有业务明细行，未计算。')
    rows = [calculate(raw, index, costs) for index, raw in enumerate(sales)]
    prevent_overallocation(rows)
    confirmed = [x for x in rows if x['status'].startswith('matched')]
    counts = Counter(x['status'] for x in rows)
    by_order = defaultdict(list)
    for row in rows: by_order[str(row.get('order_number') or '')].append(row)
    order_totals = []
    for order, group in by_order.items():
        valid = [x for x in group if x['status'].startswith('matched')]
        order_totals.append({'order_number': order, 'scope': 'input_finance_rows', 'rows': len(group),
            'needs_review': len(group)-len(valid), 'totals': totals(valid) if len(group) == len(valid) else None,
            'confirmed_subtotal': totals(valid)})
    query = {'tool': 'gjp.order-profit', 'database': credentials['database'],
        'cost_snapshot_sha256': manifest['sha256'], 'cost_basis': 'original_posted_sale'}
    with CachedDataset(frame, 'gjp/order-profit', query, quota=frame.get('source_limit_bytes', 512*1024*1024)) as dataset:
        for row in rows:
            dataset.append((json.dumps(row, ensure_ascii=False, allow_nan=False)+'\n').encode())
        dataset.metadata.update(count=len(rows), total=len(rows), pages=1, complete=True,
                                coverage='input_finance_rows', business_success=True)
        dataset.save(); receipt = dict(dataset.metadata)
    summary = {'complete': True, 'total': len(rows), 'calculated': len(confirmed),
        'needs_review': len(rows)-len(confirmed), 'all_calculated': len(confirmed) == len(rows),
        'statuses': dict(counts), 'scope': 'input_finance_rows',
        'totals': totals(confirmed) if len(rows) == len(confirmed) else None,
        'confirmed_subtotal': totals(confirmed), 'database': credentials['database'],
        'cost_basis': 'original_posted_sale', 'money_precision': 2, 'margin_unit': 'ratio'}
    # Large per-order summaries are stored beside rows, rather than sent to the model.
    with CachedDataset(frame, 'gjp/order-profit-orders', query, quota=frame.get('source_limit_bytes', 512*1024*1024)) as dataset:
        for row in order_totals:
            dataset.append((json.dumps(row, ensure_ascii=False, allow_nan=False)+'\n').encode())
        dataset.metadata.update(count=len(order_totals), total=len(order_totals), pages=1, complete=True,
                                coverage='input_finance_orders', business_success=True)
        dataset.save(); orders_receipt = dict(dataset.metadata)
    return {'data': {'summary': summary, 'file': receipt, 'orders_file': orders_receipt,
                     'preview': rows[:3] if len(rows) <= 3 else []}}
