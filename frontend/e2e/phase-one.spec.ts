import { test, expect } from '@playwright/test';
import { mockAnswer } from './run-helper';

const question = '退款什么时候到账？同时查询我的订单 ORDER-A-001。';
const reply = '本次未找到退款到账时效的有效政策依据。你的 ORDER-A-001 已支付。';
const plan = {
  protocol: 'finite-tasks-v2', status: 'partial', tasks: [
    { id: 't1', kind: 'policy_lookup', status: 'blocked', depends_on: [], reason_code: 'POLICY_EVIDENCE_UNAVAILABLE' },
    { id: 't2', kind: 'order_query', status: 'completed', depends_on: [], reason_code: '' },
  ],
};
const trace = ['intent_router', 'supervisor_route', 'knowledge_rag', 'ticket_handler', 'compliance_check', 'synthesize']
  .map(node => ({ node, status: 'done' }));
const metadata = { compliance_passed: true, task_plan: plan, execution_trace: trace };

for (const size of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
  test(`partial task outcome survives server-history reload at ${size.width}px`, async ({ page }) => {
    const mobile = size.width < 800;
    await page.setViewportSize(size);
    const user = { id: 'sample-a', role: 'customer', display_name: '合成用户' };
    let loggedIn = false;
    const session = 'phase-one-session';
    const auth = { user, access_token: 'synthetic-browser-token' };
    await page.route('**/api/auth/refresh', r => r.fulfill(loggedIn ? { json: auth } : { status: 401, json: {} }));
    await page.route('**/api/auth/login', r => { loggedIn = true; return r.fulfill({ json: auth }); });
    await page.route('**/health', r => r.fulfill({ json: { chat_ready: true } }));
    await page.route('**/api/workflow', r => r.fulfill({ status: 404 }));
    let replay = false;
    await page.route('**/api/sessions?*', r => r.fulfill({ json: { sessions: replay
      ? [{ id: session, status: 'active', title: question, updated_at: '2026-11-14T12:00:00Z' }] : [] } }));
    await page.route('**/api/history/**', r => r.fulfill({ json: replay ? {
      persistence: 'postgresql', can_continue: true, messages: [
        { id: 'question', role: 'user', content: question },
        { id: 'answer', role: 'assistant', content: reply, metadata },
      ],
    } : { messages: [{ role: 'user', content: question }] } }));
    await mockAnswer(page, req => {
      expect(req.headers().authorization).toBe('Bearer synthetic-browser-token');
      if (req.postDataJSON().message === question) return { session_id: session, response: reply, ...metadata };
      return { session_id: session, response: '合成测试政策规定两个工作日到账。[1]', compliance_passed: true,
        citations: [{ number: 1, document_id: 'demo', chunk_id: 'c1', version: '2', source: '合成政策.pdf', page: 2,
          url: '/api/knowledge/documents/demo/file#page=2' }] };
    });
    await page.route('**/api/knowledge/documents/demo/chunks/c1', r => r.fulfill({ json: {
      content: '合成测试条款：到账时效为两个工作日。', currently_effective: true, version: '2', page: 2,
    } }));
    await page.route('**/api/tickets?*', r => r.fulfill({ json: { total: 0, tickets: [], has_more: false } }));
    await page.route('**/api/action-requests?*', r => r.fulfill({ json: { items: [] } }));
    await page.route('**/api/semantic/catalog', r => r.fulfill({ json: {
      enabled: true, semantic_version: 'after-sales-v1', operations: [], ticket_statuses: [],
    } }));

    await page.goto('/');
    await page.getByLabel('账号', { exact: true }).fill(user.id);
    await page.getByLabel('密码', { exact: true }).fill('synthetic-fixture');
    await page.getByRole('button', { name: '登录工作台' }).click();
    const input = page.getByRole('textbox', { name: '输入消息' });
    await input.fill(question);
    await page.getByRole('button', { name: '发送消息' }).click();
    const card = page.getByRole('region', { name: '本轮任务计划', exact: true });
    await expect(card).toContainText('部分完成 · 1/2 项完成');
    await expect(card.getByRole('listitem').nth(0)).toContainText('缺少可引用的有效政策依据');
    await expect(card.getByRole('listitem').nth(1)).toContainText('核对订单已完成');
    await expect(page.getByRole('button', { name: '确认申请', exact: true })).toHaveCount(0);
    await expect(page.getByRole('button', { name: /核对引用正文/ })).toHaveCount(0);
    replay = true;
    await page.evaluate(() => localStorage.clear());
    await page.reload();
    await expect(card).toContainText('部分完成');
    if (mobile) await page.getByRole('button', { name: '协作过程', exact: true }).click();
    const panel = page.getByRole('region', { name: 'Agent 协作过程' });
    await expect(panel).toContainText('任务部分完成');
    await expect(panel.getByRole('region', { name: '分项任务结果' })).toContainText('缺少可引用的有效政策依据');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
    await page.screenshot({ path: test.info().outputPath(`partial-${size.width}.png`) });
    if (mobile) await page.getByRole('button', { name: '关闭协作过程' }).click();
    replay = false;
    await input.fill('核对新版本中的退款时效。');
    await page.getByRole('button', { name: '发送消息' }).click();
    await page.getByRole('button', { name: '[1] 核对引用正文' }).click();
    await expect(page.getByText('合成测试条款：到账时效为两个工作日。')).toBeVisible();
    if (mobile) await page.getByRole('button', { name: '打开会话列表' }).click();
    await page.getByRole('button', { name: '我的工单', exact: true }).click();
    await expect(page.getByText('暂无工单。', { exact: true })).toBeVisible();
  });
}
