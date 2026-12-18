import { test, expect, type Page } from '@playwright/test';
import { mockAnswer } from './run-helper';

async function customerSession(page: Page) {
  await page.route('**/api/sessions?*', route => route.fulfill({ json: { sessions: [], has_more: false } }));
  await page.route('**/api/auth/refresh', route => route.fulfill({ json: {
    access_token: 'browser-test-token', user: { id: 'ux-user', display_name: '体验用户', role: 'customer' },
  } }));
  await page.route('**/health', route => route.fulfill({ json: { chat_ready: true } }));
  await page.route('**/api/workflow', route => route.fulfill({ status: 404 }));
  await page.route('**/api/history/**', route => route.fulfill({ json: { messages: [] } }));
}

test('visitor demo entry creates an account and prefills the selected sample question', async ({ page }) => {
  await page.route('**/api/auth/refresh', route => route.fulfill({ status: 401, json: {} }));
  await page.route('**/api/auth/options', route => route.fulfill({ json: { registration_enabled: true, min_password_length: 6, max_password_length: 128 } }));
  let registered: Record<string, unknown> | undefined;
  await page.route('**/api/auth/register', route => {
    registered = route.request().postDataJSON();
    return route.fulfill({ status: 201, json: { registered: true, user: { id: 'demo-user', display_name: '体验用户', role: 'customer' } } });
  });
  await page.route('**/api/auth/login', route => route.fulfill({ json: { access_token: 'demo-token', user: { id: 'demo-user', display_name: '体验用户', role: 'customer' } } }));
  await page.route('**/api/sessions?*', route => route.fulfill({ json: { sessions: [], has_more: false } }));
  await page.route('**/health', route => route.fulfill({ json: { chat_ready: true } }));
  await page.route('**/api/workflow', route => route.fulfill({ status: 404 }));
  await page.goto('/');
  await expect(page.getByRole('button', { name: '一键体验演示账号' })).toBeVisible();
  await expect(page.getByText('对话示例', { exact: true })).toBeVisible();
  await page.getByRole('group', { name: '示例体验任务' }).getByRole('button', { name: '退货规则问答' }).click();
  await expect(page.getByRole('textbox', { name: '输入消息' })).toHaveValue('哪些商品不适用七日无理由退货？请说明资料来源。');
  expect(registered?.login_name).toMatch(/^demo-[a-f0-9]{8}$/);
  expect(registered?.display_name).toBe('体验用户');
  expect(String(registered?.password).length).toBeGreaterThanOrEqual(12);
});

test('citation markers open highlighted quotes and customers see a simplified process summary', async ({ page }) => {
  await customerSession(page);
  await page.route('**/api/knowledge/documents/doc-ux/chunks/chunk-ux', route => route.fulfill({ json: {
    content: '经营者应在自动续费日期前以显著方式提醒消费者。', version: 'v2', currently_effective: true, heading: '自动续费规定',
  } }));
  const quote = '自动续费日期前以显著方式提醒消费者';
  await mockAnswer(page, () => ({
    response: '经营者应在续费前显著提醒消费者。[1]', session_id: 'ux-session', intent: 'knowledge_rag', compliance_passed: true,
    citations: [{ number: 1, document_id: 'doc-ux', chunk_id: 'chunk-ux', source: 'policy.html', page: 2, heading: '自动续费规定', version: 'v2',
      url: '/api/knowledge/documents/doc-ux/file#page=2', quotes: [{ claim: 1, text: quote, start: 4, end: 4 + quote.length }] }],
    execution_trace: [
      { node: 'knowledge_rag', status: 'done', duration_ms: 120, summary: { retrieved_count: 20, used_count: 1, answer_status: 'answered' } },
      { node: 'compliance_check', status: 'done', duration_ms: 80, summary: { passed: true } },
      { node: 'synthesize', status: 'done', duration_ms: 10, summary: { released: true } },
    ],
  }));
  await page.goto('/');
  await expect(page.getByText('服务已连接', { exact: true })).toBeVisible();
  await page.getByRole('textbox', { name: '输入消息' }).fill('自动续费要提前提醒吗？');
  await page.getByRole('button', { name: '发送消息' }).click();
  const link = page.getByRole('link', { name: '[1]', exact: true });
  await expect(link).toBeVisible();
  await link.click();
  await expect(page.locator('.citation-quote mark')).toHaveText(quote);
  await expect(page.locator('.citation-full')).not.toHaveAttribute('open', '');
  const process = page.locator('.customer-process');
  await expect(process).toBeVisible();
  await process.locator('summary').click();
  await expect(process).toContainText('已检索 20 条资料，采用 1 条引用');
  await expect(process).toContainText('内容与合规检查通过');
  await expect(process).not.toContainText('model');
});

test('clarification replies and composer offer quick next steps and human handoff', async ({ page }) => {
  await customerSession(page);
  await mockAnswer(page, () => ({
    response: '现有资料不足以可靠回答这个问题。请补充具体平台、产品或订单号，或联系人工客服核实。',
    session_id: 'ux-clarify', intent: 'knowledge_rag', compliance_passed: true,
    knowledge_result: { status: 'clarify', reason_code: 'insufficient', support_check: 'not_released', protocol: 'grounded-rag-v1' },
    execution_trace: [{ node: 'knowledge_rag', status: 'done', duration_ms: 90, summary: { answer_status: 'clarify', reason_code: 'insufficient' } }],
  }));
  await page.goto('/');
  await expect(page.getByText('服务已连接', { exact: true })).toBeVisible();
  await page.getByRole('textbox', { name: '输入消息' }).fill('我的退款什么时候到账？');
  await page.getByRole('button', { name: '发送消息' }).click();
  const followups = page.getByRole('group', { name: '下一步建议' });
  await expect(followups).toBeVisible();
  await expect(page.getByRole('button', { name: '转人工客服', exact: true })).toHaveCount(2);
  await followups.getByRole('button', { name: '转人工客服' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();
  await expect(dialog.getByLabel('问题描述')).toHaveValue('我的退款什么时候到账？');
  await dialog.getByRole('button', { name: '关闭自助处理' }).click();
  await followups.getByRole('button', { name: '提供订单号' }).click();
  await expect(page.getByRole('textbox', { name: '输入消息' })).toHaveValue('我的订单号是：');
});
