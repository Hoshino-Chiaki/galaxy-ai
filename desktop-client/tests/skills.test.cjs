const test = require('node:test')
const assert = require('node:assert/strict')
const vm = require('node:vm')
const fs = require('node:fs')
const path = require('node:path')

function loadAuthModule({ uploadStub } = {}) {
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
      if (name === 'electron') {
        return {
          app: { getPath: () => '/tmp' },
          safeStorage: { isAsyncEncryptionAvailable: async () => false },
        }
      }
      if (name === 'node:https') return { Agent: class {} }
      if (name === './backend.json') return { baseUrl: 'https://fixture.invalid' }
      if (name === './storage-transfer.cjs') {
        return {
          upload: uploadStub || (async () => ({ files: [], failures: [] })),
          download: async () => ({ saved: true }),
          cancel: () => ({ canceled: true }),
        }
      }
      if (['./upload.cjs', './chat-jobs.cjs'].includes(name)) return {}
      return require(name)
    },
  }
  vm.runInNewContext(
    fs.readFileSync(filename, 'utf8') + '\nmodule.exports.testRoutes = routes;\nmodule.exports.setToken = value => { token = value; restored = true };',
    context,
  )
  const exported = context.module.exports
  exported.testRoutes = Object.fromEntries(Object.entries(exported.testRoutes).map(([name, route]) =>
    [name, (...args) => JSON.parse(JSON.stringify(route(...args)))],
  ))
  return exported
}

test('skills.* route whitelist maps endpoints, scopes, and validates parameters', () => {
  const auth = loadAuthModule()
  const routes = auth.testRoutes
  const uuid1 = '11111111-1111-4111-8111-111111111111'

  assert.deepEqual(routes['skills.list'](), ['GET', '/api/v1/skills'])
  assert.deepEqual(routes['skills.list']({ scope: 'all' }), ['GET', '/api/v1/skills?scope=all'])
  assert.deepEqual(routes['skills.list']({ scope: 'personal' }), ['GET', '/api/v1/skills?scope=personal'])
  assert.deepEqual(routes['skills.list']({ scope: 'shared' }), ['GET', '/api/v1/skills?scope=shared'])
  assert.deepEqual(routes['skills.detail']({ id: uuid1 }), ['GET', `/api/v1/skills/${uuid1}`])
  assert.deepEqual(routes['skills.toggle']({ id: uuid1, enabled: false }), ['PATCH', `/api/v1/skills/${uuid1}`, { enabled: false }])
  assert.deepEqual(routes['skills.toggle']({ id: uuid1, enabled: true }), ['PATCH', `/api/v1/skills/${uuid1}`, { enabled: true }])
  assert.deepEqual(routes['skills.delete']({ id: uuid1 }), ['DELETE', `/api/v1/skills/${uuid1}`])

  assert.throws(() => routes['skills.list']({ scope: 'company' }))
  assert.throws(() => routes['skills.detail']({ id: '../escape' }))
  assert.throws(() => routes['skills.toggle']({ id: uuid1, enabled: 'true' }))
  assert.throws(() => routes['skills.delete']({ id: 'invalid' }))
})

test('skills.upload forwards validated scope into reservation payload while leaving prompt/storage untouched', async () => {
  const capturedContexts = []
  const auth = loadAuthModule({
    uploadStub: async ctx => {
      capturedContexts.push(ctx)
      return { files: [], failures: [] }
    },
  })
  auth.setToken('fixture-bearer')

  const sharedResult = await auth.api('skills.upload', { scope: 'shared' })
  assert.equal(sharedResult.ok, true)
  assert.equal(capturedContexts.length, 1)
  assert.equal(capturedContexts[0].apiRoot, '/api/v1/skills')
  assert.deepEqual(JSON.parse(JSON.stringify(capturedContexts[0].reservePayload('财务整理.zip', 2048))), {
    filename: '财务整理.zip',
    size: 2048,
    scope: 'shared',
  })

  const defaultResult = await auth.api('skills.upload', {})
  assert.equal(defaultResult.ok, true)
  assert.deepEqual(JSON.parse(JSON.stringify(capturedContexts[1].reservePayload('SKILL.md', 512))), {
    filename: 'SKILL.md',
    size: 512,
    scope: 'personal',
  })

  const invalidResult = await auth.api('skills.upload', { scope: 'public' })
  assert.equal(invalidResult.ok, false)

  const promptResult = await auth.api('prompt.upload')
  assert.equal(promptResult.ok, true)
  assert.equal(capturedContexts[2].apiRoot, '/api/v1/personal-prompt')
  assert.equal(capturedContexts[2].reservePayload, undefined)
})
