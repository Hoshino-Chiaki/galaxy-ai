# 美团闪购登录：前后端约定

渠道标识 `meituan`，显示名称「美团闪购」。只接入登录，不包含订单功能。后端使用当前 Galaxy 用户的公共浏览器目录、排他锁和 Xvfb 下的有界面 Chromium。

## 接口

均要求 Galaxy Bearer 登录和 `meituan:configure` 权限，返回脱敏设置对象，禁止传入 user_id、profile、脚本路径或浏览器参数。

| 方法 | 路径 | 请求 |
| --- | --- | --- |
| GET | `/api/v1/admin/meituan` | 无 |
| PUT | `/api/v1/admin/meituan` | `{account, login_method?:"password", password?, prepare_login?:true, interactive_verification?:true, accept_terms?:false}` |
| POST | `/api/v1/admin/meituan/refresh` | `{interactive_verification?:true, accept_terms?:false}` |
| POST | `/api/v1/admin/meituan/verification` | `{id,kind:"send"}` 或 `{id,kind:"code",code:"123456"}` |
| POST | `/api/v1/admin/meituan/cancel` | 无 |

密码登录模式下，PUT 省略 password 保留同账号密码；更换账号必须提供密码，空密码不支持。`prepare_login:false` 只保存。PUT 启动任务和 refresh 返回 HTTP 202，verification 返回 202。按用户明确确认，1.0.12 客户端移除协议复选框，连接和刷新请求自动传 `accept_terms:true`，后台在官方页面勾选协议。该字段继续保留用于兼容已有客户端和显式 API 请求。

1.0.13 新增 `login_method:"sms"`：account 必须是大陆 11 位手机号，无需 password。保存后 refresh 沿用该方式；响应包含 login_method，历史配置默认 password。后台选择官方“验证码登录”表单，发送短信前通过 send 步骤确认，只有 `/gw/login/sendSmsCode` 成功后才出现 code 输入；收到人输入的验证码后经官方 `/gw/login/mobile` 登录。发送或提交验证码时遇到官方滑块，沿用原生浏览器处理。验证码只用于当前任务，不持久化。密码方式仍要求非空密码。短信方式不会自动注册账号，也不切换代理或网络出口。

## 设置响应

```json
{
  "configured": true,
  "account": "商家账号",
  "login_method": "password",
  "has_password": true,
  "connected": false,
  "last_login_at": null,
  "session": {"present": false, "expired": false, "updated_at": null, "expires_at": null},
  "job": {"id": "uuid", "status": "running", "code": "verification_pending", "message": "请输入短信验证码。", "started_at": 123, "finished_at": null},
  "verification": {"id": "uuid", "kind": "code", "rejected": false, "expires_at": 456}
}
```

未配置时 configured/has_password/connected 为 false、account 为空，job 为 null。verification 没有待处理步骤时为 null。job.status 为 running/success/failed，code/message 为后端提供的阶段及中文提示。所有时间为 Unix 秒。

短信阶段沿用有赞的面板内 send/code 交互，输入六位数字。发送成功才出现 code；code 被拒绝时发布新的 verification.id 且 rejected=true，清空旧输入。每次提交绑定当前 Galaxy 登录会话，不得共享到其他用户或其他登录会话。过期、取消后旧 id 不可再次提交。任务运行时约 2 秒轮询；空闲时可沿用渠道缓存策略。

美团页面可能在密码登录和短信发送两个阶段分别出现滑块，由后端官方页面流程处理。界面显示 job.message 即可。只有最终商家后台会话确认成功才设置 connected=true；滑块通过、短信发送成功都不算登录完成。刷新失败保留旧凭证，结合 job 显示错误。

## 前端落点（由 agy Neon 实现）

参照 YouzanSettings.tsx 新增 MeituanSettings.tsx；加入 Workspace、workspaceAccess、channelStatus 和 desktop.d.ts 等必要类型；electron/auth.cjs 增加 meituan.settings/save/refresh/verification/cancel 映射。展示账号密码、连接、短信发送/输入、任务进度、取消与会话状态。前端由 agy Neon 实现。

## 后端运行与边界

