"""Customer criteria preparation, count-only estimates and official bulk exports."""
from jsonschema import Draft202012Validator

from ...contracts.tabular import COLUMNS, ERROR, ROWS, TABLE_FILE
from ...context import read_context
from ...registry import ToolError
from ...youzan_segment.catalog import Catalog
from ...youzan_segment.client import SegmentClient
from ...youzan_segment.conditions import validate
from ...youzan_segment.export_options import normalize_export_options, choose_export_columns
from ...youzan_segment import jobs
from ...youzan_segment.field_guide import EXPORT_FIELD_GUIDE

INPUT = {'type': 'object', 'oneOf': [
    {'properties': {'action': {'const': 'prepare'}}, 'required': ['action'], 'additionalProperties': False},
    {'properties': {'action': {'const': 'validate'}, 'criteria': {'type': 'object'},
                    'export_columns': {'type': 'array', 'uniqueItems': True, 'items': {'type': 'string'}}},
     'required': ['action', 'criteria'], 'additionalProperties': False},
    {'properties': {'action': {'const': 'estimate'}, 'criteria': {'type': 'object'}},
     'required': ['action', 'criteria'], 'additionalProperties': False},
    {'properties': {'action': {'const': 'export'}, 'criteria': {'type': 'object'},
                    'export_columns': {'type': 'array', 'uniqueItems': True, 'items': {'type': 'string'}},
                    'wait_seconds': {'type': 'integer', 'minimum': 0, 'maximum': 20}},
     'required': ['action', 'criteria', 'export_columns'], 'additionalProperties': False},
    {'properties': {'action': {'enum': ['resume', 'cleanup']}, 'job_id': {'type': 'string', 'pattern': '^[0-9a-f]{32}$'},
                    'wait_seconds': {'type': 'integer', 'minimum': 0, 'maximum': 20}},
     'required': ['action', 'job_id'], 'additionalProperties': False},
]}
OUTPUT = {'type': 'object', 'properties': {'code': {'const': 0}, 'data': {'type': 'object', 'properties': {
    'status': {'type': 'string'}, 'valid': {'type': 'boolean'}, 'complete': {'type': 'boolean'},
    'export_fields': {'type': 'object', 'properties': {
        'status': {'type': 'string'}, 'required_codes': COLUMNS, 'categories': {'type': 'array'},
    }},
    'estimated_count': ROWS, 'export_columns': COLUMNS, 'job_id': {'type': 'string'},
    'cleanup': {'type': 'string'}, 'error': ERROR, 'cleanup_error': ERROR,
    'file': {'type': 'object', 'properties': {**TABLE_FILE['properties'], 'csv_files': COLUMNS}},
}}}, 'required': ['code', 'data'], 'additionalProperties': False}
DESCRIPTION = (
    '按条件估算客户人数，或用官方临时分群批量取得客户明细供分析。仅需人数时必须用 estimate，到估算返回即停止，不创建分群、不导出。'
    '年龄+购买时间+商品分类等条件应组合成一个 criteria，一次 estimate，不导出订单和客户再自行求交集。'
    '任一条件未适配时报告准确字段和原因并停止该路径，不自行删条件、改成近似统计或转为全量导出。'
    '命令 galaxy-cli youzan customer-segment --input JSON。店铺通过 galaxy_cli 顶层 shops 指定，输入内不传店铺或凭证。'
    '第一步传 {"action":"prepare"}，程序自动获取全部基础/自定义/营销筛选定义，并请求所有公共动态字典；'
    '无需逐分类、逐组件查询，不向用户展示配置表单。输出 code=0，data.features 为完整筛选定义：'
    'key/name/group/subgroup、fields 的 category/key/component_ref、field_requirements 为必填和互斥组合规则。'
    'component_ref 引用同包 data.components 中的完整子字段定义（title/operators/component_config/input_schema），没有后续详情查询；'
    '拼条件时使用 category/key，不把 component_ref 当成字段 key。'
    '字段静态候选在 options；公共字典在 data.dictionaries，通过 option_source.dictionary_ref 引用，保留完整层级。'
    'option_source.status=ready 表示候选已取得；adapter_required/unavailable 必须按 data.unresolved_fields 如实说明，不能编造 ID。'
    'options_complete 仅表示候选适配完整性，不表示已取得客户。每个字段的 input_schema 是 Galaxy 内部格式，程序负责转换为有赞提交请求。'
    'components 中各定义的 execution_supported 表示字段是否已具备提交转换；validate 的 valid=true 且 execution_supported=true 才能执行整组条件。'
    'feature 级 execution_supported=false 可能只是某个可选字段未适配，不代表整项不能用；只选支持的字段，最终以整组校验/estimate 结果为准。'
    'prepare 同时返回 data.export_fields：从当前店铺读取官方导出字段，包含分类、字段 code/name/required 和 required_codes；'
    '字段数量按实时配置，不写死为69。AI 按分析目标选所需列，不默认全选，不沿用 lastChose；关系人资料可能展开多列。'
    'validate 可额外传 export_columns 为选中的字段 code 数组，输出 export_columns 自动补齐平台必选项；不传时不指定导出列。'
    '第二步只求人数时直接传 {"action":"estimate","criteria":条件树}，内部会校验条件，无需另调 validate；validate 仅用于排查输入。组用 {"op":"and"或"or","conditions":[子条件或嵌套组]}；'
    '单项用 {"feature_key":"筛选key","fields":[{"category":"attribute/measure/time/done_status",'
    '"key":"子字段key","operator":"prepare 返回的运算符key","value":取值}]}。'
    '例如性别男的单项为 {"feature_key":"gender","fields":[{"category":"attribute","key":"gender","operator":"CONTAIN","value":["1"]}]}。'
    '多选使用实际候选值数组，不用显示名称代替 ID；cascader 使用路径数组的数组，单选以 input_schema 为准。'
    '数字比较用数值，RANGE 用两个有序数值；带单位控件使用 {"unit":unitVal,"amount":数值或区间}；'
    '日期用 {"start":"YYYY-MM-DD","end":"YYYY-MM-DD"}，无年份生日用 MM-DD，'
    '允许不限时间的控件可传 {"unlimited":true}；金额使用控件显示单位，不能自行乘 multiplier。'
    '输出 data.valid、input_valid、execution_supported、errors（path/code/message）；valid=true 表示输入及提交转换均通过；失败不得声称筛选成功。'
    '例：年龄条件用 feature_key=babyAgeStage、attribute/diyBabyAgeStage、operator=LESS_THAN_OR_EQUALS、value={"unit":4,"amount":6}；'
    '购买分类条件用 feature_key=boughtCategoryIds，必须在同一项中填 time/time 日期范围、attribute/sales_channel_id 渠道值数组、'
    'attribute/boughtCategoryIds 分类路径数组。两项放在 {"op":"and","conditions":[年龄项,购买分类项]}，分类与渠道 ID 都取本次 prepare。'
    '购买时间必须放在购买分类项内，不能拆成无关联的“某时支付过”和“历史买过分类”，否则会改变业务含义。'
    '实际执行：{"action":"estimate","criteria":条件树} 返回 estimated_count；这是平台估算，不是逐客户验证。'
    '例如浏览某类商品人数，使用 yz_browse_page 的浏览行为和对应分类条件，不用购买人数、鞋服尺码推断或订单导出替代浏览人数。'
    '时间未明确且控件要求时间时先澄清，不自行试7/30/90/365天；估算值小或为0也不是失败，不擅自换分类或用全渠道支付人数证明浏览人数错误。'
    '需要明细时传 {"action":"export","criteria":条件树,"export_columns":[字段code],"wait_seconds":10}；'
    '输入列 code 已在下方明文列出，实际以 prepare 当前店铺 export_fields 为准，自定义字段会因店铺不同而变化。'
    'export 自动估算、保存唯一临时分群、等待计算、创建官方导出、下载 ZIP 内的 CSV、验证完整行数，再删除本次创建的分群。'
    '返回 job_id、status、complete、cleanup；未完成用 {"action":"resume","job_id":"返回的编号","wait_seconds":10} 续办，严禁重复 export。'
    '只有 status=downloaded 且 complete=true 才取得客户明细；data.file.sandbox_path 为本人缓存 ZIP 路径，内含 CSV，不是 XLSX。'
    'data.file.columns 是下载文件实测表头，data.file.rows 是总数据行数，parts 列出各 CSV 分卷的名称和行数，共用同一表头；export_columns 是提交的字段 code。'
    '只作分析时读取缓存，不自动生成 Excel 或发布原始文件；用户明确要下载时再生成并 file.publish。'
    '只清理本工具创建且 ID/名称/店铺核验一致的临时分群；cleanup=deleted 才确认清理完成。'
    '取消或清理遗留任务用 {"action":"cleanup","job_id":"本工具编号"}，不能输入任意现有分群 ID。'
    'export/resume/cleanup 必须单一明确店铺，失败查看 data.error/cleanup_error；人数估算成功不等于导出成功。'
    '提交结果不确定时返回 create_unconfirmed/export_unconfirmed，不自动重试写入；先到有赞核对，不能盲目重复。'
    '客户下载需要短信时，服务端自动调用官方页面发送验证码；仅发送成功才立即弹出通用输入框并等待最多120秒，等待期间不调用其他业务工具、不重复export/resume。'
    '返回received时立即使用challenge_id和submission_id调用interaction.verification-submit，服务端校验并续接原job_id下载及清理；验证码明文不会交给AI。'
    '验证码错误时若返回verification_required，调用interaction.verification在原剩余时间内重填；超时或取消立即停止，不自行重发短信。'
    'verification_client_required表示当前入口不支持验证码弹窗，请转到桌面客户端续接原job_id；verification_send_failed/slider_required/challenge_required表示短信未确认发送，如实报告，不虚构倒计时或已下载。'
    '支持已核实的 select、cascader、number_input、number_input_with_unit、input、noop、公历日期范围/生日月日，以及行为 done_status。'
    '未做过行为用 done_status=undone，不附加只在做过时启用的统计字段。布尔条件支持平台两层分组及同运算符冗余嵌套的等价合并。'
    '农历、不限时间、专用选择器、扩展条件或无法等价合并的过深嵌套未适配时明确报错，'
    '不能删减或猜测条件。金额仍输入显示单位，程序转换倍率一次。'
    '模板 dynamic_config 仅作为声明数据提供，不执行表达式。特殊选择器和扩展条件输入适配未核实时会拒绝校验。'
    + EXPORT_FIELD_GUIDE
)


