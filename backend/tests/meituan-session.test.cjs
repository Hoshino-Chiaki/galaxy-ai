const { test } = require('node:test');
const assert = require('node:assert/strict');
const { confirmSession } = require('../meituan/flow.cjs');

function fixture({ cookies = [{ name: 'token', value: 'test-token' }, { name: 'bsid', value: 'test-bsid' }],
  http = 200, code = 0, loginStatus = 0, error = false } = {}) {
  const calls = { get: 0, disposed: 0 };
  return { calls, context: {
    cookies: async () => cookies,
    request: { get: async (url, options) => {
      calls.get++;
      assert.equal(options.maxRedirects, 0);
      assert.equal(new URL(url).pathname, '/v2/logon/history/self');
      if (error) throw Error('network failure');
      return { status: () => http, json: async () => ({ code, data: { loginStatus } }),
        dispose: async () => { calls.disposed++; } };
    } },
  } };
}

test('accepts authenticated success with loginStatus=0, as in the successful December 8 HAR', async () => {
  const f = fixture();
  assert.equal(await confirmSession(f.context), true);
  assert.equal(f.calls.disposed, 1);
});
test('continues accepting successful sessions with loginStatus=1', async () => {
  assert.equal(await confirmSession(fixture({ loginStatus: 1 }).context), true);
});
test('device-history status cannot override an authentication failure', async () => {
  assert.equal(await confirmSession(fixture({ code: 1001, loginStatus: 1 }).context), false);
});
test('rejects redirects and HTTP errors and disposes their responses', async () => {
  for (const http of [302, 401, 403, 500]) {
    const f = fixture({ http });
    assert.equal(await confirmSession(f.context), false);
    assert.equal(f.calls.disposed, 1);
  }
});
test('requires both authentication cookies before sending a probe', async () => {
  for (const cookies of [[], [{ name: 'token', value: 'test-token' }], [{ name: 'bsid', value: 'test-bsid' }]]) {
    const f = fixture({ cookies });
    assert.equal(await confirmSession(f.context), false);
    assert.equal(f.calls.get, 0);
  }
});
test('keeps network failures unauthenticated', async () => {
  assert.equal(await confirmSession(fixture({ error: true }).context), false);
});
