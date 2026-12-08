// Credentials and bearer tokens stay in the main process. Renderer gets user metadata only.
const { app, safeStorage, dialog, BrowserWindow } = require('electron')
const https = require('node:https')
const fs = require('node:fs/promises')
const path = require('node:path')
const { readFileSync } = require('node:fs')
const { baseUrl } = require('./backend.json')
const authority = new URL(baseUrl)
const uploads = require('./upload.cjs')
const storageTransfers = require('./storage-transfer.cjs')
const chatJobs = require('./chat-jobs.cjs')
if (authority.protocol !== 'https:') throw new Error('Authentication requires HTTPS')
const certificate = readFileSync(path.join(__dirname, 'certs/server.crt'))
const agent = createAgent()

function createAgent() {
  return new https.Agent({
    ca: certificate,
    keepAlive: true,
    keepAliveMsecs: 1000,
    maxSockets: 8,
    maxFreeSockets: 2,
    timeout: 20000,
  })
}
let token = null
let restored = false
let operations = Promise.resolve()
let responseLimits = { historyResponseBytes: 20 * 1024 * 1024 }
const sessionFile = () => path.join(app.getPath('userData'), 'session.encrypted')

function requestOnce(method, route, body, bearer, timeout = 15000, binary = false, fresh = false) {
  return new Promise((resolve, reject) => {
    const payload = body ? JSON.stringify(body) : null
    const req = https.request(new URL(route, authority), {
      method, agent: fresh ? false : agent, ...(fresh ? { ca: certificate } : {}), headers: { Accept: 'application/json',
        ...(payload ? { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(payload) } : {}),
        ...(bearer ? { Authorization: `Bearer ${bearer}` } : {}),
      },
    }, res => {
      let bytes = 0
      const chunks = []
      const maxBytes = binary ? 20 * 1024 * 1024 : responseLimits.historyResponseBytes
      res.on('data', chunk => {
        bytes += chunk.length
        if (bytes > maxBytes) { res.destroy(); reject(new Error('服务器返回内容过大，请在 AI 设置的高级设置中提高响应上限。')); return }
        chunks.push(chunk)
      })
      res.on('aborted', () => {
        const error = new Error('服务器连接被中断。')
        error.code = 'ECONNRESET'
        reject(error)
      })
      res.on('error', error => reject(error))
      res.on('end', () => {
        if (binary && res.statusCode >= 200 && res.statusCode < 300) {
          if (res.headers['content-type']?.split(';')[0].trim() !== binary) {
            reject(new Error('文件类型异常。')); return
          }
          resolve(Buffer.concat(chunks)); return
        }
        let value
        try { value = JSON.parse(Buffer.concat(chunks).toString('utf8')) }
        catch { const error = new Error('服务器返回格式异常。'); error.status = res.statusCode; reject(error); return }
        if (res.statusCode < 200 || res.statusCode >= 300) {
          const error = new Error(value.error?.message || '登录请求失败。')
          error.status = res.statusCode
          error.code = value.error?.code
          reject(error)
        } else resolve(value)
      })
    })
    if (timeout > 0) req.setTimeout(timeout, () => {
      const error = new Error('服务器连接超时。')
      error.code = 'ETIMEDOUT'
      req.destroy(error)
    })
    req.on('error', error => reject(error))
    if (payload) req.write(payload)
    req.end()
  })
}

function retryableNetwork(error) {
  return ['ECONNRESET', 'EPIPE', 'ETIMEDOUT', 'ESOCKETTIMEDOUT', 'ECONNREFUSED', 'ENETUNREACH', 'EHOSTUNREACH'].includes(error?.code)
    || /服务器连接被中断|服务器连接超时|socket hang up/i.test(error?.message || '')
}

function publicNetworkError(error) {
  if (error?.code === 'ETIMEDOUT' || error?.code === 'ESOCKETTIMEDOUT') return new Error('服务器连接超时，请稍后重试。')
  if (error?.code === 'ECONNRESET' || error?.code === 'EPIPE' || /socket hang up|连接被中断/i.test(error?.message || ''))
    return new Error('服务器连接中断，请稍后重试。')
  if (error?.code === 'ECONNREFUSED' || error?.code === 'ENETUNREACH' || error?.code === 'EHOSTUNREACH')
    return new Error('无法连接服务器，请检查网络。')
  return error
}

async function request(method, route, body, bearer, timeout = 15000, binary = false) {
  try {
    return await requestOnce(method, route, body, bearer, timeout, binary)
  } catch (error) {
    // Only idempotent reads are retried. A failed POST must never be replayed,
    // because it may have created a chat, uploaded a file, or changed data.
    if (method === 'GET' && retryableNetwork(error)) {
      // An isolated retry must not destroy sockets used by chat.send or uploads.
      await new Promise(resolve => setTimeout(resolve, 250))
      try { return await requestOnce(method, route, body, bearer, timeout, binary, true) }
      catch (retryError) { const exposed = publicNetworkError(retryError); exposed.retryable = retryableNetwork(retryError); throw exposed }
    }
    const exposed = publicNetworkError(error); exposed.retryable = retryableNetwork(error); throw exposed
  }
}

