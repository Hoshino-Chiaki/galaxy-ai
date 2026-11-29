from ...context import read_context
from ...file_lists import INPUT, OUTPUT, normalize, extract

DESCRIPTION=(
    '从本人表格指定列生成查询用的 JSON 字符串列表，自动去空、去重，保留首次出现的顺序；galaxy-cli file column-list --input JSON。'
    '必填 source={path}、column=真实列名，source 可选 sheet、header_row（默认1）、encoding、record_path、columns；'
    '支持 XLSX/XLS/CSV/JSON/JSONL，路径支持本人 /account-files/、/account-cache/、/workspace/ 或工作目录相对路径。'
    '先用 excel.inspect 确认列名；列不存在会失败，重复列名按 inspect 返回的 __2 等名称区分，不猜列。'
    '可选 limit 指去空去重后最多选取的数量，省略则取全部，不是每批请求大小；批量查询全部订单时应省略 limit，由聚水潭工具每批5000个自动分批。'
    '空白和纯空格移除，文本两端空格裁掉，区分大小写，文本前导零保留，数字整数不附加 .0；不会恢复 Excel 已丢失的精度或前导零。'
    '目标列公式不执行，会提示提供实际值。输出 path 是本人缓存中的 JSON 数组文件引用，并返回 count（选中数）、total_unique（全部唯一值数）、'
    'rows（原表行数）、blank、duplicates、has_more（limit 是否截断）、format、size、metadata_path。'
    '不把整个列表输出到聊天或模型参数。将实际返回 path 作为 jushuitan.order-batch 的 list_path，一次调用即可批量查询和翻页；不要读取后再拆成50个反复调用。'
    '原表不修改，文件只在当前账号目录中生成，不发布下载附件、不接触其他账号。')


def register(registry):
    @registry.tool(name='file.column-list',category='file',description=DESCRIPTION,input_schema=INPUT,output_schema=OUTPUT)
    def invoke(arguments):return extract(normalize(arguments),read_context())
