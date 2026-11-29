import copy
import json
import time
from decimal import Decimal

import pytest

from galaxy_cli.gjp.order_cost import run as query, SqlClient, assemble
from galaxy_cli.gjp.order_profit import run as profit
from galaxy_cli.gjp.order_schema import normalize
from galaxy_cli.registry import ToolError, load_registry

ORDER = 'E20261129175408045102147'
OTHER = 'E20261128175408045102147'


@pytest.fixture
def frame(tmp_path):
    cache = tmp_path / 'cache';cache.mkdir()
    work = tmp_path / 'workspace';work.mkdir()
    return {'cache_directory': str(cache), 'workspace_directory': str(work),
        'cache_identity': {'user_id': 'alice', 'workspace_id': 'w'},
        'categories': {'gjp': {'mode': 'inventory-cost-database', 'database': 'book',
                             'workspace_id': 'w', 'source_revision': 'v1'}}}


def line(code='1025260400051', qty='-1', unit='29.90', amount='-29.90', **overrides):
    return {'order_number': ORDER, 'Vchcode': 123, 'Draft': 2, 'IfTally': True,
        'Number': 'LSD-2026-11-29-0463', 'Date': '2026-11-29', 'RedWord': False, 'Redold': False,
        'bill_kind': 'retail', 'DlyOrder': 1, 'PtypeId': 'p1', 'BarCode': code,
        'FullName': '打底衫', 'Qty': qty, 'CostPrice': unit, 'CostTotal': amount,
        'multiple_order_references': False, **overrides}


def data_lines():
    return [line(), line('6936131903436', '-2', '6.54', '-13.08', DlyOrder=2, PtypeId='p2', FullName='酸奶'),
            line('6973114481130', '-1', '6.42', '-6.42', DlyOrder=3, PtypeId='p3', FullName='毛巾')]


def snapshot(frame, records=None, orders=None):
    records = records if records is not None else data_lines()
    class Client:
        def __init__(self, _): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def query_orders(self, batch): return [r for r in records if r['order_number'] in batch]
    return query({'order_numbers': orders or [ORDER]}, frame, Client)['data']


def sales(code='1025260400051', qty='1', revenue='50.00', **rest):
    return {'order_number': ORDER, 'barcode': code, 'quantity': qty, 'revenue': revenue, **rest}


def calculate(frame, rows, records=None, orders=None):
    cost = snapshot(frame, records, orders)
    result = profit({'cost_path': cost['file']['sandbox_path'], 'rows': rows}, frame)['data']
    return result, read(frame, result['file'])


def read(frame, receipt):
    from pathlib import Path
    return [json.loads(s) for s in (Path(frame['cache_directory']) / receipt['path']).read_text().splitlines()]


def test_live_sample_multi_item_order_and_exact_cost_margin(frame):
    cost = snapshot(frame)
    order = read(frame, cost['file'])[0]
    assert len(order['bills']) == 1 and len(order['bills'][0]['lines']) == 3
    assert Decimal(order['sales_cost_total']) == Decimal('49.40')
    assert order['bills'][0]['lines'][0]['sales_quantity'] == '1'
    result, rows = calculate(frame, [sales(revenue='50'), sales('6936131903436','2','20'), sales('6973114481130','1','20')])
    assert result['summary']['totals']['cost_total'] == '49.40'
    assert result['summary']['totals']['gross_profit'] == '40.60'
    assert result['summary']['totals']['gross_margin_percent'] == '45.11'
    assert len(rows) == 3 and [r['row_index'] for r in rows] == [0,1,2]
    assert all(r['cost_total'] != '49.40' for r in rows)


def test_real_book_char_flags_are_not_python_truthiness(frame):
    result=snapshot(frame,[line(RedWord='F',Redold='F')])
    assert result['summary']['all_matched']
    result=snapshot(frame,[line(RedWord='T',Redold='F')])
    assert not result['summary']['all_matched']


def test_deduplicate_only_order_query_and_batch_automatically(frame):
    orders = ['E20261129' + str(i).zfill(15) for i in range(205)]
    seen = []
    class Client:
        def __init__(self, _):pass
        def __enter__(self):return self
        def __exit__(self, *_):pass
        def query_orders(self, batch): seen.append(batch);return []
    result = query({'order_numbers': orders + orders}, frame, Client)['data']
    assert len(seen) == 3 and [len(b) for b in seen] == [100,100,5]
    assert result['summary']['total'] == result['summary']['not_found'] == 205
    assert result['summary']['complete'] and not result['summary']['all_matched']