async function eraseSession() { await fs.rm(sessionFile(), { force: true }) }
async function encryptionAvailable() {
  const available = await safeStorage.isAsyncEncryptionAvailable()
  return available && (process.platform !== 'linux' || safeStorage.getSelectedStorageBackend() !== 'basic_text')
}
async function saveSession(value) {
  if (!await encryptionAvailable()) throw new Error('系统加密不可用，请取消记住登录后重试。')
  const encrypted = await safeStorage.encryptStringAsync(JSON.stringify({ version: 1, server: baseUrl, token: value }))
  await fs.mkdir(app.getPath('userData'), { recursive: true })
  const temporary = sessionFile() + '.tmp'
  await fs.writeFile(temporary, encrypted, { mode: 0o600 })
  await fs.rename(temporary, sessionFile())
}
async function restoreSession() {
  if (restored) return
  restored = true
  try {
    const encrypted = await fs.readFile(sessionFile())
    if (!await encryptionAvailable()) throw new Error('Encryption unavailable')
    const decrypted = await safeStorage.decryptStringAsync(encrypted)
    const value = JSON.parse(decrypted.result)
    if (value.version !== 1 || value.server !== baseUrl || typeof value.token !== 'string' || value.token.length > 256)
      throw new Error('Invalid session cache')
    token = value.token
    if (decrypted.shouldReEncrypt) await saveSession(token)
  } catch (error) {
    token = null
    if (error.code !== 'ENOENT') await eraseSession()
  }
}
async function current() {
  await restoreSession()
  if (!token) return null
  try { return await request('GET', '/api/v1/auth/me', null, token) }
  catch (error) {
    if (error.status === 401) { token = null; await eraseSession(); return null }
    throw error
  }
}
async function login(value) {
  if (!value || typeof value.username !== 'string' || !value.username.trim() || value.username.length > 160 ||
      typeof value.password !== 'string' || !value.password || value.password.length > 256 || typeof value.remember !== 'boolean')
    throw new Error('请检查账号和密码格式。')
  if (value.remember && !await encryptionAvailable())
    throw new Error('系统加密不可用，请取消记住登录后重试。')
  const result = await request('POST', '/api/v1/auth/login', value)
  try {
    if (value.remember) await saveSession(result.access_token)
    else await eraseSession()
  } catch {
    await request('POST', '/api/v1/auth/logout', null, result.access_token).catch(() => {})
    throw new Error('无法安全保存登录，请稍后重试。')
  }
  token = result.access_token
  restored = true
  return { user: result.user, expires_at: result.expires_at, remember: result.remember }
}
async function logout() {
  if (token) await request('POST', '/api/v1/auth/logout', null, token)
  token = null
  await eraseSession()
  return null
}

