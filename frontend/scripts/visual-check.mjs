import { chromium } from 'playwright';
import { mkdir } from 'node:fs/promises';

const base = 'http://127.0.0.1:8000';
const out = 'test-results/visual';
await mkdir(out, { recursive: true });

const now = Date.now();
const iso = offset => new Date(now - offset).toISOString();
const sessions = Array.from({ length: 18 }, (_, i) => ({
  id: `s-${i}`, title: `会话 ${i + 1}`, status: 'active', updated_at: iso((i % 7) * 86400000 + i * 3600000),
}));
const tickets = [
  { ticket_id: 'TK-20261130-A1', summary: '包装破损，申请补发说明书', details: '外箱挤压，说明书缺页', type: 'complaint', priority: 'high', status: 'escalated', version: 3, can_assign: true, allowed_transitions: ['processing'], source: 'approved_action', updated_at: iso(3600000) },
  { ticket_id: 'TK-20261130-B2', summary: '退款申请待复核', details: '订单 ORD-1042 申请退款', type: 'refund', priority: 'medium', status: 'pending_review', version: 1, can_assign: true, allowed_transitions: ['processing'], source: 'agent', updated_at: iso(7200000) },
  { ticket_id: 'TK-20261130-C3', summary: '查询物流进度', details: '订单已发货三天', type: 'general', priority: 'low', status: 'processing', version: 2, can_assign: false, allowed_transitions: [], source: 'agent', updated_at: iso(10800000) },
  { ticket_id: 'TK-20261130-D4', summary: '自动续费提醒咨询', details: '希望关闭自动续费', type: 'general', priority: 'medium', status: 'resolved', version: 4, can_assign: false, allowed_transitions: [], source: 'agent', updated_at: iso(86400000) },
  { ticket_id: 'TK-20261129-E5', summary: '发票信息修改', details: '抬头写错', type: 'general', priority: 'low', status: 'closed', version: 2, can_assign: false, allowed_transitions: [], source: 'agent', updated_at: iso(2 * 86400000) },
  { ticket_id: 'TK-20261129-F6', summary: '商品型号确认', details: 'DEMO-X1 说明书', type: 'general', priority: 'medium', status: 'created', version: 1, can_assign: true, allowed_transitions: ['processing'], source: 'agent', updated_at: iso(2.2 * 86400000) },
];
const approvals = { items: [
  { action_id: 'a-1', session_id: 's-1', turn_id: 't-1', tool: 'ticket_create', parameters: { summary: '包装破损补偿申请' }, parameter_hash: 'a'.repeat(64), status: 'awaiting_staff', required_approval: 'staff', expires_at: iso(-86400000), approvals: [] },
  { action_id: 'a-2', session_id: 's-2', turn_id: 't-2', tool: 'ticket_transition', parameters: { summary: '退款工单状态变更' }, parameter_hash: 'b'.repeat(64), status: 'awaiting_user', required_approval: 'user', expires_at: iso(-43200000), approvals: [] },
] };
const docs = { total: 12, documents: [
  { id: 'd-1', title: '消费者权益保护法实施条例摘录', source: 'law.html', version: 'v3', status: 'published', access_scope: 'public', domain: 'consumer_reference', content_hash: 'c'.repeat(64), chunks: 48, publisher: '政策发布机构', license: '公开政务资料', effective_from: '2024-07-01', file_url: '/api/admin/knowledge/documents/d-1/file' },
  { id: 'd-2', title: 'DEMO-X1 产品说明书', source: 'manual.html', version: 'v2', status: 'published', access_scope: 'public', domain: 'consumer_reference', content_hash: 'd'.repeat(64), chunks: 32, publisher: '演示品牌', license: '项目演示', effective_from: '2026-01-01', file_url: '/api/admin/knowledge/documents/d-2/file' },
  { id: 'd-3', title: '售后工单处理规范', source: 'ticket.md', version: 'v5', status: 'draft', access_scope: 'support', domain: 'helpdesk_reference', content_hash: 'e'.repeat(64), chunks: 21, publisher: '客服中心', license: '内部资料', effective_from: '2026-02-01', file_url: '/api/admin/knowledge/documents/d-3/file' },
] };
const indexes = { active_index_id: 'idx-20261128-dense', indexes: [
  { id: 'idx-20261128-dense', active: true, documents: 11, chunks: 547, protocol: 'dense-exact-v1', created_at: iso(86400000), model_identity: { embedding: 'bge-m3', dimensions: 1024 } },
  { id: 'idx-20261130-dense', active: false, documents: 12, chunks: 641, protocol: 'dense-exact-v1', created_at: iso(3600000), model_identity: { embedding: 'bge-m3', dimensions: 1024 } },
] };
const jobs = { jobs: [
  { id: 'j-1', kind: 'index', status: 'succeeded', stage: 'done', progress: 641, total: 641, attempt: 1, max_attempts: 3, payload_hash: 'f'.repeat(64), created_at: iso(3600000), result: { index_id: 'idx-20261130-dense', chunks: 641 } },
  { id: 'j-2', kind: 'ingest', status: 'running', stage: 'embedding', progress: 32, total: 48, attempt: 1, max_attempts: 3, payload_hash: 'g'.repeat(64), created_at: iso(1800000) },
  { id: 'j-3', kind: 'retrieval_evaluation', status: 'failed', stage: 'scoring', progress: 12, total: 50, attempt: 2, max_attempts: 3, payload_hash: 'h'.repeat(64), created_at: iso(2 * 86400000), error_code: 'MODEL_TIMEOUT' },
] };
const audit = { events: [
  { id: 'e-1', kind: 'index_activated', resource_id: 'idx-20261128-dense', created_at: iso(86400000) },
  { id: 'e-2', kind: 'document_published', resource_id: 'd-1', created_at: iso(2 * 86400000) },
  { id: 'e-3', kind: 'document_published', resource_id: 'd-2', created_at: iso(3 * 86400000) },
] };
const perf = {
  runs: 186, observed_attempts: 412, retries: 9, cache_hits: 128, cache_misses: 44, known_reported_tokens: 184320,
  unknown_usage_calls: 3, final_reply_ms: { samples: 174, p50: 1280, p95: 2860 }, first_execution_progress_ms: { samples: 91, p50: 420, p95: 860 },
  failures: { MODEL_TIMEOUT: 2, UPSTREAM_429: 1 },
  nodes: [
    { node: 'intent_router', latency_ms: { samples: 180, p50: 220, p95: 540 } },
    { node: 'knowledge_rag', latency_ms: { samples: 132, p50: 820, p95: 1840 } },
    { node: 'ticket_handler', latency_ms: { samples: 61, p50: 640, p95: 1420 } },
    { node: 'compliance_checker', latency_ms: { samples: 174, p50: 310, p95: 760 } },
  ],
  models: [
    { role: 'knowledge_rag', model: 'qwen2.5-14b-instruct', kind: 'chat', attempts: 132, failed: 1, latency_ms: { samples: 132, p50: 820, p95: 1840 }, queue_ms: 40, known_input_tokens: 9120, known_output_tokens: 2040, unknown_usage_calls: 1 },
    { role: 'intent_router', model: 'qwen2.5-7b-instruct', kind: 'chat', attempts: 180, failed: 0, latency_ms: { samples: 180, p50: 220, p95: 540 }, queue_ms: 12, known_input_tokens: 5200, known_output_tokens: 800 },
  ],
};
const workflow = { ready: true, nodes: [
  { id: 'intent_router', label: '意图路由 Agent', description: '识别需求', model: 'qwen2.5-7b-instruct' },
  { id: 'knowledge_rag', label: '知识检索 Agent', description: '检索', model: 'qwen2.5-14b-instruct' },
  { id: 'ticket_handler', label: '工单处理 Agent', description: '办理', model: 'qwen2.5-14b-instruct' },
  { id: 'compliance_check', label: '合规审查 Agent', description: '审查', model: 'qwen2.5-7b-instruct' },
], edges: [] };

