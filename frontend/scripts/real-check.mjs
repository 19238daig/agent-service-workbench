import { chromium } from 'playwright';
import { readFile } from 'node:fs/promises';
import { mkdir } from 'node:fs/promises';

const accounts = JSON.parse(await readFile('../.local/auth/bootstrap-accounts.json', 'utf8')).accounts;
const admin = accounts.find(account => account.role === 'admin');
if (!admin) throw new Error('No local admin account found.');
await mkdir('test-results/visual', { recursive: true });

const browser = await chromium.launch({ channel: 'msedge', headless: true });
const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
const page = await context.newPage();
const errors = [];
page.on('console', message => { if (message.type() === 'error') errors.push(message.text()); });
page.on('pageerror', error => errors.push(String(error)));

await page.goto('http://127.0.0.1:8000/');
await page.getByLabel('账号', { exact: true }).fill(admin.login_name);
await page.getByLabel('密码', { exact: true }).fill(admin.password);
await page.getByRole('button', { name: '登录工作台' }).click();
await page.getByRole('textbox', { name: '输入消息' }).waitFor({ timeout: 20000 });
await page.getByRole('button', { name: '运营总览', exact: true }).click();
await page.getByRole('heading', { name: '运营总览', exact: true }).waitFor({ timeout: 15000 });
await page.waitForTimeout(2200);
await page.screenshot({ path: 'test-results/visual/real-overview-1440.png', fullPage: false });

const summary = await page.evaluate(() => {
  const cards = [...document.querySelectorAll('.metric-card')].map(card => card.innerText.replace(/\s+/g, ' ').trim());
  const panels = [...document.querySelectorAll('.console-panel-head h2')].map(node => node.textContent.trim());
  const emptyPanels = [...document.querySelectorAll('.panel-empty strong')].map(node => node.textContent.trim());
  const scroller = document.querySelector('.desk-page');
  const overflow = [...document.querySelectorAll('.desk-page, .console-panel, .metric-card, .overview-hero')]
    .filter(node => node.scrollWidth > node.clientWidth + 1)
    .map(node => node.className);
  return {
    title: document.title,
    cards, panels, emptyPanels, overflow,
    pageHeight: scroller?.scrollHeight,
    viewportHeight: innerHeight,
    chartPoints: document.querySelectorAll('.chart-dot').length,
    agentRows: document.querySelectorAll('.agent-row').length,
    ticketRows: document.querySelectorAll('.overview-table tbody tr').length,
    revealPending: document.querySelectorAll('[data-reveal]:not(.is-revealed)').length,
  };
});

await page.getByRole('navigation', { name: '工作区导航' }).getByRole('button', { name: '知识管理', exact: true }).click();
await page.getByRole('heading', { name: '从原文件到可追溯知识', exact: true }).waitFor({ timeout: 15000 });
await page.waitForTimeout(1200);
const knowledge = await page.locator('.desk-page').innerText();

await page.getByRole('navigation', { name: '工作区导航' }).getByRole('button', { name: '运行观测', exact: true }).click();
await page.getByRole('heading', { name: '运行观测', exact: true }).waitFor({ timeout: 15000 });
await page.waitForTimeout(1500);
await page.screenshot({ path: 'test-results/visual/real-performance-1440.png', fullPage: false });

const performance = await page.locator('.desk-page').innerText();

await page.getByRole('button', { name: '切换到深色模式' }).click();
await page.waitForTimeout(500);
await page.getByRole('navigation', { name: '工作区导航' }).getByRole('button', { name: '知识管理', exact: true }).click();
await page.getByRole('heading', { name: '从原文件到可追溯知识', exact: true }).waitFor({ timeout: 15000 });
await page.waitForTimeout(1200);
await page.screenshot({ path: 'test-results/visual/real-knowledge-dark-1440.png', fullPage: false });
const dark = await page.evaluate(() => {
  const read = selector => {
    const node = document.querySelector(selector);
    if (!node) return null;
    const style = getComputedStyle(node);
    return { background: style.backgroundColor, color: style.color, border: style.borderColor };
  };
  return {
    theme: document.documentElement.dataset.theme,
    page: read('.desk-page'), card: read('.desk-card'), topbar: read('.topbar'),
    listItem: read('.desk-list > button'), heading: read('.desk-page-heading h1'),
  };
});

console.log(JSON.stringify({
  login: 'admin ok',
  summary,
  knowledgePreview: knowledge.slice(0, 260).replace(/\s+/g, ' '),
  performancePreview: performance.slice(0, 260).replace(/\s+/g, ' '),
  dark,
  errors,
}, null, 2));
await browser.close();
