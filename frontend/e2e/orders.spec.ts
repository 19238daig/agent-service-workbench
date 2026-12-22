import { test, expect, type Page } from '@playwright/test';

const orders = [
  { order_id: 'DEMO-AAA-01', user_id: 'order-user', product_name: '降噪蓝牙耳机 Pro', paid_amount: '399.00', currency: 'CNY', status: 'delivered',
    paid_at: '2026-12-12T08:00:00Z', shipped_at: '2026-12-13T08:00:00Z', delivered_at: '2026-12-15T08:00:00Z',
    refunded_amount: '0.00', refund_reserved_amount: '0.00', return_policy: 'standard_7d', return_condition: 'intact', fact_version: 1, source: 'registration_demo' },
  { order_id: 'DEMO-AAA-02', user_id: 'order-user', product_name: '定制刻字机械键盘', paid_amount: '699.00', currency: 'CNY', status: 'delivered',
    paid_at: '2026-12-09T08:00:00Z', shipped_at: '2026-12-10T08:00:00Z', delivered_at: '2026-12-12T08:00:00Z',
    refunded_amount: '0.00', refund_reserved_amount: '0.00', return_policy: 'excluded', return_condition: 'intact', fact_version: 1, source: 'registration_demo' },
  { order_id: 'DEMO-AAA-03', user_id: 'order-user', product_name: '智能保温杯 500ml', paid_amount: '129.00', currency: 'CNY', status: 'shipped',
    paid_at: '2026-12-15T08:00:00Z', shipped_at: '2026-12-16T08:00:00Z', delivered_at: null,
    refunded_amount: '0.00', refund_reserved_amount: '0.00', return_policy: 'standard_7d', return_condition: 'unknown', fact_version: 1, source: 'registration_demo' },
  { order_id: 'DEMO-AAA-04', user_id: 'order-user', product_name: '便携榨汁杯', paid_amount: '259.00', currency: 'CNY', status: 'pending_shipment',
    paid_at: '2026-12-17T02:00:00Z', shipped_at: null, delivered_at: null,
    refunded_amount: '0.00', refund_reserved_amount: '0.00', return_policy: 'standard_7d', return_condition: 'unknown', fact_version: 1, source: 'registration_demo' },
];

const overview = {
  demo_only: true, currency: 'CNY', total_orders: 4, total_paid_amount: '1486.00',
  total_refunded_amount: '0.00', total_refund_reserved_amount: '0.00', active_orders: 2, delivered_orders: 2, cancelled_orders: 0,
  status_summary: [
    { status: 'pending_shipment', count: 1, paid_amount: '259.00' },
    { status: 'shipped', count: 1, paid_amount: '129.00' },
    { status: 'delivered', count: 2, paid_amount: '1098.00' },
    { status: 'cancelled', count: 0, paid_amount: '0.00' },
  ],
  monthly_summary: ['2026-07', '2026-08', '2026-09', '2026-10', '2026-11', '2026-12'].map(month => ({
    month, order_count: month === '2026-12' ? 4 : 0, paid_amount: month === '2026-12' ? '1486.00' : '0.00',
  })),
  recent_orders: orders,
};

const tickets = [
  { ticket_id: 'TK-20261217-AAA', summary: '蓝牙耳机申请退货退款', details: '演示数据', type: 'refund', priority: 'medium', status: 'processing',
    version: 2, can_assign: true, allowed_transitions: [], source: 'registration_demo', order_id: 'DEMO-AAA-01', updated_at: '2026-12-16T08:00:00Z' },
];

