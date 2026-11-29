const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { createInteractiveSlider } = require('./interactive-slider.cjs');
const PAGE = 'https://store.youzan.com/v2/order/exportList';
const ACCOUNT = 'https://account.youzan.com';
const PASSPORT = 'https://passport.youzan.com';
const COOKIE_DOMAINS = new Set(['youzan.com', 'www.youzan.com', 'store.youzan.com', 'account.youzan.com', 'passport.youzan.com']);

function classify(response, body, ticketPresent) {
  const url = new URL(response.url());
  if (url.origin === PASSPORT && url.pathname === '/api/captcha/get-behavior-captcha-data.json' && body.code === 0) {
    if (body.data?.captchaType === 1) return { captcha_type: 1 };
    if (body.data?.captchaType === 3) return { status: 'challenge_required' };
  }
  if (url.origin !== ACCOUNT || url.pathname !== '/api/captcha/sms/send.json') return null;
  if (!ticketPresent) return { status: 'ticket_missing' };
  if (response.status() === 200 && body.code === 0 && body.data?.success === true) return { status: 'sent', ticket_present: true };
  return { status: 'send_failed', upstream_code: typeof body.code === 'number' ? body.code : null };
}

async function send(page, input, { verification } = {}) {
  const slider = createInteractiveSlider();
  let captchaType;
  let sliderAttempted = false;
  const observations = new Set();
  let finish;
  const outcome = new Promise(resolve => { finish = resolve; });
  let ticketPresent = false;
  const requestHook = request => {
    const url = new URL(request.url());
    if (url.origin === ACCOUNT && url.pathname === '/api/captcha/sms/send.json') {
      ticketPresent = !!url.searchParams.get('ticket')?.trim();
      if (!ticketPresent) finish({ status: 'ticket_missing' });
      if (url.searchParams.get('mobile') !== input.mobile) finish({ status: 'account_mismatch' });
    }
  };
  const responseHook = response => {
    const observation = (async () => {
      try {
        const url = new URL(response.url());
        if (url.origin !== ACCOUNT && url.origin !== PASSPORT) return;
        if (response.request().method() === 'OPTIONS') return;
        await slider.observe(response);
        const result = classify(response, await response.json(), ticketPresent);
        if (result && 'captcha_type' in result) captchaType = result.captcha_type;
        else if (result) finish(result);
      } catch { /* Only confirmed JSON responses change the outcome. */ }
    })().finally(() => observations.delete(observation));
    observations.add(observation);
  };
  page.on('request', requestHook);
  page.on('response', responseHook);
  try {
    await page.goto('https://www.youzan.com/v4/shop/enter-shop?' + new URLSearchParams({ kdtId: input.shop_id, redirect: PAGE }), { waitUntil: 'domcontentloaded', timeout: 45000 });
    const target = new URL(page.url());
    if (target.origin !== new URL(PAGE).origin || target.pathname !== '/v2/order/exportList') return { status: 'session_unavailable' };
    // Open only an existing task. This adapter never creates an export or logs in.
    const row = page.locator('.export-item').filter({ hasText: input.created_at_label });
    await row.first().waitFor({ state: 'visible', timeout: 15000 });
    if (await row.count() !== 1) return { status: 'task_ambiguous' };
    await row.getByRole('button', { name: '下载自定义报表：商品维度', exact: true }).click({ timeout: 10000 });
    const sendButton = page.getByText('获取验证码', { exact: true });
    await sendButton.waitFor({ state: 'visible', timeout: 10000 });
    const phones = page.locator('input[type="tel"]:visible');
    if (await phones.count() === 1 && !(await phones.inputValue())) await phones.fill(input.mobile);
    await sendButton.click({ timeout: 10000 });
    const deadline = Date.now() + 45000;
    for (;;) {
      const result = await Promise.race([outcome, new Promise(resolve => setTimeout(resolve, 150, null))]);
      if (result) {
        if (result.status !== 'sent') return result;
        return { ...result, cookies: (await page.context().cookies()).filter(cookie => COOKIE_DOMAINS.has(cookie.domain.replace(/^\./, ''))),
          user_agent: await page.evaluate(() => navigator.userAgent) };
      }
      if (captchaType === 1 && !sliderAttempted && await page.locator('#slideBlockRef:visible').count()) {
        if (!verification) return { status: 'slider_required' };
        sliderAttempted = true;
        try {
          if (!await slider.perform({ page, context: page.context(), verification })) return { status: 'verification_rejected' };
        } catch { return { status: 'verification_failed' }; }
        // The native SDK continues with its fresh ticket; never submit a login request
        // or replay SMS here. Only the SMS response above confirms that it was sent.
        continue;
      }
      if (Date.now() >= deadline) return { status: 'verification_timeout' };
    }
  } finally {
    page.off('request', requestHook);
    page.off('response', responseHook);
    await Promise.allSettled([...observations]);
  }
}

