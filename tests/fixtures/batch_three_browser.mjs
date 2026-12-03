// Talk to the real verification server. Each viewport gets its own authenticated session.
import { createRequire } from 'node:module';
import { resolve } from 'node:path';
import { readFileSync } from 'node:fs';

const { chromium, expect } = createRequire(resolve('package.json'))('@playwright/test');
const [origin, login, password, sample] = JSON.parse(readFileSync(0, 'utf8'));
const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_BROWSER_CHANNEL || 'msedge' });
try {
  for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
    const context = await browser.newContext({ viewport });
    const page = await context.newPage();
    await page.goto(origin);
    await page.getByLabel('账号', { exact: true }).fill(login);
    await page.getByLabel('密码', { exact: true }).fill(password);
    await Promise.all([
      page.waitForResponse(r => new URL(r.url()).pathname.startsWith('/api/history/') && r.ok()),
      page.getByRole('button', { name: '登录工作台' }).click(),
    ]);
    if (viewport.width < 800) await page.getByRole('button', { name: '打开会话列表' }).click();
    await page.getByRole('button', { name: '新建对话', exact: true }).click();
    await page.getByRole('textbox', { name: '输入消息' }).fill('我还有哪些工单没处理完？');
    const [submitted] = await Promise.all([
      page.waitForResponse(r => new URL(r.url()).pathname === '/api/runs' && r.request().method() === 'POST'),
      page.getByRole('button', { name: '发送消息' }).click(),
    ]);
    expect(submitted.status()).toBe(202);
    const reply = page.getByRole('main').getByText(sample.ticket, { exact: false }).first();
    await expect(reply).toBeVisible({ timeout: 40000 });
    await expect(page.getByRole('main').getByText(sample.closed, { exact: false })).toHaveCount(0);
    const { session_id } = await submitted.json();
    await page.evaluate(() => localStorage.clear());
    await Promise.all([
      page.waitForResponse(r => new URL(r.url()).pathname === '/api/history/' + session_id && r.ok()),
      page.reload(),
    ]);
    await expect(reply).toBeVisible();
    console.log(`Verified active ticket follow-up and authenticated history at ${viewport.width}x${viewport.height}`);
    await context.close();
  }
} finally {
  await browser.close();
}
