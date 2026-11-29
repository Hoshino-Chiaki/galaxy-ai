# Galaxy CLI 说明书维护

工具说明只有一个源头：`galaxy-cli/src/galaxy_cli/tools/` 下对应工具注册的 `description`、`input_schema`、`output_schema`、`examples`。修改工具时同步修改注册定义，CLI help 和网页自动使用新内容，不另写一份静态参数表。

`galaxy-cli/src/galaxy_cli/manual.py` 统一生成短目录、每工具 Markdown、结构化详情和 llms.txt。`excel/prompt.py` 中的 `EXCEL_MANUAL` 是按需阅读的 Excel 批量处理示例，已不作分类提示词注入。飞书操作目录来自现有 `feishu_capabilities`，具体操作的完整输入结构仍按 `action=help, command=操作名` 读取。

新增或修改工具时，操作说明需明确：

1. 适用的问题、与相邻工具的分工。
2. 必填项、实际默认值、动态选项从哪里取得。
3. 合法输入示例；真实业务 ID/路径只用当前返回值，不复制历史假值。
4. 业务返回字段含义、单位、分页/缓存位置及完整性。
5. 用户要求何时完成、何时停止；哪些结果不能当成功。
6. 参数错误、无权限、会话失效、部分失败及任务续接怎么处理。

说明书内容不是权限。`backend/xingxu/tool_manual.py` 沿用网关权限规则过滤可见工具和飞书子操作；Skill 只读限制由既有执行网关独立校验，不能通过描述、分享文档或查看示例获取权限。

旧分类提示词的默认长文和自动加载已移除。旧设置接口只返回已停用状态，写入返回 410；不读取旧数据库内容。全局身份提示词、个人提示词和 Skills 是独立功能，保持现有行为。

日常查看：

```sh
galaxy-cli help --format json
galaxy-cli help youzan.customer-segment --format text
```

网页接口及前端实现要求见同目录 `前端AI对接-GalaxyCLI说明书.txt`。目录和详情需要当前用户鉴权，不对外公开，也不一次注入所有详情。