- `backend/xingxu/meituan/` 负责个人配置、加密存储、任务、权限检查、验证码等待和浏览器适配；`backend/meituan/` 负责官方页面登录。
- 启用 `GALAXY_ACCOUNT_STORAGE=files-v1` 时，会话元数据放在当前用户 `channels/meituan/connection.json`，使用与有赞相同的 `Accounts.browser(user)` 和 `.galaxy-profile.lock`。旧存储模式保留独立的 `meituan-profiles/<connection-id>` 兼容路径。
- 首次切换到原生运行时，会在当前目录中仅重建美团站点状态，并写入 `.meituan-runtime.json` 标记；之后同账号登录复用会话，不重复清理。有赞等其他渠道数据和账号目录不清空。
- Chromium 通过原生系统进程启动，窗口参数 1280×900，后台使用 Xvfb；不使用 Playwright 启动浏览器或覆盖页面视口、语言。原生浏览器就绪后通过仅监听 127.0.0.1 的临时非零 CDP 端口连接 Playwright，继续原来的页面登录和验证流程。端口和启动参数由服务器确定，不接受 API 输入；正常结束及取消时关闭连接和原生浏览器，再释放当前用户公共目录锁。运行依赖 `/usr/bin/node`、系统 Chromium、Xvfb/xauth；Playwright Core 版本沿用 `backend/browser/package.json` 的 1.63.0。
- 旧 MySQL 渠道存储部署先应用 `backend/migrations/016_meituan.sql`，注册存储表和渠道权限。启用个人文件存储的服务器只需执行该文件的 INSERT 权限及锁注册语句，不需要创建渠道 SQL 表，也不需要给运行账号增加 DDL 权限。
- 账号密码、验证码和会话秘密通过私有进程管道传递，密码和导出会话使用现有 Fernet 加密；浏览器目录由现有文件权限保护。前端、普通日志不返回 Cookie、Token 或签名。
- 登录使用官方页面自己的 H5guard/Yoda 上下文；不固定或重放 behavior、mtgsig、request_code，也不把 merchantlogin 和 merchantloginverify 的请求拼接互换。
- 官方协议由客户端随连接和刷新传入已确认标志；代码等待官方安全 SDK 就绪后再提交。滑块通过后继续原页面，由页面自行触发提交；密码登录和短信发送阶段均允许出现新滑块，最多处理三次。短信输入可重试三次，每次等待 180 秒，整体浏览器执行上限 480 秒。
- 最终须同时存在闪购域的非空 `token`、`bsid` Cookie，并由 `/v2/logon/history/self` 返回 HTTP 200、业务 `code=0` 确认已认证会话；不跟随重定向。该接口的 `data.loginStatus` 是设备历史记录字段，2026-12-08 成功登录的真实响应也可为 0，不能要求它等于 1。仅获得 accessToken 不算已连接。旧会话只在确认新会话后替换。GET 设置仅返回缓存，不向平台发起登录或业务请求。
- 2026-12-04 原生启动验证通过后移除临时的 28 秒等待，沿用三倍轨迹和页面自行提交逻辑。原生 CDP 上下文不设置固定 viewport，拖动使用当前页面实际视口计算边界。
- 个人存储迁移包括美团记录；旧模式迁移后首次刷新可能需要重新登录，以在公共浏览器目录中建立美团状态。备份脚本同时持有美团记录锁和公共浏览器锁。

## 验证

后端使用测试账号和注入的登录适配器验证存储隔离、加密、同一任务短信重输、登录会话绑定、取消/超时、权限变化和失败保留旧凭证。Node 测试在本地路由拦截下运行真实有界面 Chromium，覆盖跨域 iframe、一次按下/释放、三倍密度轨迹，以及密码滑块→短信滑块→错误验证码→正确验证码的完整进程通信。测试不向美团发送真实登录或短信请求；真实平台联调仍需另行进行。

```sh
cd backend
python -m pytest tests/test_meituan.py tests/test_meituan_login_adapter.py -q
node --test tests/meituan-flow.test.cjs
node --test tests/meituan-session.test.cjs
GALAXY_BROWSER_TEST=1 xvfb-run -a -s '-screen 0 1280x900x24 -nolisten tcp' node --test tests/meituan-browser.test.cjs tests/meituan-worker.test.cjs
```