def normalize(arguments):
    if not isinstance(arguments, dict) or not Draft202012Validator(INPUT).is_valid(arguments):
        raise ToolError('invalid_input', '使用 prepare、validate/estimate(criteria)、export(criteria/export_columns)、resume/cleanup(job_id)；不接受凭证、URL、店铺或任意分群 ID。')
    return dict(arguments)


def run(client, arguments, frame=None):
    args = normalize(arguments)
    if args['action'] in ('resume', 'cleanup'):
        return client.redact(jobs.run(client, args, frame or {}))
    catalog = Catalog(client)
    prepared = catalog.prepare()
    if args['action'] in ('estimate', 'export'):
        checked = validate(catalog, args['criteria'], prepared)
        if not checked['valid']:
            return client.redact({'code': 0, 'data': {**checked, 'status': 'invalid_conditions'}})
        return client.redact(jobs.run(client, args, frame or {}, catalog, checked['criteria']))
    if args['action'] == 'prepare':
        try:
            prepared['export_fields'] = normalize_export_options(client.export_fields())
        except ToolError as error:
            prepared['export_fields'] = {'status': 'unavailable', 'error': {'code': error.code, 'message': error.message}}
        result = prepared
    else:
        result = validate(catalog, args['criteria'], prepared)
        if 'export_columns' in args:
            try:
                options = normalize_export_options(client.export_fields())
                result['export_columns'] = choose_export_columns(options, args['export_columns'])
            except ToolError as error:
                result.update(valid=False, execution_supported=False)
                result.pop('criteria', None)
                result['errors'].append({'path': '$.export_columns', 'code': error.code, 'message': error.message})
    return client.redact({'code': 0, 'data': result})


def register(registry):
    @registry.tool(name='youzan.customer-segment', category='youzan', description=DESCRIPTION,
                   input_schema=INPUT, output_schema=OUTPUT,
                   examples=('galaxy-cli youzan customer-segment --input \'{"action":"prepare"}\'',))
    def invoke(arguments):
        args = normalize(arguments)
        frame = read_context()
        try: credentials = frame['categories']['youzan']
        except (TypeError, KeyError):
            raise ToolError('connection_required', '需当前账号绑定的有赞店铺会话。') from None
        if not isinstance(credentials, dict) or not all(isinstance(credentials.get(k), str) and credentials[k] for k in ('sid', 'csrf', 'kdt_id')):
            raise ToolError('connection_required', '当前账号的有赞店铺会话不完整。')
        return run(SegmentClient(credentials), args, frame)
