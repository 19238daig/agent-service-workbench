import { chromium } from 'playwright';
import { mkdir, readFile } from 'node:fs/promises';

const output = '../.local/ui-preview';
await mkdir(output, { recursive: true });
const accounts = JSON.parse(await readFile('../.local/auth/bootstrap-accounts.json', 'utf8')).accounts;
const admin = accounts.find(account => account.role === 'admin');
if (!admin) throw new Error('No local admin account found.');

const browser = await chromium.launch({ channel: 'msedge', headless: true });
const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
const page = await context.newPage();
await page.goto('http://127.0.0.1:8000/');
await page.getByRole('heading', { name: '登录工作台' }).waitFor();
await page.waitForTimeout(900);
await page.screenshot({ path: `${output}/01-login-1440.png`, fullPage: false });

await page.getByLabel('账号', { exact: true }).fill(admin.login_name);
await page.getByLabel('密码', { exact: true }).fill(admin.password);
await page.getByRole('button', { name: '登录工作台' }).click();
await page.getByRole('textbox', { name: '输入消息' }).waitFor({ timeout: 20000 });
await page.waitForTimeout(1600);
await page.screenshot({ path: `${output}/02-welcome-1440.png`, fullPage: false });

await page.getByRole('navigation', { name: '工作区导航' }).getByRole('button', { name: '运营总览', exact: true }).click();
await page.getByRole('heading', { name: '运营总览', exact: true }).waitFor();
await page.waitForTimeout(2000);
await page.screenshot({ path: `${output}/03-overview-1440.png`, fullPage: false });

await page.getByRole('button', { name: '切换到深色模式' }).click();
await page.waitForTimeout(700);
await page.screenshot({ path: `${output}/04-overview-dark-1440.png`, fullPage: false });

console.log(JSON.stringify({ output, files: ['01-login-1440.png', '02-welcome-1440.png', '03-overview-1440.png', '04-overview-dark-1440.png'] }));
await browser.close();
