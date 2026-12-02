import pytest
from galaxy_cli.feishu_capabilities import normalize,describe
from galaxy_cli.registry import ToolError

def body(limit):return {'action':'+record-list','options':{'base-token':'base','table-id':'tblRecords','limit':limit}}

@pytest.mark.parametrize('limit',[0,-1,201,300,2000,True,'200',None])
def test_invalid_record_limits_are_rejected_before_upstream(limit):
    with pytest.raises(ToolError,match='1至200'):normalize('base',body(limit))

@pytest.mark.parametrize('limit',[1,100,200])
def test_valid_record_limits_and_offset_preserved(limit):
    value=body(limit);value['options']['offset']=200
    assert normalize('base',value)==value

def test_help_exposes_json_limit_and_not_ndjson_allowance():
    schema=describe('base',{'command':'+record-list'})
    text=str(schema)
    assert '2000' not in text
    assert '200' in text and 'offset' in text
