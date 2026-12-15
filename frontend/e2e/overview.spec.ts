import { test, expect, type Page } from '@playwright/test';

const tickets = [
  { ticket_id: 'TK-OVERVIEW-1', summary: '包装破损补发', details: '外箱挤压', type: 'complaint', priority: 'high', status: 'escalated', version: 1, can_assign: true, allowed_transitions: [], source: 'agent', updated_at: '2026-11-30T08:00:00Z' },
  { ticket_id: 'TK-OVERVIEW-2', summary: '退款进度查询', details: '订单已退款', type: 'general', priority: 'medium', status: 'processing', version: 1, can_assign: false, allowed_transitions: [], source: 'agent', updated_at: '2026-11-30T07:00:00Z' },
  { ticket_id: 'TK-OVERVIEW-3', summary: '说明书补发', details: '缺少说明书', type: 'general', priority: 'low', status: 'resolved', version: 2, can_assign: false, allowed_transitions: [], source: 'agent', updated_at: '2026-11-29T07:00:00Z' },
];

async function setup(page: Page, role = 'admin') {
  await page.route('**/api/**', route => route.fulfill({ status: 404, json: { detail: 'Not mocked' } }));
  await page.route('**/api/auth/refresh', route => route.fulfill({ json: { access_token: 'overview-token', user: { id: 'overview-user', display_name: '运营管理员', role } } }));
  await page.route('**/api/sessions?*', route => route.fulfill({ json: { sessions: [{ id: 'overview-session', title: '运营会话', status: 'active', updated_at: new Date().toISOString() }] } }));
  await page.route('**/api/history/**', route => route.fulfill({ json: { messages: [] } }));
  await page.route('**/health', route => route.fulfill({ json: { chat_ready: true } }));
  await page.route('**/api/workflow', route => route.fulfill({ json: { ready: true, nodes: [], edges: [] } }));
  await page.route('**/api/admin/performance', route => route.fulfill({ json: {
    runs: 12, observed_attempts: 24, retries: 1, cache_hits: 8, cache_misses: 4, known_reported_tokens: 1000, unknown_usage_calls: 0,
    final_reply_ms: { samples: 12, p50: 1200, p95: 2800 }, first_execution_progress_ms: { samples: 6, p50: 300, p95: 700 },
    failures: {}, nodes: [{ node: 'knowledge_rag', latency_ms: { samples: 12, p50: 800, p95: 1400 } }], models: [],
  } }));
  await page.route('**/api/support/tickets?*', route => route.fulfill({ json: { tickets, total: 3, has_more: false } }));
  await page.route('**/api/staff/action-requests?*', route => route.fulfill({ json: { items: [] } }));
  await page.route('**/api/admin/knowledge/documents?*', route => route.fulfill({ json: { documents: [
    { id: 'overview-doc', title: '售后政策汇编', source: 'policy.md', version: 'v2', status: 'published', access_scope: 'public', domain: 'consumer_reference', content_hash: 'a'.repeat(64), chunks: 12, publisher: '运营中心', license: '内部资料', effective_from: '2026-01-01', file_url: '/api/admin/knowledge/documents/overview-doc/file' },
  ], total: 1, has_more: false } }));
  await page.route('**/api/admin/knowledge/indexes', route => route.fulfill({ json: { active_index_id: 'index-live', indexes: [{ id: 'index-live', active: true, documents: 1, chunks: 12, protocol: 'dense-exact-v1', created_at: '2026-11-29T00:00:00Z', model_identity: { embedding: 'bge-m3' } }] } }));
  await page.route('**/api/admin/jobs', route => route.fulfill({ json: { jobs: [] } }));
  await page.route('**/api/admin/knowledge/events', route => route.fulfill({ json: { events: [] } }));
}

test('administrator dashboard summarises live operations without overflow', async ({ page }) => {
  await setup(page);
  await page.goto('/#/overview');
  await expect(page.getByRole('heading', { name: '运营总览', exact: true })).toBeVisible();
  await expect(page.getByText('服务运行态势', { exact: true })).toBeVisible();
  await expect(page.getByText('待我处理工单', { exact: true })).toBeVisible();
  await expect(page.getByText('已发布知识', { exact: true })).toBeVisible();
  await expect(page.getByText('包装破损补发', { exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await page.getByRole('button', { name: '切换到浅色模式' }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await page.getByRole('button', { name: '切换到深色模式' }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByRole('heading', { name: '运营总览', exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test('customer cannot open the operations dashboard', async ({ page }) => {
  await setup(page, 'customer');
  await page.goto('/#/overview');
  await expect(page.getByRole('textbox', { name: '输入消息' })).toBeVisible();
  await expect(page.getByRole('button', { name: '运营总览', exact: true })).toHaveCount(0);
  await expect(page.getByRole('heading', { name: '运营总览', exact: true })).toHaveCount(0);
});
