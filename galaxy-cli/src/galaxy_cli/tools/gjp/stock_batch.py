from ...context import read_context
from ...gjp.stock_schema import INPUT
from ...gjp.schemas import OUTPUT

DESCRIPTION=(
 '管家婆数据库批量查门店库存，galaxy-cli gjp stock-batch --input JSON。只读本人绑定账套，不依赖网页Cookie有效；需独立guanjia:inventory:read和服务端机构范围授权。'
 '先action=organizations一次读取本人获准机构树（organization_id/name/parent_id/warehouse_count），不得猜ID；只有明确一个可选范围可直接用，否则沿用用户范围或询问。'
 'action=search传terms关键词数组，空格分隔的词全部匹配商品名称/规格/型号/条码/货号；每词组默认30个候选，limit_per_term最大100。仅提供候选，多个规格、条码重复、券名/礼包不能默认取第一项或自动认定映射。truncated=true须缩小关键词，不能当全量。'
 'action=query必填organization_ids，另传product_ids或barcodes数组（最多5000），或source={path,可选sheet/header_row/encoding}及product_id_column/barcode_column其中一个。支持本人工作区、上传、缓存的表格/JSONL文件。'
 'include_descendants默认true，机构父节点包含下属机构；结果按实际机构逐行返回，不重复计算父子重叠选择。include_zero默认false，只返回非零库存（包括负库存，负库存不是有货）；true返回所选商品与有仓库机构的完整矩阵，缺库存记录数量为null，不冒充0。'
 '一次传全部商品和门店，服务端自动分批SQL聚合GoodsStocks.Qty，已汇总同机构多个仓库，不按商品×门店循环调用、不写ThreadPoolExecutor并发脚本、不重复全表扫描。'
 '返回商品ID/条码/名称/规格/型号/基本单位、机构ID/名称、quantity十进制字符串及availability；这是当前账面基本单位库存，不保证可用库存、未占用量或券可核销资格，不含成本价。'
 'summary.complete仅表示所选条件查完；missing_products（摘要最多20项）、organizations_without_warehouses和搜索截断需分别说明。query缓存record_type=stock为库存行，missing_product为未匹配输入的完整清单。未匹配与缺记录不能叫无货。'
 '完整结果保存本人缓存，返回data.file.sandbox_path及summary和少量preview；AI读取缓存生成答案。新查询为新快照，partial/error文件不能当完整数据。无Excel需求不额外导出。')

def register(registry):
    @registry.tool(name='gjp.stock-batch',category='gjp',description=DESCRIPTION,input_schema=INPUT,output_schema=OUTPUT)
    def invoke(arguments):
        from ...gjp.stock_batch import run
        return run(arguments,read_context())
