// Managed JSON-lines login worker. Credentials and human input arrive on stdin.
const path = require('node:path');
const readline = require('node:readline');
const { openProfile } = require('./runtime.cjs');
const { createDiagnostics } = require('./diagnostics.cjs');
const { LOGIN_URL, belongs, sleep, resetChannel, confirmSession, handoff, credentials, dragSlider, observeResponse } = require('./flow.cjs');

const emit = value => process.stdout.write(JSON.stringify(value) + '\n');
const lines = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
const input = lines[Symbol.asyncIterator]();
async function read() {
  const line = await input.next();
  if (line.done || line.value.length > 8192) throw Error('verification_expired');
  return JSON.parse(line.value);
}
async function ask(kind, rejected = false) {
  emit({ event: 'verification_input', kind, rejected });
  const action = await read();
  if (action.kind !== kind || (kind === 'code' && !/^[0-9]{6}$/.test(action.code))) throw Error('verification_expired');
  return action;
}

async function visible(frame, selector) {
  for (const element of await frame.locator(selector).all()) if (await element.isVisible()) return element;
  return null;
}
async function button(frame, id, pattern) {
  const element = await visible(frame, id);
  if (element) return element;
  for (const candidate of await frame.getByText(pattern, { exact: true }).all()) {
    if (await candidate.isVisible() && await candidate.isEnabled()) return candidate;
  }
  return null;
}

