import { test, expect } from '@playwright/test';
import { mockSession } from './auth-helper';

test.beforeEach(async ({ page }) => { await mockSession(page); });

test('resizable workbench resize, keyboard and persistence', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.route('**/health', route => route.fulfill({ json: { chat_ready: true } }));
  await page.route('**/api/workflow', route => route.fulfill({ status: 404 }));
  await page.route('**/api/history/**', route => route.fulfill({ json: { messages: [] } }));
  await page.goto('/');
  await expect(page.getByText('服务已连接', { exact: true })).toBeVisible();
  const separator = page.getByRole('separator', { name: '调整对话与协作面板宽度' });
  await expect(separator).toBeVisible();
  const chat = page.locator('.chat-panel');
  const aside = page.locator('.workflow-docked');
  const before = (await chat.boundingBox())!;
  const sepBox = (await separator.boundingBox())!;
  await page.mouse.move(sepBox.x + sepBox.width / 2, sepBox.y + 200);
  await page.mouse.down();
  await page.mouse.move(sepBox.x + sepBox.width / 2 - 140, sepBox.y + 200, { steps: 8 });
  await page.mouse.up();
  const after = (await chat.boundingBox())!;
  expect(after.width).toBeLessThan(before.width - 100);
  const asideBox = (await aside.boundingBox())!;
  expect(asideBox.width).toBeGreaterThan(380);
  // keyboard resize
  await separator.focus();
  await page.keyboard.press('ArrowRight');
  await page.waitForTimeout(300);
  const afterKey = (await chat.boundingBox())!;
  expect(afterKey.width).toBeGreaterThan(after.width + 5);
  // persists after reload
  const width = afterKey.width;
  await page.reload();
  await expect(page.getByText('服务已连接', { exact: true })).toBeVisible();
  await page.waitForTimeout(400);
  const reloaded = (await chat.boundingBox())!;
  expect(Math.abs(reloaded.width - width)).toBeLessThan(40);
  // collapse then expand re-mounts workflow panel
  await page.getByRole('button', { name: '收起协作' }).click();
  await expect(page.getByRole('region', { name: 'Agent 协作过程' })).toHaveCount(0);
  const full = (await chat.boundingBox())!;
  expect(full.width).toBeGreaterThan(1100);
  await page.getByRole('button', { name: '协作过程', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Agent 协作过程' })).toBeVisible();
});

test('mobile and 1024 layout without overflow', async ({ page }) => {
  await page.route('**/health', route => route.fulfill({ json: { chat_ready: true } }));
  await page.route('**/api/workflow', route => route.fulfill({ status: 404 }));
  await page.route('**/api/history/**', route => route.fulfill({ json: { messages: [] } }));
  await page.goto('/');
  await expect(page.getByText('服务已连接', { exact: true })).toBeVisible();
  for (const width of [1440, 1200, 1024, 800, 768, 390]) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    await page.waitForTimeout(200);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  }
});
