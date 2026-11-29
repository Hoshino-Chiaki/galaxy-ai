const test = require('node:test');
const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const { classify, send } = require('../youzan/order-sms.cjs');

const passport = 'https://passport.youzan.com/api/captcha/';
const sms = 'https://account.youzan.com/api/captcha/sms/send.json';
const input = { shop_id: '94598170', created_at_label: '2026-11-26 18:32:12', mobile: '13800000000' };
const response = (url, body, method = 'GET', status = 200) => ({
  url: () => url, status: () => status, request: () => ({ method: () => method }), json: async () => body,
});

function fixture({ captchaType = 1, checked = true, smsResult = 'sent' } = {}) {
  const page = new EventEmitter();
  const clicks = [], moves = [], fetched = [];
  const background = 'https://images.invalid/current.png';
  const piece = 'https://images.invalid/piece.png';
  let resolveCheck, checkPredicate;
  const context = {
    cookies: async () => [
      { name: 'sid', value: 'private-session', domain: '.youzan.com', path: '/' },
      { name: 'other', value: 'foreign', domain: 'attacker.example', path: '/' },
    ],
    request: { get: async url => {
      fetched.push(url);
      return { ok: () => true, body: async () => Buffer.from(url) };
    } },
  };
  function emitSms() {
    if (smsResult === 'none') return;
    const url = new URL(sms);
    url.searchParams.set('mobile', smsResult === 'account_mismatch' ? '13900000000' : input.mobile);
    if (smsResult !== 'ticket_missing') url.searchParams.set('ticket', 'fresh-sdk-ticket');
    page.emit('request', { url: () => url.href });
    page.emit('response', response(url.href, {
      code: smsResult === 'send_failed' ? 1 : 0, data: { success: smsResult !== 'send_failed' },
    }));
  }
  const slider = {
    count: async () => 1, first() { return this; }, waitFor: async () => {},
    locator: () => ({ screenshot: async () => Buffer.from('preview') }),
    evaluate: async fn => fn({
      closest: () => ({ getBoundingClientRect: () => ({ x: 10, y: 10, width: 280 }) }),
      getBoundingClientRect: () => ({ x: 20, y: 50, width: 20, height: 20 }),
    }),
    boundingBox: async () => ({ x: 20, y: 50, width: 20, height: 20 }),
  };
  Object.assign(page, {
    goto: async () => {}, url: () => 'https://store.youzan.com/v2/order/exportList',
    context: () => context, evaluate: async () => 'official-browser-agent',
    locator: selector => {
      if (selector === '.export-item') return { filter: () => ({
        first: () => ({ waitFor: async () => {} }), count: async () => 1,
        getByRole: () => ({ click: async () => clicks.push('download') }),
      }) };
      if (selector.includes('tel')) return { count: async () => 0 };
      if (selector.startsWith('#slide')) return slider;
      if (selector.startsWith('#bigImg')) return { first: () => ({
        evaluate: async fn => fn({ decode: async () => {}, currentSrc: background }),
      }) };
      throw Error('unexpected selector: ' + selector);
    },
    getByText: () => ({ waitFor: async () => {}, click: async () => {
      clicks.push('get-code');
      if (captchaType === null) return emitSms();
      // Data may arrive before token metadata, as it does in the login bridge test.
      page.emit('response', response(passport + 'get-behavior-captcha-data.json?token=current', {
        code: 0, data: { captchaType, captchaObtainInfoResult: { bigUrl: background, smallUrl: piece, cy: 100 } },
      }));
      page.emit('response', response(passport + 'get-behavior-captcha-token-v2.json', {
        code: 0, data: { token: 'current', randomStr: 'private-random' },
      }));
    } }),
    waitForResponse: predicate => {
      checkPredicate = predicate;
      return new Promise(resolve => { resolveCheck = resolve; });
    },
    mouse: {
      move: async (x, y) => moves.push(['move', x, y]),
      down: async () => moves.push(['down']),
      up: async () => {
        moves.push(['up']);
        const check = response(passport + 'check-behavior-captcha-data.json', {
          code: 0, data: { success: checked },
        }, 'POST');
        assert.equal(checkPredicate(check), true);
        resolveCheck(check);
        if (checked) emitSms();
      },
    },
  });
  return { page, clicks, moves, fetched, background, piece };
}

