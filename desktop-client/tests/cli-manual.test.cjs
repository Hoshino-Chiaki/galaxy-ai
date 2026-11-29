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
  return Object.fromEntries(Object.entries(context.module.exports.testRoutes).map(([name, route]) =>
    [name, (...args) => JSON.parse(JSON.stringify(route(...args)))],
  ))
}

test('cliManual.* whitelist maps manual endpoints and blocks invalid tool names', () => {
  const routes = loadAuthRoutes()

  assert.deepEqual(routes['cliManual.catalog'](), ['GET', '/api/v1/galaxy-cli/manual'])
  assert.deepEqual(
    routes['cliManual.detail']({ tool: 'youzan.customer-segment' }),
    ['GET', '/api/v1/galaxy-cli/manual/youzan.customer-segment'],
  )
  assert.deepEqual(
    routes['cliManual.detail']({ tool: 'feishu.doc' }),
    ['GET', '/api/v1/galaxy-cli/manual/feishu.doc'],
  )

  for (const invalid of ['', '../secret', 'youzan..segment', 'youzan.', 'UPPER.tool', 'a/b', 'tool?x=1', null]) {
    assert.throws(() => routes['cliManual.detail']({ tool: invalid }))
  }
})

test('removed admin.toolPrompts and admin.saveToolPrompt routes are absent while admin.tools remains', () => {
  const routes = loadAuthRoutes()
  assert.equal(Object.hasOwn(routes, 'admin.toolPrompts'), false)
  assert.equal(Object.hasOwn(routes, 'admin.saveToolPrompt'), false)
  assert.deepEqual(routes['admin.tools'](), ['GET', '/api/v1/admin/ai/tools'])
})