// Serialize restore/login/logout, including duplicate React development effects.
function invoke(action, value) {
  const pending = operations.then(async () => {
    try {
      const data = await ({ current, login, logout }[action])(value)
      return { ok: true, data }
    } catch (error) { return { ok: false, message: error.message } }
  })
  operations = pending.catch(() => {})
  return pending
}
const identifier = value => {
  if (typeof value !== 'string' || !/^[0-9a-f-]{36}$/i.test(value)) throw new Error('无效的记录标识。')
  return value
}
const messageKind = value => {
  if (value !== 'notice' && value !== 'private') throw new Error('无效的消息类型。')
  return value
}
const messageBox = value => {
  const box = value == null ? 'inbox' : value
  if (box !== 'inbox' && box !== 'sent') throw new Error('无效的列表类型。')
  return box
}
const positiveInt = (value, fallback, max, label) => {
  const num = value == null ? fallback : Number(value)
  if (!Number.isInteger(num) || num < 1 || num > max) throw new Error(`无效的${label}。`)
  return num
}
const uniqueIdentifiers = (values, label) => {
  if (!Array.isArray(values) || values.length === 0 || values.length > 500) throw new Error(`${label}数量需在 1 到 500 之间。`)
  const normalized = values.map(identifier)
  if (new Set(normalized).size !== normalized.length) throw new Error(`${label}不能重复。`)
  return normalized
}
const skillUploadScope = value => {
  const scope = value == null ? 'personal' : value
  if (scope !== 'personal' && scope !== 'shared') throw new Error('技能范围只能选择个人或公共。')
  return scope
}
const skillListScope = value => {
  if (value == null) return null
  if (value !== 'all' && value !== 'personal' && value !== 'shared') throw new Error('无效的技能列表范围。')
  return value
}
const cliToolName = value => {
  if (typeof value !== 'string' || !/^[a-z][a-z0-9._-]{0,95}$/.test(value) || value.includes('..') || value.endsWith('.')) {
    throw new Error('无效的工具名称。')
  }
  return value
}
const publishedScope = value => {
  const scope = value == null ? 'personal' : value
  if (scope !== 'personal' && scope !== 'shared') throw new Error('无效的托管文件范围。')
  return scope
}
const publishedName = value => {
  if (
    typeof value !== 'string'
    || !value
    || value.length > 512
    || value.includes('/')
    || value.includes('\\')
    || value === '.'
    || value === '..'
    || /[\x00-\x1f\x7f]/.test(value)
  ) {
    throw new Error('无效的托管文件名称。')
  }
  return value
}
const storageSavePayload = value => {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('无效的文件存储配置。')
  const payload = {}
  if (value.quota_mb !== undefined) payload.quota_mb = positiveInt(value.quota_mb, 0, 2147483647, '每人总容量')
  if (value.cache_retention_days !== undefined) payload.cache_retention_days = positiveInt(value.cache_retention_days, 0, 2147483647, '缓存文件保留天数')
  if (value.published_retention_days !== undefined) payload.published_retention_days = positiveInt(value.published_retention_days, 0, 2147483647, '托管文件保留天数')
  if (Object.keys(payload).length === 0) throw new Error('请至少提供一项存储配置。')
  return payload
}
const meituanSavePayload = value => {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('无效的美团闪购配置。')
  let loginMethod = 'password'
  const payload = {}
  if (value.login_method !== undefined) {
    if (value.login_method !== 'password' && value.login_method !== 'sms') {
      throw new Error('无效的美团闪购登录方式。')
    }
    loginMethod = value.login_method
    payload.login_method = loginMethod
  }
  if (typeof value.account !== 'string' || !value.account.trim() || value.account.length > 160) {
    throw new Error(loginMethod === 'sms' ? '请输入 11 位大陆手机号。' : '请输入有效的美团闪购账号。')
  }
  const account = value.account.trim()
  if (loginMethod === 'sms' && !/^1[0-9]{10}$/.test(account)) {
    throw new Error('短信验证码登录请输入 11 位大陆手机号。')
  }
  payload.account = account
  if (loginMethod === 'password' && value.password !== undefined) {
    if (typeof value.password !== 'string' || !value.password || value.password.length > 256) {
      throw new Error('请输入有效的美团闪购登录密码（不支持空密码）。')
    }
    payload.password = value.password
  }
  if (value.prepare_login !== undefined) {
    if (typeof value.prepare_login !== 'boolean') throw new Error('无效的登录准备参数。')
    payload.prepare_login = value.prepare_login
  }
  if (value.interactive_verification !== undefined) {
    if (typeof value.interactive_verification !== 'boolean') throw new Error('无效的交互验证参数。')
    payload.interactive_verification = value.interactive_verification
  }
  if (value.accept_terms !== undefined) {
    if (typeof value.accept_terms !== 'boolean') throw new Error('无效的协议确认参数。')
    payload.accept_terms = value.accept_terms
  }
  return payload
}
const meituanRefreshPayload = value => {
  if (value == null) return {}
  if (typeof value !== 'object' || Array.isArray(value)) throw new Error('无效的美团闪购刷新参数。')
  const payload = {}
  if (value.interactive_verification !== undefined) {
    if (typeof value.interactive_verification !== 'boolean') throw new Error('无效的交互验证参数。')
    payload.interactive_verification = value.interactive_verification
  }
  if (value.accept_terms !== undefined) {
    if (typeof value.accept_terms !== 'boolean') throw new Error('无效的协议确认参数。')
    payload.accept_terms = value.accept_terms
  }
  return payload
}
const meituanVerificationPayload = value => {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('无效的验证参数。')
  if (typeof value.id !== 'string' || !/^[A-Za-z0-9_-]{1,128}$/.test(value.id)) {
    throw new Error('无效的验证标识。')
  }
  if (value.kind === 'send') {
    return { id: value.id, kind: 'send' }
  }
  if (value.kind === 'code') {
    if (typeof value.code !== 'string' || !/^[0-9]{6}$/.test(value.code)) {
      throw new Error('请输入 6 位数字短信验证码。')
    }
    return { id: value.id, kind: 'code', code: value.code }
  }
  throw new Error('无效的验证类型。')
}
const collaborationPath = '/api/v1/collaboration/conversations'
const collaborationRoom = id => collaborationPath + '/' + identifier(id)
const collaborationMessage = value => collaborationRoom(value.id) + '/messages/' + identifier(value.messageId)
const collaborationTask = (id, taskId) => collaborationRoom(id) + '/tasks/' + identifier(taskId)
function collaborationQuery(value) {
  const params = new URLSearchParams()
  for (const key of ['q', 'offset', 'state', 'before', 'after', 'category']) {
    if (value?.[key] != null) params.set(key, String(value[key]))
  }
  return '?' + params.toString()
}