async function mock(page, role = 'admin') {
  await page.route('**/api/**', route => route.fulfill({ status: 404, json: { detail: 'not mocked' } }));
  await page.route('**/api/auth/refresh', route => route.fulfill({ json: { access_token: 'visual-token', user: { id: 'visual-user', display_name: '林知远', role } } }));
  await page.route('**/api/sessions?*', route => route.fulfill({ json: { sessions } }));
  await page.route('**/api/history/**', route => route.fulfill({ json: { messages: [] } }));
  await page.route('**/health', route => route.fulfill({ json: { chat_ready: true, pilot: false } }));
  await page.route('**/api/workflow', route => route.fulfill({ json: workflow }));
  await page.route('**/api/admin/performance', route => route.fulfill({ json: perf }));
  await page.route('**/api/support/tickets?*', route => route.fulfill({ json: { tickets, total: tickets.length, has_more: false } }));
  await page.route('**/api/staff/action-requests?*', route => route.fulfill({ json: approvals }));
  await page.route('**/api/admin/knowledge/documents?*', route => route.fulfill({ json: docs }));
  await page.route('**/api/admin/knowledge/indexes', route => route.fulfill({ json: indexes }));
  await page.route('**/api/admin/jobs', route => route.fulfill({ json: jobs }));
  await page.route('**/api/admin/knowledge/events', route => route.fulfill({ json: audit }));
  await page.route('**/api/tickets?*', route => route.fulfill({ json: { tickets, total: tickets.length, has_more: false } }));
  await page.route('**/api/action-requests?*', route => route.fulfill({ json: { items: [] } }));
  await page.route('**/api/semantic/catalog', route => route.fulfill({ json: { enabled: true, operations: [], ticket_statuses: [] } }));
}

