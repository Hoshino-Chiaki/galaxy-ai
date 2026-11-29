"""On-demand Excel manual examples; never injected as a category prompt."""

EXCEL_MANUAL = '''以下为 excel.transform 的文件处理用法，参数结构以本页运行时 Schema 为准。通过 galaxy_cli 调用时，args 中 --input 后紧跟一个完整的 JSON 字符串；通过终端调用时，JSON 必须正确引用（如下例），不要直接拼接未转义的文件名。批量任务采用“文件路径＋处理规则”，不把整张表的行数据写进命令，也不逐行调用工具。源文件保持原样；工具输出是新文件。下面的字段名和路径只是演示，实际必须用本轮真实文件和列名替换。

【实现方式自由选择】
1. 可自由选择 Python、excel.transform、excel.create 或组合处理。允许用 Python 完成整套解析、匹配、筛选、计算、追加、排版和最终导出，包括使用 pandas、openpyxl、xlsxwriter 或共享环境已有的其他库；不强制调用 excel.transform，不必先证明工具存在能力缺口，也无需为选用 Python 询问用户。
2. 按任务选择直接、可靠的实现方案。复杂字符串规则、多部门处理、分类路径、条件标红可放在同一份 Python 脚本完成；简单批量步骤也可直接使用 excel.transform。选定方案后及时运行和核对，不反复讨论实现分工或为凑工具记录拆成多轮转换。工具说明中的示例是可选用法。
3. 文件和中间结果只保存在本人已授权目录。调用现有业务工具取得数据和凭证范围，不能因为使用 Python 而绕过账号、店铺或文件权限。不要把整张表的行数据送入模型上下文。
4. 无论采用哪种方式，都须保留原始业务字段和逐笔明细、核实匹配唯一性、记录原始行数及追加行数，并按任务规则核对数量与金额。重复键不能默认取第一条，匹配不能放大行数；未确认的数据保持空白，不补0、不编造，不自行增加业务规则。金额用十进制计算。
5. 遇到参数、路径、编码、文件格式、表头或工作表错误，根据真实错误和帮助修正后执行。缓存扩展名不代表内容格式，可用程序按真实格式解析；不能随意改后缀冒充受支持格式。
6. 完成后回读实际生成的工作簿，核对工作表、行数、合计、待核对数量及文件路径。如实说明采用的处理方式，不伪造工具调用记录。Python 生成的成果同样通过 file.publish 发布，取得真实附件回执后交付。

一、先确定文件、表头和字段
1. 文件来自上传、业务查询缓存或本轮执行成果。/account-files/... 是本人的长期上传文件；/account-cache/... 是本人查询缓存；/workspace/... 是本轮执行环境的文件；工具实际返回的相对 path 可直接继续使用。不能传服务器绝对路径、URL、其他账号目录或凭证文件。需要对提示词附件操作时，可先在本轮 /workspace 内准备数据文件再调用。
2. 用 excel inspect 看结构，不猜列名、工作表名和表头行。例如：
galaxy-cli excel inspect --input '{"source":{"path":"/account-files/实际上传路径.xlsx"},"preview_rows":3}'
查看返回的 sheets、sheet、columns、rows 和 preview。默认首个工作表、第一行为表头。表头不是第一行时指定 header_row；需要其他工作表时指定 sheet。重复表头会成为“所属门店”“所属门店__2”，无标题列会成为“未命名列N”，按这些真实列名引用，不能把重复列当成同一列。公式按文本处理，不会自动重算；formula_cells>0 时先核实是否应使用实际值。
3. XLSX/XLS/CSV/JSON/JSONL 均可作为来源。CSV 默认 utf-8-sig，乱码时按实际编码选 gb18030。JSON 需定位记录数组，例如 source={"path":"/account-cache/实际文件.json","record_path":"data.items","columns":{"订单号":"order.no","金额":"payment.amount"}}：columns 左边是提取后的列名，右边是每条记录内的键路径，不是整份文件的路径。JSONL 每行一个记录对象。嵌套对象若未提取，会保留为文本。复杂嵌套明细可在本轮工作目录先程序化展开成文件，不能漏掉子行或重复累计整单金额。
4. 条码、订单号、会员号按文本处理，保留前导零。必要时 source.text_columns=["规格编码"]。文本转换不能恢复源文件本已丢失的前导零；不能凭长度补造号码。inspect 的 preview 只是少量样例，preview_truncated=true 表示样例文本被截断，不代表源数据被截断。

二、选择 excel.transform 时的批量处理用法
调用 galaxy-cli excel transform --input JSON。基本结构：
{"sources":{"主表":{"path":"真实主表.xlsx","sheet":"真实工作表"}},"steps":[],"exports":[{"table":"主表","sheet":"最终明细","totals":["成交金额"],"formats":{"成交金额":"currency"}}],"filename":"整理结果.xlsx"}
上例仅演示已有数据原样导出的结构。有匹配、筛选、计算或追加要求时，必须按下文添加真实步骤和所需来源表，并将 exports.table 指向最后的结果别名，不能照抄空 steps。sources 中每个键都是内存表别名，所有步骤都通过别名引用表。每步 into 指定结果别名，可覆盖已有内存别名，源文件不会覆盖。steps 依次执行，exports 只选择最终要交付的表，未导出的中间表不会成为工作表。不需要处理的原字段和明细保持原样，不擅自去重、聚合、补零、改符号或换单位。

三、按目标选择步骤
1. 补充字段用 lookup（精确左匹配）：
{"op":"lookup","table":"主表","from":"匹配表","into":"补充后","left_on":["源订单号"],"right_on":["订单号"],"columns":{"支付方式":"支付方式","会员卡号":"会员号"},"match_column":"订单已匹配"}
left_on/right_on 是等长列名数组，可用多个字段联合匹配。此处 columns 左边是匹配表来源列，右边是主表新增列名。新增列不能覆盖主表已有列；需要替换旧列时，明确保留哪个原字段，再通过 select 选择和改名。空键不互相匹配。summary.details.matched/unmatched 是主表匹配/未匹配行数，不能忽略未匹配行。
默认 multiple=error，匹配表重复键会直接停止，防止一对多匹配放大行数和金额。先检查是否缺少商品明细ID、规格等联合键。仅在业务明确要求保留多个匹配值时，传 multiple="join",separator="、"，把不同值合入同一单元格，仍保持主表行数。例如同人多部门可合在一格；不能默认取第一行，也不能复制成多条计入成本。要按名称/规格确认同条码商品时，应先完成唯一性核实，不靠 join 把多个价格拼成价格。
2. 筛选用 filter：
{"op":"filter","table":"补充后","into":"未匹配","logic":"AND","conditions":[{"column":"订单已匹配","operator":"==","value":false}]}
logic 可 AND/OR；==/!=/>/</>=/<= 为比较；contains/startswith/endswith 为区分大小写的文本匹配；in/not_in 的 value 是数组；is_blank/not_blank 不传 value。数字比较用 JSON 数字，字符串比较不自动去空格或改大小写。筛选只改变目标结果表，原表别名仍可另行导出。
3. 计算用 calculate，一次提交多个计算列，按顺序执行：
{"op":"calculate","table":"补充后","into":"计算后","columns":[{"name":"成本","expression":"p*q","variables":{"p":"库存均价","q":"实际销售数量"},"decimals":2,"status_column":"成本状态"},{"name":"毛利","expression":"a-c","variables":{"a":"成交金额","c":"成本"},"decimals":2,"status_column":"毛利状态"}]}
variables 左边是表达式变量名，右边是本表真实列名。用十进制 + - * /、比较、条件表达式和 abs；默认四舍五入保留2位，可按要求调整 decimals。不能使用任意 Python、文件访问或其他函数。金额单位与数量倍率必须事先核实，工具不会自动换算。
合法0和负数正常计算；null、空白、非数值、除零不会当作0，结果为空，并记录 summary.details 内的原因计数；可选 status_column 把逐行原因保存在结果文件。数量为“-”时要回查实际销售/退货数量后再算，不能用库存数量、整单数量或0代替。缺均价与均价为0是两种情况。库存均价是当前口径时，不能称历史出库成本。
4. 选列或改名用 select：
{"op":"select","table":"计算后","into":"交付","columns":["源订单号","商品名称","成本","毛利"],"rename":{"源订单号":"订单号"}}
columns 顺序就是输出列顺序；未选列会被排除，所以只有用户要求精简时才删列。
5. 追加用 concat：
{"op":"concat","tables":["主表","实际缺失明细"],"into":"完整明细"}
按数组顺序追加，同名列对齐，不同列的空缺保持空白，不自动去重。补入前用真实明细唯一键核实“确实不存在”，不能仅按订单号去重。多个商品或退款可属于同一订单。

四、核对并交付
1. transform 返回 path、filename、size、sheets 和 summary，不返回全部业务明细。按 summary 检查每步 input_rows/output_rows、匹配与异常计数；核对主表行数、追加数量和金额是否按预期变化。exports.totals 指定列的合计结果为十进制字符串，同时返回 numeric、blank、invalid；全空列 sum=null，不能当作0。
2. 部分行成本未知时，只能报告已知成本行的毛利，不能把全表成交金额减部分成本说成总毛利。必要时把待核对行筛选出来继续查询，不能将工具运行成功理解为业务数据全部核对成功。
3. 可用 excel inspect 再检查实际生成文件的行数、表名及少量样例，合计列也可复核。exports.formats 可选 text/number/currency/integer/percent；CSV 数量和金额原为文本时，明确配置对应数值格式，合法数字文本将作为数字写入，异常文本保留原值，不能强行补0。text 强制文本，percent 使用小数（0.25显示25%），currency 只设格式而不换算金额单位。输出 XLSX 有筛选、冻结表头和基础排版，不保留源宏、图表或原格式，字符串不会执行成公式。
4. 需要给用户下载时，再调用 galaxy-cli file publish --input '{"path":"实际生成文件的path"}'，Python 或工具生成的文件均可发布，用实际 file_id 显示附件。不要编造链接、路径或文件ID。最终只交付用户要求的表，聊天报告简短进度、核对结果、待处理项与文件附件。
5. 任一步失败就说明已完成和未完成部分，不把空值猜成数据。可继续修正 Python 脚本或工具参数，不限制实现方式；所有方式均按相同业务规则核对，不把上千行送入模型上下文。'''
