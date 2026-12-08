// Reuse the merchant page's official SMS component; no login or export creation.
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { classify } = require('./order-sms.cjs');
const { createInteractiveSlider } = require('./interactive-slider.cjs');
const PAGE = 'https://crm.youzan.com/crm/member/customer/manage';
const ACCOUNT = 'https://account.youzan.com';
const PASSPORT = 'https://passport.youzan.com';
const DOMAINS = new Set(['youzan.com', 'www.youzan.com', 'store.youzan.com', 'crm.youzan.com', 'account.youzan.com', 'passport.youzan.com']);

async function mount(page, input) {
  return page.evaluate(({ mobile }) => {
    const chunks = Object.keys(window).filter(key => key.startsWith('webpackChunk') && Array.isArray(window[key]));
    let requireModule;
    for (const key of chunks) {
      window[key].push([[`galaxy-sms-${Date.now()}`], {}, r => { requireModule = r; }]);
      if (requireModule?.m) break;
    }
    if (!requireModule?.m) return 'sdk_unavailable';
    const factories = Object.entries(requireModule.m);
    const component = factories.find(([, f]) => {
      const s = String(f);
      return s.includes('/api/captcha/sms/cache.json') && s.includes('isCheckCaptchaCache');
    });
    if (!component) return 'sdk_unavailable';
    let React, renderer;
    // These are the page's own already installed libraries, not remote scripts.
    for (const [id, factory] of factories) {
      const source = String(factory);
      if (!React && source.includes('useState') && source.includes('createElement') && source.includes('version')) {
        try { const value = requireModule(id); if (typeof value.createElement === 'function' && typeof value.useState === 'function') React = value; } catch {}
      }
      if (!renderer && source.includes('findDOMNode') && source.includes('createPortal')) {
        try { const value = requireModule(id); if (typeof value.render === 'function') renderer = value; } catch {}
      }
      if (React && renderer) break;
    }
    const global = window._global || {};
    if (!global.userInfo?.mobile) return 'sdk_unavailable';
    if (String(global.userInfo?.mobile || '') !== mobile) return 'account_mismatch';
    if (!React || !renderer) return 'sdk_unavailable';
    const Module = requireModule(component[0]);
    if (typeof Module.E !== 'function') return 'sdk_unavailable';
    const container = document.createElement('div'); document.body.appendChild(container);
    renderer.render(React.createElement(Module.E, {
      visible: true, biz: 'trade_export_double_check', bizType: 187,
      operationType: 'CUSTOMER_EXPORT', mobile, countryCode: '+86',
      isCheckCaptchaCache: true, onSuccess() {}, onClose() {},
    }), container);
    return 'mounted';
  }, { mobile: input.mobile });
}

async function mountReady(page, input) {
  const deadline = Date.now() + 15000;
  for (;;) {
    const status = await mount(page, input);
    if (status !== 'sdk_unavailable' || Date.now() >= deadline) return status;
    await new Promise(resolve => setTimeout(resolve, 300));
  }
}

async function send(page, input, { verification } = {}) {
  const slider = createInteractiveSlider();
  let ticketPresent = false, captchaType, sliderAttempted = false, finish;
  const outcome = new Promise(resolve => { finish = resolve; });
  const observations = new Set();
  const requestHook = request => {
    const url = new URL(request.url());
    if (url.origin === ACCOUNT && url.pathname === '/api/captcha/sms/send.json') {
      ticketPresent = !!url.searchParams.get('ticket')?.trim();
      if (!ticketPresent) finish({ status: 'ticket_missing' });
      if (url.searchParams.get('mobile') !== input.mobile) finish({ status: 'account_mismatch' });
    }
  };
  const responseHook = response => {
    const pending = (async () => {
      try {
        const url = new URL(response.url());
        if (![ACCOUNT, PASSPORT].includes(url.origin) || response.request().method() === 'OPTIONS') return;
        await slider.observe(response);
        const result = classify(response, await response.json(), ticketPresent);
        if (result && 'captcha_type' in result) captchaType = result.captcha_type;
        else if (result) finish(result);
      } catch {}
    })().finally(() => observations.delete(pending));
    observations.add(pending);
  };
  page.on('request', requestHook); page.on('response', responseHook);
  try {
    await page.goto('https://www.youzan.com/v4/shop/enter-shop?' + new URLSearchParams({ kdtId: input.shop_id, redirect: PAGE }),
      { waitUntil: 'domcontentloaded', timeout: 45000 });
    const url = new URL(page.url());
    if (url.origin !== 'https://crm.youzan.com' || url.pathname !== new URL(PAGE).pathname) return { status: 'session_unavailable' };
    await page.waitForFunction(() => Object.keys(window).some(k => k.startsWith('webpackChunk')), undefined, { timeout: 15000 });
    const status = await mountReady(page, input);
    if (status !== 'mounted') return { status };
    const button = page.locator('.js-get-identify-code:visible').first();
    await button.waitFor({ state: 'visible', timeout: 10000 });
    await button.click({ timeout: 10000 });
    const deadline = Date.now() + 45000;
    for (;;) {
      const result = await Promise.race([outcome, new Promise(resolve => setTimeout(resolve, 150, null))]);
      if (result) {
        if (result.status !== 'sent') return result;
        return { ...result, cookies: (await page.context().cookies()).filter(c => DOMAINS.has(c.domain.replace(/^\./, ''))),
          user_agent: await page.evaluate(() => navigator.userAgent),
          csrf: await page.evaluate(() => window._global?.csrf_token || '') };
      }
      if (captchaType === 1 && !sliderAttempted && await page.locator('#slideBlockRef:visible').count()) {
        if (!verification) return { status: 'slider_required' };
        sliderAttempted = true;
        if (!await slider.perform({ page, context: page.context(), verification })) return { status: 'verification_rejected' };
      }
      if (Date.now() >= deadline) return { status: 'verification_timeout' };
    }
  } finally {
    page.off('request', requestHook); page.off('response', responseHook);
    await Promise.allSettled([...observations]);
  }
}

