from ...context import read_context
from ...gjp.order_schema import COST_INPUT, OUTPUT

DESCRIPTION = (
    '批量按有赞订单号查询管家婆已过账的实际商品成本，命令 galaxy-cli gjp order-cost --input JSON。'
    '输入order_numbers完整E开头订单号数组（最多5000个），或source={path,可选sheet/header_row/encoding}及order_column（默认源单号）；两者只选一种。'
    '文件支持本人/workspace、/account-files、/account-cache下的XLSX/XLS/CSV/JSON/JSONL，不接受SQL、数据库或凭证。'
    '自动去重并分批查询本人绑定账套的RetailBill/SaleBill及明细；不逐单调用、不依赖网页登录会话、不用当前库存均价。'
    '按单据Address/Summary/Comment及输入单号字段中的完整订单号边界匹配，不会把E123与E1234混为一单。'
    '一单多商品、多张单据全部保留，按订单→单据→商品明细返回；不能取第一件商品代表整单，不能把整单成本回填到每行商品。'
    '仅IfTally=true且Draft=2使用实际CostPrice/CostTotal；草稿、红冲、包含多个不同有赞订单号的合并单据或成本不一致标记待核对，不自动分摊。'
    '商品明细unit_cost为实际成本单价，stock_quantity/stock_cost_total保留管家婆原始出入库符号，sales_quantity/sales_cost为取反后的销售口径；负库存变动通常表示销售，不能因此认定退款。'
    '订单sales_cost_total为匹配单据的销售口径成本合计；有缺失/待核对时为null，confirmed_cost_subtotal仅代表已确认部分。'
    '当前库存为0不影响读取过去已过账的成本；已确认的0成本可以使用，缺失成本不能当0。'
    '输出data.summary、data.file.sandbox_path；完整JSONL每行一个订单，含bills[].lines[]及对应管家婆单号、条码、商品ID、名称、成本和数量。'
    'summary.complete仅表示本次请求全处理；all_matched表示所查引用均可用，仍不能证明有赞全单均已发货/同步。仅匹配部分发货时不能称为整单完整成本。'
    '无记录不代表0成本；保留待核对。查询失败读取data.error，不重复把已完成批次称全量。'
    '财务计算随后调用gjp.order-profit，把本工具file.sandbox_path作为cost_path，程序复用缓存，不需要AI重新查库或逐行计算。'
    '权限guanjia:order-cost:read；文件输入另需file:read。默认仅摘要和本人缓存，不生成Excel。')


def register(registry):
    @registry.tool(name='gjp.order-cost', category='gjp', description=DESCRIPTION,
                   input_schema=COST_INPUT, output_schema=OUTPUT,
                   examples=('galaxy-cli gjp order-cost --input \'{"order_numbers":["E20261129175408045102147"]}\'',
                             'galaxy-cli gjp order-cost --input \'{"source":{"path":"/workspace/激励明细.csv"},"order_column":"源单号"}\''))
    def invoke(arguments):
        from ...gjp.order_cost import run
        return run(arguments, read_context())