const browser = await chromium.launch({ channel: 'msedge', headless: true });
const report = {};

async function auditPage(page, name, selectors) {
  await page.evaluate(async () => {
    const scroller = document.querySelector('.desk-page') || document.querySelector('.chat-scroll') || document.scrollingElement;
    const step = Math.max(320, (scroller.clientHeight || innerHeight) * 0.8);
    for (let y = 0; y < scroller.scrollHeight; y += step) {
      scroller.scrollTop = y;
      await new Promise(resolve => setTimeout(resolve, 110));
    }
    scroller.scrollTop = 0;
    await new Promise(resolve => setTimeout(resolve, 360));
  });
  const metrics = await page.evaluate(({ selectors }) => {
    const rgb = value => {
      const match = value.match(/rgba?\(([^)]+)\)/);
      if (!match) return null;
      const parts = match[1].split(',').map(Number);
      return { r: parts[0], g: parts[1], b: parts[2], a: parts[3] ?? 1 };
    };
    const lum = color => {
      const channel = value => {
        const v = value / 255;
        return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
      };
      return 0.2126 * channel(color.r) + 0.7152 * channel(color.g) + 0.0722 * channel(color.b);
    };
    const contrast = (fg, bg) => {
      if (!fg || !bg) return null;
      const l1 = lum(fg), l2 = lum(bg);
      return Number(((Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05)).toFixed(2));
    };
    const findBackground = node => {
      let current = node;
      while (current) {
        const value = getComputedStyle(current).backgroundColor;
        const parsed = rgb(value);
        if (parsed && parsed.a > 0.6) return parsed;
        current = current.parentElement;
      }
      return rgb(getComputedStyle(document.body).backgroundColor);
    };
    const results = {};
    for (const selector of selectors) {
      const node = document.querySelector(selector);
      if (!node) { results[selector] = null; continue; }
      const style = getComputedStyle(node);
      const box = node.getBoundingClientRect();
      results[selector] = {
        text: node.textContent.slice(0, 60),
        fontSize: style.fontSize,
        color: style.color,
        background: findBackground(node),
        contrast: contrast(rgb(style.color), findBackground(node)),
        width: Math.round(box.width),
        height: Math.round(box.height),
        overflowX: node.scrollWidth - node.clientWidth,
      };
    }
    return {
      viewport: { width: innerWidth, height: innerHeight },
      scrollWidth: document.documentElement.scrollWidth,
      revealed: document.querySelectorAll('[data-reveal].is-revealed').length,
      pendingReveal: document.querySelectorAll('[data-reveal]:not(.is-revealed)').length,
      theme: document.documentElement.dataset.theme,
      boxes: Object.fromEntries(['.welcome', '.welcome-hero', '.welcome-copy', '.welcome h1', '.suggestions', '.suggestions > button', '.suggestions > button strong', '.suggestion-text', '.suggestion-meta', '.suggestion-icon', '.desk-page', '.overview-hero', '.desk-card', '.auth-page', '.auth-intro', '.auth-intro-copy', '.auth-form-panel', '.auth-form', '.console-tabs'].map(selector => {
        const node = document.querySelector(selector);
        if (!node) return [selector, null];
        const box = node.getBoundingClientRect();
        const style = getComputedStyle(node);
        return [selector, { width: Math.round(box.width), height: Math.round(box.height), padding: style.padding, display: style.display, containerType: style.containerType, fontSize: style.fontSize, opacity: style.opacity }];
      })),
      elements: results,
    };
  }, { selectors });
  report[name] = metrics;
  await page.screenshot({ path: `${out}/${name}.png`, fullPage: true });
}

