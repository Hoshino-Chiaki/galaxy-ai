import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from galaxy_cli.registry import ToolError, load_registry
from galaxy_cli.tools.feishu.meeting_join import normalize,vc_input


@pytest.mark.parametrize('text',[
    '269720860','269 720 860','269-720-860','https://vc.feishu.cn/j/269720860',
    '姜宇邀请你参加会议\n会议号：269 720 860\n会议链接：https://vc.feishu.cn/j/269720860',
    'Meeting ID: 269-720-860',
])
def test_number_link_and_invitation_map_to_the_same_official_operation(text):
    assert vc_input({'meeting':text})=={'action':'+meeting-join','options':{'meeting-number':'269720860'}}


@pytest.mark.parametrize('value',[
    {},{'meeting':'7712650387051908360'}, {'meeting':'２６９７２０８６０'},
    {'meeting':'https://evil.invalid/j/269720860'}, {'meeting':'https://vc.feishu.cn.evil.invalid/j/269720860'},
    {'meeting':'https://vc.feishu.cn@evil.invalid/j/269720860'},
    {'meeting':'https://vc.feishu.cn/j/269720860 会议号：123456789'},
    {'meeting':'https://vc.feishu.cn/j/269720860','access_token':'injected'},
    {'meeting':'@/etc/passwd'},{'meeting':'会议ID：7712650387051908360'},
])
def test_ambiguous_or_untrusted_input_never_selects_a_meeting(value):
    with pytest.raises(ToolError):normalize(value)


def test_registered_tool_calls_fixed_bot_route_without_catalog_or_model(tmp_path):
    binary=tmp_path/'cli';binary.touch()
    context={'categories':{'feishu':{'app_id':'cli_fixture','access_token':'private-fixture',
        'identity':'application','meeting_target':'269720860'}},'workspace_directory':str(tmp_path)}
    def run(args,**kwargs):
        assert args[1:3]==['vc','+meeting-join']
        assert '--meeting-number=269720860' in args
        assert args[args.index('--as')+1]=='bot'
        return SimpleNamespace(returncode=0,stdout=b'{"ok":true,"data":{"meeting":{"id":"7712650387051908360"}}}',stderr=b'')
    with patch('galaxy_cli.feishu_client.read_context',return_value=context),patch('galaxy_cli.feishu_client.BINARY',binary),patch('subprocess.run',side_effect=run) as call:
        tool=load_registry().get('feishu.meeting-join')
        assert tool.category=='feishu'
        assert tool.handler({'meeting':'269 720 860'})['data']['meeting']['id']=='7712650387051908360'
        call.assert_called_once()
