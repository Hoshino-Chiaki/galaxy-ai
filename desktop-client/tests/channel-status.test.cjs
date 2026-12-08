const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const ts = require('typescript')

function loadChannelStatusModule() {
  const filename = path.resolve(__dirname, '../src/channelStatus.ts')
  const source = fs.readFileSync(filename, 'utf8')
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
      esModuleInterop: true,
    },
    fileName: filename,
  })
  const moduleObj = { exports: {} }
  const context = {
    module: moduleObj,
    exports: moduleObj.exports,
    Date,
    Number,
    Boolean,
    Set,
    Array,
    Math,
    Promise,
    Error,
    require(name) {
      if (name === 'react') {
        return {
          useCallback: fn => fn,
          useEffect: () => {},
          useMemo: fn => fn(),
          useRef: value => ({ current: value }),
          useState: initial => [typeof initial === 'function' ? initial() : initial, () => {}],
        }
      }
      if (name === './service') return { service: async () => ({}) }
      if (name === './workspaceAccess') return { hasChannelAccess: () => true }
      return require(name)
    },
  }
  vm.runInNewContext(outputText, context, { filename })
  return moduleObj.exports
}

const channelStatus = loadChannelStatusModule()
const {
  deriveGuanjiaStatus,
  deriveChannelStatus,
  deriveJushuitanStatus,
  deriveMeituanStatus,
  deriveYouzanStatus,
  deriveFeishuStatus,
  deriveClawbotStatus,
  formatChannelTimestamp,
} = channelStatus

test('deriveGuanjiaStatus shows connected with ledger and last login time for valid logged-in session', () => {
  const loginAt = 1733300000
  const formatted = formatChannelTimestamp(loginAt)
  assert.ok(formatted)

  const status = deriveGuanjiaStatus({
    account: 'admin',
    has_password: true,
    connected: true,
    cookie: { present: true },
    sid: { present: true },
    database: 'gjp_main',
    database_name: '旗舰店账套',
    last_login_at: loginAt,
  })

  assert.equal(status.tone, 'connected')
  assert.equal(status.label, '已连接')
  assert.match(status.detail, /账套：旗舰店账套/)
  assert.ok(status.detail.includes(`最近登录：${formatted}`))
  assert.doesNotMatch(status.detail, /实时在线|已保存/)
})

test('deriveGuanjiaStatus falls back to database id and handles optional metadata', () => {
  const loginAt = 1733301234
  const formatted = formatChannelTimestamp(loginAt)

  const fallbackDb = deriveGuanjiaStatus({
    account: 'admin',
    has_password: false,
    connected: true,
    cookie: { present: true },
    sid: { present: true },
    database: 'gjp_prod_01',
    database_name: '',
    last_login_at: loginAt,
  })
  assert.equal(fallbackDb.tone, 'connected')
  assert.equal(fallbackDb.label, '已连接')
  assert.match(fallbackDb.detail, /账套：gjp_prod_01/)
  assert.ok(fallbackDb.detail.includes(`最近登录：${formatted}`))

  const noLoginTime = deriveGuanjiaStatus({
    account: 'admin',
    has_password: true,
    connected: true,
    cookie: { present: true },
    sid: { present: true },
    database: 'gjp_prod_01',
    database_name: '主账套',
    last_login_at: null,
  })
  assert.equal(noLoginTime.tone, 'connected')
  assert.equal(noLoginTime.label, '已连接')
  assert.match(noLoginTime.detail, /账套：主账套/)
  assert.doesNotMatch(noLoginTime.detail, /最近登录/)

  const minimal = deriveGuanjiaStatus({
    account: 'admin',
    has_password: false,
    connected: true,
    cookie: { present: true },
    sid: { present: true },
    database: '',
    database_name: '',
    last_login_at: null,
  })
  assert.equal(minimal.tone, 'connected')
  assert.equal(minimal.label, '已连接')
  assert.doesNotMatch(minimal.detail, /实时在线/)
})

test('deriveGuanjiaStatus returns disconnected when no session or credentials are incomplete', () => {
  const empty = deriveGuanjiaStatus({
    account: '',
    has_password: false,
    connected: false,
    cookie: { present: false },
    sid: { present: false },
    database: '',
    database_name: '',
    last_login_at: null,
  })
  assert.equal(empty.tone, 'disconnected')
  assert.equal(empty.label, '未连接')

  const explicitFalse = deriveGuanjiaStatus({
    account: 'admin',
    has_password: true,
    connected: false,
    cookie: { present: true },
    sid: { present: true },
    database: 'gjp_main',
    database_name: '主账套',
    last_login_at: 1733300000,
  })
  assert.equal(explicitFalse.tone, 'disconnected')
  assert.equal(explicitFalse.label, '未连接')

  for (const partial of [
    { connected: true, cookie: { present: true }, sid: { present: false } },
    { connected: true, cookie: { present: false }, sid: { present: true } },
    { connected: true, cookie: { present: false }, sid: { present: false } },
    { connected: true, cookie: { present: true } },
    { connected: true, sid: { present: true } },
  ]) {
    const status = deriveGuanjiaStatus({
      account: 'admin',
      has_password: true,
      database: 'gjp_main',
      database_name: '主账套',
      last_login_at: 1733300000,
      ...partial,
    })
    assert.equal(status.tone, 'disconnected')
    assert.equal(status.label, '未连接')
    assert.match(status.detail, /不完整/)
  }
})