async function main() {
  // Use the login adapter's private JSON-lines protocol for encoder actions.
  const reader = require('node:readline').createInterface({ input: process.stdin });
  const lines = reader[Symbol.asyncIterator]();
  let browser;
  let temporary;
  try {
    const first = await lines.next();
    const input = JSON.parse(first.value);
    if (!/^\d{1,24}$/.test(input.shop_id) || !/^\d{11}$/.test(input.mobile) || typeof input.created_at_label !== 'string' || !/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(input.created_at_label) || !Array.isArray(input.cookies)) throw Error('Invalid private context');
    const { chromium } = require('../../session_research/runtime/node_modules/playwright-core');
    temporary = fs.mkdtempSync(path.join(os.tmpdir(), 'galaxy-order-sdk-'));
    fs.mkdirSync(path.join(temporary, 'config'));fs.mkdirSync(path.join(temporary, 'cache'));
    browser = await chromium.launch({ env: { ...process.env, XDG_CONFIG_HOME: path.join(temporary, 'config'), XDG_CACHE_HOME: path.join(temporary, 'cache') }, executablePath: '/usr/bin/chromium', headless: true, args: ['--no-sandbox', '--disable-dev-shm-usage'] });
    const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, acceptDownloads: false });
    await context.addCookies(input.cookies.filter(cookie => COOKIE_DOMAINS.has(cookie.domain.replace(/^\./, ''))));
    // Disallow business writes. Only the site's own CAPTCHA SDK may POST to its verification endpoint.
    await context.route('**/*', async route => {
      const request = route.request(), url = new URL(request.url());
      if (url.origin === ACCOUNT && url.pathname === '/api/captcha/sms/send.json'
          && (!url.searchParams.get('ticket')?.trim() || url.searchParams.get('mobile') !== input.mobile)) return route.abort();
      const allowedPost = request.method() === 'POST' && url.origin === PASSPORT && url.pathname === '/api/captcha/check-behavior-captcha-data.json';
      if (!['GET', 'HEAD', 'OPTIONS'].includes(request.method()) && !allowedPost) return route.abort();
      if (request.isNavigationRequest() && request.frame() === request.frame().page().mainFrame()
          && !['https://www.youzan.com', 'https://store.youzan.com'].includes(url.origin)) return route.abort();
      await route.continue();
    });
    const verification = async (kind, details) => {
      process.stdout.write(JSON.stringify({ event: 'verification_input', kind, ...details }) + '\n');
      const next = await lines.next();
      if (next.done || next.value.length > 32768) throw Error('verification_input_closed');
      const action = JSON.parse(next.value);
      if (action.kind !== kind) throw Error('unexpected_verification_action');
      return action;
    };
    const result = await send(await context.newPage(), input, { verification });
    console.log(JSON.stringify(result));
  } finally {
    await browser?.close();
    if (temporary) fs.rmSync(temporary, { recursive: true, force: true });
    reader.close();
    process.stdin.pause();
  }
}
if (require.main === module) main().catch(() => { console.log(JSON.stringify({ status: 'browser_failed' })); process.exitCode = 1; });
module.exports = { classify, send };
