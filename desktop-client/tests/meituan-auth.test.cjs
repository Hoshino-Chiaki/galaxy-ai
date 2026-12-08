const test = require('node:test')
const assert = require('node:assert/strict')
const vm = require('node:vm')
const fs = require('node:fs')
const path = require('node:path')
const { createRequire } = require('node:module')
const { EventEmitter } = require('node:events')

function createAuthHarness() {
  const pending = []
  class Agent {
    constructor() { this.requests = [] }
    destroy() {}
  }
  const https = {
    Agent,
    request(url, options, callback) {
      const request = new EventEmitter()
      const chunks = []
      request.setTimeout = () => request
      request.write = data => { chunks.push(Buffer.from(data)) }
      request.end = () => {
        const bodyText = Buffer.concat(chunks).toString('utf8')
        pending.push({
          url: url.pathname + url.search,
          method: options.method,
          headers: options.headers,
          body: bodyText ? JSON.parse(bodyText) : null,
          callback,
          request,
        })
      }
      return request
    },
  }
  const filename = path.resolve(__dirname, '../electron/auth.cjs')
  const sourceRequire = createRequire(filename)
  const context = {
    module: { exports: {} },
    __dirname: path.dirname(filename),
    URL,
    URLSearchParams,
    Buffer,
    setTimeout: callback => { callback(); return 0 },
    require(name) {
      if (name === 'electron') return { app: { getPath: () => '/tmp' }, safeStorage: {} }
      if (name === 'node:https') return https
      if (name === './backend.json') return { baseUrl: 'https://fixture.invalid' }
      if (name === './upload.cjs' || name === './storage-transfer.cjs' || name === './chat-jobs.cjs') return {}
      return sourceRequire(name)
    },
  }
  vm.runInNewContext(
    fs.readFileSync(filename, 'utf8') + '\nmodule.exports.testRoutes = routes;\nmodule.exports.setTestToken = t => { token = t; restored = true; };',
    context,
  )
  function respond(entry, statusCode, body) {
    const response = new EventEmitter()
    response.statusCode = statusCode
    response.headers = {}
    entry.callback(response)
    response.emit('data', Buffer.from(JSON.stringify(body)))
    response.emit('end')
  }
  return {
    routes: context.module.exports.testRoutes,
    api: context.module.exports.api,
    setTestToken: context.module.exports.setTestToken,
    pending,
    respond,
  }
}

const toPlain = value => JSON.parse(JSON.stringify(value))

test('meituan routes map endpoints and strip forbidden fields', () => {
  const h = createAuthHarness()
  assert.deepEqual(toPlain(h.routes['meituan.settings']()), ['GET', '/api/v1/admin/meituan'])
  assert.deepEqual(toPlain(h.routes['meituan.cancel']()), ['POST', '/api/v1/admin/meituan/cancel'])

  assert.deepEqual(
    toPlain(h.routes['meituan.save']({
      account: ' 13800138000 ',
      prepare_login: true,
      interactive_verification: true,
      accept_terms: true,
      user_id: 'evil',
      profile: '/tmp/profile',
      script_path: '/bin/sh',
      browser_args: ['--no-sandbox'],
    })),
    [
      'PUT',
      '/api/v1/admin/meituan',
      {
        account: '13800138000',
        prepare_login: true,
        interactive_verification: true,
        accept_terms: true,
      },
    ],
  )

  assert.deepEqual(
    toPlain(h.routes['meituan.save']({
      account: '13800138000',
      password: 'secret-password',
      prepare_login: false,
      accept_terms: false,
    })),
    [
      'PUT',
      '/api/v1/admin/meituan',
      {
        account: '13800138000',
        password: 'secret-password',
        prepare_login: false,
        accept_terms: false,
      },
    ],
  )

  assert.deepEqual(
    toPlain(h.routes['meituan.refresh']({
      interactive_verification: true,
      accept_terms: true,
      user_id: 'evil',
      profile: '/tmp/profile',
    })),
    [
      'POST',
      '/api/v1/admin/meituan/refresh',
      { interactive_verification: true, accept_terms: true },
    ],
  )

  assert.deepEqual(
    toPlain(h.routes['meituan.verification']({
      id: '11111111-1111-1111-1111-111111111111',
      kind: 'send',
      code: '123456',
      user_id: 'evil',
    })),
    [
      'POST',
      '/api/v1/admin/meituan/verification',
      { id: '11111111-1111-1111-1111-111111111111', kind: 'send' },
    ],
  )

  assert.deepEqual(
    toPlain(h.routes['meituan.verification']({
      id: '11111111-1111-1111-1111-111111111111',
      kind: 'code',
      code: '654321',
      profile: 'ignored',
    })),
    [
      'POST',
      '/api/v1/admin/meituan/verification',
      { id: '11111111-1111-1111-1111-111111111111', kind: 'code', code: '654321' },
    ],
  )
})

