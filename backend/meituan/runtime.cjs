// Fixed server-owned runtime; no launch arguments supplied by API clients.
const fs = require('node:fs');
const path = require('node:path');
const net = require('node:net');
const { spawn } = require('node:child_process');

const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

async function availablePort() {
  const reservation = net.createServer();
  await new Promise((resolve, reject) => {
    reservation.once('error', reject);
    reservation.listen(0, '127.0.0.1', resolve);
  });
  const port = reservation.address().port;
  await new Promise(resolve => reservation.close(resolve));
  return port;
}

async function openProfile(profile) {
  let chromium;
  for (const directory of ['../browser/node_modules/playwright-core', '../../session_research/runtime/node_modules/playwright-core']) {
    const candidate = path.resolve(__dirname, directory);
    if (fs.existsSync(path.join(candidate, 'package.json'))) {
      chromium = require(candidate).chromium;
      break;
    }
  }
  if (!chromium) throw Error('login_runtime_unavailable');
  const executablePath = ['/usr/sbin/chromium', '/usr/bin/chromium'].find(file => fs.existsSync(file));
  if (!executablePath) throw Error('browser_missing');
  if (typeof profile !== 'string' || !path.isAbsolute(profile)) throw Error('credentials_missing');
  fs.mkdirSync(profile, { recursive: true, mode: 0o700 });
  // Match the verified native browser launch. The nonzero debug port is local
  // only; neither launch flags nor port can be supplied by an API client.
  const port = await availablePort();
  const child = spawn(executablePath, ['--disable-gpu', '--no-first-run', '--no-default-browser-check',
    '--window-size=1280,900', '--remote-debugging-address=127.0.0.1', '--remote-debugging-port=' + port,
    '--user-data-dir=' + profile, 'about:blank'], {
    env: { ...process.env, HOME: profile, XDG_CONFIG_HOME: path.join(profile, 'config'),
      XDG_CACHE_HOME: path.join(profile, 'cache') }, stdio: 'ignore',
  });
  let spawnError, browser, closing;
  child.once('error', () => { spawnError = true; });
  const stopChild = async () => {
    if (child.exitCode !== null || child.signalCode !== null || spawnError) return;
    child.kill('SIGTERM');
    for (let attempt = 0; attempt < 30 && child.exitCode === null && child.signalCode === null; attempt++) await pause(50);
    if (child.exitCode === null && child.signalCode === null) {
      child.kill('SIGKILL');
      await new Promise(resolve => child.once('exit', resolve));
    }
  };
  const close = () => closing ||= (async () => {
    process.removeListener('SIGTERM', terminate);
    process.removeListener('SIGINT', interrupt);
    try { if (browser) await Promise.race([browser.close().catch(() => {}), pause(1500)]); }
    finally { await stopChild(); }
  })();
  const terminate = () => { void close().finally(() => process.exit(143)); };
  const interrupt = () => { void close().finally(() => process.exit(130)); };
  process.once('SIGTERM', terminate);
  process.once('SIGINT', interrupt);
  try {
    let ready = false;
    for (let attempt = 0; attempt < 80; attempt++) {
      if (spawnError || child.exitCode !== null || child.signalCode !== null) throw Error('browser_missing');
      try {
        const response = await fetch('http://127.0.0.1:' + port + '/json/version', { signal: AbortSignal.timeout(500) });
        if (response.ok) { ready = true; break; }
      } catch {}
      await pause(250);
    }
    if (!ready) throw Error('browser_missing');
    browser = await chromium.connectOverCDP('http://127.0.0.1:' + port, { timeout: 15000 });
    const context = browser.contexts()[0];
    if (!context) throw Error('browser_missing');
    // The adapter owns both the native process and CDP connection. Cancellation
    // and normal completion must release the same profile before another job.
    context.close = close;
    return context;
  } catch {
    await close();
    throw Error('browser_missing');
  }
}

module.exports = { openProfile };
