// Fixed merchant endpoints only. Signing is performed by the current official SDK.
const { openProfile } = require('./runtime.cjs');
const { confirmSession, MERCHANT_ORIGIN, belongs } = require('./flow.cjs');
const { randomUUID } = require('node:crypto');

const PAGE = MERCHANT_ORIGIN + '/page/manageAnalysis/pc?ignoreSetRouterProxy=true';
const BASE = '/igate/recoanalysis/';
const REPORTS = { 'trade-export': 'daySgBusinessAnalysisDetail', 'order-export': 'commodityData' };
const compactDate = value => value.replaceAll('-', '');
const clean = value => Array.isArray(value) ? value.map(clean) : value && typeof value === 'object'
  ? Object.fromEntries(Object.entries(value).filter(([key]) => !/password|cookie|token|mtgsig|authorization|fileUrl|^headers$/i.test(key))
    .map(([key, item]) => [key, clean(item)])) : value;

function taskInfo(row) {
  let params = {};
  try { params = typeof row.params === 'string' ? JSON.parse(row.params) : row.params || {}; } catch {}
  return { task_key: row.cacheKey, report_type: params.reportType, begin_date: params.fromDate,
    end_date: params.toDate, status: row.status, ready: row.status === 1 && !!row.fileUrl,
    filename: String(row.fileName || '').slice(0, 240), created_at: row.fileCtime,
    indexes: params.selectIndex || [] };
}

