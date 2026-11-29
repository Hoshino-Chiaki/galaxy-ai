import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from galaxy_cli.feishu_capabilities import normalize, cli_arguments, describe, all_scopes
from galaxy_cli.feishu_client import invoke
from galaxy_cli.registry import ToolError


def test_join_schema_and_help_do_not_expose_token_identity_or_start():
    body={'action':'+meeting-join','options':{'meeting-number':'225576598'}}
    assert cli_arguments('vc', normalize('vc', body))==['vc','+meeting-join','--meeting-number=225576598']
    assert describe('vc',{'command':'+meeting-join'})['data']['required_identity']=='application'
    assert 'vc:meeting.bot.join:write' not in all_scopes()
    for options in ({'meeting-number':'7712650387051908360'}, {'meeting-number':'１２３４５６７８９'},
                    {'meeting-number':'225576598','as':'bot'}, {'meeting-number':'225576598','action':'start'}):
        with pytest.raises(ToolError):normalize('vc',{'action':'+meeting-join','options':options})


@pytest.mark.parametrize('action,key,target,identity',[
    ('+meeting-join','meeting-number','225576598','application'),
    ('+meeting-leave','meeting-id','7712650387051908360','application'),
    ('+meeting-events','meeting-id','7712650387051908360','application'),
    ('+meeting-events','meeting-id','7712650387051908360','user')])
def test_cli_uses_server_selected_identity_and_keeps_tokens_private(tmp_path,action,key,target,identity):
    binary=tmp_path/'binary';binary.touch()
    credentials={'app_id':'cli_fixture','access_token':'private-fixture','identity':identity,'meeting_target':target}
    def run(args,**kwargs):
        assert args[args.index('--as')+1]==('bot' if identity=='application' else 'user')
        assert 'private-fixture' not in repr(args)+repr(kwargs['env'])
        assert json.loads(kwargs['input'])['identity']==identity
        return SimpleNamespace(returncode=0,stdout=b'{"ok":true,"data":{"events":[]}}',stderr=b'')
    with patch('galaxy_cli.feishu_client.read_context',return_value={'categories':{'feishu':credentials},'workspace_directory':str(tmp_path)}),patch('galaxy_cli.feishu_client.BINARY',binary),patch('subprocess.run',side_effect=run):
        assert invoke('vc',{'action':action,'options':{key:target}})['ok'] is True


def test_cli_refuses_meeting_target_changed_after_gateway_validation(tmp_path):
    with patch('galaxy_cli.feishu_client.read_context',return_value={'categories':{'feishu':{
        'app_id':'cli_fixture','access_token':'private','identity':'application','meeting_target':'7712650387051908360'}}}),patch('subprocess.run') as run:
        with pytest.raises(ToolError):invoke('vc',{'action':'+meeting-leave','options':{'meeting-id':'9999999999999999999'}})
        run.assert_not_called()
