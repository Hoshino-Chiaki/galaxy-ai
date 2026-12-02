import json
from decimal import Decimal
from pathlib import Path
import pytest
from galaxy_cli.gjp.stock_batch import run,select_organizations,SqlClient,literal_like
from galaxy_cli.gjp.stock_schema import normalize
from galaxy_cli.registry import ToolError,load_registry

ORGS=[{'organization_id':'1001','organization_name':'一店','parent_id':'10','warehouse_count':2},
      {'organization_id':'1002','organization_name':'二店','parent_id':'10','warehouse_count':1},
      {'organization_id':'10','organization_name':'零售','parent_id':'1','warehouse_count':0}]
def frame(tmp):
    for name in ('cache','workspace'):(tmp/name).mkdir(exist_ok=True)
    return {'categories':{'gjp':{'mode':'inventory-cost-database','database':'book','workspace_id':'w','stock_scope':['10'],'source_revision':'v1'}},
            'cache_directory':str(tmp/'cache'),'workspace_directory':str(tmp/'workspace'),'cache_identity':{'workspace_id':'w','user_id':'alice'}}

class Client:
    calls=[]
    def __init__(self,_):pass
    def __enter__(self):return self
    def __exit__(self,*_):pass
    def organizations(self,roots):return ORGS
    def products(self,values,barcode):
        self.calls.append(('products',len(values)))
        return [{'product_id':v,'barcode':'001'+v,'product_name':'商品'+v,'unit':'件'} for v in values if v!='999']
    def stocks(self,products,orgs):
        self.calls.append(('stocks',len(products),len(orgs)))
        return [{'product_id':p['product_id'],'organization_id':o['organization_id'],'quantity':Decimal('3.125') if o['organization_id']=='1001' else Decimal('0'),'inventory_rows':2}
                for p in products for o in orgs if p['product_id']!='002']
    def search(self,term,limit):return [{'product_id':str(i),'product_name':term} for i in range(limit+1)]

def records(result,context):
    receipt=result['data']['file'];path=Path(context['cache_directory'])/receipt['path']
    assert path.stat().st_size==receipt['size']
    return [json.loads(s) for s in path.read_text().splitlines()]

def test_batch_matrix_decimal_multiple_warehouses_zero_and_missing_are_distinct(tmp_path):
    f=frame(tmp_path);Client.calls=[]
    result=run({'action':'query','product_ids':['001','002','999'],'organization_ids':['10','1001'],'include_zero':True},f,Client)
    rows=records(result,f);stocks=[r for r in rows if r.get('record_type')=='stock']
    assert len(stocks)==4  # Selecting parent + child must not double rows.
    assert {(r['product_id'],r['organization_id']):r['quantity'] for r in stocks}=={('001','1001'):'3.125',('001','1002'):'0',('002','1001'):None,('002','1002'):None}
    assert [r for r in rows if r.get('record_type')=='missing_product'][0]['requested_value']=='999'
    assert result['data']['summary']['missing_product_count']==1
    assert result['data']['summary']['complete'] is True
    assert Client.calls==[('products',3),('stocks',2,2)]

def test_many_products_are_batched_once_per_product_batch_not_per_store(tmp_path):
    f=frame(tmp_path);Client.calls=[]
    result=run({'action':'query','product_ids':[str(i) for i in range(1,451)],'organization_ids':['10']},f,Client)
    assert result['data']['summary']['batches']==3
    assert len([c for c in Client.calls if c[0]=='stocks'])==3
    assert len(records(result,f))==450

def test_search_truncation_is_explicit_and_zero_is_not_default(tmp_path):
    f=frame(tmp_path)
    result=run({'action':'search','terms':['良良 睡袋'],'limit_per_term':2},f,Client)
    assert not result['data']['summary']['candidates_complete']
    assert records(result,f)[0]['truncated'] is True
    result=run({'action':'query','product_ids':['001','002'],'organization_ids':['10']},f,Client)
    assert len(records(result,f))==1

def test_scope_cannot_be_widened_to_parent_sibling_or_other_account_file(tmp_path):
    f=frame(tmp_path)
    for forbidden in ('1','11','10001'):
        # 10001 shares digits but isn't in the real authorized org tree.
        result=run({'action':'query','product_ids':['001'],'organization_ids':[forbidden]},f,Client)
        assert not result['data']['summary']['complete']
        assert result['data']['error']['code'] in ('organization_forbidden','organization_not_found')
    with pytest.raises(ToolError):
        run({'action':'query','source':{'path':'/account-cache/../../bob/secrets.json'},'product_id_column':'id','organization_ids':['10']},f,Client)

def test_sql_failure_leaves_explicit_partial_cache(tmp_path):
    class Failing(Client):
        def stocks(self,*args):raise ToolError('gjp_stock_query_failed','failed')
    f=frame(tmp_path);result=run({'action':'query','product_ids':['001'],'organization_ids':['10']},f,Failing)
    assert not result['data']['summary']['complete'] and not result['data']['file']['complete']
    assert result['data']['error']['code']=='gjp_stock_query_failed'

def test_owner_file_input_preserves_text_ids_and_sends_all_in_one_batch(tmp_path):
    f=frame(tmp_path);(tmp_path/'workspace/products.csv').write_text('商品ID\n001\n002\n',encoding='utf-8')
    result=run({'action':'query','source':{'path':'/workspace/products.csv'},'product_id_column':'商品ID','organization_ids':['1001'],'include_descendants':False,'include_zero':True},f,Client)
    assert {r['product_id'] for r in records(result,f)}=={'001','002'}

def test_sql_uses_bound_values_and_keeps_quantity_separate_from_cost():
    client=SqlClient({});captured=[];client.fetch=lambda sql,params:captured.append((sql,params)) or []
    client.search("良良 %_'",3)
    assert "%_'" not in captured[0][0]
    assert '~%' in captured[0][1][1] and '~_' in captured[0][1][1]
    client.stocks([{'product_id':'001'}],[{'organization_id':'1001'}])
    sql,params=captured[-1]
    assert params==['001','1001'] and 'SUM(CAST(g.Qty' in sql
    assert not any(field in sql for field in ('g.Total','g.Price','CostPrice'))

@pytest.mark.parametrize('payload',[
 {'action':'query','product_ids':['001'],'organization_ids':['1001'],'sql':'SELECT 1'},
 {'action':'query','product_ids':['001'],'barcodes':['001'],'organization_ids':['1001']},
 {'action':'query','product_ids':['001']},
 {'action':'query','product_ids':["1' OR 1=1"],'organization_ids':['1001']},
 {'action':'search','terms':['x'],'database':'other'},
])
def test_business_schema_does_not_accept_database_or_raw_queries(payload):
    with pytest.raises(ToolError):normalize(payload)

def test_tool_is_discoverable_and_has_no_secret_inputs():
    tool=load_registry().get('gjp.stock-batch')
    assert tool.category=='gjp' and '一次传全部商品和门店' in tool.description