async function run(config) {
  if (!config || !['today', 'history', ...Object.keys(REPORTS)].includes(config.name)) throw Error('invalid_input');
  const context = await openProfile(config.profile);
  try {
    if (!(await confirmSession(context))) {
      // Session cookies may disappear when Chromium exits. Restore only the
      // encrypted, server-selected Meituan snapshot belonging to this account.
      const saved = config.session;
      const state = saved?.storage_state;
      if (Array.isArray(state?.cookies)) await context.addCookies(state.cookies.filter(cookie =>
        typeof cookie.domain === 'string' && belongs(cookie.domain.replace(/^\./, ''))));
      await context.addInitScript(({ origins, sessions }) => {
        const local = origins.find(item => item.origin === location.origin);
        if (local) for (const item of local.localStorage || []) localStorage.setItem(item.name, item.value);
        const session = sessions.find(item => item.origin === location.origin);
        if (session) for (const [key, value] of Object.entries(session.values || {})) sessionStorage.setItem(key, value);
      }, { origins: (state?.origins || []).filter(item => belongs(new URL(item.origin).hostname)),
           sessions: (saved?.session_storage || []).filter(item => belongs(new URL(item.origin).hostname)) });
      if (!(await confirmSession(context))) throw Error('meituan_login_required');
    }
    const page = context.pages()[0] || await context.newPage();
    for (const tab of context.pages()) if (tab !== page) await tab.close();
    await page.goto(PAGE, { waitUntil: 'domcontentloaded', timeout: 45000 });
    await page.waitForFunction(() => typeof window.H5guard?.sign === 'function', null, { timeout: 30000 });
    if (new URL(page.url()).hostname !== 'shangoue.meituan.com') throw Error('meituan_login_required');
    const cookies = new Map((await context.cookies(MERCHANT_ORIGIN)).map(c => [c.name, c.value]));
    const acctId = cookies.get('acctId'), wmPoiId = cookies.get('wmPoiId');
    if (!/^\d+$/.test(acctId || '') || !/^(?:-1|\d+)$/.test(wmPoiId || '')) throw Error('meituan_scope_unavailable');
    const scope = { acctId, wmPoiId, source: 0 };
    const input = config.input || {};
    const request = async (endpoint, params, method = 'GET') => page.evaluate(async ({ endpoint, params, method }) => {
      const url = new URL(endpoint, location.origin);
      url.searchParams.set('yodaReady', 'h5'); url.searchParams.set('csecplatform', '4'); url.searchParams.set('csecversion', '4.3.0');
      if (method === 'GET') for (const [key, value] of Object.entries(params)) url.searchParams.set(key, String(value));
      const data = method === 'POST' ? JSON.stringify(params) : undefined;
      const signed = await window.H5guard.sign({ url: url.href, method, ...(data === undefined ? {} : { data }),
        headers: { 'X-Requested-With': 'XMLHttpRequest', ...(data === undefined ? {} : { 'Content-Type': 'application/json' }) } });
      if (!signed || !signed.url || new URL(signed.url, location.origin).origin !== location.origin) throw Error('official_sdk_unavailable');
      const response = await fetch(signed.url, { method, headers: signed.headers, credentials: 'include',
        ...(data === undefined ? {} : { body: signed.data ?? data }), signal: AbortSignal.timeout(30000) });
      if (!response.ok) throw Error('meituan_request_failed');
      return response.json();
    }, { endpoint: BASE + endpoint, params: { ...scope, ...params }, method });
    const call = async (endpoint, params, method) => {
      const body = await request(endpoint, params, method);
      if (!body || typeof body !== 'object' || typeof body.code !== 'number') throw Error('meituan_response_invalid');
      return body;
    };
    const view = input.view || 'shangou';
    if (config.name === 'today' || config.name === 'history') {
      let sections;
      if (config.name === 'today') {
        const prefix = 'businessAnalysis/' + (view === 'shangou' ? 'sg/' : '');
        const yesterday = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' })
          .format(new Date(Date.now() - 86400000));
        sections = { summary: await call(prefix + 'currentMetrics', { needRatio: 1 }) };
        if (input.include_trend !== false) sections.trend = await call(prefix + 'currentTrend', {
          needRatio: 1, ringDate: compactDate(input.compare_date || yesterday), type: view === 'shangou' ? 0 : 1 });
      } else {
        const prefix = 'hisBusinessAnalysis/' + (view === 'shangou' ? 'sg/' : 'chain/');
        const params = { beginTime: compactDate(input.begin_date), endTime: compactDate(input.end_date), recentDays: 0 };
        if (view === 'chain') params.cityId = 0;
        sections = { summary: await call(prefix + 'businessSummary', { ...params, needRatio: 1 }),
          trend: await call(prefix + (view === 'shangou' ? 'newBusinessTrend' : 'businessTrend'), params),
          ranking: await call(prefix + 'businessTop', { ...params, pageNum: input.page || 1, pageSize: input.page_size || 10,
            ...(view === 'chain' ? { rankField: 'turnover', rankType: 1 } : {}) }) };
        if (view === 'shangou') sections.cancellations = await call(prefix + 'cancelOrderSummary', params);
      }
      const values = Object.values(sections);
      return { ok: values.every(v => v.code === 0), complete: values.every(v => v.code === 0),
        processing: values.some(v => v.code === 100), view, scope: wmPoiId === '-1' ? 'account' : 'current_shop',
        pagination: config.name === 'history' ? { page: input.page || 1, page_size: input.page_size || 10, coverage: 'ranking_page' } : null,
        sections: clean(sections) };
    }
    const reportType = REPORTS[config.name];
    const options = async () => {
      const result = await call('bizDataReport/indexList', { queryIndexType: config.name === 'trade-export' ? 1 : 3 });
      if (result.code !== 0) throw Error('meituan_export_options_failed');
      return result.data;
    };
    const listing = async (pageNum = input.page || 1, pageSize = input.page_size || 10) => {
      const result = await call('bizDataReport/taskList', { pageNum, pageSize });
      if (result.code !== 0 || !Array.isArray(result.data?.currentPageData)) throw Error('meituan_export_list_failed');
      return result.data;
    };
    if (input.action === 'options') return { ok: true, report_type: reportType, indexes: clean(await options()) };
    if (input.action === 'list' || input.action === 'download') {
      const list = await listing();
      const rows = list.currentPageData.filter(row => taskInfo(row).report_type === reportType);
      if (input.action === 'list') return { ok: true, report_type: reportType, tasks: rows.map(taskInfo),
        page: list.currentPage, page_size: list.pageSize, total_tasks_all_types: list.totalSum, total_pages: list.totalPage };
      const row = rows.find(row => row.cacheKey === input.task_key);
      if (!row) throw Error('meituan_export_task_not_found');
      const task = taskInfo(row);
      if (!task.ready) return { ok: true, pending: true, task };
      return { ok: true, task, _download: { url: row.fileUrl, filename: task.filename } };
    }
    if (input.action !== 'create') throw Error('invalid_input');
    const available = [];
    const collect = value => {
      if (Array.isArray(value)) return value.forEach(collect);
      if (!value || typeof value !== 'object') return;
      if (Number.isInteger(value.indexId) && Number.isInteger(value.indexGroup)) available.push({ indexId: value.indexId, indexGroup: value.indexGroup });
      for (const item of Object.values(value)) if (item && typeof item === 'object') collect(item);
    };
    collect(await options());
    if (!available.length) throw Error('meituan_export_options_failed');
    const indexes = input.select_indexes || available;
    const signature = values => [...new Set(values.map(i => `${i.indexGroup}:${i.indexId}`))].sort().join(',');
    if (!indexes.every(i => available.some(a => a.indexId === i.indexId && a.indexGroup === i.indexGroup))) throw Error('invalid_input');
    const begin = compactDate(input.begin_date), end = compactDate(input.end_date);
    const list = await listing(1, 100);
    const reusable = list.currentPageData.map(taskInfo).find(task => task.report_type === reportType &&
      task.begin_date === begin && task.end_date === end && signature(task.indexes) === signature(indexes) && (task.status === 0 || task.status === 1));
    if (reusable) return { ok: true, submitted: true, reused: true, task: reusable, report_type: reportType };
    const result = await call('bizDataReport/taskCreator', { beginTime: begin, endTime: end, desc: '下载', fileSuffix: 2,
      params: JSON.stringify({ recentDays: 0, beginTime: begin, endTime: end }), reportType, taskId: -1, type: 61, selectIndex: indexes }, 'POST');
    if (result.code !== 0) return { ok: false, submitted: false, response: clean(result), report_type: reportType };
    return { ok: true, submitted: true, reused: false, report_type: reportType, begin_date: input.begin_date,
      end_date: input.end_date, note: '任务已提交，请查询任务列表并等待文件生成。' };
  } finally { await context.close(); }
}

if (require.main === module) {
  let raw = '';
  process.stdin.on('data', data => { raw += data; if (Buffer.byteLength(raw) > 2 * 1024 * 1024) process.exit(2); });
  process.stdin.on('end', async () => {
    try { process.stdout.write(JSON.stringify({ result: await run(JSON.parse(raw)) }) + '\n'); }
    catch (error) {
      const code = /^(?:meituan_[a-z_]+|official_sdk_unavailable|invalid_input)$/.test(error.message) ? error.message : 'meituan_request_failed';
      process.stdout.write(JSON.stringify({ error: { code } }) + '\n'); process.exitCode = 1;
    }
  });
}
module.exports = { run, taskInfo, clean };
