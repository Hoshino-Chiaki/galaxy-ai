import json
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import Workbook

from galaxy_cli.product_classification import normalize, fetch_fixed, classify_item, run
from galaxy_cli.registry import ToolError, load_registry
from galaxy_cli.tools.feishu.product_classify import DESCRIPTION


@pytest.fixture
def frame(tmp_path):
    for name in ('work', 'cache'):(tmp_path/name).mkdir()
    return {'workspace_directory': str(tmp_path/'work'), 'cache_directory': str(tmp_path/'cache'),
            'cache_identity': {'user_id': 'alice', 'workspace_id': 'company'},
            'categories': {'feishu': {'app_id': 'fixture-app', 'access_token': 'fixture-private-token'}}}


def fixed():
    return {'001': {'K'}, '002': {'A'}, '003': {'K', 'A'}}, {'sha256': 'fixture-list-hash', 'complete': True}


def read_rows(value, frame):
    return [json.loads(l) for l in (Path(frame['cache_directory'])/value['data']['file']['path']).read_text().splitlines()]


@pytest.mark.parametrize('revenue,cost,expected', [
    ('100', '95', 'C'), ('100', '90', 'B'), ('100', '89', 'B'), ('100', '100', 'C'),
    ('100', '101', 'C'), ('100', '0', 'B'), ('0.1', '0.09', 'B'),
    ('100', '90.00000000000000000000000001', 'C'),
    ('100', '89.99999999999999999999999999', 'B'),
    ('-100', '-95', 'C'), ('-100', '-90', 'B'), ('-100', '-80', 'B'), ('-100', '-101', 'C'),
])
def test_exact_threshold_and_refund_signs(revenue, cost, expected):
    row = classify_item({'barcode': 'unlisted', 'revenue': revenue, 'cost': cost}, {}, 1)
    assert row['classification'] == expected and row['status'] == 'classified'
    assert Decimal(row['gross_profit']) == Decimal(revenue)-Decimal(cost)


@pytest.mark.parametrize('revenue,cost,reason', [
    (None, '1', 'missing_financials'), ('100', None, 'missing_financials'), ('100', '-', 'invalid_financials'),
    ('100', '=1+1', 'invalid_financials'), ('NaN', '1', 'invalid_financials'),
    ('Infinity', '1', 'invalid_financials'), (True, '1', 'invalid_financials'),
    ('0', '0', 'zero_revenue'), ('0', '20', 'zero_revenue')])
def test_uncertain_financial_values_never_default_to_zero_or_b(revenue, cost, reason):
    row = classify_item({'barcode': 'unlisted', 'revenue': revenue, 'cost': cost}, {}, 1)
    assert row['classification'] is None and row['status'] == 'needs_review' and row['reason'] == reason


def test_fixed_ka_wins_without_financials_but_ka_conflict_is_reported():
    index, _ = fixed()
    assert classify_item({'barcode': '001', 'revenue': '100', 'cost': '99'}, index, 1)['classification'] == 'K'
    assert classify_item({'barcode': '002'}, index, 2)['classification'] == 'A'
    row = classify_item({'barcode': '003', 'revenue': 100, 'cost': 1}, index, 3)
    assert row['classification'] is None and row['fixed_candidates'] == ['A', 'K']


def test_batch_keeps_order_duplicate_barcodes_and_row_ids_and_fetches_once(frame):
    calls=[]
    def lookup():calls.append(True);return fixed()
    items=[{'barcode':'same','row_id':'refund','revenue':'-100','cost':'-95'},
           {'barcode':'same','row_id':'sale','revenue':'100','cost':'70'}, '001', '002', 'unknown']
    result=run({'barcodes':items},frame,fetcher=lookup)
    rows=read_rows(result,frame)
    assert calls==[True] and [r['classification'] for r in rows]==['C','B','K','A',None]
    assert [r['row_index'] for r in rows]==list(range(1,6))
    assert [r['row_id'] for r in rows[:2]]==['refund','sale']
    assert result['data']['complete'] and not result['data']['all_classified']
    assert result['data']['summary']=={'total':5,'classified':4,'needs_review':1,'K':1,'A':1,'B':1,'C':1}
    assert 'fixture-private-token' not in json.dumps(result)


def page(rows, ids=None, more=False, rev=10):
    return {'ok':True,'data':{'fields':['商品条码','商品全名','归类'], 'data':rows,
        'record_id_list':ids or [str(i) for i in range(len(rows))], 'has_more':more,'rev':rev}}


def test_real_table_ac_conflicts_do_not_override_fixed_a_and_c_is_ignored():
    def call(domain, value):
        assert domain=='base' and value['action']=='+record-list'
        assert value['options']['table-id']=='tbltEpbWXVRw2oFl'
        return page([['8801121113561','item',['A']], ['8801121113561','item',['C']],
                     ['001','fixed',['K']], ['004','non-fixed',['C']]])
    index, source=fetch_fixed(call)
    assert index=={'8801121113561':{'A'},'001':{'K'}} and source['ignored_non_ka_rows']==2
    assert classify_item({'barcode':'004','revenue':100,'cost':20}, index, 1)['classification']=='B'


def test_table_pagination_respects_offsets_and_does_not_read_per_barcode():
    calls=[]
    def call(_, value):
        calls.append(value['options'])
        return page([['001','K item',['K']]],['first'],True) if len(calls)==1 else page([['002','A item',['A']]],['second'])
    index, source=fetch_fixed(call)
    assert index=={'001':{'K'},'002':{'A'}} and source['pages']==2 and source['rows']==2
    assert [c['offset'] for c in calls]==[0,1]


