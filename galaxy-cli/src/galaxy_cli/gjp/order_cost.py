"""Posted bill costs by exact Youzan order token; never current inventory prices."""
import hashlib
import json
import re
import time
from collections import Counter, defaultdict
from decimal import Decimal, localcontext

from .inventory_cost import SqlClient as InventorySqlClient, number
from .order_schema import normalize, order_date
from ..excel.engine import read_table, require_columns
from ..registry import ToolError
from ..request_cache import CachedDataset

BATCH_SIZE = 100
ORDER_TOKEN = re.compile(r'(?<![A-Za-z0-9])E[0-9]{15,40}(?![A-Za-z0-9])')


def decimal_text(value):
    return None if value is None else format(value, 'f')


def bill_flag(value):
    # This book stores RedWord/Redold as char 'F'/'T', not SQL bit.
    if isinstance(value, bool): return value
    if isinstance(value, (str, int)):
        value = str(value).strip().upper()
        if value in ('F', 'FALSE', '0'): return False
        if value in ('T', 'TRUE', '1'): return True
    return None


def context(frame):
    credentials = frame.get('categories', {}).get('gjp', {})
    identity = frame.get('cache_identity', {})
    if (credentials.get('mode') != 'inventory-cost-database' or not credentials.get('database')
            or not all(isinstance(identity.get(k), str) and identity[k] for k in ('user_id', 'workspace_id'))
            or credentials.get('workspace_id') != identity['workspace_id']):
        raise ToolError('server_context_required', '订单成本工具需通过本人登录后的Galaxy CLI及已绑定账套调用。')
    return credentials


class SqlClient(InventorySqlClient):
    def query_orders(self, orders):
        # A batch is scanned once per bill family, not one SQL call per order.
        # Only order references are searched; customer names/phones never leave SQL.
        values = ','.join('(CAST(%s AS nvarchar(64)),CAST(%s AS date))' for _ in orders)
        requested = [v for order in orders for v in (order, order_date(order))]
        earliest = min(order_date(order) for order in orders)
        result = []
        for kind, header, detail in (('retail', 'RetailBill', 'RetailBillData'), ('sale', 'SaleBill', 'SaleBillData')):
            sql = f'''WITH requested AS (
                SELECT order_number,order_date FROM (VALUES {values}) v(order_number,order_date)),
            bills AS (SELECT h.Vchcode,h.Draft,h.Number,h.Date,h.IfTally,h.RedWord,h.Redold,
                CONCAT(' ',h.Address,' ',h.Summary,' ',h.Comment,' ',h.InputNo,' ',h.InputNO1,' ',
                    h.InputNO2,' ',h.InputNO3,' ',h.InputNO4,' ',h.InputNO5,' ',h.OrderList,' ') AS refs
                FROM dbo.{header} h WHERE h.Date >= %s)
            SELECT r.order_number,h.Vchcode,h.Draft,h.Number,h.Date,h.IfTally,h.RedWord,h.Redold,h.refs,
                d.DlyOrder,d.PtypeId,p.BarCode,p.FullName,d.Qty,d.CostPrice,d.CostTotal
            FROM requested r JOIN bills h ON h.Date >= r.order_date
                AND PATINDEX(N'%[^0-9A-Za-z]'+r.order_number+N'[^0-9A-Za-z]%',
                    h.refs COLLATE Latin1_General_100_BIN2)>0
            LEFT JOIN dbo.{detail} d ON d.Vchcode=h.Vchcode AND d.Draft=h.Draft
            LEFT JOIN dbo.Ptype p ON p.TypeID=d.PtypeId
            ORDER BY r.order_number,h.Date,h.Vchcode,d.DlyOrder'''
            try:
                with self.connection.cursor() as cursor:
                    cursor.execute(sql, tuple(requested) + (earliest,))
                    fetched = cursor.fetchall()
            except self.driver.Error:
                raise ToolError('gjp_order_cost_query_failed', '订单成本数据库查询失败或超时；已保存批次仅代表部分结果，不能当作全量。') from None
            for row in fetched:
                refs = str(row.pop('refs', '') or '')
                row['multiple_order_references'] = len(set(ORDER_TOKEN.findall(refs))) > 1
                row['bill_kind'] = kind
                result.append(row)
        return result


def cost_line(raw):
    qty, unit, amount = (number(raw.get(k)) for k in ('Qty', 'CostPrice', 'CostTotal'))
    status = 'matched'
    if raw.get('PtypeId') is None or qty is None or unit is None or amount is None:
        status = 'missing_cost'
    elif unit < 0 or qty == 0 and amount != 0:
        status = 'cost_inconsistent'
    else:
        with localcontext() as ctx:
            ctx.prec = 50
            if abs(qty * unit - amount) > Decimal('0.01'):
                status = 'cost_inconsistent'
    return {'line_id': str(raw.get('DlyOrder', '')), 'product_id': str(raw.get('PtypeId') or ''),
        'barcode': str(raw.get('BarCode') or ''), 'product_name': str(raw.get('FullName') or ''),
        'stock_quantity': decimal_text(qty), 'stock_cost_total': decimal_text(amount),
        # Stock decreases are sales; this sign is not a refund classification.
        'sales_quantity': decimal_text(-qty) if qty is not None else None,
        'unit_cost': decimal_text(unit), 'sales_cost': decimal_text(-amount) if amount is not None else None,
        'status': status}


