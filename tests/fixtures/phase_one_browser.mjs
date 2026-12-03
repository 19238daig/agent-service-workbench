// Uses the real HTTP and SSE routes of the disposable verification server.
import { createRequire } from 'node:module';
import { resolve } from 'node:path';
import { readFileSync } from 'node:fs';
const { chromium, expect } = createRequire(resolve('package.json'))('@playwright/test');
const [origin, login, password, question] = JSON.parse(readFileSync(0, 'utf8'));
const browser = await chromium.launch({channel: process.env.PLAYWRIGHT_BROWSER_CHANNEL || 'msedge'});
try {
  for (const viewport of [{width: 1440, height: 900}, {width: 390, height: 844}]) {
    const context = await browser.newContext({viewport});
    const page = await context.newPage();
    await page.goto(origin);
    await page.getByLabel('账号', {exact: true}).fill(login);
    await page.getByLabel('密码', {exact: true}).fill(password);
    await Promise.all([
      page.waitForResponse(r => new URL(r.url()).pathname === '/api/sessions' && r.ok()),
      page.getByRole('button', {name: '登录工作台'}).click(),
    ]);
    await expect(page.getByRole('region', {name: '本轮任务计划', exact: true}).last()).toBeVisible();
    if (viewport.width < 800) await page.getByRole('button', {name: '打开会话列表'}).click();
    await page.getByRole('button', {name: '新建对话', exact: true}).click();
    await page.getByRole('textbox', {name: '输入消息'}).fill(question);
    const [submitted] = await Promise.all([
      page.waitForResponse(r => new URL(r.url()).pathname === '/api/runs' && r.request().method() === 'POST'),
      page.getByRole('button', {name: '发送消息'}).click(),
    ]);
    expect(submitted.status()).toBe(202);
    const {session_id: sessionId} = await submitted.json();
    const card = page.getByRole('region', {name: '本轮任务计划', exact: true});
    await expect(card).toContainText('部分完成', {timeout: 40000});
    await expect(card).toContainText('核对订单');
    await expect(page.getByRole('button', {name: '确认申请', exact: true})).toHaveCount(0);
    await page.evaluate(() => localStorage.clear());
    await Promise.all([
      page.waitForResponse(r => new URL(r.url()).pathname === '/api/history/' + sessionId && r.ok()),
      page.reload(),
    ]);
    await expect(card).toContainText('部分完成', {timeout: 15000});
    if (viewport.width < 800) await page.getByRole('button', {name: '打开会话列表'}).click();
    await page.getByRole('button', {name: '我的工单', exact: true}).click();
    await expect(page.getByRole('heading', {name: '我的工单列表'})).toBeVisible();
    console.log(`Verified login, partial answer, history and tickets at ${viewport.width}x${viewport.height}`);
    await context.close();
  }
} finally {
  await browser.close();
}
