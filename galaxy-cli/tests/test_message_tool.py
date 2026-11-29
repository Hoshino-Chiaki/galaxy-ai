import pytest
from galaxy_cli.registry import ToolError, load_registry
from galaxy_cli.tools.message.send import normalize, DESCRIPTION


def feedback():
    return {'action':'report-missing','request_key':'feedback-1','user_confirmed':True,
        'scenario':'批量查询客户分群','missing_capability':'当前工具尚未支持某项筛选','impact':'无法完成本次统计'}


@pytest.mark.parametrize('value', [False,None,1,'true'])
def test_feedback_requires_explicit_true(value):
    with pytest.raises(ToolError):normalize({**feedback(),'user_confirmed':value})
    body=feedback();body.pop('user_confirmed')
    with pytest.raises(ToolError):normalize(body)


@pytest.mark.parametrize('body', [{},{'action':'send','request_key':'k','content':'hello'},
    {'action':'send','request_key':'k','content':'hello','recipient_account':'alice','recipient_user_id':'not-an-id'},
    {'action':'send','request_key':'k','content':'   ','recipient_account':'alice'},
    {'action':'send','request_key':'k','content':'hello','recipient_account':'alice','sender':'other'},
    {'action':'targets','query':'bad\x00query'},{'action':'targets','page_size':101},
    {'action':'send','request_key':'bad\nkey','content':'hello','recipient_account':'alice'},
    {**feedback(),'recipient_account':'someone-else'},{**feedback(),'scenario':' '},
    {**feedback(),'attempted_tools':['not\na-tool']}])
def test_invalid_or_impersonating_arguments_are_rejected(body):
    with pytest.raises(ToolError):normalize(body)


def test_valid_sends_do_not_need_an_extra_confirmation_flag():
    body={'action':'send','request_key':'message-1','recipient_account':'chiaki','content':'第一行\n第二行'}
    assert normalize(body)==body
    assert normalize({'action':'targets'})=={'action':'targets'}


def test_tool_help_and_shipped_prompt_require_consent_and_real_capability_check():
    tool=load_registry().get('message.send');assert tool.category=='message'
    assert 'message.send' in {t['tool'] for t in load_registry().invoke('help',{'category':'message'})['data']}
    for phrase in ['当前登录账号','message:create','用户明确同意','不代表对方已读','相同key只产生一条私信']:
        assert phrase in DESCRIPTION
    manual=load_registry().invoke('help', {'tool': 'message.send'})['data'][0]['description']
    for phrase in ['用户明确同意','chiaki','参数错误','用户已明确要求反馈时直接执行','取消、超时、默认选项不算同意']:
        assert phrase in manual