async function setup(page: Page) {
  await page.route('**/api/**', route => route.fulfill({ status: 404, json: { detail: 'Not mocked' } }));
  await page.route('**/api/auth/refresh', route => route.fulfill({ json: { access_token: 'orders-token', user: { id: 'order-user', display_name: '体验用户', role: 'customer' } } }));
  await page.route('**/api/sessions?*', route => route.fulfill({ json: { sessions: [], has_more: false } }));
  await page.route('**/health', route => route.fulfill({ json: { chat_ready: true } }));
  await page.route('**/api/workflow', route => route.fulfill({ status: 404 }));
  await page.route('**/api/orders/overview', route => route.fulfill({ json: overview }));
  await page.route('**/api/orders?*', route => route.fulfill({ json: { demo_only: true, orders, total: 4, limit: 100, offset: 0, has_more: false } }));
  await page.route('**/api/orders/*/refund-eligibility', route => {
    const id = route.request().url().split('/').at(-2);
    const order = orders.find(item => item.order_id === id)!;
    const decision = order.return_policy === 'excluded' ? 'requires_review' : order.status === 'shipped' ? 'requires_review' : 'allowed';
    return route.fulfill({ json: {
      order_id: order.order_id, decision, can_apply: decision === 'allowed',
      reason_codes: [decision === 'allowed' ? (order.status === 'pending_shipment' ? 'BEFORE_SHIPMENT' : 'WITHIN_RETURN_WINDOW') : order.return_policy === 'excluded' ? 'EXCLUDED_POLICY_REVIEW' : 'IN_TRANSIT_REVIEW'],
      missing_facts: [], maximum_refund_amount: decision === 'allowed' ? order.paid_amount : '0.00', remaining_paid_amount: order.paid_amount,
      requested_amount: null, currency: 'CNY', evaluated_at: '2026-12-17T00:00:00Z', application_deadline: '2026-12-22T08:00:00Z',
      policy_version: 'synthetic-shop-refund-v1', fact_version: 1, facts: order, scope: 'synthetic_shop_application_check_only', disclaimer: '演示',
    } });
  });
  await page.route('**/api/tickets?*', route => route.fulfill({ json: { tickets, total: 1, has_more: false } }));
}

test('customer orders overview visualizes spend, filters orders and starts chat', async ({ page }) => {
  await setup(page);
  await page.goto('/#/orders');
  await expect(page.getByRole('heading', { name: '订单总览', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '订单总览', exact: true })).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('img', { name: '近六个月消费趋势柱状图' })).toBeVisible();
  await expect(page.getByRole('button', { name: /筛选已签收订单/ })).toContainText('2 笔');
  await expect(page.getByText('降噪蓝牙耳机 Pro', { exact: true })).toBeVisible();
  await expect(page.getByText('当前可申请上限 ¥399.00', { exact: false })).toBeVisible();
  await expect(page.getByText('此商品不适用无理由退货规则', { exact: false })).toBeVisible();
  await expect(page.getByText('演示环境', { exact: false })).toHaveCount(0);
  await expect(page.getByText('演示数据', { exact: false })).toHaveCount(0);
  await page.screenshot({ path: test.info().outputPath('orders-overview.png'), fullPage: true });
  await page.getByRole('group', { name: '筛选订单状态' }).getByRole('button', { name: '运输中', exact: true }).click();
  await expect(page.getByText('智能保温杯 500ml', { exact: true })).toBeVisible();
  await expect(page.getByText('降噪蓝牙耳机 Pro', { exact: true })).toHaveCount(0);
  await page.getByRole('group', { name: '筛选订单状态' }).getByRole('button', { name: '全部', exact: true }).click();
  await page.getByRole('searchbox', { name: '搜索订单' }).fill('榨汁杯');
  await expect(page.getByText('便携榨汁杯', { exact: true })).toBeVisible();
  await page.getByRole('article', { name: '订单 DEMO-AAA-04' }).getByRole('button', { name: '咨询此订单' }).click();
  await expect(page.getByRole('textbox', { name: '输入消息' })).toHaveValue(/DEMO-AAA-04.*便携榨汁杯/);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({ path: test.info().outputPath('orders-desktop.png'), fullPage: true });
});

test('orders overview opens self-service with the selected order and fits mobile', async ({ page }) => {
  await setup(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/#/orders');
  await expect(page.getByRole('heading', { name: '订单总览', exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.getByRole('article', { name: '订单 DEMO-AAA-01' }).getByRole('button', { name: '售后处理' }).click();
  const selfService = page.getByRole('main', { name: '售后自助处理' });
  await expect(selfService).toBeVisible();
  await expect(page.getByRole('button', { name: '打开会话列表' })).toBeVisible();
  await expect(selfService.getByLabel('本人订单号（选填）')).toHaveValue('DEMO-AAA-01');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});