async function run(config, diagnostic) {
  const smsLogin = config?.login_method === 'sms';
  if (!config || typeof config.account !== 'string' || !config.account || typeof config.password !== 'string' ||
      (!smsLogin && !config.password) || (smsLogin && !/^1[0-9]{10}$/.test(config.account)) ||
      typeof config.profile !== 'string' || !path.isAbsolute(config.profile)) throw Error('credentials_missing');
  const context = await openProfile(config.profile);
  const state = { loginIssued: false, smsSent: false, rejectedCodes: 0, failure: null };
  const observations = new Set();
  try {
    emit({ event: 'browser_ready' });
    if (config.reset_account) {
      await resetChannel(context);
      emit({ event: 'channel_state_reset' });
    }
    if (await confirmSession(context)) return await credentials(context);
    const page = context.pages()[0] || await context.newPage();
    // Close restored tabs so their account activity cannot affect this login task.
    for (const tab of context.pages()) if (tab !== page) await tab.close();
    context.on('response', response => {
      const url = new URL(response.url());
      if (!['epassport.meituan.com', 'verify.meituan.com'].includes(url.hostname) ||
          !/\/gw\/login\/(password|mobile|sendSmsCode)$|\/v2\/ext_api\//.test(url.pathname)) return;
      const task = response.json().then(body => {
        const postData = response.request().postData() || '';
        observeResponse(state, response.url(), body, postData);
        diagnostic.response(response.url(), body, postData, response.request().headers());
      }).catch(() => {}).finally(() => observations.delete(task));
      observations.add(task);
    });
    await page.goto(LOGIN_URL, { waitUntil: 'domcontentloaded', timeout: 30000 });
    let ready = false;
    for (let attempt = 0; attempt < 80; attempt++) {
      if (smsLogin ? await visible(page.mainFrame(), '#phone') :
          await visible(page.mainFrame(), '#login') && await visible(page.mainFrame(), '#password')) { ready = true; break; }
      const tab = await button(page.mainFrame(), smsLogin ? '.ep-sms-login-tab' : '.ep-password-login-tab',
        smsLogin ? /^验证码登录$/ : /^账号登录$/);
      if (tab) await tab.click();
      await sleep(250);
    }
    if (!ready) {
      if (await confirmSession(context)) return await credentials(context);
      throw Error('login_unconfirmed');
    }
    try {
      await page.waitForFunction(() => typeof window.H5guard?.sign === 'function' && typeof window.YodaSeed === 'function',
        null, { timeout: 30000 });
    } catch { throw Error('official_sdk_unavailable'); }
    diagnostic.environment(await page.evaluate(() => ({ userAgent: navigator.userAgent, webdriver: navigator.webdriver,
      platform: navigator.platform, language: navigator.language, viewport: [innerWidth, innerHeight],
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone })));
    const checkbox = page.locator('#checkbox');
    if (await checkbox.count() && !(await checkbox.isChecked())) {
      if (config.accept_terms !== true) throw Error('terms_required');
      // The official form may visually hide the input behind its custom label.
      if (await checkbox.isVisible()) await checkbox.check();
      else await checkbox.evaluate(element => element.click());
      if (!(await checkbox.isChecked())) throw Error('terms_required');
    }
    if (smsLogin) await page.locator('#phone').fill(config.account);
    else {
      await page.locator('#login').fill(config.account);
      await page.locator('#password').fill(config.password);
    }
    emit({ event: 'form_ready' });
    if (!smsLogin) {
      const submit = page.locator('button[type=submit]').filter({ hasText: /^\s*登录\s*$/ });
      await submit.click({ timeout: 10000 });
    }
    const dragged = new Map();
    const waiting = new Map();
    let sliderCount = 0, sendAuthorized = false, codeAttempts = 0, codeSubmitted = false;
    let handledRejections = 0, handoffDone = false, nextProbe = 0, activityDeadline = Date.now() + 90000;
    while (Date.now() < activityDeadline) {
      if (state.failure) throw Error(state.failure);
      if (state.loginIssued && Date.now() >= nextProbe) {
        emit({ event: 'session_check' });
        if (await confirmSession(context)) return await credentials(context);
        if (!handoffDone) handoffDone = await handoff(context, page);
        if (await confirmSession(context)) return await credentials(context);
        nextProbe = Date.now() + 2000;
      }
      for (const frame of page.frames()) {
        let slider;
        try {
          slider = await frame.evaluate(() => {
            const s = window.seed?.slider?.initModule;
            if (!s?.drag?.isConnected || !s.drag.getBoundingClientRect().width ||
                getComputedStyle(s.maxContainer).visibility === 'hidden' || !s.maxContainer.getBoundingClientRect().height) return null;
            return { id: String(s.initTimeStamp) + ':' + String(s.config?.requestCode || ''),
              age_ms: Date.now() - Number(s.initTimeStamp) };
          });
        } catch { continue; }
        if (slider && dragged.get(frame) !== slider.id) {
          if (waiting.get(frame) !== slider.id) {
            waiting.set(frame, slider.id);
            emit({ event: 'slider_running' });
          }
          if (!Number.isFinite(slider.age_ms) || slider.age_ms < 0) throw Error('login_unconfirmed');
          if (++sliderCount > 3) throw Error('slider_rejected');
          dragged.set(frame, slider.id);
          diagnostic.drag(await dragSlider(page, frame));
          activityDeadline = Date.now() + 90000;
          continue;
        }
        const codeInput = await visible(frame, '#yodaVerification, input[autocomplete="one-time-code"], input[placeholder*="验证码"]');
        if (!codeInput) continue;
        if (!state.smsSent && !sendAuthorized) {
          const send = await button(frame, '#yodaSmsCodeBtn', /^(获取验证码|发送验证码|获取短信验证码|发送短信验证码)$/);
          if (send) {
            await ask('send');
            sendAuthorized = true;
            activityDeadline = Date.now() + 90000;
            await send.click();
            continue;
          }
        }
        if (state.smsSent && (!codeSubmitted || state.rejectedCodes > handledRejections)) {
          if (++codeAttempts > 3) throw Error('sms_code_rejected');
          emit({ event: 'sms_sent' });
          const action = await ask('code', state.rejectedCodes > 0);
          handledRejections = state.rejectedCodes;
          codeSubmitted = true;
          activityDeadline = Date.now() + 90000;
          await codeInput.fill(action.code);
          const verify = await button(frame, '#yodaSubmit', /^(验证|确认|下一步|提交|登录)$/);
          if (!verify) throw Error('login_unconfirmed');
          await verify.click();
        }
      }
      await sleep(150);
    }
    throw Error('timeout');
  } finally {
    await context.close();
    await Promise.allSettled([...observations]);
  }
}

const errors = new Set(['credentials_missing', 'terms_required', 'verification_expired', 'login_runtime_unavailable',
  'browser_missing', 'official_sdk_unavailable', 'login_unconfirmed', 'slider_rejected', 'sms_send_failed', 'sms_code_rejected', 'login_rejected', 'timeout']);
(async () => {
  let diagnostic, outcome = 'browser_or_adapter_error';
  try {
    const config = await read();
    diagnostic = createDiagnostics(config.profile);
    const result = await run(config, diagnostic);
    outcome = 'success';
    emit({ event: 'managed_credentials', ...result });
    emit({ result: 'success', authenticated: true });
  } catch (error) {
    outcome = errors.has(error.message) ? error.message : 'browser_or_adapter_error';
    emit({ result: outcome, authenticated: false });
    process.exitCode = 1;
  } finally { diagnostic?.finish(outcome); lines.close(); }
})();
