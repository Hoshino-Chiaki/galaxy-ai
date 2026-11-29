"""Export the native merchant incentive-detail workbook."""
from ...youzan_incentive_export import INPUT, normalize, run
from ...youzan_catalog import client_context

DESCRIPTION = ('导出有赞激励表／业绩明细表，使用有赞后台原生导出，商品维度 type=2，保留原表字段和文件字节。分类youzan，需youzan:report:read。'
 '命令 galaxy-cli youzan incentive-export create/status/download --input JSON。create 必填start_time/end_time，支持北京时间YYYY-MM-DD、YYYY-MM-DD HH:mm:ss或13位毫秒时间戳；结束日期包含全天。'
 '当前已验证的筛选为时间范围，导出当前目标店铺全部渠道的商品业绩明细，不接受任意过滤JSON。'
 'create提交一次原生任务，默认等待10秒，生成后自动下载；wait_seconds可设0至20秒。未完成时返回export_id和processing，继续用同一export_id，禁止重复create。'
 'status/download必填本工具返回的export_id（32位小写十六进制），可选wait_seconds；status只查进度，download在完成后下载，已缓存的原文件会直接复用。'
 '编号严格绑定当前Galaxy账号、工作区和有赞店铺，不接受平台任务号、凭证或下载URL。外层shops指定授权店铺范围；不同店铺分别产生文件。'
 '只有status=downloaded、complete=true且有sandbox_path时才取得文件；ready仅表示有赞已生成。文件在本人/account-cache内，format=binary，filename是原文件名，file_type指明实际格式。'
 'Python按file_type用打开的二进制文件句柄解析；如需给用户下载，复制到/workspace/原文件名再file.publish。任务与文件默认缓存7天。'
 '平台失败或下载失败如实报告；提交结果未确认时先到有赞导出记录核对，不能盲目重试。此工具不生成订单表、不修改商品、不重制Excel。')


def register(registry):
    @registry.tool(name='youzan.incentive-export', category='youzan', description=DESCRIPTION,
                   input_schema=INPUT, output_schema={'type': 'object'})
    def invoke(arguments):
        args = normalize(arguments)
        client, context = client_context('incentive-export', args)
        return run(client, args, context)