def assemble(order, records):
    bills = {}
    for raw in records:
        key = (raw['bill_kind'], str(raw['Vchcode']), str(raw['Draft']))
        if key not in bills:
            red_flags = [bill_flag(raw.get(k)) for k in ('RedWord', 'Redold')]
            status = ('not_posted' if not raw.get('IfTally') or raw.get('Draft') != 2 else
                      'reversal_review' if True in red_flags else
                      'bill_flags_review' if None in red_flags else
                      'multi_order_bill_review' if raw.get('multiple_order_references') else 'matched')
            bills[key] = {'bill_kind': key[0], 'bill_id': key[1], 'bill_number': raw['Number'],
                'date': str(raw['Date']), 'posted': bool(raw.get('IfTally')) and raw.get('Draft') == 2,
                'status': status, 'lines': []}
        bills[key]['lines'].append(cost_line(raw))
    result = list(bills.values())
    for bill in result:
        seen = set()
        for line in bill['lines']:
            if line['line_id'] in seen:
                bill['status'] = 'duplicate_line_review'
            seen.add(line['line_id'])
        if bill['status'] == 'matched' and any(x['status'] != 'matched' for x in bill['lines']):
            bill['status'] = 'cost_needs_review'
        bill['sales_cost_total'] = (decimal_text(sum((number(x['sales_cost']) for x in bill['lines']), Decimal(0)))
                                    if bill['status'] == 'matched' else None)
    confirmed = [b for b in result if b['status'] == 'matched']
    all_matched = bool(result) and len(confirmed) == len(result)
    return {'order_number': order, 'status': 'matched' if all_matched else 'not_found' if not result else 'needs_review',
        'cost_basis': 'posted_bill', 'bills': result, 'bill_count': len(result),
        'sales_cost_total': decimal_text(sum((number(b['sales_cost_total']) for b in confirmed), Decimal(0))) if all_matched else None,
        'confirmed_cost_subtotal': decimal_text(sum((number(b['sales_cost_total']) for b in confirmed), Decimal(0))),
        'coverage': 'matched_order_references', 'coverage_note': '仅包含账套中带该订单号引用的单据；不能证明有赞整单已全部发货或没有漏同步。'}


def read_orders(arguments, frame):
    if 'order_numbers' in arguments:
        orders = arguments['order_numbers']
    else:
        df, _ = read_table(arguments['source'], frame)
        column = arguments.get('order_column', '源单号')
        require_columns(df, [column])
        orders = [str(x).strip() for x in df[column] if x is not None and str(x).strip()]
    if not orders or any(order_date(x) is None for x in orders):
        raise ToolError('invalid_order_number', '输入没有完整有效的有赞订单号，或订单号列含无效值；请先去空并核对列名。')
    return list(dict.fromkeys(orders))


def run(arguments, frame, client_factory=SqlClient):
    arguments = normalize(arguments, 'order-cost')
    credentials = context(frame)
    orders = read_orders(arguments, frame)
    query = {'tool': 'gjp.order-cost', 'database': credentials['database'],
        'source_revision': credentials['source_revision'],
        'orders_sha256': hashlib.sha256(json.dumps(orders).encode()).hexdigest(), 'cost_basis': 'posted_bill'}
    counts, processed, batches, preview, error = Counter(), 0, 0, [], None
    with CachedDataset(frame, 'gjp/order-cost', query, quota=frame.get('source_limit_bytes', 512*1024*1024)) as dataset:
        try:
            with client_factory(credentials) as client:
                for offset in range(0, len(orders), BATCH_SIZE):
                    batch = orders[offset:offset+BATCH_SIZE]
                    grouped = defaultdict(list)
                    for row in client.query_orders(batch): grouped[row['order_number']].append(row)
                    for order in batch:
                        row = assemble(order, grouped[order])
                        dataset.append((json.dumps(row, ensure_ascii=False, allow_nan=False)+'\n').encode())
                        counts[row['status']] += 1
                        processed += 1
                        if len(orders) == 1:
                            preview = [{k: v for k, v in row.items() if k != 'bills'}]
                    batches += 1
                    dataset.metadata.update(count=processed, total=len(orders), pages=batches,
                        complete=processed == len(orders), coverage='requested_orders', business_success=True)
                    dataset.save()
        except ToolError as exc:
            error = {'code': exc.code, 'message': exc.message}
        summary = {'total': len(orders), 'processed': processed, 'batches': batches,
            'matched': counts['matched'], 'not_found': counts['not_found'], 'needs_review': counts['needs_review'],
            'complete': processed == len(orders) and error is None,
            'all_matched': counts['matched'] == len(orders) and error is None,
            'database': credentials['database'], 'cost_basis': 'posted_bill',
            'as_of': time.time()}
        dataset.metadata.update(complete=summary['complete'], count=processed, total=len(orders),
                                pages=batches, coverage='requested_orders', business_success=error is None)
        dataset.save()
        receipt = dict(dataset.metadata)
    return {'data': {'summary': summary, 'file': receipt, 'preview': preview, **({'error': error} if error else {})}}
