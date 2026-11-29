import datetime as dt
import re
from jsonschema import Draft202012Validator
from ...registry import ToolError
TEMPLATES=('AI财务订单表1','系统标准模板')
INPUT={'type':'object','properties':{'action':{'enum':['create','resume']},'start_time':{'type':'string'},'end_time':{'type':'string'},'template':{'enum':list(TEMPLATES),'default':TEMPLATES[0]},'job_id':{'type':'string','pattern':'^[a-f0-9]{32}$'}},'additionalProperties':False}
OUTPUT={'type':'object'}
def normalize(value):
 if not isinstance(value,dict) or not Draft202012Validator(INPUT).is_valid(value):raise ToolError('invalid_input','请填写起止时间或已返回的job_id。')
 value=dict(value);value.setdefault('action','create')
 if value['action']=='resume':
  if set(value)!={'action','job_id'}:raise ToolError('invalid_input','续接只接受 action=resume 和 job_id。')
 else:
  if set(value)-{'action','start_time','end_time','template'} or not {'start_time','end_time'}<=set(value):raise ToolError('invalid_input','创建导出需要 start_time 和 end_time，可选 template，不能混入 job_id。')
  value.setdefault('template',TEMPLATES[0])
  try:
   times=[dt.datetime.strptime(value[k],'%Y-%m-%d %H:%M:%S') for k in ('start_time','end_time')]
   if times[0]>times[1]:raise ValueError()
  except ValueError:raise ToolError('invalid_input','时间须为有效的 YYYY-MM-DD HH:mm:ss，开始不得晚于结束。') from None
 return value
DESCRIPTION=('按北京时间下单时间批量取得有赞官方订单CSV，用于整月、全年分段等大量订单及按门店/分类/品牌/渠道的统计分析；youzan order-export --input JSON。查询少量订单的具体信息、补查某笔订单使用 youzan.order-search，不为批量月份分析逐单逐页查询。'
 '创建必填 start_time/end_time（YYYY-MM-DD HH:mm:ss），可选 action=create、template=“AI财务订单表1”或“系统标准模板”；店铺用 galaxy_cli 的 shops 指定明确一家，不支持 all 或多家同时导出。导出范围固定按订单创建时间，不得称为按支付时间或交易成功时间取数；需要其他时间口径时先核实数据覆盖，不能仅换月份分组就宣称完整。'
 '命令没有 create/resume 位置子命令。输入示例（时间替换为本次真实范围）：galaxy-cli youzan order-export --input {"start_time":"2026-01-01 00:00:00","end_time":"2026-01-31 23:59:59","template":"系统标准模板"}；续接同一命令的JSON为{"action":"resume","job_id":"实际返回的job_id"}。'
 'template 省略时保留原来的“AI财务订单表1”，只含订单号、商品名称、订单商品状态、订单状态、付款方式、订单类型6列，适用于已有财务激励流程的订单补充。通用销售分析应显式选择“系统标准模板”，它是官方内置模板，包含订单与商品明细、归属店铺、品牌、一级至四级分类、规格编码、数量、成交金额、退款及导购等字段；实际列以返回的 headers 为准，不创建或修改模板。'
 '服务端从当前店铺模板列表确认模板身份、校验字段定义，按下载文件的实际表头验证关键字段，保留全部列和行。系统标准模板通常原生生成订单表、商品表两个CSV，字段顺序、名称和分表结构以返回为准，不把模板98列当成每个CSV都有98列。程序创建导出、查询进度并下载，模型不用逐页查询订单。数据取得供分析不等于用户要求生成Excel：默认直接分析缓存并在聊天输出，只有用户明确要求Excel时才另行生成。'
 '分类统计先从本次CSV的商品一级至四级分类提取去空去重的实际分类路径，再把用户说的“营养品”等范围映射到明确分类及其子类，不按品牌或商品标题猜分类；仍有歧义时 interaction.ask 确认。该列表仅覆盖本次导出商品，不代表店铺全部商品分类目录。未分类商品可用规格编码作为条码调用有权限的 gjp.inventory-cost 补具体商品分类，不能把管家婆分类当作有赞原分类。商品类型、行业类目、店铺商品分类、商品分组是不同维度，不能混用。'
 '遇短信验证先自动发送短信，发送成功立即弹出客户端输入框并等待，期间不需要模型另发一轮请求。返回 received 含 challenge_id、submission_id、job_id；取消或超时分别返回 cancelled/expired。若渠道返回 verification_required，再调用通用 interaction.verification 等待，不要仅回复让用户发验证码。'
 '收到 submission_id 后调用通用 interaction.verification-submit，服务器验证并继续下载。等待最多120秒，超时/取消应停止。'
 '短信ticket由官方页面SDK本次获取并传递，不是登录token、不用旧ticket或编造值。服务端仅对captchaType=1复用登录编码器，通过页面原生SDK完成滑块验证后继续发送短信；只有短信接口确认成功才进入验证码输入流程。captchaType=3仍返回challenge_required并停止。若返回slider_required或challenge_required（sms_sent=false、needs_processing=true），告知验证待处理、短信未发、原任务已保留；不弹滑块界面，不将其称为账号风控，不重复create或重发，后续只能按真实job_id续接。'
 '已有导出任务只用 action=resume 和真实 job_id 续接，不能更换模板、时间或原店铺，不重复创建。成功返回 status=downloaded、本人缓存 sandbox_path/path、format=csv、rows（商品明细行数，不是去重订单数）、headers、时间范围和模板；完整数据不进入对话。'
 '多文件时 files 列出每份原始CSV的kind=orders/goods/combined、sandbox_path/path、headers、rows和缓存信息；file_count为文件数，order_rows为订单表行数。顶层path指第一份商品表，不代表已经合并全部文件。按商品分类/数量/成交额读goods；需要月份、付款、订单状态等字段时还要读orders，先核对订单号唯一性及匹配覆盖，再按订单号作多对一关联，不能直接多对多拼接。关联冲突保留待核对，不取第一行。原始文件仅缓存，不自动生成多个下载附件。'
 '系统标准模板一单可能多行：订单总金额和订单退款额可能逐商品行重复，订单指标需按订单核实一致性后统计；商品指标用商品数量、商品实际成交金额等商品字段，不把订单总金额逐行累加。不能仅按订单号或订单号+规格编码删除业务明细。金额是否已扣退款先核实，不二次扣减；条码/编码/订单号按文本保留前导零，空值不当0。'
 '此商品维度一单多行，补订单级字段须先核实同单一致性，避免多对多放大；导出时间范围不能覆盖所有跨期退款原单。')
def register(registry):
 @registry.tool(name='youzan.order-export',category='youzan',description=DESCRIPTION,input_schema=INPUT,output_schema=OUTPUT)
 def call(arguments):normalize(arguments);raise ToolError('server_context_required','请通过服务器 galaxy_cli 调用导出。')
