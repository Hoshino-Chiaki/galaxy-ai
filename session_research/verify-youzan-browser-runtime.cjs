// Read-only browser-runtime check, followed by migration of the same account's exported cookies.
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('./runtime/node_modules/playwright-core');
(async () => {
  const profile = process.argv[2];
  const statePath = path.join(profile, 'restore-state.json');
  const state = JSON.parse(fs.readFileSync(statePath, 'utf8'));
  const context = await chromium.launchPersistentContext(profile, {
    executablePath: '/usr/sbin/chromium', headless: false, viewport: { width: 1280, height: 900 },
  });
  try {
    const expected = state.cookies.filter(c => ['dfp', 'yz_fp_hash'].includes(c.name));
    let cookies = await context.cookies();
    const matches = () => expected.every(c => cookies.some(k => k.name === c.name && k.domain === c.domain && k.value === c.value));
    const migrated = !matches();
    if (migrated) {
      await context.addCookies(state.cookies.filter(c => c.expires <= 0 || c.expires > Date.now() / 1000));
      cookies = await context.cookies();
    }
    if (expected.length !== 2 || !matches()) throw Error('original fingerprint cookies unavailable');
    const page = context.pages()[0] || await context.newPage();
    const runtime = await page.evaluate(() => ({ user_agent: navigator.userAgent,
      language: navigator.language, viewport: { width: innerWidth, height: innerHeight } }));
    console.log(JSON.stringify({ original_fingerprint_cookies_recovered: true,
      cookies_imported_from_same_account_export: migrated, ...runtime }));
  } finally { await context.close(); }
  fs.unlinkSync(statePath);
})().catch(error => { console.error(error.name); process.exitCode = 1; });
