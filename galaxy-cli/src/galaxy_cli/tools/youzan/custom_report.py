"""AI-facing custom-report workflow and its single manual source."""
from ...context import read_context
from ...registry import ToolError
from ...youzan_custom_report.catalog import compact_catalog
from ...youzan_custom_report.client import ReportClient
from ...youzan_custom_report.report import INPUT, OUTPUT, normalize, run

DESCRIPTION = '''有赞自助取数：固定维度/指标目录，实时校验组合与筛选，预览或官方全量导出到本人缓存。
命令：galaxy-cli youzan custom-report --input JSON，无位置子命令，action 写在 JSON 内。
店铺通过 galaxy_cli 顶层 shops 指定，沿用当前员工的有赞会话及 youzan:report:read 权限，不接受密码、Cookie、CSRF、URL 或原生请求体。

严格按以下流程操作：
1. action=catalog：取得固定的77个维度和396个指标的 id/name/group。同一 catalog_version 在当前会话已读过则复用，不反复读整份目录。选项固定，不按名称猜 ID；候选存在不代表该组合或当前店铺支持。
2. action=prepare：必填 start_date/end_date（YYYY-MM-DD，含首尾）、dimension_ids（可为空，不拆分该业务维度）、metric_ids（至少一个）。
   维度决定按什么分行，也会成为输出列；指标决定统计什么值；筛选条件才限定哪些数据。
   有父维度的字段须显式同时选父维度；程序不擅自加维度改变粒度。
   返回 valid、errors、compatible_dimension_ids/compatible_metric_ids、available_filters。output_fields 列出本次选择的业务字段、字段代码和指标格式，完整指标口径见 selected_metrics，另按自然日出数；实际文件表头以下载回执为准。
   available_filters 会随组合变化，不能沿用另一组合的筛选条件。supported=false 只说明平台列出了该字段，当前提交适配尚未核实，禁止执行。
3. 根据用户要求选筛选。当前已核实的可执行筛选为分店店铺ID（dimension_id=426），取 prepare 返回的 values[].value。
   格式为 filters=[{"dimension_id":426,"operator":"EQUAL","values":["实际店铺ID"]}]；同一字段多个值为或。
   filters=[] 明确表示不增加筛选。不能为了通过校验删掉用户要求的分类、店铺等条件，也不能拿其他账号的店铺ID。
4. action=preview：带上同样日期、维度、指标以及 filters，程序自动重新校验当前组合和筛选值，然后执行；不必额外调用 validate。
   action=validate 仅在用户需要单独检查配置时使用，不执行取数。
5. 需要完整数据来分析时用 action=export：同样的日期、维度、指标、filters，再加 request_id（本任务随机生成的32位小写十六进制标识）。
   wait_seconds 可选0—30，默认10。程序重新校验后只提交一次，随机命名报表，自动等待、下载官方原生文件到当前账号缓存。
   同一任务始终沿用同一request_id；提交超时、调用中断或等待未结束时，不更换标识重新export。
6. 未完成时 action=resume，必填 job_id（上次返回值），wait_seconds 可选0—30。无需重新传日期、筛选或平台ID；程序不会重新提交。
   status=submission_unconfirmed 表示提交结果未确认，resume会核对本次随机报表名，不自动重复提交。
7. 下载成功后程序自动删除本任务创建的报表，并回读报表列表确认消失；清理失败时保留已下载文件，用 action=cleanup 加 job_id 重试。
   成功为cleanup=report_deleted、report_definition_retained=false。不再单独删除导出记录，不能删除任意现有报表，不能传平台reportId。

返回与完成条件：所有动作返回 code/data。valid=false、status=invalid_conditions 表示未执行查询，按 errors 修正或说明不支持，不能解释为零数据。
preview 成功仅表示预览：status=previewed、coverage=preview_only、complete=false，rows 最多10行，columns 为平台列定义。
export/resume返回job_id、status、complete、cleanup、selection；导出状态0等待、1执行中、2成功、3失败、4过期，由程序处理，AI无需逐次查平台状态。
complete=true 表示官方文件已完整下载并解析验证，file提供sandbox_path、file_type、format、rows、columns及SHA256；文件仅保存在本人缓存供分析，不自动发布或另行生成Excel。
必须按file.file_type读取文件：csv按file.encoding读取；xlsx以文件句柄交给openpyxl读取。平台可能把XLSX命名为.csv且标成text/csv，程序按内容识别，缓存.bin也不代表未知格式。
大范围导出可能返回ZIP分卷：file_type=zip，file.parts列出每个CSV/XLSX分卷、列名和行数；用ZipFile打开缓存文件句柄，逐一读取全部分卷再汇总，不能只取第一份。程序已校验分卷完整性和列结构一致，不解压到任意路径。
导出提交返回report_id，用于删除报表（id参数）；export_log_id仅用于取得下载地址（reportId参数），二者由程序关联，不能混用。文件下载失败不提前删除报表；文件已下载但cleanup_error存在时，不要重新导出。
当前仅支持抓包已核实的自然日/每日汇总；不支持累计汇总，不能将预览视为完整数据。
访客类指标是在当前时间分组及业务分组内去重，多商品、多天、多门店的UV不可直接相加作为整个集合的去重人数。
如果所需分类筛选在 prepare 结果中消失，明确告知该组合不支持；不得擅自导出订单、按尺码推测年龄或用购买人数替代浏览人数。
业务错误返回 error.code/message；会话失效按连接失败处理，不当作无数据。export会创建远端报表及导出任务，因此限明确单店，Skill只读模式仅能使用catalog/prepare/validate/preview。
示例：{"action":"prepare","start_date":"2026-11-22","end_date":"2026-11-28","dimension_ids":[426,572],"metric_ids":[1439,1442]}。
示例：{"action":"preview","start_date":"2026-11-22","end_date":"2026-11-28","dimension_ids":[426,572],"metric_ids":[1439],"filters":[]}。日期须替换为用户实际范围，相对日期先读 time.now。
'''


def register(registry):
    @registry.tool(name='youzan.custom-report', category='youzan', description=DESCRIPTION,
                   input_schema=INPUT, output_schema=OUTPUT,
                   examples=('galaxy-cli youzan custom-report --input \'{"action":"catalog"}\'',))
    def invoke(arguments):
        args = normalize(arguments)
        if args['action'] == 'catalog':
            return {'code': 0, 'data': compact_catalog()}
        frame = read_context()
        try: credentials = frame['categories']['youzan']
        except (KeyError, TypeError):
            raise ToolError('connection_required', '需当前账号绑定的有赞店铺会话。') from None
        if not isinstance(credentials, dict) or not all(isinstance(credentials.get(k), str) and credentials[k]
                                                       for k in ('sid', 'csrf', 'kdt_id')):
            raise ToolError('connection_required', '当前账号的有赞店铺会话不完整。')
        return run(ReportClient(credentials), args, frame)
