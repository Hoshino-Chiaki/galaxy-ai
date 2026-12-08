"""Meituan business contracts; credentials and signing remain server owned."""
import copy
import datetime as dt
from zoneinfo import ZoneInfo
from jsonschema import Draft202012Validator
from .registry import ToolError


def obj(properties, required=()):
    return {'type': 'object', 'properties': properties, 'required': list(required), 'additionalProperties': False}


DATE = {'type': 'string', 'pattern': r'^20[0-9]{2}-[0-9]{2}-[0-9]{2}$'}
VIEW = {'type': 'string', 'enum': ['shangou', 'chain'], 'default': 'shangou'}
PAGE = {'type': 'integer', 'minimum': 1, 'default': 1}
SIZE = {'type': 'integer', 'minimum': 1, 'maximum': 100, 'default': 10}
INDEXES = {'type': 'array', 'minItems': 1, 'maxItems': 150, 'uniqueItems': True, 'items': obj({
    'indexId': {'type': 'integer', 'minimum': 1}, 'indexGroup': {'type': 'integer', 'minimum': 1}}, ['indexId', 'indexGroup'])}
EXPORT = {'type': 'object', 'oneOf': [
    obj({'action': {'const': 'options'}}, ['action']),
    obj({'action': {'const': 'list'}, 'page': PAGE, 'page_size': SIZE}, ['action']),
    obj({'action': {'const': 'create'}, 'begin_date': DATE, 'end_date': DATE, 'select_indexes': INDEXES},
        ['action', 'begin_date', 'end_date']),
    obj({'action': {'const': 'download'}, 'task_key': {'type': 'string', 'minLength': 1, 'maxLength': 512},
         'page': PAGE, 'page_size': SIZE}, ['action', 'task_key'])]}
INPUTS = {
    'today': obj({'view': VIEW, 'include_trend': {'type': 'boolean', 'default': True}, 'compare_date': DATE}),
    'history': obj({'view': VIEW, 'begin_date': DATE, 'end_date': DATE,
                    'page': PAGE, 'page_size': SIZE}, ['begin_date', 'end_date']),
    'trade-export': copy.deepcopy(EXPORT), 'order-export': copy.deepcopy(EXPORT)}
PERMISSIONS = {'meituan.' + name: 'meituan:order:read' if name == 'order-export' else 'meituan:report:read' for name in INPUTS}
COMMON = ('沿用当前用户“我的账号→美团闪购”的已登录会话，不接受账号、Cookie、签名、acctId 或任意接口地址。'
          '数据范围为当前美团账号及官方当前店铺/总部范围；不借用其他员工会话。相对日期先调用 time.now，日期均为北京时间。'
          'view=shangou 为闪购经营口径（默认），view=chain 为总部经营口径，两种金额/指标口径不同，不能混加。'
          '业务 code=100 表示数据处理中，不能当作零订单或查询成功；会话失效请回渠道重新登录。')
EXPORT_HELP = (
    'action=options 读取官方可导出的指标，action=list 分页读取导出任务（page 默认1，page_size 默认10，最多100）。'
    'action=create 必填 begin_date/end_date（YYYY-MM-DD，不能包含今天），可选 select_indexes（options 返回的 indexId/indexGroup 数组），'
    '省略指标表示使用官方当前可选全部指标。返回 submitted=true 只代表已请求生成，不能声称已取得文件。'
    'create 后必须 action=list 找到对应 report_type/日期的真实 task_key，再 action=download，不能凭空拼 key 或 URL。'
    '相同范围的已有任务优先复用，创建结果不确定时先查 list，勿盲目重复创建。'
    'download 只接受本账号 list 返回的 task_key，按需传它所在的 page/page_size；任务未完成时返回 pending=true。'
    'downloaded=true 返回原始报表 file。本人缓存模式下直接读取 file.sandbox_path（/account-cache/...），不要拼接 /workspace。'
    'file 包含 filename、size、file_type 和 metadata_path；CSV/XLS/XLSX 可把 sandbox_path 传给 excel.inspect，再用表格工具或 Python 核对订单号。'
    'ZIP 用 zipfile 读取。只有用户要求附件时才将缓存文件复制到 /workspace 后调用 file.publish。'
    '旧存储模式没有 sandbox_path 时沿用 file.path；远程带签名下载地址不会返回给 AI。'
    '导出文件保留平台原始格式及原始字段，不自行伪造统计值。')
DESCRIPTIONS = {
    'today': '查询美团闪购今日经营数据及小时趋势。' + COMMON +
             'include_trend 默认true；compare_date 为趋势对比日期，默认昨天，不能晚于今天。返回各接口真实业务状态和数据。',
    'history': '查询美团闪购历史经营汇总、趋势、取消订单及店铺排行。' + COMMON +
               'begin_date/end_date 必填，YYYY-MM-DD，起止均包含，结束不晚于昨天；一次最多366天。排行按 page/page_size 分页，不能把第一页当全量。',
    'trade-export': '导出美团闪购交易经营汇总，含收入、订单及取消指标（daySgBusinessAnalysisDetail）。' + COMMON + EXPORT_HELP +
                    '单次最多60天，最早2023-01-01。',
    'order-export': '导出美团闪购订单商品维度明细，含订单编号、下单时间及商品信息（commodityData）。' + COMMON + EXPORT_HELP +
                    '这是经营分析页明细，不等同订单管理页完整订单字段；单次最多183天，最早为昨天往前365天。'}


def normalize(name, body):
    if name not in INPUTS or not isinstance(body, dict) or not Draft202012Validator(INPUTS[name]).is_valid(body):
        raise ToolError('invalid_input', '美团工具参数无效，请先阅读对应工具 help。')
    value = copy.deepcopy(body)
    dates = {}
    for key in ('begin_date', 'end_date', 'compare_date'):
        if key in value:
            try: dates[key] = dt.date.fromisoformat(value[key])
            except ValueError: raise ToolError('invalid_input', '请使用真实的 YYYY-MM-DD 日期。') from None
    today = dt.datetime.now(ZoneInfo('Asia/Shanghai')).date()
    if dates.get('compare_date', today) > today:
        raise ToolError('invalid_input', '对比日期不能晚于今天。')
    if 'begin_date' in dates:
        begin, end = dates['begin_date'], dates['end_date']
        limit = 60 if name == 'trade-export' else 183 if name == 'order-export' else 366
        if begin > end or end >= today or (end - begin).days + 1 > limit:
            raise ToolError('invalid_input', f'起止日期须为历史日期，且单次最多 {limit} 天。')
        if name == 'trade-export' and begin < dt.date(2023, 1, 1) or name == 'order-export' and begin < today - dt.timedelta(days=366):
            raise ToolError('invalid_input', '所选日期早于该报表允许的范围。')
    if 'task_key' in value and any(ord(c) < 32 for c in value['task_key']):
        raise ToolError('invalid_input', '无效的导出任务标识。')
    return value