const action = { kind: 'slider', points: [{ x: 0, y: 0, ms: 0 }, { x: 150, y: 1, ms: 0 }], release_delay_ms: 0 };

test('classification only routes type 1 to processing and preserves type 3', () => {
  for (const type of [1, 3]) {
    assert.deepEqual(classify(response(passport + 'get-behavior-captcha-data.json'),
      { code: 0, data: { captchaType: type } }, false),
    type === 1 ? { captcha_type: 1 } : { status: 'challenge_required' });
  }
  assert.equal(classify(response('https://attacker.example/api/captcha/sms/send.json'), { code: 0 }, true), null);
  assert.equal(classify(response(sms), { code: 0, data: { success: true } }, false).status, 'ticket_missing');
  assert.equal(classify(response(sms, {}, 'GET', 500), { code: 0, data: { success: true } }, true).status, 'send_failed');
});

test('type 1 uses the current login bridge and waits for native SMS confirmation', async () => {
  const f = fixture();
  let calls = 0;
  const result = await send(f.page, input, { verification: async (kind, details) => {
    calls++;
    assert.equal(kind, 'slider');
    assert.deepEqual(details.encoder_input, {
      background: Buffer.from(f.background).toString('base64'), piece: Buffer.from(f.piece).toString('base64'),
      raw_cy: 100, display_width: 280, start_x: 20, start_y: 50, random_string: 'private-random',
    });
    return action;
  } });
  assert.equal(calls, 1);
  assert.equal(result.status, 'sent');
  assert.equal(result.ticket_present, true);
  assert.equal(result.user_agent, 'official-browser-agent');
  assert.equal(result.cookies.length, 1);
  assert.deepEqual(f.fetched, [f.background, f.piece]);
  assert.deepEqual(f.clicks, ['download', 'get-code']);
  assert.deepEqual(f.moves, [['move', 30, 60], ['down'], ['move', 30, 60], ['move', 180, 61], ['up']]);
  assert.deepEqual(f.page.eventNames(), []);
});

test('type 3 stops unchanged without invoking the encoder even if a slider is visible', async () => {
  const f = fixture({ captchaType: 3 });
  const result = await send(f.page, input, { verification: async () => { throw Error('must not encode type 3'); } });
  assert.deepEqual(result, { status: 'challenge_required' });
  assert.deepEqual(f.moves, []);
  assert.deepEqual(f.fetched, []);
  assert.deepEqual(f.page.eventNames(), []);
});

for (const smsResult of ['send_failed', 'ticket_missing', 'account_mismatch', 'none']) {
  test('a passed slider alone does not confirm SMS: ' + smsResult, async t => {
    let tick = 0;
    t.mock.method(Date, 'now', () => tick++ * 60000);
    const f = fixture({ smsResult });
    const result = await send(f.page, input, { verification: async () => action });
    assert.equal(result.status, smsResult === 'none' ? 'verification_timeout' : smsResult);
    assert.equal(result.cookies, undefined);
    assert.deepEqual(f.clicks, ['download', 'get-code']);
  });
}

test('rejected verification stops without sending SMS', async () => {
  const f = fixture({ checked: false });
  assert.deepEqual(await send(f.page, input, { verification: async () => action }), { status: 'verification_rejected' });
  assert.deepEqual(f.page.eventNames(), []);
});

test('encoder failure stops without pointer actions', async () => {
  const f = fixture();
  assert.deepEqual(await send(f.page, input, { verification: async () => { throw Error('private-failure'); } }),
    { status: 'verification_failed' });
  assert.deepEqual(f.moves, []);
  assert.deepEqual(f.page.eventNames(), []);
});

test('SMS without a challenge succeeds without the encoder', async () => {
  const f = fixture({ captchaType: null });
  assert.equal((await send(f.page, input, { verification: async () => { throw Error('unexpected encoder'); } })).status, 'sent');
  assert.deepEqual(f.moves, []);
});
