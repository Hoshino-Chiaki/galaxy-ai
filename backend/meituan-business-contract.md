# 美团闪购经营工具

来源：用户提供的 `shangoue.meituan.com3.har`。HAR 和会话值不加入源码。

CLI 版本 1.0.1，工具运行于当前 Galaxy 身份和本人美团已连接会话，不接收账号、Cookie、签名、任意 URL 或 acctId 覆盖。当前美团店铺范围来自本人的官方 Cookie；总部和闪购两种指标口径不混加。

- `meituan.today`：今日概览及小时趋势，可选择闪购或总部口径。
- `meituan.history`：指定历史日期的汇总、趋势、排行，闪购另含取消指标；排行分页。业务 code=100 表示数据处理中，不能记作零数据。
- `meituan.trade-export`：交易经营汇总，官方 reportType=`daySgBusinessAnalysisDetail`。
- `meituan.order-export`：用户确认的订单商品维度明细，官方 reportType=`commodityData`，包含订单编号、下单时间及商品信息，不等同订单管理完整字段。

两种导出均支持 options/list/create/download。指标从官方 indexList 取得；create 仅提交任务，list 确认状态并取得真实 task_key，download 从本人任务列表校验后保存文件。已有匹配日期和指标的任务优先复用。官方签名在当前官方页面中实时生成，不复用 HAR 签名。成功下载后返回当前账号缓存中的原始文件及其 sandbox_path。DSH 可直接读取，用户要求交付时再复制到 /workspace 并调用 file.publish。旧存储模式仍返回本人工作目录文件描述。下载限 HTTPS 官方 s3plus.meituan.net，限制跳转及文件大小，阻止错误 HTML 当作报表。不向 AI 暴露签名下载 URL。

浏览器使用既有原生 Chromium 启动后 CDP 连接方式，沿用与有赞共享的个人浏览器目录及文件锁。新进程必要时恢复本人加密会话的站点 Cookie 和存储，不清除其他渠道。业务操作与登录/配置变更互斥；取消会回收子进程。读取和导出权限分别为 meituan:report:read、meituan:order:read。Skill 只读模式可查询及下载已有任务，禁止新建远程导出任务。

# 内部公告 AI 工具

`message.notice` 使用现有 Galaxy 公告服务和 notice:create 权限。departments/targets 查询真实目标；publish 必填标题、正文、明确 audience 和 request_key。当前身份、公司范围、接收人在职状态和发布权限均由原 SQL 服务重新校验。request_key 派生当前发送者的稳定 request_id，重试不重复发布；标题/正文/范围变更不可复用同一标识。只要求起草不会自动发布，未明确范围须询问。Skill 只读模式不允许发布公告。
