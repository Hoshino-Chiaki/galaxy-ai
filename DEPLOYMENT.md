# Galaxy AI 服务器部署

服务地址：`https://124.222.51.137`，使用 TCP 443。Nginx 将应用请求转给仅监听本机的 `127.0.0.1:18443`；不需要对外开放内部端口。原有 HTTP 站点及其他域名 HTTPS 站点独立保留。

项目目录 `/opt/galaxy-ai`。服务为 `galaxy-ai.service`，以专用系统用户运行并开机启动。配置、账号、会话、聊天记录、AI 加密密钥、有赞加密凭证、附件索引保存在 `backend/private`；生成附件位于 `hosted-files`。不要把 private 内容加入安装包或下载目录。备份时同时保存 private 与 hosted-files。

客户端只包含服务器地址与用于校验 HTTPS 的公开证书，AI Key 和有赞账号密码都从服务器端使用。换电脑安装后使用原 Galaxy AI 账号登录即可；更换服务器地址后需要重新登录。

此 IP 入口使用客户端内置证书校验，未关闭 TLS 验证。证书私钥仅位于服务器 `/etc/nginx/galaxy-ai`；更换证书时应同步更新客户端内置公开证书。

管理命令：`systemctl status galaxy-ai`、`journalctl -u galaxy-ai`。Nginx 配置见本目录模板。

文件下载：`/files/<文件名>`。自动生成文件带 UUID 前缀防止同名覆盖，并校验登录用户、工作区与对话归属；手动放入 hosted-files 的普通文件对已登录用户共享。隐藏文件、符号链接、路径跳转和未完成的附件不会公开。原按文件 ID 的接口继续兼容。

Windows 安装程序由 electron-builder NSIS 生成，可选择安装位置，保留现有用户数据；安装包不包含后端私有配置。安装包可放到服务器 `releases` 目录，通过 `/downloads/<安装包文件名>` 下载。

有赞现有配置、加密密码、SID、CSRF 及业务 token 已迁移，云端报表读取已实测成功。原本研究环境中的自动滑块登录运行时未随服务部署；需要重新登录时，仍须完成有赞的官方验证流程。普通接口和基于当前有效会话的操作不依赖该运行时。
