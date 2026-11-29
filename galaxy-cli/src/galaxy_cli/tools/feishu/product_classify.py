from ...context import read_context
from ...product_classification import INPUT, OUTPUT, normalize, run

DESCRIPTION = (
    '批量确定商品K/A/B/C，命令 galaxy-cli feishu product-classify --input JSON。'
    '固定来源为已确认的飞书“KAC商品列表”，程序用本人飞书授权完整分页读一次再批量匹配，不逐条查飞书、不使用其他员工的授权或缓存。'
    '凭证由服务器提供，不能在输入中传token、账号、表地址或切换身份。'
    'K和A固定：按有赞规格编码=商品条码精确匹配；名单KPP与K是同类，接口统一返回K，财务模板“分类”列显示KPP；A/B/C原样显示。原表内的C标记不使用，不把C名单当作固定分类。'
    '未命中K/A时程序计算毛利率=(revenue-cost)/revenue，严格低于10%为C，等于或高于10%为B。K/A优先，不被低毛利覆盖。'
    'barcodes和source只传一种。少量传barcodes数组，可用条码字符串，或{barcode,row_id,revenue,cost}明细对象；条码字符串保留前导零。'
    '只有条码可确认K/A；其余商品缺成交金额或成本价时返回待核对，不能只凭条码判B/C。'
    '大量数据直接传source={path}，可选sheet、header_row、encoding、record_path，支持本人/workspace、/account-files、/account-cache下的XLSX/XLS/CSV/JSON/JSONL。'
    'barcode_column默认规格编码，revenue_column默认成交金额，cost_column默认成本价，可选id_column保留原行标识；真实列名先用excel.inspect核对。'
    'revenue为该行成交金额，cost为该行总成本，必须已确认；财务周报传gjp.order-profit的cost_total（实际出库成本），不是unit_cost、库存金额或库存数量。'
    '退款金额和成本保留输入负号，程序不取绝对值、不额外反转金额。均价或成本真实为0可以计算；缺失、“-”、公式或非数字不当作0。'
    '同条码在不同明细可有不同毛利，因此保留全部输入行及顺序，不按条码去重输出、不按商品汇总后再分类。'
    'K/A重复且一致可匹配；同条码同时K和A时待核对。原表A与C重复时按A处理，因为C不参与固定名单。'
    '成交金额0、缺少金额/成本、K/A冲突、空条码等返回classification=null及reason，不猜分类。飞书无权限、分页不完整或名单为空则整次失败，不将未取得名单视为全部未命中。'
    '返回data.summary及data.file.sandbox_path，完整逐行结果在本人缓存JSONL中，使用Python读取后按row_index或row_id回填原表，不用让模型逐行计算。'
    'data.complete表示所有输入行已处理；all_classified=true才表示全部有分类，needs_review不为0须披露。gross_margin是比例，0.1代表10%。'
    '默认只返回摘要和文件引用，不生成或发布Excel；用户要求下载才另行生成。')


def register(registry):
    @registry.tool(name='feishu.product-classify', category='feishu', description=DESCRIPTION,
                   input_schema=INPUT, output_schema=OUTPUT)
    def invoke(arguments):
        return run(normalize(arguments), read_context())
