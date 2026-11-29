"""Backward-compatible inspection plus a path-only structure preview."""
from ...context import read_context
from ...excel.schema import INSPECT_INPUT as INPUT, INSPECT_OUTPUT as OUTPUT, normalize
from ...table_inspect import inspect as inspect_structure

DESCRIPTION = ('查看Excel/CSV/TSV表结构，基于共享python-calamine解析器和Python标准CSV库，不需要pandas。'
 '命令galaxy-cli excel inspect --input JSON，必填path，直接使用实际取得的/workspace/、/account-cache/、/account-files/、/account-prompts/文件路径；相对路径以/workspace为准。只能读当前账号已授权目录，不接受URL、宿主机路径、身份参数或目录跳转。'
 '按文件内容识别xlsx/xls/xlsb/ods，能处理有赞.xls实际为xlsx以及缓存.bin文件；支持UTF-8/GB18030/UTF-16 CSV/TSV，保留文本前导零。单文件上限32MiB，压缩内容展开上限128MiB。'
 '输出实际格式、文件指纹、工作表目录、有效行列范围、表头候选、列字母、抽样类型、少量样例和合并区域。有效范围不是业务记录数，不自动排除标题、空白或合计。'
 '默认详查前6个工作表，每表抽样前100个有效区域行、前80列和3行数据预览。可传sheet指定实际工作表名；header_row指定Excel中从1开始的表头行，否则仅为自动候选、需AI核对。'
 '可选sample_rows=5至200、preview_rows=0至10、column_offset从0开始、max_columns=1至200；范围不足或输出裁剪会明确标注，不把抽样推断当全表统计。'
 '不计算公式、不执行宏、不修改文件、不上传到外部网站，不自动推断业务口径。CSV公式样文本仅作为字符串。'
 '按统一缓存规则返回本人cache中的解析结果路径，AI用Python读取该JSON后结合用户需求分析；不要把整本表塞进上下文，也不要为查看结构先尝试安装pandas。') + ('保留旧输入source={path,...}及totals的全量检查接口，原JSON/JSONL、列合计等能力不变；仅需要表结构时请优先使用上面的顶层path模式。旧source模式输出rows/sheet/sheets/columns/preview/totals/formula_cells，受原excel:process权限控制。')


def register(registry):
    @registry.tool(name='excel.inspect', category='excel', description=DESCRIPTION, input_schema=INPUT, output_schema=OUTPUT)
    def invoke(arguments):
        arguments = normalize(arguments, 'inspect')
        if 'path' in arguments:return inspect_structure(arguments, read_context())
        from ...excel.engine import inspect_file
        return inspect_file(arguments, read_context())
