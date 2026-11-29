import json
import threading
from pathlib import Path

import pytest
from openpyxl import Workbook
from galaxy_cli.file_lists import extract, read_list
from galaxy_cli.jushuitan.batch import collect, normalize
from galaxy_cli.registry import ToolError, load_registry


@pytest.fixture
def frame(tmp_path):
    workspace=tmp_path/'work';cache=tmp_path/'cache';workspace.mkdir();cache.mkdir()
    return {'workspace_directory':str(workspace),'cache_directory':str(cache),
        'cache_identity':{'user_id':'one','workspace_id':'company'}}


def records(receipt,frame):
    return [json.loads(line) for line in (Path(frame['cache_directory'])/receipt['path']).read_text().splitlines()]


def test_column_list_removes_empty_and_duplicates_preserving_text_and_order(frame):
    p=Path(frame['workspace_directory'])/'orders.xlsx';book=Workbook();ws=book.active
    ws.append(['订单号','订单号']);ws.append([' 001 ', 'other']);ws.append([None,'x']);ws.append(['001','y'])
    ws.append([' ',None]);ws.append([27,None]);ws['A6'].number_format='0000';ws.append(['002',None]);book.save(p)
    result=extract({'source':{'path':'orders.xlsx'},'column':'订单号'},frame)
    assert read_list(result['path'],frame)==['001','0027','002']
    assert result['count']==3 and result['total_unique']==3 and result['blank']==2 and result['duplicates']==1
    limited=extract({'source':{'path':'orders.xlsx'},'column':'订单号','limit':2},frame)
    assert read_list(limited['path'],frame)==['001','0027'] and limited['has_more']
    assert p.is_file()


def test_file_list_rejects_other_roots_links_and_formula_cells(frame,tmp_path):
    work=Path(frame['workspace_directory']);(work/'formula.csv').write_text('编号\n=1+1\n')
    with pytest.raises(ToolError):extract({'source':{'path':'formula.csv'},'column':'编号'},frame)
    secret=tmp_path/'private.json';secret.write_text('["secret"]');(work/'linked.json').symlink_to(secret)
    for value in [str(secret),'../private.json','linked.json','/account-cache/../private.json']:
        with pytest.raises(ToolError):read_list(value,frame)


class Platform:
    def __init__(self,total=103):self.calls=[];self.total=total
    def post(self,body):
        self.calls.append(body)
        if body['searchType']==2:return {'code':'0000','success':True,'data':[],'total':self.total,'hasNext':True}
        start=(body['pageNum']-1)*body['pageSize'];stop=min(start+body['pageSize'],self.total)
        return {'code':'0000','success':True,'total':-1,'hasNext':True,'data':[{'oid':i,'amount':1} for i in range(start,stop)]}


def test_all_pages_ignore_unreliable_hasnext_and_count_only_twice(frame):
    client=Platform();progress=[]
    result=collect({'online_order_nos':['x','x',' '],'page_size':50},frame,client=client,progress=lambda **v:progress.append(v))
    assert result['complete'] and result['success'] and not result['partial']
    assert result['count']==103 and result['pages']==3 and result['input_count']==1
    assert [x['pageNum'] for x in client.calls if x['searchType']==1]==[1,2,3]
    assert len([x for x in client.calls if x['searchType']==2])==2
    data=[row for row in records(result,frame) if row['kind']=='page']
    assert sum(len(row['data']['data']) for row in data)==103
    assert progress[-1]['rows']==103 and progress[-1]['page']==3


def test_5001_inputs_are_split_5000_plus_one_without_model_loop(frame):
    class Echo:
        calls=[]
        def post(self,body):
            self.calls.append(body)
            return {'success':True,'code':'0000','total':0,'data':[],'hasNext':True}
    client=Echo();values=[f'order-{i}' for i in range(5001)]
    path=Path(frame['workspace_directory'])/'list.json';path.write_text(json.dumps(values+['order-0',' ']))
    result=collect({'list_path':'list.json'},frame,client=client)
    assert result['processed_inputs']==5001 and result['batches']==2 and result['total_batches']==2
    assert [len(call['soIdList']) for call in client.calls]==[5000,5000,1,1]
    assert result['complete'] and result['pages']==0


@pytest.mark.parametrize('problem',['empty','short','repeat','network','changed'])
def test_incomplete_exports_keep_real_partial_records_and_never_claim_complete(frame,problem):
    class Broken(Platform):
        counts=0
        def post(self,body):
            if body['searchType']==2:
                self.counts+=1
                if problem=='changed' and self.counts==2:return {'total':104,'data':[]}
            if body['searchType']==1 and body['pageNum']==2:
                if problem=='network':raise ToolError('jushuitan_network_error','network failed')
                if problem=='empty':return {'data':[]}
                if problem=='short':return {'data':[{'oid':50}]}
                if problem=='repeat':return super().post({**body,'pageNum':1})
            return super().post(body)
    result=collect({'online_order_nos':['x']},frame,client=Broken())
    assert not result['complete'] and not result['success'] and result['partial'] and result['error']['code']
    assert result['count']>=50
    metadata=Path(frame['cache_directory'])/result['metadata_path'].removeprefix('/account-cache/')
    assert json.loads(metadata.read_text())['complete'] is False
    assert records(result,frame)


def test_empty_list_never_queries_all_orders_and_cancellation_keeps_incomplete_metadata(frame):
    path=Path(frame['workspace_directory'])/'empty.json';path.write_text('[]');client=Platform()
    result=collect({'list_path':'empty.json'},frame,client=client)
    assert result['complete'] and result['count']==0 and not client.calls
    cancel=threading.Event()
    class Cancelling(Platform):
        def post(self,body):
            value=super().post(body)
            if body['searchType']==1:cancel.set()
            return value
    with pytest.raises(ToolError) as error:collect({'online_order_nos':['x']},frame,client=Cancelling(),cancel=cancel)
    assert error.value.code=='cache_cancelled'
    snapshots=list(Path(frame['cache_directory']).glob('jushuitan/order-batch/*.meta.json'))
    assert any(json.loads(p.read_text())['complete'] is False for p in snapshots)


def test_registration_and_batch_arguments_are_explicit():
    registry=load_registry()
    assert {tool['name'] for tool in registry.describe()} >= {'file.column-list','jushuitan.order-batch','account.version','erp.employee-password'}
    for value in [{},{'online_order_nos':['x'],'list_path':'x.json'},{'online_order_nos':['x'],'batch_size':5001}]:
        with pytest.raises(ToolError):normalize(value)
