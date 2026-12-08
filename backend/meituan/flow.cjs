const LOGIN_URL = 'https://waimaie.meituan.com/new_fe/login_gw#/login';
const MERCHANT_ORIGIN = 'https://shangoue.meituan.com';
const belongs = host => host === 'meituan.com' || host.endsWith('.meituan.com') ||
  host === 'sankuai.com' || host.endsWith('.sankuai.com');
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

async function resetChannel(context) {
  const state = await context.storageState();
  const page = context.pages()[0] || await context.newPage();
  const cdp = await context.newCDPSession(page);
  try {
    const origins = new Set(['https://waimaie.meituan.com', MERCHANT_ORIGIN,
      'https://epassport.meituan.com', 'https://passport.meituan.com', 'https://verify.meituan.com']);
    for (const item of state.origins) if (belongs(new URL(item.origin).hostname)) origins.add(item.origin);
    for (const origin of origins) await cdp.send('Storage.clearDataForOrigin', { origin, storageTypes: 'all' });
    await context.clearCookies({ domain: /(^|\.)(meituan\.com|sankuai\.com)$/ });
    for (const tab of context.pages()) {
      if (belongs(new URL(tab.url()).hostname)) await tab.evaluate(() => sessionStorage.clear()).catch(() => {});
    }
  } finally { await cdp.detach(); }
}

async function confirmSession(context) {
  const cookies = await context.cookies(MERCHANT_ORIGIN);
  if (!cookies.some(c => c.name === 'token' && c.value) || !cookies.some(c => c.name === 'bsid' && c.value)) return false;
  try {
    const response = await context.request.get(MERCHANT_ORIGIN + '/v2/logon/history/self?ignoreSetRouterProxy=true', {
      timeout: 10000, maxRedirects: 0, headers: { Referer: MERCHANT_ORIGIN + '/' },
    });
    try {
      if (response.status() !== 200) return false;
      const value = await response.json();
      // loginStatus describes a device-history record, not whether this
      // authenticated merchant request succeeded (valid sessions can return 0).
      return value?.code === 0;
    } finally { await response.dispose(); }
  } catch { return false; }
}

async function handoff(context, page) {
  const cookies = new Map((await context.cookies(LOGIN_URL)).map(cookie => [cookie.name, cookie.value]));
  const names = ['token', 'acctId', 'region_version', 'wmPoiId', 'bsid', 'device_uuid'];
  if (!names.every(name => cookies.get(name))) return false;
  const url = new URL('/v2/logon/setToken', MERCHANT_ORIGIN);
  for (const name of names) url.searchParams.set(name, cookies.get(name));
  try { await page.goto(url.href, { waitUntil: 'domcontentloaded', timeout: 30000 }); }
  catch (error) { if (!/interrupted by another navigation|net::ERR_ABORTED/.test(error.message)) throw error; }
  return true;
}

async function credentials(context) {
  const state = await context.storageState();
  const storage_state = {
    cookies: state.cookies.filter(cookie => belongs(cookie.domain.replace(/^\./, ''))),
    origins: state.origins.filter(item => belongs(new URL(item.origin).hostname)),
  };
  const session_storage = [];
  for (const page of context.pages()) {
    if (belongs(new URL(page.url()).hostname)) {
      const values = await page.evaluate(() => Object.fromEntries(Object.entries(sessionStorage)));
      session_storage.push({ origin: new URL(page.url()).origin, values });
    }
  }
  const expirations = (await context.cookies(MERCHANT_ORIGIN))
    .filter(cookie => ['token', 'bsid'].includes(cookie.name) && cookie.expires > 0).map(cookie => cookie.expires);
  return { storage_state, session_storage, expires_at: expirations.length ? Math.min(...expirations) : null };
}

