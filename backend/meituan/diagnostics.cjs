// Keep only the last attempt's non-secret measurements inside its private profile.
const fs = require('node:fs');
const path = require('node:path');
const { randomUUID } = require('node:crypto');

const code = value => typeof value === 'number' && Number.isFinite(value) ? value :
  typeof value === 'string' && /^[A-Za-z0-9_-]{1,32}$/.test(value) ? value : null;

function createDiagnostics(profile) {
  const data = { schema_version: 1, started_at: Date.now(), browser: null, responses: [], drags: [] };
  return {
    environment(value) {
      data.browser = { user_agent: String(value.userAgent || '').slice(0, 256),
        platform: String(value.platform || '').slice(0, 32), language: String(value.language || '').slice(0, 32),
        timezone: String(value.timezone || '').slice(0, 64), webdriver: value.webdriver === true,
        viewport: Array.isArray(value.viewport) ? value.viewport.slice(0, 2).map(Number) : null };
    },
    response(url, body, postData, headers = {}) {
      const endpoint = new URL(url);
      if (!['epassport.meituan.com', 'verify.meituan.com'].includes(endpoint.hostname)) return;
      const form = new URLSearchParams(postData || '');
      const h = Object.fromEntries(Object.entries(headers).map(([name, value]) => [name.toLowerCase(), value]));
      const signature = h.mtgsig || endpoint.searchParams.get('mtgsig');
      let parsedSignature;
      try { parsedSignature = JSON.parse(signature); } catch {}
      const signatureKeys = parsedSignature && typeof parsedSignature === 'object' && !Array.isArray(parsedSignature)
        ? Object.keys(parsedSignature).filter(name => /^(a(?:1|2|3|5|6|8|9|10)|d1|x0)$/.test(name)).sort() : [];
      // JSON login bodies are not URL-encoded forms. Never log their parsed
      // "keys", which could otherwise contain the entire password request.
      const formFields = form.has('behavior') ? Object.fromEntries([...form.entries()]
        .filter(([name]) => /^[A-Za-z0-9_]{1,64}$/.test(name)).map(([name, value]) => [name, { length: value.length }])) : null;
      data.responses.push({ at: Date.now(), host: endpoint.hostname, path: endpoint.pathname,
        status: code(typeof body?.status === 'object' ? body?.status?.code : body?.status),
        error_code: code(body?.error?.code), action: ['merchantlogin', 'merchantloginverify'].includes(body?.data?.action) ? body.data.action : null,
        challenge_type: code(body?.data?.type), verify_type: ['SMS', 'SLIDER'].includes(body?.data?.needVerify?.verifyType) ? body.data.needVerify.verifyType : null,
        has_behavior: form.has('behavior'), behavior_length: form.has('behavior') ? form.get('behavior').length : null,
        form_fields: formFields,
        mtgsig: { present: !!signature, location: h.mtgsig ? 'header' : signature ? 'query' : null,
          length: signature ? signature.length : null, fields: signatureKeys,
          version: typeof parsedSignature?.a1 === 'string' && /^\d+(\.\d+){1,3}$/.test(parsedSignature.a1) ? parsedSignature.a1 : null },
        authentication_headers: Object.fromEntries(['authencation', 'authentication', 'authorization'].map(name =>
          [name, { present: !!h[name], length: h[name] ? h[name].length : null }])) });
      if (data.responses.length > 40) data.responses.shift();
    },
    drag(value) { if (data.drags.length < 3) data.drags.push(value); },
    finish(result) {
      data.finished_at = Date.now(); data.result = result;
      let temporary;
      try {
        const file = path.join(profile, '.meituan-login-diagnostic.json');
        temporary = file + '.' + randomUUID() + '.tmp';
        fs.writeFileSync(temporary, JSON.stringify(data), { mode: 0o600, flag: 'wx' });
        fs.renameSync(temporary, file);
      } catch { /* Diagnostics must never change a login result. */ }
      finally { if (temporary) { try { fs.unlinkSync(temporary); } catch {} } }
    },
  };
}

module.exports = { createDiagnostics };