const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 1 });
const page = await context.newPage();
const errors = [];
page.on('console', message => { if (message.type() === 'error') errors.push(message.text()); });
page.on('pageerror', error => errors.push(String(error)));
page.on('response', response => { if (response.status() >= 400) errors.push(`${response.status()} ${response.url()}`); });
await mock(page);
await page.goto(`${base}/#/overview`);
await page.getByRole('heading', { name: '运营总览', exact: true }).waitFor();
await page.waitForTimeout(1200);
await auditPage(page, 'overview-1440', ['.overview-hero h1', '.overview-hero p', '.metric-note', '.console-panel-head h2', '.agent-copy small', '.overview-table td', '.overview-footnote']);

await page.getByRole('button', { name: '切换到深色模式' }).click();
await page.waitForTimeout(500);
await auditPage(page, 'overview-dark-1440', ['.overview-hero h1', '.metric-value', '.metric-note', '.console-panel-head h2', '.agent-copy small']);

await page.setViewportSize({ width: 390, height: 844 });
await page.waitForTimeout(500);
await auditPage(page, 'overview-390', ['.overview-hero h1', '.hero-stats strong', '.metric-value', '.console-panel-head h2', '.overview-footnote']);

await page.emulateMedia({ reducedMotion: 'reduce' });
await page.setViewportSize({ width: 1440, height: 1000 });
await page.goto(`${base}/#/`);
await page.getByRole('heading', { name: '你好，有什么可以帮你？' }).waitFor();
await page.waitForTimeout(600);
await auditPage(page, 'welcome-1440', ['.welcome h1', '.welcome-copy p', '.welcome-eyebrow', '.suggestion-text', '.suggestions-heading', '.composer-caption']);

await page.setViewportSize({ width: 390, height: 844 });
await page.waitForTimeout(500);
await auditPage(page, 'welcome-390', ['.welcome h1', '.welcome-copy p', '.suggestion-text', '.suggestions-heading']);

await page.emulateMedia({ reducedMotion: 'no-preference' });
await page.evaluate(() => localStorage.setItem('smartcs.theme', 'light'));
for (const [name, hash, heading, selectors] of [
  ['tickets-1440', '#/tickets', '查看你的工单进度', ['.desk-page-heading h1', '.desk-page-heading p', '.ticket-status', '.desk-list strong', '.ticket-filters button']],
  ['knowledge-1440', '#/knowledge', '从原文件到可追溯知识', ['.desk-page-heading h1', '.desk-card h2', '.desk-list strong', '.desk-hint']],
  ['performance-1440', '#/performance', '运行观测', ['.desk-page-heading h1', '.performance-stats dd', '.performance-table td', '.performance-bars strong']],
]) {
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto(`${base}/${hash}`);
  await page.getByRole('heading', { name: heading, exact: true }).waitFor();
  await page.waitForTimeout(900);
  const initial = await page.evaluate(() => {
    const node = document.querySelector('.desk-card');
    if (!node) return null;
    const style = getComputedStyle(node);
    return { opacity: style.opacity, translate: style.translate };
  });
  await auditPage(page, name, selectors);
  report[name].initial = initial;
}

const loginContext = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
const loginPage = await loginContext.newPage();
loginPage.on('console', message => { if (message.type() === 'error') errors.push(message.text()); });
loginPage.on('pageerror', error => errors.push(String(error)));
await loginPage.route('**/api/auth/refresh', route => route.fulfill({ status: 401, json: {} }));
await loginPage.route('**/api/**', route => route.fulfill({ status: 404 }));
await loginPage.goto(`${base}/`);
await loginPage.getByRole('heading', { name: '登录工作台' }).waitFor();
await loginPage.waitForTimeout(500);
await auditPage(loginPage, 'login-1440', ['.auth-intro h1', '.auth-description', '.auth-form h2', '.auth-form > p', '.auth-security span']);
await loginPage.setViewportSize({ width: 390, height: 844 });
await loginPage.waitForTimeout(400);
await auditPage(loginPage, 'login-390', ['.auth-intro h1', '.auth-description', '.auth-form h2', '.auth-form > p']);

report.consoleErrors = errors;
console.log(JSON.stringify(report, null, 2));
await browser.close();