const routes = {
  'usage.mine': () => ['GET', '/api/v1/usage/me'],
  'usage.report': value => ['GET', '/api/v1/usage?' + new URLSearchParams({ start:value.start, end:value.end, ...(value.entry_point ? {entry_point:value.entry_point} : {}) })],
  'clawbot.settings': () => ['GET', '/api/v1/clawbot'],
  'clawbot.connect': () => ['POST', '/api/v1/clawbot/connect'],
  'clawbot.poll': value => ['POST', '/api/v1/clawbot/poll', { id: identifier(value.id), ...(value.verify_code ? {verify_code:value.verify_code} : {}) }],
  'clawbot.disconnect': () => ['DELETE', '/api/v1/clawbot'],
  'schedule.list': () => ['GET', '/api/v1/schedule'],
  'schedule.delete': value => ['DELETE', '/api/v1/schedule/' + identifier(value.id) + '?revision=' + identifier(value.revision)],
  'guanjia.settings': () => ['GET', '/api/v1/guanjia'],
  'jushuitan.settings': () => ['GET', '/api/v1/jushuitan'],
  'jushuitan.login': value => ['POST', '/api/v1/jushuitan/login', value],
  'jushuitan.captcha': value => ['POST', '/api/v1/jushuitan/captcha', value],
  'guanjia.databases': () => ['GET', '/api/v1/guanjia/databases'],
  'guanjia.login': value => ['POST', '/api/v1/guanjia/login', value],
  'profile.get': () => ['GET', '/api/v1/me/profile'],
  'profile.save': value => ['PUT', '/api/v1/me/profile', value],
  'profile.password': value => ['PUT', '/api/v1/me/password', value],
  'erp.deleteDepartment': value => ['DELETE', '/api/v1/erp/departments/' + identifier(value.id)],
  'erp.departments': () => ['GET', '/api/v1/erp/departments'],
  'permissions.get': value => ['GET', `/api/v1/permissions/${value.kind === 'department' ? 'department' : 'user'}/${identifier(value.id)}`],
  'permissions.save': value => ['PUT', `/api/v1/permissions/${value.kind === 'department' ? 'department' : 'user'}/${identifier(value.id)}`, { revision: value.revision, effects: value.effects, ...(typeof value.management === 'boolean' ? { management: value.management } : {}) }],
  'erp.saveDepartment': value => value.id ? ['PUT', '/api/v1/erp/departments/' + identifier(value.id), {name:value.name}] : ['POST', '/api/v1/erp/departments', {name:value.name}],
  'erp.employees': value => ['GET', '/api/v1/erp/employees?' + new URLSearchParams({ q: value?.q || '', page: String(value?.page || 1), ...(value?.status ? {status:value.status} : {}), ...(typeof value?.department === 'string' ? {department:value.department} : {}) })],
  'erp.saveEmployee': value => value.id ? ['PUT', '/api/v1/erp/employees/' + identifier(value.id), value.employee] : ['POST', '/api/v1/erp/employees', value.employee],
  'feishu.bot': () => ['GET', '/api/v1/feishu/bot'],
  'feishu.settings': () => ['GET', '/api/v1/feishu'],
  'feishu.saveApp': value => ['PUT', '/api/v1/feishu/app', value],
  'feishu.authorize': value => ['POST', '/api/v1/feishu/authorize', value || {}],
  'feishu.poll': value => ['POST', '/api/v1/feishu/poll', { id: identifier(value.id) }],
  'feishu.disconnect': () => ['DELETE', '/api/v1/feishu'],
  'youzan.settings': () => ['GET', '/api/v1/admin/youzan'],
  'youzan.shops': () => ['GET', '/api/v1/admin/youzan/shops'],
  'youzan.selectShop': value => ['PUT', '/api/v1/admin/youzan/shop', { kdt_id: value.kdt_id }],
  'youzan.save': value => ['PUT', '/api/v1/admin/youzan', value],
  'youzan.refresh': value => ['POST', '/api/v1/admin/youzan/refresh', { kind: value.kind }],
  'youzan.verification': value => ['POST', '/api/v1/admin/youzan/verification', value],
  'youzan.cancel': () => ['POST', '/api/v1/admin/youzan/cancel'],
  'youzan.renewal': value => ['PUT', '/api/v1/admin/youzan/renewal', value],
  'meituan.settings': () => ['GET', '/api/v1/admin/meituan'],
  'meituan.save': value => ['PUT', '/api/v1/admin/meituan', meituanSavePayload(value)],
  'meituan.refresh': value => ['POST', '/api/v1/admin/meituan/refresh', meituanRefreshPayload(value)],
  'meituan.verification': value => ['POST', '/api/v1/admin/meituan/verification', meituanVerificationPayload(value)],
  'meituan.cancel': () => ['POST', '/api/v1/admin/meituan/cancel'],
  'admin.settings': () => ['GET', '/api/v1/admin/ai'],
  'admin.tools': () => ['GET', '/api/v1/admin/ai/tools'],
  'cliManual.catalog': () => ['GET', '/api/v1/galaxy-cli/manual'],
  'cliManual.detail': value => ['GET', '/api/v1/galaxy-cli/manual/' + cliToolName(value?.tool)],
  'admin.addProvider': value => ['POST', '/api/v1/admin/ai/providers', value],
  'admin.updateProvider': value => ['PUT', `/api/v1/admin/ai/providers/${identifier(value.id)}`, value.provider],
  'admin.deleteProvider': value => ['DELETE', `/api/v1/admin/ai/providers/${identifier(value.id)}`],
  'admin.providerBalance': value => ['GET', `/api/v1/admin/ai/providers/${identifier(value.id)}/balance`],
  'admin.testProvider': value => ['POST', `/api/v1/admin/ai/providers/${identifier(value.id)}/test`],
  'admin.defaultProvider': value => ['PUT', '/api/v1/admin/ai/default', { provider_id: identifier(value.id) }],
  'admin.prompt': value => ['PUT', '/api/v1/admin/ai/prompt', { prompt: value.prompt }],
  'admin.advanced': value => ['PUT', '/api/v1/admin/ai/advanced', value],
  'chat.status': () => ['GET', '/api/v1/ai/status'],
  'chat.list': () => ['GET', '/api/v1/chat/conversations'],
  'chat.get': value => ['GET', `/api/v1/chat/conversations/${identifier(value.id)}`],
  'chat.delete': value => ['DELETE', `/api/v1/chat/conversations/${identifier(value.id)}`],
  'chat.send': value => ['POST', '/api/v1/chat/send', value],
  'chat.answer': value => ['POST', '/api/v1/chat/answer', value],
  'chat.verification': value => ['POST', '/api/v1/chat/verification', value],
  'chat.cancel': value => ['POST', '/api/v1/chat/cancel', value],
  'chat.progress': value => ['GET', `/api/v1/chat/runs/${identifier(value.request_id)}`],
  'chat.jobs': () => ['GET', '/api/v1/chat/jobs'],
  'chat.ack': value => ['POST', `/api/v1/chat/jobs/${identifier(value.request_id)}/ack`, {}],
  'chat.resume': value => ['GET', `/api/v1/chat/runs/${identifier(value.request_id)}`],
  'executions.list': value => {
    const limit = value?.limit == null ? 10 : Number(value.limit)
    if (!Number.isInteger(limit) || limit < 1 || limit > 100) throw new Error('无效的条数限制。')
    return ['GET', '/api/v1/chat/executions?' + new URLSearchParams({ limit: String(limit) })]
  },
  'executions.detail': value => {
    const offset = value?.offset == null ? 0 : Number(value.offset)
    const limit = value?.limit == null ? 100 : Number(value.limit)
    if (!Number.isInteger(offset) || offset < 0) throw new Error('无效的分页偏移。')
    if (!Number.isInteger(limit) || limit < 1 || limit > 500) throw new Error('无效的条数限制。')
    return ['GET', `/api/v1/chat/executions/${identifier(value?.request_id)}?` + new URLSearchParams({ offset: String(offset), limit: String(limit) })]
  },
  'executions.events': value => {
    const after = value?.after == null ? 0 : Number(value.after)
    const limit = value?.limit == null ? 100 : Number(value.limit)
    if (!Number.isInteger(after) || after < 0) throw new Error('无效的事件序号。')
    if (!Number.isInteger(limit) || limit < 1 || limit > 500) throw new Error('无效的条数限制。')
    return ['GET', `/api/v1/chat/executions/${identifier(value?.request_id)}/events?` + new URLSearchParams({ after: String(after), limit: String(limit) })]
  },
  'collaboration.inbox': value => ['GET', collaborationPath + collaborationQuery(value)],
  'collaboration.unread': () => ['GET', collaborationPath + '/unread'],
  'collaboration.people': value => ['GET', collaborationPath + '/people' + collaborationQuery(value)],
  'collaboration.progress': value => ['GET', collaborationPath + '/progress/' + identifier(value.person) + collaborationQuery(value)],
  'collaboration.detail': value => ['GET', collaborationRoom(value.id) + collaborationQuery(value)],
  'collaboration.read': value => ['PUT', collaborationRoom(value.id) + '/read', { sequence_no: value.sequence_no }],
  'collaboration.post': value => ['POST', collaborationRoom(value.id) + '/messages', { id: identifier(value.messageId), content: value.content, mention_mode: value.mention_mode }],
  'collaboration.reply': value => ['POST', collaborationMessage(value) + '/reply'],
  'collaboration.confirmSummary': value => ['POST', collaborationMessage(value) + '/confirm-summary', { dates: value.dates }],
  'collaboration.confirmProgress': value => ['POST', collaborationMessage(value) + '/confirm-progress'],
  'collaboration.updateProgress': ({ id, taskId, ...body }) => ['PUT', collaborationTask(id, taskId) + '/progress', body],
  'collaboration.updatePriority': ({ id, taskId, ...body }) => ['PUT', collaborationTask(id, taskId) + '/priority', body],
  'collaboration.editTask': ({ id, taskId, ...body }) => ['PATCH', collaborationTask(id, taskId), body],
  'messages.summary': () => ['GET', '/api/v1/messages/summary'],
  'messages.departments': () => ['GET', '/api/v1/messages/departments'],
  'messages.targets': value => {
    const kind = messageKind(value?.kind)
    const page = positiveInt(value?.page, 1, 100000, '页码')
    const pageSize = positiveInt(value?.page_size, 50, 100, '每页条数')
    const params = new URLSearchParams({ kind, page: String(page), page_size: String(pageSize) })
    if (typeof value?.q === 'string' && value.q.trim()) params.set('q', value.q.trim().slice(0, 160))
    if (value?.department_id) params.set('department_id', identifier(value.department_id))
    return ['GET', '/api/v1/messages/targets?' + params]
  },
  'messages.list': value => {
    const kind = messageKind(value?.kind)
    const box = messageBox(value?.box)
    const unread = value?.unread === true
    const page = positiveInt(value?.page, 1, 100000, '页码')
    const pageSize = positiveInt(value?.page_size, 30, 100, '每页条数')
    const params = new URLSearchParams({ box, unread: unread ? 'true' : 'false', page: String(page), page_size: String(pageSize) })
    return ['GET', `/api/v1/messages/${kind}?` + params]
  },
  'messages.detail': value => ['GET', `/api/v1/messages/${messageKind(value?.kind)}/${identifier(value?.id)}`],
  'messages.read': value => {
    const kind = messageKind(value?.kind)
    const revision = positiveInt(value?.revision, 0, 2147483647, '版本号')
    return ['POST', `/api/v1/messages/${kind}/${identifier(value?.id)}/read`, { revision }]
  },
  'messages.createNotice': value => {
    const request_id = identifier(value?.request_id)
    if (typeof value?.title !== 'string' || typeof value?.content !== 'string') throw new Error('请填写公告标题和正文。')
    const mode = value?.audience?.mode
    let audience
    if (mode === 'all') {
      audience = { mode: 'all' }
    } else if (mode === 'departments') {
      audience = { mode: 'departments', department_ids: uniqueIdentifiers(value.audience.department_ids, '接收部门') }
    } else if (mode === 'users') {
      audience = { mode: 'users', user_ids: uniqueIdentifiers(value.audience.user_ids, '接收人员') }
    } else {
      throw new Error('请选择有效的接收范围。')
    }
    return ['POST', '/api/v1/messages/notice', { request_id, title: value.title, content: value.content, audience }]
  },
  'messages.createPrivate': value => {
    const request_id = identifier(value?.request_id)
    const recipient_user_id = identifier(value?.recipient_user_id)
    if (typeof value?.content !== 'string') throw new Error('请填写私信内容。')
    return ['POST', '/api/v1/messages/private', { request_id, recipient_user_id, content: value.content }]
  },
  'messages.updateNotice': value => {
    const id = identifier(value?.id)
    const revision = positiveInt(value?.revision, 0, 2147483647, '版本号')
    if (typeof value?.title !== 'string' || typeof value?.content !== 'string') throw new Error('请填写公告标题和正文。')
    return ['PUT', `/api/v1/messages/notice/${id}`, { revision, title: value.title, content: value.content }]
  },
  'messages.deleteNotice': value => {
    const id = identifier(value?.id)
    const revision = positiveInt(value?.revision, 0, 2147483647, '版本号')
    return ['DELETE', `/api/v1/messages/notice/${id}?revision=${revision}`]
  },
  'upload.status': value => ['GET', `/api/v1/uploads/${identifier(value.id)}`],
  'storage.list': () => ['GET', '/api/v1/storage'],
  'prompt.get': () => ['GET', '/api/v1/personal-prompt'],
  'prompt.save': value => ['PUT', '/api/v1/personal-prompt', { prompt: value.prompt }],
  'prompt.delete': value => ['DELETE', `/api/v1/personal-prompt/files/${identifier(value.id)}`],
  'skills.list': value => {
    const scope = skillListScope(value?.scope)
    return ['GET', scope ? '/api/v1/skills?' + new URLSearchParams({ scope }) : '/api/v1/skills']
  },
  'skills.detail': value => ['GET', `/api/v1/skills/${identifier(value?.id)}`],
  'skills.toggle': value => {
    if (typeof value?.enabled !== 'boolean') throw new Error('无效的技能状态。')
    return ['PATCH', `/api/v1/skills/${identifier(value?.id)}`, { enabled: value.enabled }]
  },
  'skills.delete': value => ['DELETE', `/api/v1/skills/${identifier(value?.id)}`],
  'storage.published': () => ['GET', '/api/v1/storage/published'],
  'storage.publishedDelete': value => ['DELETE', `/api/v1/storage/published/${publishedScope(value?.scope)}/${encodeURIComponent(publishedName(value?.name))}`],
  'storage.publishedClear': value => ['DELETE', `/api/v1/storage/published?scope=${publishedScope(value?.scope)}`],
  'storage.delete': value => ['DELETE', `/api/v1/storage/files/${identifier(value.id)}`],
  'admin.storage': () => ['GET', '/api/v1/admin/ai/storage'],
  'admin.storageSave': value => ['PUT', '/api/v1/admin/ai/storage', storageSavePayload(value)],
  'upload.delete': value => ['DELETE', `/api/v1/uploads/${identifier(value.id)}`],
}
async function api(action, value, notify = () => {}) {
  try {
    const transferActions = [
      'storage.upload', 'storage.download', 'storage.thumbnail', 'storage.cancel',
      'prompt.upload', 'prompt.download', 'prompt.cancel',
      'skills.upload', 'skills.cancel', 'skills.downloadFile',
    ]
    if (!Object.hasOwn(routes, action) && !['file.download', 'file.upload', 'file.upload.cancel', ...transferActions].includes(action)) throw new Error('不支持的操作。')
    await operations
    await restoreSession()
    if (!token) throw new Error('请先登录。')
    const captured = token
    if (transferActions.includes(action)) {
      const personalPrompt = action.startsWith('prompt.')
      const skillAction = action.startsWith('skills.')
      const uploadScope = action === 'skills.upload' ? skillUploadScope(value?.scope) : 'personal'
      const apiRoot = skillAction ? '/api/v1/skills' : personalPrompt ? '/api/v1/personal-prompt' : '/api/v1/storage'
      const context = {
        bearer: captured,
        authority,
        agent,
        request,
        isCurrent: () => token === captured,
        apiRoot,
        title: skillAction
          ? (uploadScope === 'shared'
            ? '上传公共技能（本公司所有成员可见）· 与提示词附件合计最多 25 MB'
            : '上传个人技能（仅本人可见）· 与提示词附件合计最多 25 MB')
          : personalPrompt
            ? '添加个人提示词附件 · 合计最多 25 MB'
            : undefined,
        ...(skillAction ? {
          filters: [{ name: '技能文件 (SKILL.md / ZIP)', extensions: ['md', 'zip'] }],
          deletePath: id => `/api/v1/skills/${id}`,
          ...(action === 'skills.upload' ? {
            reservePayload: (filename, size) => ({ filename, size, scope: uploadScope }),
          } : {}),
        } : {}),
        notify: progress => { if (token === captured) notify(progress) },
      }
      if (action.endsWith('.upload')) return { ok: true, data: await storageTransfers.upload(context) }
      if (action.endsWith('.cancel')) return { ok: true, data: storageTransfers.cancel(identifier(value?.id), captured) }
      if (action === 'skills.downloadFile') {
        const skillId = identifier(value?.id)
        if (typeof value?.path !== 'string' || !value.path) throw new Error('无效的技能文件路径。')
        const detail = await request('GET', `/api/v1/skills/${skillId}`, null, captured)
        if (token !== captured) throw Error('账号已切换。')
        const entry = Array.isArray(detail?.files) ? detail.files.find(item => item.path === value.path) : null
        if (!entry) throw new Error('技能附件不存在。')
        const encodedPath = entry.path.split('/').map(encodeURIComponent).join('/')
        const metadata = {
          filename: path.posix.basename(entry.path),
          size: entry.size,
          download_path: `/api/v1/skills/${skillId}/files/${encodedPath}`,
        }
        return { ok: true, data: await storageTransfers.download(metadata, context) }
      }
      if (action === 'storage.thumbnail') {
        const content = await request('GET', `/api/v1/storage/files/${identifier(value?.id)}/thumbnail`, null, captured, 30000, 'image/jpeg')
        if (token !== captured) throw Error('账号已切换。')
        return { ok: true, data: { image: 'data:image/jpeg;base64,' + content.toString('base64') } }
      }
      const route = !personalPrompt && value?.kind === 'published'
        ? `/api/v1/storage/published/${publishedScope(value.scope)}/${encodeURIComponent(publishedName(value.name))}/metadata`
        : `${apiRoot}/files/${identifier(value?.id)}/metadata`
      const metadata = await request('GET', route, null, captured)
      if (token !== captured) throw Error('账号已切换。')
      return { ok: true, data: await storageTransfers.download(metadata, context) }
    }
    if (action === 'file.upload.cancel') return { ok: true, data: uploads.cancel(identifier(value?.id), captured) }
    if (action === 'file.upload') {
      if (!value || Object.keys(value).some(key => key !== 'id')) throw new Error('上传仅接受已申请的入口标识。')
      const data = await uploads.upload(identifier(value.id), { bearer: captured, authority, agent, request,
        isCurrent: () => token === captured, notify: progress => { if (token === captured) notify(progress) } })
      return { ok: true, data }
    }
    if (action === 'file.download') {
      const id = identifier(value?.id)
      const metadata = await request('GET', `/api/v1/files/${id}/metadata`, null, captured)
      if (token !== captured) throw new Error('账号已切换，请重新操作。')
      const filename = path.basename(metadata.filename).replace(/[<>:"/\\|?*\x00-\x1f]/g, '_')
      const selected = await dialog.showSaveDialog(BrowserWindow.getFocusedWindow(), {
        title: '保存文件', defaultPath: path.join(app.getPath('downloads'), filename),
        filters: [{ name: '文件', extensions: [path.extname(filename).slice(1) || '*'] }, { name: '所有文件', extensions: ['*'] }],
      })
      if (selected.canceled || !selected.filePath) return { ok: true, data: { canceled: true } }
      if (token !== captured) throw new Error('账号已切换，请重新操作。')
      const downloadPath = metadata.download_path || `/api/v1/files/${id}`
      if (typeof downloadPath !== 'string' || !downloadPath.startsWith('/files/') && downloadPath !== `/api/v1/files/${id}` || new URL(downloadPath, authority).origin !== authority.origin)
        throw new Error('文件下载地址无效。')
      const content = await request('GET', downloadPath, null, captured, 60000, metadata.media_type || 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
      if (token !== captured) throw new Error('账号已切换，请重新操作。')
      if (content.length !== metadata.size) throw new Error('文件下载不完整，请重试。')
      await fs.writeFile(selected.filePath, content)
      return { ok: true, data: { saved: true, filename } }
    }
    if (action === 'chat.send' || action === 'chat.resume') {
      const options = { isCurrent: () => token === captured,
        request: (method, route, body, timeout) => request(method, route, body, captured, timeout) }
      const data = action === 'chat.send' ? await chatJobs.submitJob(options, value)
        : await chatJobs.followJob(options, identifier(value.request_id))
      if (token !== captured) throw new Error('账号已切换，请重新操作。')
      return { ok: true, data }
    }
    const [method, route, body] = routes[action](value)
    const data = await request(method, route, body, captured, action === 'chat.send' ? 0 : action === 'guanjia.databases' ? 40000 : action === 'guanjia.login' ? 120000 : action === 'jushuitan.login' ? 100000 : action === 'jushuitan.captcha' ? 35000 : action === 'admin.testProvider' ? 140000 : action === 'collaboration.reply' ? 100000 : 15000)
    if (token !== captured) throw new Error('账号已切换，请重新操作。')
    if (action === 'chat.status' && Number.isFinite(data?.history_response_mb)) {
      responseLimits.historyResponseBytes = Math.max(2, Math.min(64, data.history_response_mb)) * 1024 * 1024
    }
    return { ok: true, data }
  } catch (error) {
    return {
      ok: false,
      message: error.message,
      ...(typeof error.status === 'number' ? { status: error.status } : {}),
      ...(typeof error.code === 'string' ? { code: error.code } : {}),
      ...(error.retryable === true ? { retryable: true } : {}),
    }
  }
}
async function uploadDroppedFiles(filePaths, notify = () => {}) {
  try {
    await operations
    await restoreSession()
    if (!token) throw new Error('请先登录。')
    const captured = token
    const context = {
      bearer: captured,
      authority,
      agent,
      request,
      isCurrent: () => token === captured,
      apiRoot: '/api/v1/storage',
      notify: progress => { if (token === captured) notify(progress) },
    }
    return { ok: true, data: await storageTransfers.uploadPaths(filePaths, context) }
  } catch (error) {
    return {
      ok: false,
      message: error.message,
      ...(typeof error.status === 'number' ? { status: error.status } : {}),
      ...(typeof error.code === 'string' ? { code: error.code } : {}),
      ...(error.retryable === true ? { retryable: true } : {}),
    }
  }
}
module.exports = { invoke, api, uploadDroppedFiles }