@pytest.mark.parametrize('patch,status', [({'IfTally':False}, 'not_posted'),
    ({'Draft':1}, 'not_posted'), ({'RedWord':True}, 'reversal_review'),
    ({'multiple_order_references':True}, 'multi_order_bill_review'),
    ({'CostPrice':None}, 'cost_needs_review'), ({'CostTotal':'-1'}, 'cost_needs_review')])
def test_unconfirmed_cost_not_totalled_or_zeroed(frame, patch, status):
    result = snapshot(frame, [line(**patch)])
    row = read(frame, result['file'])[0]
    assert row['bills'][0]['status'] == status and row['sales_cost_total'] is None
    value = profit({'cost_path':result['file']['sandbox_path'],'rows':[sales()]},frame)['data']
    assert value['summary']['totals'] is None
    assert read(frame,value['file'])[0]['cost_total'] is None


def test_split_bills_and_different_costs_whole_only(frame):
    records = [line(unit='10', amount='-10'),
        line(qty='-2', unit='15', amount='-30', Vchcode=456, Number='LSD-2')]
    result, rows = calculate(frame, [sales(qty='3', revenue='100')], records)
    assert rows[0]['allocation'] == 'whole_item_actual_cost'
    assert rows[0]['cost_total'] == '40.00' and len(rows[0]['bill_numbers']) == 2
    result, rows = calculate(frame, [sales(qty='1')], records)
    assert rows[0]['status'] == 'ambiguous_cost_allocation'
    assert result['summary']['totals'] is None


def test_same_barcode_multiple_products_need_unique_exact_name(frame):
    records = [line(),line(DlyOrder=2, PtypeId='other', FullName='另一个商品')]
    _, rows = calculate(frame, [sales()], records)
    assert rows[0]['status'] == 'ambiguous_product'
    _, rows = calculate(frame, [sales(product_name='另一个商品')], records)
    assert rows[0]['product_id'] == 'other' and rows[0]['cost_total'] == '29.90'


def test_refund_sign_zero_revenue_and_actual_zero_cost(frame):
    _, rows = calculate(frame, [sales(qty='-1', revenue='-50')])
    assert rows[0]['cost_total'] == '-29.90' and rows[0]['gross_profit'] == '-20.10'
    assert Decimal(rows[0]['gross_margin']) == Decimal('.402')
    _, rows = calculate(frame, [sales(revenue='0')])
    assert rows[0]['cost_total'] == '29.90' and rows[0]['gross_profit'] == '-29.90'
    assert rows[0]['gross_margin'] is None
    _, rows = calculate(frame, [sales()], [line(unit='0', amount='0')])
    assert rows[0]['cost_total'] == '0.00' and rows[0]['gross_profit'] == '50.00'


def test_duplicate_input_cannot_repeat_full_cost_or_expand_quantity(frame):
    result, rows = calculate(frame, [sales(row_id='a'), sales(row_id='b')])
    assert len(rows) == 2 and [r['row_id'] for r in rows] == ['a','b']
    assert {r['status'] for r in rows} == {'rows_exceed_posted_quantity'}
    assert result['summary']['totals'] is None


def test_invalid_missing_and_partial_results_never_presented_as_total(frame):
    result, rows = calculate(frame, [sales(),sales(qty='-'),sales(OTHER,qty='0'),sales(revenue='1e999')])
    assert result['summary']['complete'] and result['summary']['needs_review'] == 3
    assert result['summary']['totals'] is None
    assert rows[1]['status'] == 'quantity_required' and rows[3]['status'] == 'invalid_revenue'
    assert result['summary']['confirmed_subtotal']['row_count'] == 1


@pytest.mark.parametrize('change', ['identity','book','source','expired','incomplete','tamper'])
def test_reject_other_account_book_stale_or_tampered_cost_cache(frame, change):
    from pathlib import Path
    receipt = snapshot(frame)['file']
    updated = copy.deepcopy(frame)
    if change == 'identity': updated['cache_identity']['user_id'] = 'bob'
    if change == 'book': updated['categories']['gjp']['database'] = 'other'
    if change == 'source': updated['categories']['gjp']['source_revision'] = 'v2'
    if change in ('expired','incomplete'):
        path=Path(frame['cache_directory'])/receipt['metadata_path'].removeprefix('/account-cache/')
        meta=json.loads(path.read_text())
        meta.update({'expires_at':time.time()-1} if change=='expired' else {'complete':False})
        path.write_text(json.dumps(meta))
    if change == 'tamper':
        path=Path(frame['cache_directory'])/receipt['path'];path.write_text(path.read_text().replace('29.90','99.90'))
    with pytest.raises(ToolError,match='缓存') as error:
        profit({'cost_path':receipt['sandbox_path'],'rows':[sales()]},updated)
    assert error.value.code == 'invalid_cost_snapshot'


