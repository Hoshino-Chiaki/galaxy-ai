import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from cryptography.fernet import Fernet
from xingxu.account_storage import Accounts,atomic_json
from xingxu.auth import AuthFailure
from xingxu.guanjia.cost_source import CostSource
from xingxu.guanjia.service import owner_key
from xingxu.store import JsonRepository
from xingxu.tools import GalaxyDispatcher,ExecutionContext,help_visible,command_allowed
from xingxu.skill_policy import allowed

P='guanjia:inventory:read'

@pytest.fixture
def service(tmp_path,monkeypatch):
    monkeypatch.delenv('GALAXY_DATABASE_CONFIG',raising=False)
    cipher=Fernet(Fernet.generate_key());repo=JsonRepository(tmp_path,'guanjia',('connections',))
    u={'id':'alice','username':'alice','workspace_id':'w','role':'employee','permissions':[P,'tools:galaxy_cli','galaxy:help','file:read']}
    with repo.transaction() as state:state['connections'][owner_key(u)]={'database':'book'}
    config={'database':'book','workspace_id':'w','server':'fixture','port':1433,'user':'readonly','password':'never-public'}
    (tmp_path/'gjp-cost-sources.json').write_text(json.dumps({'sources':{json.dumps(['w','book'],separators=(',',':')):cipher.encrypt(json.dumps(config).encode()).decode()}}))
    return CostSource(tmp_path,cipher,SimpleNamespace(repo=repo)),u

def grant(service,user,**extra):
    policy={'user_id':user['id'],'workspace_id':user['workspace_id'],'database':'book','organization_ids':['100'],**extra}
    atomic_json(Accounts(service.directory).path(user,'channels/guanjia')/'database-stock-policy.json',policy)

def test_database_stock_is_separate_from_login_and_cost_permissions(service):
    source,u=service
    args=['gjp','stock-batch','--input','{"action":"organizations"}']
    assert help_visible('gjp.stock-batch',[P]) and command_allowed('gjp.stock-batch',args,[P])
    assert not help_visible('gjp.stock-batch',['guanjia:configure'])
    assert not help_visible('gjp.inventory-cost',[P])
    with pytest.raises(AuthFailure):source.credentials({**u,'permissions':['guanjia:configure']},permission=P)
    with pytest.raises(AuthFailure) as caught:source.credentials(u,permission=P)
    assert caught.value.code=='gjp_stock_scope_required'
    assert allowed('gjp.stock-batch',args)

def test_scope_is_owner_workspace_and_book_bound_and_revision_changes(service):
    source,u=service;grant(source,u)
    first=source.credentials(u,permission=P)
    assert first['stock_scope']==['100']
    grant(source,u,organization_ids=['1001'])
    assert source.credentials(u,permission=P)['source_revision']!=first['source_revision']
    for extra in ({'user_id':'bob'},{'workspace_id':'other'},{'database':'other'},{'organization_ids':[]}):
        grant(source,u,**extra)
        with pytest.raises(AuthFailure):source.credentials(u,permission=P)

def test_dispatcher_never_passes_credentials_in_model_arguments(service):
    source,u=service;grant(source,u)
    dispatcher=GalaxyDispatcher(source.directory,authorize=lambda _:{'user':u});dispatcher.gjp_cost_provider=source
    context=ExecutionContext(u['id'],u['workspace_id'],tuple(u['permissions']),'chat','session')
    async def execute(args,principal,**kwargs):
        assert kwargs['credentials']['stock_scope']==['100']
        assert kwargs['file_context']['cache_identity']['user_id']=='alice'
        assert 'never-public' not in str(args)
        return {'data':{'summary':{'complete':True}}}
    dispatcher._run=AsyncMock(side_effect=execute)
    result=asyncio.run(dispatcher._gjp_order_cost_run(context,'gjp.stock-batch',['gjp','stock-batch','--input','{"action":"organizations"}']))
    assert result['data']['summary']['complete']

def test_file_input_requires_own_file_permission(service):
    _,u=service
    args=['gjp','stock-batch','--input',json.dumps({'action':'query','source':{'path':'/workspace/p.csv'},'product_id_column':'id','organization_ids':['100']})]
    assert not command_allowed('gjp.stock-batch',args,[P])
    assert command_allowed('gjp.stock-batch',args,[P,'file:read'])