def test_kpp_alias_preserves_fixed_priority_and_reports_a_conflicts():
    index, source = fetch_fixed(lambda *_: page([
        ['001', 'KPP item', ['KPP']], ['001', 'same item', ['K']],
        ['002', 'conflicting item', ['KPP', 'A']],
    ]))
    assert index == {'001': {'K'}, '002': {'K', 'A'}}
    assert source['conflicting_ka_barcodes'] == 1
    assert classify_item({'barcode': '001', 'revenue': '100', 'cost': '99'}, index, 1)['classification'] == 'K'
    result = classify_item({'barcode': '002', 'revenue': '100', 'cost': '99'}, index, 2)
    assert result['classification'] is None and result['reason'] == 'conflicting_fixed_ka'


@pytest.mark.parametrize('problem', ['duplicate','changed','empty_page','missing_fields','wrong_shape','empty_list'])
def test_incomplete_or_changed_fixed_list_cannot_be_used_for_classification(problem):
    calls=[]
    def call(_, value):
        calls.append(True)
        if problem=='empty_list':return page([])
        if problem=='missing_fields':return {'ok':True,'data':{'fields':[],'data':[],'record_id_list':[],'has_more':False}}
        if problem=='wrong_shape':return page([['001','item','K']])
        if len(calls)==1:return page([['001','item',['K']]],['first'],True)
        return page([],[],True) if problem=='empty_page' else page([['002','item',['A']]],
            ['first'] if problem=='duplicate' else ['second'],rev=11 if problem=='changed' else 10)
    with pytest.raises(ToolError):fetch_fixed(call)


def test_source_permission_error_is_not_replaced_by_another_account_cache(frame):
    def denied():raise ToolError('feishu_permission_denied','no access')
    with pytest.raises(ToolError) as error:run({'barcodes':['001']},frame,fetcher=denied)
    assert error.value.code=='feishu_permission_denied' and not list(Path(frame['cache_directory']).rglob('*.jsonl'))


def test_source_excel_leading_zeroes_custom_columns_refunds_and_no_excel_generated(frame):
    work=Path(frame['workspace_directory']);book=Workbook();ws=book.active;ws.title='实际明细'
    ws.append(['条码','实付','总成本','原行']);ws.append(['001',100,99,'a']);ws.append([2,100,99,'b']);ws['A3'].number_format='000'
    ws.append(['same',-100,-95,'c']);ws.append(['same',100,80,'d']);ws.append(['unknown',100,'-','e'])
    original=work/'明细.xlsx';book.save(original);before=original.read_bytes()
    result=run({'source':{'path':'/workspace/明细.xlsx','sheet':'实际明细'},'barcode_column':'条码',
                'revenue_column':'实付','cost_column':'总成本','id_column':'原行'},frame,fetcher=fixed)
    rows=read_rows(result,frame)
    assert [r['classification'] for r in rows]==['K','A','C','B',None]
    assert [r['row_id'] for r in rows]==['a','b','c','d','e']
    assert original.read_bytes()==before and list(work.glob('*.xlsx'))==[original]


def test_file_access_is_scoped_to_current_account_and_does_not_follow_links(frame,tmp_path):
    work=Path(frame['workspace_directory']);other=tmp_path/'other.csv';other.write_text('规格编码\n001\n')
    (work/'linked.csv').symlink_to(other)
    for path in [str(other),'../other.csv','linked.csv','/account-cache/../other.csv']:
        with pytest.raises(ToolError):run({'source':{'path':path}},frame,fetcher=fixed)


def test_5000_rows_use_one_lookup_and_small_receipt(frame):
    calls=[]
    def lookup():calls.append(True);return fixed()
    items=[{'barcode':'same','row_id':i,'revenue':'100','cost':'95' if i%2 else '80'} for i in range(5000)]
    result=run({'barcodes':items},frame,fetcher=lookup)
    assert calls==[True] and result['data']['summary']['B']==result['data']['summary']['C']==2500
    assert len(read_rows(result,frame))==5000 and len(json.dumps(result))<4000


@pytest.mark.parametrize('body', [{},{'barcodes':[]},{'barcodes':['x'],'source':{'path':'x.csv'}},
    {'barcodes':['x'],'access_token':'other'},{'barcodes':['x'],'table_id':'another'},
    {'source':{'path':'/etc/passwd'}},{'barcodes':['x'],'cost_column':'x'}])
def test_unapproved_inputs_fail(body):
    with pytest.raises(ToolError):normalize(body)


def test_help_has_exact_financial_units_and_priority_rules():
    tool=load_registry().get('feishu.product-classify')
    assert tool.input_schema['type']=='object'
    for text in ['10%','等于或高于','不使用','该行总成本','不按条码去重','原表A与C重复时按A']:
        assert text in DESCRIPTION


def test_actual_cli_accepts_private_stdin_and_returns_only_cached_results(frame,monkeypatch,capsys):
    from galaxy_cli.cli import main
    frame={**frame,'input':{'barcodes':[{'barcode':'unlisted','revenue':'100','cost':'95'},'001']}}
    monkeypatch.setattr('galaxy_cli.cli.read_context',lambda:frame)
    monkeypatch.setattr('galaxy_cli.product_classification.fetch_fixed',fixed)
    assert main(['feishu','product-classify','--input-stdin'])==0
    result=json.loads(capsys.readouterr().out)
    assert result['data']['summary']['C']==result['data']['summary']['K']==1
    assert len(read_rows(result,frame))==2