test('meituan routes reject empty password and invalid verification payloads', () => {
  const h = createAuthHarness()
  assert.throws(() => h.routes['meituan.save']({ account: '13800138000', password: '' }), /不支持空密码/)
  assert.throws(() => h.routes['meituan.save']({ login_method: 'password', account: '13800138000', password: '' }), /不支持空密码/)
  assert.throws(() => h.routes['meituan.save']({ account: '   ' }), /账号/)
  assert.throws(() => h.routes['meituan.save']({ login_method: 'wechat', account: '13800138000' }), /登录方式/)
  assert.throws(() => h.routes['meituan.save']({ login_method: 'sms', account: '   ' }), /11 位大陆手机号/)
  assert.throws(() => h.routes['meituan.save']({ login_method: 'sms', account: 'merchant_account' }), /11 位大陆手机号/)
  assert.throws(() => h.routes['meituan.save']({ login_method: 'sms', account: '1380013800' }), /11 位大陆手机号/)
  assert.throws(() => h.routes['meituan.save']({ login_method: 'sms', account: '23800138000' }), /11 位大陆手机号/)
  assert.throws(() => h.routes['meituan.save']({ login_method: 'sms', account: '138001380001' }), /11 位大陆手机号/)
  assert.throws(() => h.routes['meituan.verification']({ id: '../bad', kind: 'send' }), /验证标识/)
  assert.throws(() => h.routes['meituan.verification']({ id: 'abc-123', kind: 'slider' }), /验证类型/)
  assert.throws(() => h.routes['meituan.verification']({ id: 'abc-123', kind: 'code', code: '12345' }), /6 位数字/)
})

test('meituan.save supports sms login_method without password and strips forbidden fields', () => {
  const h = createAuthHarness()
  assert.deepEqual(
    toPlain(h.routes['meituan.save']({
      login_method: 'sms',
      account: ' 13800138000 ',
      password: 'should-be-stripped',
      prepare_login: true,
      interactive_verification: true,
      accept_terms: true,
      user_id: 'evil',
      profile: '/tmp/profile',
    })),
    [
      'PUT',
      '/api/v1/admin/meituan',
      {
        login_method: 'sms',
        account: '13800138000',
        prepare_login: true,
        interactive_verification: true,
        accept_terms: true,
      },
    ],
  )

  assert.deepEqual(
    toPlain(h.routes['meituan.save']({
      login_method: 'sms',
      account: '13900139000',
      password: '',
      prepare_login: false,
      interactive_verification: true,
      accept_terms: false,
    })),
    [
      'PUT',
      '/api/v1/admin/meituan',
      {
        login_method: 'sms',
        account: '13900139000',
        prepare_login: false,
        interactive_verification: true,
        accept_terms: false,
      },
    ],
  )

  assert.deepEqual(
    toPlain(h.routes['meituan.save']({
      login_method: 'password',
      account: 'merchant_shop',
      prepare_login: true,
      interactive_verification: true,
      accept_terms: true,
    })),
    [
      'PUT',
      '/api/v1/admin/meituan',
      {
        login_method: 'password',
        account: 'merchant_shop',
        prepare_login: true,
        interactive_verification: true,
        accept_terms: true,
      },
    ],
  )
})

test('meituan.save accepts HTTP 202 async job response with bearer token', async () => {
  const h = createAuthHarness()
  h.setTestToken('bearer-token-1')
  const call = h.api('meituan.save', {
    account: '13800138000',
    password: 'pw',
    prepare_login: true,
    interactive_verification: true,
    accept_terms: true,
  })
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(h.pending.length, 1)
  assert.equal(h.pending[0].method, 'PUT')
  assert.equal(h.pending[0].url, '/api/v1/admin/meituan')
  assert.equal(h.pending[0].headers.Authorization, 'Bearer bearer-token-1')
  assert.deepEqual(h.pending[0].body, {
    account: '13800138000',
    password: 'pw',
    prepare_login: true,
    interactive_verification: true,
    accept_terms: true,
  })
  const expected = {
    configured: true,
    account: '13800138000',
    login_method: 'password',
    has_password: true,
    connected: false,
    last_login_at: null,
    session: { present: false, expired: false, updated_at: null, expires_at: null },
    job: { id: 'job-1', status: 'running', code: 'starting', message: '正在启动登录任务。', started_at: 1700000000, finished_at: null },
    verification: null,
  }
  h.respond(h.pending[0], 202, expected)
  const result = await call
  assert.deepEqual(toPlain(result), { ok: true, data: expected })
})

test('meituan.save and meituan.refresh support sms mode without password over HTTP 202', async () => {
  const h = createAuthHarness()
  h.setTestToken('bearer-token-sms')

  const saveCall = h.api('meituan.save', {
    login_method: 'sms',
    account: '13800138000',
    prepare_login: true,
    interactive_verification: true,
    accept_terms: true,
  })
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(h.pending.length, 1)
  assert.equal(h.pending[0].method, 'PUT')
  assert.equal(h.pending[0].url, '/api/v1/admin/meituan')
  assert.equal(h.pending[0].headers.Authorization, 'Bearer bearer-token-sms')
  assert.deepEqual(h.pending[0].body, {
    login_method: 'sms',
    account: '13800138000',
    prepare_login: true,
    interactive_verification: true,
    accept_terms: true,
  })
  assert.equal('password' in h.pending[0].body, false)

  const smsExpected = {
    configured: true,
    account: '13800138000',
    login_method: 'sms',
    has_password: false,
    connected: false,
    last_login_at: null,
    session: { present: false, expired: false, updated_at: null, expires_at: null },
    job: { id: 'job-sms-1', status: 'running', code: 'starting', message: '正在启动登录任务。', started_at: 1700000010, finished_at: null },
    verification: null,
  }
  h.respond(h.pending[0], 202, smsExpected)
  assert.deepEqual(toPlain(await saveCall), { ok: true, data: smsExpected })

  const refreshCall = h.api('meituan.refresh', {
    interactive_verification: true,
    accept_terms: true,
  })
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(h.pending.length, 2)
  assert.equal(h.pending[1].method, 'POST')
  assert.equal(h.pending[1].url, '/api/v1/admin/meituan/refresh')
  assert.deepEqual(h.pending[1].body, {
    interactive_verification: true,
    accept_terms: true,
  })
  h.respond(h.pending[1], 202, smsExpected)
  assert.deepEqual(toPlain(await refreshCall), { ok: true, data: smsExpected })
})
