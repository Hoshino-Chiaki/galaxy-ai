from ...context import read_context
from ...jushuitan.batch import INPUT,OUTPUT,normalize,collect

DESCRIPTION=(
    '按线上订单号批量拉取聚水潭供应链订单，一次调用自动分批并取完每批全部分页，只读；galaxy-cli jushuitan order-batch --input JSON。'
    '输入 online_order_nos 字符串数组或 list_path，二选一；大批量优先先调用 file.column-list，再将其实际返回 path 直接填到 list_path，'
    '不把几千个订单号拼进模型参数、不自行写循环、不逐个查询。list_path 只接受本人目录内的 JSON 字符串数组。'
    'batch_size 默认5000、范围1—5000，是每批输入订单号数量；page_size 默认50、范围1—50，是上游返回每页记录数，两者不同。'
    '输入自动去两端空格、去空、去重，按原序查询；空列表文件只生成空结果，绝不变成查询全库。'
    '每批开始/结束核对一次总数，分页依靠实际行数与总数，不依赖可能误报的hasNext；重复页、提前空页、总数变化、权限失效或请求失败会停止并标明未完成。'
    '返回本人缓存JSONL的 sandbox_path/path、metadata_path、format、size、input_count、processed_inputs、count、pages、batches、total_batches、complete、success、partial及可能的error。'
    '只在 complete=true且success=true时把本次输入范围称为拉取完成；partial=true须明确说明部分结果，不能当作全量。'
    'JSONL每行kind=page时data为完整上游分页，data.data为订单及商品明细；kind=count/count_after为计数响应。'
    '金额/数量保留原值，输入去重不等于业务明细去重，返回行数可能超过订单号数（如拆单），不可按输入数截断结果。'
    '只用当前员工的渠道登录凭证和订单读取权限，文件只限本人目录；list_path额外要求file:read，不接受他人账号、Cookie、token或自定义网址。'
    '执行中可显示真实批次、页数和累计行数；取消后停止后续请求，已执行的只读请求不重跑，正在等待的网络请求退出后释放会话锁。')


def register(registry):
    @registry.tool(name='jushuitan.order-batch',category='jushuitan',description=DESCRIPTION,input_schema=INPUT,output_schema=OUTPUT)
    def invoke(arguments):return collect(normalize(arguments),read_context())
