from ...context import read_context
from ...gjp.order_schema import PROFIT_INPUT, OUTPUT

DESCRIPTION = (
    '基于已查询的订单成本缓存，按财务明细批量计算成本、毛利及毛利率，命令 galaxy-cli gjp order-profit --input JSON。'
    '先调用gjp.order-cost；本工具不联网、不查询数据库，也不要求重新导出订单。'
    '必填cost_path为订单成本工具返回的file.sandbox_path；缓存必须完整、未过期且属于当前账号、账套和数据源，禁止借用上传者或他人缓存。'
    '再传rows数组或source文件引用二选一。rows每项为{order_number,barcode,quantity,revenue,可选product_name,row_id}；'
    'source={path,可选sheet/header_row/encoding}支持XLSX/XLS/CSV/JSON/JSONL，列映射order_column默认源单号、barcode_column默认规格编码、quantity_column默认实际数量、revenue_column默认成交金额，可选name_column/id_column。'
    '条码按文本，输入金额单位元、数量单位件，须先核实原数据倍率。程序不猜千分位、负号或“-”数量。数量为“-”先按财务流程查清原销售数量并转负数后再传。'
    '每条输入行输出一行，row_index从0开始，保留row_id，不合并、去重或增加财务行。以订单号+条码匹配原销售出库商品；同条码多商品只有商品名精确匹配唯一ID时才采用。'
    '同商品同成本单价可累计原销售数量；不同批次成本单价不同，仅当本行绝对数量覆盖完整原销售商品数量时使用实际成本合计并返回加权单价，部分数量无法分摊则待核对。'
    '退款行以已确认的负数量乘原销售成本单价，不额外反转成交金额；不把出库Qty为负认作退款。'
    '部分同单价明细成本=本行数量×成本单价；完整覆盖原销售商品数量时优先使用已过账CostTotal合计，保留平台逐行舍入。毛利=本行成交金额−成本合计；毛利率=毛利/成交金额。Decimal金额四舍五入两位，单价保留数据库精度，不先截断。'
    '0成交金额时成本、毛利仍算，毛利率null，不除零；gross_margin为比例（0.1=10%），gross_margin_percent为百分数（10.00=10%）。'
    '同订单商品的重复输入累计数量超出对应原销售数量时全部标记待核对，不能重复计算整单成本。'
    '缺成本、未过账、同码多商品/不同批次无法确定、数量无效等成本和毛利留null，不用0或当前均价替代。当前库存为0不阻止使用已过账成本。'
    '输出data.summary、file（JSONL每行一条原财务明细）、orders_file（每行一个订单的本次输入范围汇总），按row_index/row_id回填原表。'
    'complete只代表所有输入行已处理；all_calculated才表示全算。存在待核对时总计totals=null，confirmed_subtotal仅限已确认行，不能冒充总毛利。'
    '订单汇总scope=input_finance_rows，只代表输入明细，不声称整单全部商品；不要把订单汇总重复填入每件商品。'
    '权限guanjia:order-cost:read，读取cost_path及source还需file:read；Skill允许此只读查询结果计算。默认不生成Excel，用户要求交付下载才另外制表发布。')


def register(registry):
    @registry.tool(name='gjp.order-profit', category='gjp', description=DESCRIPTION,
                   input_schema=PROFIT_INPUT, output_schema=OUTPUT,
                   examples=('galaxy-cli gjp order-profit --input \'{"cost_path":"/account-cache/gjp/order-cost/真实ID.jsonl","source":{"path":"/workspace/激励明细.csv"},"order_column":"源单号","quantity_column":"实际数量","name_column":"商品名称"}\'',))
    def invoke(arguments):
        from ...gjp.order_profit import run
        return run(arguments, read_context())