// Use the official page's initialized slider and its own automatic submission.
// Keep one press and one release, with the denser moves verified in the research.
async function dragSlider(page, frame, options = {}) {
  await page.bringToFront();
  const geometry = await frame.evaluate(() => {
    const slider = window.seed?.slider?.initModule;
    if (!slider?.drag?.isConnected) return null;
    slider.maxContainer.scrollIntoView({ block: 'center', inline: 'center' });
    const drag = slider.drag.getBoundingClientRect(), track = slider.maxContainer.getBoundingClientRect();
    const hit = document.elementFromPoint(drag.x + drag.width / 2, drag.y + drag.height / 2);
    return { drag: { x: drag.x, y: drag.y, width: drag.width, height: drag.height },
      track: { width: track.width }, width: innerWidth, height: innerHeight,
      init_timestamp: Number(slider.initTimeStamp), measured_at: Date.now(), focus: document.hasFocus(),
      visible: document.visibilityState === 'visible', hit: !!hit && (hit === slider.drag || slider.drag.contains(hit)) };
  });
  if (!geometry || !geometry.visible || !geometry.hit) throw Error('login_unconfirmed');
  const d = geometry.drag;
  // CDP input coordinates belong to the top-level viewport. Resolve the iframe
  // element there instead of reusing coordinates from an out-of-process frame.
  let offset = { x: 0, y: 0 };
  if (frame !== page.mainFrame()) {
    const element = await frame.frameElement();
    const box = await element.boundingBox();
    if (!box) throw Error('login_unconfirmed');
    const border = await element.evaluate(e => ({ x: e.clientLeft, y: e.clientTop }));
    offset = { x: box.x + border.x, y: box.y + border.y };
  }
  const start = { x: offset.x + d.x + d.width * (.4 + Math.random() * .2),
    y: offset.y + d.y + d.height * (.4 + Math.random() * .2) };
  const endX = start.x + geometry.track.width - d.width + 1;
  const viewport = page.viewportSize() || await page.evaluate(() => ({ width: innerWidth, height: innerHeight }));
  if (d.width <= 0 || d.height <= 0 || geometry.track.width <= d.width ||
      start.x < 0 || start.y < 0 || endX >= viewport.width || start.y >= viewport.height) throw Error('login_unconfirmed');
  const cdp = await page.context().newCDPSession(page);
  const mouse = (type, x, y, pressed) => cdp.send('Input.dispatchMouseEvent', {
    type, x, y, button: type === 'mouseMoved' ? 'none' : 'left', buttons: pressed ? 1 : 0,
    ...(type === 'mouseMoved' ? {} : { clickCount: 1 }),
  });
  let pressed = false;
  try {
    await mouse('mouseMoved', start.x, start.y, false);
    await sleep(200);
    await mouse('mousePressed', start.x, start.y, true);
    pressed = true;
    const pressedAt = Date.now();
    const steps = (48 + Math.floor(Math.random() * 17)) * 3;
    const duration = 1100 + Math.random() * 400;
    const pause = options.sleep || sleep;
    for (let i = 1; i <= steps; i++) {
      const u = i / steps, fraction = u * u * (3 - 2 * u);
      const x = start.x + (endX - start.x) * fraction;
      const y = start.y + (i === steps ? 0 : (Math.random() - .5) * 1.5);
      await pause(duration / steps);
      await mouse('mouseMoved', x, y, true);
    }
    await mouse('mouseReleased', endX, start.y, false);
    pressed = false;
    const releasedAt = Date.now();
    // Read only after release: no screenshot, evaluation or extra mouse action
    // is inserted into the held drag sequence.
    const observed = await frame.evaluate(() => {
      const slider = window.seed?.slider?.initModule;
      const data = slider?.data;
      const points = Array.isArray(data?.trajectory) ? data.trajectory.flatMap(t => Array.isArray(t?.point) ? t.point : []) : [];
      const env = data?.env || {};
      const numeric = value => typeof value === 'number' && Number.isFinite(value) ? value : null;
      const pair = value => Array.isArray(value) ? value.slice(0, 2).map(numeric) : null;
      const timestamps = points.map(p => numeric(p?.[3])).filter(t => t !== null);
      return { init_timestamp: numeric(slider?.initTimeStamp), actual_move: numeric(slider?.actualMove),
        point_count: points.length, recorded_hold_ms: timestamps.length > 1 ? timestamps.at(-1) - timestamps[0] : null,
        zone: pair(env.zone), client: pair(env.client), timestamps: pair(env.Timestamp), count: numeric(env.count),
        timeout: numeric(env.timeout), type: numeric(env.Type), return: numeric(env.Return) };
    }).catch(() => null);
    return { multiplier: 3, requested_moves: steps, planned_duration_ms: Math.round(duration),
      dispatched_hold_ms: releasedAt - pressedAt, geometry, top_viewport: viewport,
      iframe_offset: offset, observed };
  } finally {
    if (pressed) await mouse('mouseReleased', endX, start.y, false).catch(() => {});
    await cdp.detach();
  }
}

function observeResponse(state, url, body, postData = '') {
  const endpoint = new URL(url);
  if (endpoint.hostname === 'epassport.meituan.com' && /^\/gw\/login\/(password|mobile)$/.test(endpoint.pathname)) {
    if (body?.status?.code === 0 && body?.data?.accessToken) state.loginIssued = true;
    else if (!body?.data?.needVerify) {
      if (endpoint.pathname.endsWith('/mobile')) state.rejectedCodes++;
      else state.failure = 'login_rejected';
    }
  }
  if (endpoint.hostname === 'epassport.meituan.com' && endpoint.pathname === '/gw/login/sendSmsCode') {
    if (body?.status?.code === 0 && !body?.data?.needVerify) state.smsSent = true;
    else if (!body?.data?.needVerify) state.failure = 'sms_send_failed';
  }
  if (endpoint.hostname !== 'verify.meituan.com' || !/^\/v2\/ext_api\/[A-Za-z0-9_]{1,64}\/(info|verify)$/.test(endpoint.pathname)) return;
  if (endpoint.pathname === '/v2/ext_api/merchantloginverify/info' && body?.status === 1) state.smsSent = true;
  if (endpoint.pathname.endsWith('/verify') && body?.status === 0) {
    if (new URLSearchParams(postData).has('behavior')) state.failure = 'slider_rejected';
    else state.rejectedCodes++;
  }
  if (endpoint.pathname.endsWith('/info') && body?.status === 0 && String(body?.error?.code) !== '121060') state.failure = 'sms_send_failed';
}

module.exports = { LOGIN_URL, MERCHANT_ORIGIN, belongs, sleep, resetChannel, confirmSession, handoff, credentials,
  dragSlider, observeResponse };
