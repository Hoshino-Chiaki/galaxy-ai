import json

import pytest

from xingxu.ai import tool_label


@pytest.mark.parametrize('args,expected',[
    (['excel','transform'], '处理 Excel 表格'),
    (['excel','inspect'], '读取表格结构'),
    (['file','publish'], '生成与发布文件'),
    (['gjp','inventory-cost'], '处理管家婆任务'),
    (['jushuitan','order-search'], '处理聚水潭任务'),
    (['schedule','create'], '处理定时任务'),
    (['erp','department-create'], '处理人员与部门'),
    (['youzan','order-export'], '导出有赞订单'),
    (['youzan','order-search'], '处理有赞任务'),
    (['feishu','vc'], '处理飞书任务'),
    (['help'], '读取工具目录'),
    (['unknown','whatever'], '处理工具请求'),
])
def test_tool_progress_labels_match_the_actual_registered_category(args,expected):
    call={'function':{'name':'galaxy_cli','arguments':json.dumps({'args':args+['--input','{"password":"not-for-display"}']})}}
    assert tool_label(call)==expected


@pytest.mark.parametrize('call',[
    {}, {'function':{'name':'python'}}, {'function':{'name':'galaxy_cli','arguments':'bad-json'}},
    {'function':{'name':'galaxy_cli','arguments':'{"args":null}'}},
])
def test_malformed_or_non_galaxy_tools_do_not_claim_a_channel(call):
    assert tool_label(call)=='处理工具请求'
