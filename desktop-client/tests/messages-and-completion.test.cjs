const test = require('node:test')
const assert = require('node:assert/strict')
const vm = require('node:vm')
const fs = require('node:fs')
const path = require('node:path')

function loadAuthRoutes() {
  const filename = path.resolve(__dirname, '../electron/auth.cjs')
  const context = {
    module: { exports: {} },
    __dirname: path.dirname(filename),
    URL,
    URLSearchParams,
    Buffer,
    setTimeout,
    clearTimeout,
    require(name) {
      if (name === 'electron') return { app: { getPath: () => '/tmp' } }
      if (name === 'node:https') return { Agent: class {} }
      if (name === './backend.json') return { baseUrl: 'https://fixture.invalid' }
      if (['./upload.cjs', './storage-transfer.cjs', './chat-jobs.cjs'].includes(name)) return {}
      return require(name)
    },
  }
  vm.runInNewContext(fs.readFileSync(filename, 'utf8') + '\nmodule.exports.testRoutes = routes;', context)
  // VM arrays and objects have different prototypes. Compare their JSON values
  // in this realm while keeping the actual route validation and exceptions.
  return Object.fromEntries(Object.entries(context.module.exports.testRoutes).map(([name, route]) => [
    name, value => JSON.parse(JSON.stringify(route(value))),
  ]))
}

test('messages.* route whitelist maps endpoints and enforces parameter validation', () => {
  const routes = loadAuthRoutes()
  const uuid1 = '11111111-1111-4111-8111-111111111111'
  const uuid2 = '22222222-2222-4222-8222-222222222222'

  assert.deepEqual(routes['messages.summary'](), ['GET', '/api/v1/messages/summary'])
  assert.deepEqual(routes['messages.departments'](), ['GET', '/api/v1/messages/departments'])
  assert.deepEqual(
    routes['messages.targets']({ kind: 'notice', q: '张三', department_id: uuid1, page: 2, page_size: 50 }),
    ['GET', `/api/v1/messages/targets?kind=notice&page=2&page_size=50&q=%E5%BC%A0%E4%B8%89&department_id=${uuid1}`],
  )
  assert.deepEqual(
    routes['messages.list']({ kind: 'private', box: 'inbox', unread: true, page: 1, page_size: 30 }),
    ['GET', '/api/v1/messages/private?box=inbox&unread=true&page=1&page_size=30'],
  )
  assert.deepEqual(
    routes['messages.detail']({ kind: 'notice', id: uuid1 }),
    ['GET', `/api/v1/messages/notice/${uuid1}`],
  )
  assert.deepEqual(
    routes['messages.read']({ kind: 'notice', id: uuid1, revision: 2 }),
    ['POST', `/api/v1/messages/notice/${uuid1}/read`, { revision: 2 }],
  )
  assert.deepEqual(
    routes['messages.createNotice']({
      request_id: uuid1,
      title: '放假通知',
      content: '第一行\n第二行',
      audience: { mode: 'all', department_ids: [uuid2] },
    }),
    ['POST', '/api/v1/messages/notice', { request_id: uuid1, title: '放假通知', content: '第一行\n第二行', audience: { mode: 'all' } }],
  )
  assert.deepEqual(
    routes['messages.createPrivate']({ request_id: uuid1, recipient_user_id: uuid2, content: '你好' }),
    ['POST', '/api/v1/messages/private', { request_id: uuid1, recipient_user_id: uuid2, content: '你好' }],
  )
  assert.deepEqual(
    routes['messages.updateNotice']({ id: uuid1, revision: 1, title: '新标题', content: '新正文' }),
    ['PUT', `/api/v1/messages/notice/${uuid1}`, { revision: 1, title: '新标题', content: '新正文' }],
  )
  assert.deepEqual(
    routes['messages.deleteNotice']({ id: uuid1, revision: 3 }),
    ['DELETE', `/api/v1/messages/notice/${uuid1}?revision=3`],
  )

  assert.throws(() => routes['messages.list']({ kind: 'group' }))
  assert.throws(() => routes['messages.list']({ kind: 'notice', page_size: 101 }))
  assert.throws(() => routes['messages.createNotice']({ request_id: uuid1, title: 't', content: 'c', audience: { mode: 'users', user_ids: [uuid2, uuid2] } }))
  assert.throws(() => routes['messages.deleteNotice']({ id: uuid1, revision: 0 }))
})