async function main() {
  const reader = require('node:readline').createInterface({ input: process.stdin, crlfDelay: Infinity });
  const lines = reader[Symbol.asyncIterator](); let browser, temporary;
  try {
    const input = JSON.parse((await lines.next()).value);
    if (!/^[1-9]\d{0,19}$/.test(input.shop_id) || !/^\d{11}$/.test(input.mobile) || !Array.isArray(input.cookies)) throw Error('Invalid context');
    const { chromium } = require('../../session_research/runtime/node_modules/playwright-core');
    temporary = fs.mkdtempSync(path.join(os.tmpdir(), 'galaxy-customer-sms-'));
    fs.mkdirSync(path.join(temporary, 'config')); fs.mkdirSync(path.join(temporary, 'cache'));
    browser = await chromium.launch({ executablePath: '/usr/bin/chromium', headless: true,
      env: { ...process.env, XDG_CONFIG_HOME: path.join(temporary, 'config'), XDG_CACHE_HOME: path.join(temporary, 'cache') },
      args: ['--no-sandbox', '--disable-dev-shm-usage'] });
    const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, acceptDownloads: false });
    await context.addCookies(input.cookies.filter(c => DOMAINS.has(c.domain.replace(/^\./, ''))));
    await context.route('**/*', async route => {
      const request = route.request(), url = new URL(request.url());
      if (url.origin === ACCOUNT && url.pathname === '/api/captcha/sms/send.json' &&
          (!url.searchParams.get('ticket')?.trim() || url.searchParams.get('mobile') !== input.mobile ||
           url.searchParams.get('biz') !== 'trade_export_double_check' || url.searchParams.get('behaviorBizType') !== '187')) return route.abort();
      const allowedPost = request.method() === 'POST' && url.origin === PASSPORT && url.pathname === '/api/captcha/check-behavior-captcha-data.json';
      if (!['GET', 'HEAD', 'OPTIONS'].includes(request.method()) && !allowedPost) return route.abort();
      if (request.isNavigationRequest() && request.frame() === request.frame().page().mainFrame() &&
          !['https://www.youzan.com', 'https://crm.youzan.com'].includes(url.origin)) return route.abort();
      await route.continue();
    });
    const verification = async (kind, details) => {
      process.stdout.write(JSON.stringify({ event: 'verification_input', kind, ...details }) + '\n');
      const next = await lines.next();
      if (next.done || next.value.length > 32768) throw Error('verification_input_closed');
      const action = JSON.parse(next.value); if (action.kind !== kind) throw Error('verification_input_mismatch'); return action;
    };
    console.log(JSON.stringify(await send(await context.newPage(), input, { verification })));
  } finally {
    await browser?.close(); if (temporary) fs.rmSync(temporary, { recursive: true, force: true });
    reader.close(); process.stdin.pause();
  }
}
if (require.main === module) main().catch(() => { console.log(JSON.stringify({ status: 'browser_failed' })); process.exitCode = 1; });
module.exports = { mount, mountReady, send };
