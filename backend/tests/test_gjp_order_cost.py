import asyncio
import json
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import Fernet

from xingxu.auth import AuthFailure
from xingxu.guanjia.cost_source import CostSource
from xingxu.guanjia.service import owner_key
from xingxu.store import JsonRepository
from xingxu.tools import GalaxyDispatcher, help_visible, help_arguments, required_permissions
from xingxu.tool_context import ExecutionContext, DispatchDenied
from xingxu.skill_policy import allowed
from xingxu.tool_cache import cacheable

PERMISSION='guanjia:order-cost:read'
ORDER='E20261129175408045102147'


@pytest.fixture
def source(tmp_path,monkeypatch):
    monkeypatch.delenv('GALAXY_DATABASE_CONFIG',raising=False)
    cipher=Fernet(Fernet.generate_key());repo=JsonRepository(tmp_path,'guanjia',('connections',))
    user={'id':'alice','username':'alice','workspace_id':'w','permissions':[PERMISSION,'tools:galaxy_cli','galaxy:help','file:read']}
    with repo.transaction() as state:state['connections'][owner_key(user)]={'database':'book','session':'expired'}
    config={'workspace_id':'w','database':'book','server':'fixture.invalid','port':1433,'user':'fixture','password':'fixture-secret'}
    key=json.dumps(['w','book'],separators=(',',':'))
    (tmp_path/'gjp-cost-sources.json').write_text(json.dumps({'sources':{key:cipher.encrypt(json.dumps(config).encode()).decode()}}))
    return CostSource(tmp_path,cipher,SimpleNamespace(repo=repo)),user


def test_cost_has_separate_grant_and_skill_is_readonly(source):
    service,user=source
    assert service.credentials(user,permission=PERMISSION)['database']=='book'
    with pytest.raises(AuthFailure):service.credentials(user)
    for name in ('gjp.order-cost','gjp.order-profit'):
        assert help_visible(name,[PERMISSION]) and not help_visible(name,['guanjia:configure','guanjia:inventory-cost:read'])
        assert allowed(name,[]) and not cacheable(name,[])
    args=help_arguments(json.dumps({'args':['gjp.order-cost','--input',json.dumps({'order_numbers':[ORDER]})]}))
    assert args[:2]==['gjp','order-cost'] and required_permissions('gjp.order-cost',args)=={PERMISSION}
    file=help_arguments(json.dumps({'args':['gjp','order-cost','--input','{"source":{"path":"/workspace/a.csv"}}']}))
    assert required_permissions('gjp.order-cost',file)=={PERMISSION,'file:read'}
    with pytest.raises(DispatchDenied):help_arguments(json.dumps({'args':['gjp','order-cost','--input','{"sql":"SELECT *"}']}))


@pytest.mark.parametrize('name',['order-cost','order-profit'])
def test_dispatch_uses_live_permission_book_binding_and_hides_sql_from_calculator(source,name):
    service,user=source
    dispatcher=GalaxyDispatcher(service.directory,authorize=lambda _:{'user':user});dispatcher.gjp_cost_provider=service
    ctx=ExecutionContext(user['id'],user['workspace_id'],tuple(user['permissions']),'chat','session')
    body={'order_numbers':[ORDER]} if name=='order-cost' else {'cost_path':'/account-cache/gjp/order-cost/'+uuid.uuid4().hex+'.jsonl','rows':[{'order_number':ORDER,'barcode':'001','quantity':'1','revenue':'1'}]}
    args=help_arguments(json.dumps({'args':['gjp',name,'--input',json.dumps(body)]}))
    async def execute(canonical,principal,**kwargs):
        frame=kwargs['file_context']
        assert frame['cache_identity']=={'user_id':'alice','workspace_id':'w'}
        assert 'fixture-secret' not in json.dumps(canonical)
        if name=='order-profit':
            assert not {'server','user','password'} & frame['categories']['gjp'].keys()
        else:assert frame['categories']['gjp']['password']=='fixture-secret'
        return {'data':{'summary':{'complete':True}}}
    dispatcher._run=AsyncMock(side_effect=execute)
    result=asyncio.run(dispatcher._gjp_order_cost_run(ctx,'gjp.'+name,args))
    assert result['data']['summary']['complete']
    user['permissions'].remove(PERMISSION)
    with pytest.raises(DispatchDenied):asyncio.run(dispatcher._gjp_order_cost_run(ctx,'gjp.'+name,args))


def test_bound_book_change_during_query_is_rejected(source):
    service,user=source
    dispatcher=GalaxyDispatcher(service.directory,authorize=lambda _:{'user':user});dispatcher.gjp_cost_provider=service
    ctx=ExecutionContext(user['id'],user['workspace_id'],tuple(user['permissions']),'chat','session')
    args=help_arguments(json.dumps({'args':['gjp','order-cost','--input',json.dumps({'order_numbers':[ORDER]})]}))
    async def execute(*a,**k):
        with service.guanjia.repo.transaction() as state:state['connections'][owner_key(user)]['database']='other'
        return {'data':{'summary':{'complete':True}}}
    dispatcher._run=AsyncMock(side_effect=execute)
    with pytest.raises(DispatchDenied):asyncio.run(dispatcher._gjp_order_cost_run(ctx,'gjp.order-cost',args))


def test_real_cli_subprocess_accepts_private_stdin_and_safe_cost_receipt(source,tmp_path):
    service,user=source
    executable=tmp_path/'fixture-cli'
    import sys
    executable.write_text('#!'+sys.executable+'\n'+'''import json,sys
frame=json.load(sys.stdin)
assert sys.argv[1:]==['gjp','order-profit','--input-stdin']
assert 'password' not in frame['categories']['gjp']
print(json.dumps({'version':'0.1.0','data':{'summary':{'complete':True},'file':{'sandbox_path':'/account-cache/result.jsonl'}}}))
''')
    executable.chmod(0o700)
    dispatcher=GalaxyDispatcher(service.directory,authorize=lambda _:{'user':user});dispatcher.gjp_cost_provider=service
    dispatcher.executable=executable
    ctx=ExecutionContext(user['id'],user['workspace_id'],tuple(user['permissions']),'chat','session')
    args=['gjp','order-profit','--input',json.dumps({'cost_path':'/account-cache/gjp/order-cost/'+'a'*32+'.jsonl',
        'rows':[{'order_number':ORDER,'barcode':'001','quantity':'1','revenue':'1'}]})]
    result=asyncio.run(dispatcher._gjp_order_cost_run(ctx,'gjp.order-profit',args))
    assert result['data']['summary']['complete']
