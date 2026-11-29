# Galaxy AI

当前开发目录：`/home/chiaki/Galaxy`。

本目录于 2026-11-28T13:26:49.093976+08:00 从服务器当前部署代码建立基线。服务端继续运行在 `124.222.51.137:/opt/galaxy-ai`，本次迁移不部署、不启动本地服务。

| 目录 | 内容与来源 |
| --- | --- |
| `backend/` | 服务器当前后端源码、测试和迁移文件 |
| `galaxy-cli/` | 服务器当前 CLI 与工具源码 |
| `desktop-client/` | 当前客户端源码（1.0.5）；源码已同步至服务器备份 |
| `dsh-runtime/` | 服务器实际安装的 DSH 启动代码及依赖声明；含 `bin/galaxy-cli` 脚本 |
| `deploy/`、`designs/` | 服务器现有部署资料和设计文档 |
| `session_research/`、`investigation/` | 服务器现有登录相关源码，未改动逻辑 |
| `scripts/` | 原本地开发辅助脚本，保留供参考；其中旧路径需使用前核对 |

服务器源码逐文件 SHA-256 记录在 `SERVER-SOURCE-SNAPSHOT.json`；迁移来源和归档位置记录在 `MIGRATION.json`。保留原 Git 历史；当前源码包含服务器部署修复及 1.0.5 客户端更新。

原本地项目完整归档至：
`/home/chiaki/有赞调查/archives/source-snapshots/galaxy-ai-local-before-server-baseline-20261128-132649`

归档保留所有旧源码、未部署的会议逐字稿工具、Git 历史、依赖及构建产物。它们没有覆盖新项目的服务器代码。

本目录仅包含源码和依赖声明，不包含服务器账号密码、加密密钥、Cookie、员工聊天、业务缓存、数据库或附件。Python/Node 虚拟环境及已安装二进制也未复制；需要开发测试时按声明重建，不能把这里当成可直接启动的完整生产环境。

## 当前版本与设置

客户端正式版为 **1.0.5**，更新接口为 `/api/v1/updates/latest`。管理员在「AI 设置 → 高级设置」配置单次任务执行分钟数（默认15分钟）及 DSH 存档容量。任务达到执行时间后进入情况汇报；明确工具错误后停止继续尝试，向 chiaki 发送问题反馈须经用户同意。

公共财务 Skill 源码见 `skill-packages/weekly-finance-report/`，部署记录见 `deploy/desktop-release-1.0.5.json`。Skill 的业务附件、账号凭证、聊天、数据库和缓存不随代码提交。