test('deriveGuanjiaStatus handles legacy payloads reasonably', () => {
  const legacyConnectedOnly = deriveGuanjiaStatus({
    account: 'admin',
    has_password: true,
    connected: true,
    database: 'legacy_db',
    database_name: '旧版账套',
    last_login_at: 1733300000,
  })
  assert.equal(legacyConnectedOnly.tone, 'connected')
  assert.equal(legacyConnectedOnly.label, '已连接')
  assert.match(legacyConnectedOnly.detail, /旧版账套/)

  const legacyCredsOnly = deriveGuanjiaStatus({
    account: 'admin',
    has_password: true,
    cookie: { present: true },
    sid: { present: true },
    database: 'legacy_db',
    last_login_at: null,
  })
  assert.equal(legacyCredsOnly.tone, 'connected')
  assert.equal(legacyCredsOnly.label, '已连接')
  assert.match(legacyCredsOnly.detail, /legacy_db/)

  const legacyDisconnected = deriveGuanjiaStatus({
    account: 'admin',
    has_password: true,
    connected: false,
    database: '',
    last_login_at: null,
  })
  assert.equal(legacyDisconnected.tone, 'disconnected')
  assert.equal(legacyDisconnected.label, '未连接')

  const legacyPartialCreds = deriveGuanjiaStatus({
    account: 'admin',
    has_password: true,
    cookie: { present: true },
    sid: { present: false },
    database: 'legacy_db',
    last_login_at: null,
  })
  assert.equal(legacyPartialCreds.tone, 'disconnected')
  assert.equal(legacyPartialCreds.label, '未连接')
})

test('deriveChannelStatus wraps guanjia status across loading, loaded, and refresh error states', () => {
  assert.equal(
    deriveChannelStatus('guanjia', { data: null, loading: true, error: '', updatedAt: null }).tone,
    'loading',
  )
  assert.equal(
    deriveChannelStatus('guanjia', { data: null, loading: false, error: '网络超时', updatedAt: null }).tone,
    'unavailable',
  )

  const connectedData = {
    account: 'admin',
    has_password: true,
    connected: true,
    cookie: { present: true },
    sid: { present: true },
    database: 'gjp_1',
    database_name: '主账套',
    last_login_at: 1733300000,
  }
  const loaded = deriveChannelStatus('guanjia', { data: connectedData, loading: false, error: '', updatedAt: Date.now() })
  assert.equal(loaded.tone, 'connected')
  assert.equal(loaded.label, '已连接')

  const staleError = deriveChannelStatus('guanjia', { data: connectedData, loading: false, error: '502', updatedAt: Date.now() })
  assert.equal(staleError.tone, 'unavailable')
  assert.match(staleError.detail, /上次状态：已连接/)
})

test('other channel status derivations remain unchanged', () => {
  const now = 1733300000 * 1000

  assert.equal(
    deriveJushuitanStatus({
      account: 'jst',
      has_password: true,
      connected: true,
      identity: { uid: 1, coId: 2, user_name: 'tester' },
      last_login_at: 1733290000,
      expires_at: null,
    }, now).tone,
    'saved',
  )

  assert.equal(
    deriveMeituanStatus({
      configured: true,
      account: '13800138000',
      login_method: 'sms',
      has_password: false,
      connected: true,
      last_login_at: 1733290000,
      session: { present: true, expired: false, updated_at: 1733290000, expires_at: 1733400000 },
      job: null,
      verification: null,
    }, now).tone,
    'connected',
  )

  assert.equal(
    deriveYouzanStatus({
      configured: true,
      account: 'yz',
      kdt_id: '1',
      has_password: true,
      auto_refresh: true,
      sid: { present: true, expires_at: 1733400000 },
      csrf: { present: true, expires_at: 1733400000 },
      shops: [],
      shop_sessions: [{ kdt_id: '1', name: '门店', ready: true }],
      job: null,
    }, now).tone,
    'connected',
  )

  assert.equal(
    deriveFeishuStatus({
      configured: true,
      app_id: 'cli_1',
      connected: true,
      cli_ready: true,
      identity: { name: '张三', open_id: 'ou_1', tenant_key: 't_1' },
      expires_at: 1733400000,
      refresh_expires_at: 1733500000,
      scopes: [],
      required_scopes: [],
      pending: null,
    }, now).tone,
    'connected',
  )

  assert.equal(
    deriveClawbotStatus({
      connected: true,
      status: 'connected',
      bot_id: 'bot_1',
      connected_at: 1733290000,
      last_message_at: null,
      last_reply_at: null,
      error: null,
    }).tone,
    'connected',
  )
})

test('MeituanSettings and GuanjiaSettings copy reflects AI capabilities and non-probed session semantics', () => {
  const meituanSource = fs.readFileSync(path.resolve(__dirname, '../src/MeituanSettings.tsx'), 'utf8')
  assert.doesNotMatch(meituanSource, /不包含订单功能/)
  assert.match(meituanSource, /通过 AI 查询今日及历史经营数据/)
  assert.match(meituanSource, /交易导出/)
  assert.match(meituanSource, /订单商品明细导出/)
  assert.match(meituanSource, /只有最终商家后台会话确认成功后才会显示为已连接；刷新失败不会覆盖已保存的凭证。/)
  assert.match(meituanSource, /短信验证码登录/)

  const guanjiaSource = fs.readFileSync(path.resolve(__dirname, '../src/GuanjiaSettings.tsx'), 'utf8')
  assert.match(guanjiaSource, /deriveGuanjiaStatus/)
  assert.match(guanjiaSource, /账套与会话状态/)
  assert.match(guanjiaSource, /不包含实时在线探活/)
})
