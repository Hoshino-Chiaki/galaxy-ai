import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

from xingxu.auth import AuthFailure
from xingxu.tools import GalaxyDispatcher, help_arguments, required_permissions, help_visible, command_allowed
from xingxu.tool_context import ExecutionContext, DispatchDenied
from xingxu.tool_cache import cacheable


def arguments(body):
    return ['feishu','product-classify','--input',json.dumps(body,ensure_ascii=False)]


def test_catalog_permissions_and_file_read_are_checked_separately():
    direct=help_arguments(json.dumps({'args':arguments({'barcodes':['001']})}))
    source=help_arguments(json.dumps({'args':arguments({'source':{'path':'rows.csv'}})}))
    assert required_permissions('feishu.product-classify',direct)=={'feishu:read'}
    assert required_permissions('feishu.product-classify',source)=={'feishu:read','file:read'}
    assert help_visible('feishu.product-classify',['feishu:read'])
    assert not help_visible('feishu.product-classify',['excel:process'])
    assert not command_allowed('feishu.product-classify',source,['feishu:read'])
    assert not cacheable('feishu.product-classify',direct)
    alias=['feishu.product-classify','--input','{"barcodes":["001"]}']
    assert help_arguments(json.dumps({'args':alias}))==direct


def dispatcher(tmp_path):
    user={'id':'u','workspace_id':'w','username':'alice','permissions':['tools:galaxy_cli','feishu:read','file:read']}
    instance=GalaxyDispatcher(tmp_path,authorize=lambda _:{'user':user})
    creds={'app_id':'fixture','access_token':'fixture-private-token','scopes':'base:record:read','revision':'v1'}
    instance.feishu_provider=SimpleNamespace(credentials=AsyncMock(return_value=creds),unchanged=lambda *_:True)
    instance._run=AsyncMock(return_value={'ok':True,'data':{'complete':True,'all_classified':True}})
    context=ExecutionContext('u','w',tuple(user['permissions']),'chat','session')
    return instance,user,context,creds


def test_uses_only_callers_feishu_credential_and_private_stdin_context(tmp_path):
    d,user,context,creds=dispatcher(tmp_path)
    args=help_arguments(json.dumps({'args':arguments({'source':{'path':'rows.csv'}})}))
    result=asyncio.run(d._feishu_run(context,'feishu.product-classify',args))
    assert result['ok']
    call=d.feishu_provider.credentials.call_args
    assert call.args[0]['id']=='u' and call.kwargs=={'domain':'base','action':'+record-list'}
    frame=d._run.call_args.kwargs['file_context']
    assert frame['categories']['feishu']==creds
    assert frame['cache_identity']=={'user_id':'u','workspace_id':'w'}
    assert 'fixture-private-token' not in json.dumps(args)


def test_no_feishu_auth_or_changed_auth_is_not_ignored(tmp_path):
    d,user,context,_=dispatcher(tmp_path);args=arguments({'barcodes':['001']})
    d.feishu_provider.credentials=AsyncMock(side_effect=AuthFailure('feishu_connection_required','connect',409))
    with pytest.raises(DispatchDenied):asyncio.run(d._feishu_run(context,'feishu.product-classify',args))
    d._run.assert_not_awaited()
    d.feishu_provider.credentials=AsyncMock(return_value={'access_token':'fixture'})
    d.feishu_provider.unchanged=lambda *_:False
    with pytest.raises(DispatchDenied) as error:asyncio.run(d._feishu_run(context,'feishu.product-classify',args))
    assert error.value.code=='connection_changed'


def test_revoked_file_permission_denies_before_fetching_fixed_list(tmp_path):
    d,user,context,_=dispatcher(tmp_path);user['permissions'].remove('file:read')
    with pytest.raises(DispatchDenied):asyncio.run(d._feishu_run(context,'feishu.product-classify',arguments({'source':{'path':'rows.csv'}})))
    d.feishu_provider.credentials.assert_not_awaited();d._run.assert_not_awaited()


def test_dsh_passes_live_sandbox_source_through_existing_account_file_bridge():
    from xingxu.dsh_runtime import DshTurn
    context=ExecutionContext('u','w',('feishu:read','file:read'),'chat','session')
    user={'permissions':['feishu:read','file:read']}
    dispatcher=SimpleNamespace(_check_command=Mock(return_value=user),
        execute=AsyncMock(return_value={'result':{'ok':True,'data':{}}}))
    turn=DshTurn(SimpleNamespace(dispatcher=dispatcher),context,{},run=None,
        progress={},thinking=None,reasoning_effort=None)
    turn.export_excel_source=AsyncMock(return_value='/workspace/dsh-exports/actual.csv')
    body={'args':arguments({'source':{'path':'/workspace/source.csv'}})}
    with patch.object(turn,'principal',return_value=user):asyncio.run(turn.cli(body))
    turn.export_excel_source.assert_awaited_once_with('/workspace/source.csv')
    call=dispatcher.execute.call_args.args[1]
    args=json.loads(call['function']['arguments'])['args']
    assert json.loads(args[3])['source']['path']=='/workspace/dsh-exports/actual.csv'


def test_real_subprocess_receives_business_input_and_tokens_only_in_stdin(tmp_path):
    d,user,context,creds=dispatcher(tmp_path)
    del d._run  # Exercise the real subprocess boundary rather than the stub.
    output=tmp_path/'observed.json';child=tmp_path/'fixture-cli'
    child.write_text('#!/usr/bin/python3\nimport sys,json\nfrom pathlib import Path\n'
        'f=json.load(sys.stdin)\nPath('+repr(str(output))+').write_text(json.dumps({"args":sys.argv[1:],"frame":f}))\n'
        'print(json.dumps({"ok":True,"data":{"complete":True,"summary":{"total":1},"file":{"sandbox_path":"/account-cache/result.jsonl"}}}))\n')
    child.chmod(0o700);d.executable=child
    args=help_arguments(json.dumps({'args':arguments({'barcodes':['001']})}))
    result=asyncio.run(d._feishu_run(context,'feishu.product-classify',args))
    observed=json.loads(output.read_text())
    assert result['data']['complete']
    assert observed['args']==['feishu','product-classify','--input-stdin']
    assert observed['frame']['input']=={'barcodes':['001']}
    assert observed['frame']['categories']['feishu']['access_token']==creds['access_token']
    assert creds['access_token'] not in json.dumps(observed['args'])+json.dumps(result)