def test_file_inputs_keep_text_barcodes_and_do_not_dedup_finance_rows(frame):
    from pathlib import Path
    path=Path(frame['workspace_directory'])/'input.csv'
    path.write_text('源单号,规格编码,实际数量,成交金额,原行\n'+ORDER+',00001,1,50,a\n'+ORDER+',00001,-1,-50,b\n')
    receipt=snapshot(frame,[line(code='00001')])['file']
    result=profit({'cost_path':receipt['sandbox_path'],'source':{'path':'/workspace/input.csv'},'id_column':'原行'},frame)['data']
    rows=read(frame,result['file'])
    assert len(rows)==2 and rows[0]['barcode']=='00001' and rows[1]['row_id']=='b'
    assert Decimal(result['summary']['totals']['cost_total']) == 0


def test_json_decimal_invalid_row_remains_serializable_for_review(frame):
    from pathlib import Path
    path=Path(frame['workspace_directory'])/'input.json'
    path.write_text('[{"源单号":null,"规格编码":"00001","实际数量":1.25,"成交金额":12.35}]')
    receipt=snapshot(frame)['file']
    result=profit({'cost_path':receipt['sandbox_path'],'source':{'path':'/workspace/input.json'}},frame)['data']
    row=read(frame,result['file'])[0]
    assert row['status']=='invalid_order_number' and row['revenue']=='12.35'


def test_query_failure_preserves_partial_receipt(frame):
    class Client:
        calls=0
        def __init__(self,_):pass
        def __enter__(self):return self
        def __exit__(self,*_):pass
        def query_orders(self,batch):
            self.calls+=1
            if self.calls==2: raise ToolError('database_timeout','test timeout')
            return []
    orders=['E20261129'+str(i).zfill(15) for i in range(101)]
    result=query({'order_numbers':orders},frame,Client)['data']
    assert result['summary']['processed']==100 and not result['summary']['complete']
    assert result['error']['code']=='database_timeout' and len(read(frame,result['file']))==100
    with pytest.raises(ToolError):profit({'cost_path':result['file']['sandbox_path'],'rows':[sales()]},frame)


def test_fixed_sql_uses_parameterized_order_boundaries_and_no_write():
    statements=[]
    class Cursor:
        def __enter__(self):return self
        def __exit__(self,*_):pass
        def execute(self,sql,args):statements.append((sql,args))
        def fetchall(self):return []
    class Connection:
        def cursor(self):return Cursor()
    client=SqlClient({});client.connection=Connection();client.driver=type('Driver',(),{'Error':RuntimeError})
    assert client.query_orders([ORDER])==[]
    assert len(statements)==2
    for sql,params in statements:
        assert ORDER not in sql and ORDER in params
        assert 'PATINDEX' in sql and '[^0-9A-Za-z]' in sql and 'd.Draft=h.Draft' in sql
        assert not any(word in sql.upper() for word in ('INSERT ', 'UPDATE ', 'DELETE '))


def test_partial_item_cost_rounding_and_refund_does_not_change_revenue_sign(frame):
    _,rows=calculate(frame,[sales(qty='3',revenue='2')],[line(qty='-3',unit='.3333',amount='-.9999')])
    assert rows[0]['unit_cost']=='0.3333'
    assert rows[0]['cost_total']=='1.00' and rows[0]['gross_margin_percent']=='50.00'
    _,rows=calculate(frame,[sales(qty='-1',revenue='50')])
    assert rows[0]['revenue']=='50' and rows[0]['gross_profit']=='79.90'


def test_zero_quantity_and_same_order_other_barcode_preserve_rows(frame):
    _,rows=calculate(frame,[sales(qty='0',revenue='0'),sales(code='6936131903436',qty='2',revenue='25')])
    assert rows[0]['cost_total']=='0.00' and rows[0]['gross_margin'] is None
    assert rows[1]['cost_total']=='13.08' and rows[1]['gross_profit']=='11.92'


def test_registry_and_input_boundaries():
    registry=load_registry()
    assert 'CostPrice' in registry.get('gjp.order-cost').description
    assert '不查询数据库' in registry.get('gjp.order-profit').description
    for value in ({'order_numbers':[ORDER],'database':'other'}, {'source':{'path':'../other.csv'}},
                  {'order_numbers':[ORDER], 'source':{'path':'x.csv'}}, {'order_numbers':['E2026132900000000000']}):
        with pytest.raises(ToolError):normalize(value,'order-cost')
    with pytest.raises(ToolError):normalize({'cost_path':'/workspace/fake.jsonl','rows':[sales()]},'order-profit')
