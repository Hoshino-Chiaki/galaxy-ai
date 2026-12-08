"""Export the native merchant incentive-detail workbook."""
from ...youzan_incentive_export import INCENTIVE_COLUMNS, INPUT, OUTPUT, normalize, run
from ...youzan_catalog import client_context

DESCRIPTION = ('导出有赞激励表／业绩明细表，使用有赞后台原生导出，商品维度 type=2，保留原表字段和文件字节。分类youzan，需youzan:report:read。'
 '命令 galaxy-cli youzan incentive-export create/status/download --input JSON。create 必填start_time/end_time，支持北京时间YYYY-MM-DD、YYYY-MM-DD HH:mm:ss或13位毫秒时间戳；结束日期包含全天。'
 '当前已验证的筛选为时间范围，导出当前目标店铺全部渠道的商品业绩明细，不接受任意过滤JSON。'
 'create提交一次原生任务，默认等待10秒，生成后自动下载；wait_seconds可设0至20秒。未完成时返回export_id和processing，继续用同一export_id，禁止重复create。'
 'status/download必填本工具返回的export_id（32位小写十六进制），可选wait_seconds；status只查进度，download在完成后下载，已缓存的原文件会直接复用。'
 '编号严格绑定当前Galaxy账号、工作区和有赞店铺，不接受平台任务号、凭证或下载URL。外层shops指定授权店铺范围；不同店铺分别产生文件。'
 '只有status=downloaded、complete=true且有sandbox_path时才取得文件；ready仅表示有赞已生成。文件在本人/account-cache内，format=binary，filename是原文件名，file_type指明实际格式。'
 '导出成功直接返回 data.columns（首个非空工作表或 CSV 的实际列）、rows（数据行数）、sheets（各工作表的 name/columns/rows）；ZIP 另有 parts。'
 '真实样表的 30 列为：' + '、'.join(INCENTIVE_COLUMNS) + '。以本次返回实际列为准；如果上游改列或旧缓存返回 schema_error，按文件实际表头核对。'
 '一行是商品业绩明细。用源单号关联有赞订单；规格编码是管家婆查成本时的条码；成交金额(元)是商品成交额，销售业绩(元)是导购业绩。'
 '查历史实际成本时，从业绩表取源单号先批量调用 gjp.order-cost，随后按源单号及规格编码等明细字段用 gjp.order-profit 计算成本和毛利。'
 '补付款方式、订单状态等业绩表未提供的字段时，再取有赞订单表。'
 '按file_type用文件句柄解析；如需给用户下载，复制到/workspace/原文件名再file.publish。缓存默认自写入起保留72小时，由管理员调整。'
 '平台失败或下载失败如实报告；提交结果未确认时先到有赞导出记录核对，不能盲目重试。此工具不生成订单表、不修改商品、不重制Excel。')


def register(registry):
    @registry.tool(name='youzan.incentive-export', category='youzan', description=DESCRIPTION,
                   input_schema=INPUT, output_schema=OUTPUT)
    def invoke(arguments):
        args = normalize(arguments)
        client, context = client_context('incentive-export', args)
        return run(client, args, context)
