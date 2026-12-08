/** Actual UI recordings. No request mocking, fabricated messages, or hidden paid replays. */
import { chromium, expect } from '@playwright/test';
import { readFile, writeFile, mkdir } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';

const out = '../.local/portfolio';await mkdir(`${out}/raw`, { recursive: true });
const actors = JSON.parse(await readFile(`${out}/actors-private.json`, 'utf8')).actors;
const fixture = JSON.parse(await readFile(`${out}/fixture.json`, 'utf8'));const base = 'http://127.0.0.1:18000';
if (!fixture.synthetic || !fixture.isolated_database) throw new Error('Isolated synthetic fixtures required');
const browser = await chromium.launch({ channel: 'msedge', headless: true, args: ['--disable-gpu', '--disable-dev-shm-usage'] });
const report = process.argv.includes('--continue') ? JSON.parse(await readFile(`${out}/recording.json`, 'utf8')) : { completed: false, mocked_requests: 0, synthetic_actors: true, synthetic_approval: true, clips: [], cases: [] };
report.completed = false;
const contexts = [];
function delay(ms) { return new Promise(resolve => setTimeout(resolve, ms)); }
function timestamp(ms) { return new Date(Math.max(0, ms)).toISOString().slice(11, 23); }
async function save() { await writeFile(`${out}/recording.json`, JSON.stringify(report, null, 2), 'utf8'); }
async function open(label, id) {
  const actor = actors.find(a => a.label === label);
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, recordVideo: { dir: `${out}/raw`, size: { width: 1440, height: 900 } } });
  // Log in before a page exists, so neither password nor login payload enters video.
  const response = await context.request.post(`${base}/api/auth/login`, { data: { login_name: actor.login_name, password: actor.password }, headers: { Origin: base } });
  if (!response.ok()) throw new Error(`Synthetic actor login failed ${response.status()}`);
  const value = await response.json();const page = await context.newPage();
  const state = { context, page, headers: { Authorization: `Bearer ${value.access_token}` }, id, started: Date.now(), cues: [], video: page.video(), closed: false };
  page.on('response', async r => { if (new URL(r.url()).pathname === '/api/auth/refresh' && r.ok()) { const v = await r.json().catch(() => null);if (v?.access_token) state.headers.Authorization = `Bearer ${v.access_token}`; } });
  contexts.push(state);const refreshed = page.waitForResponse(r => new URL(r.url()).pathname === '/api/auth/refresh' && r.ok());
  await page.goto(base);const refreshedValue = await (await refreshed).json();state.headers.Authorization = `Bearer ${refreshedValue.access_token}`;
  await page.getByRole('button', { name: '我的工单', exact: true }).waitFor();return state;
}
function cue(actor, text) { actor.cues.push({ at: Date.now() - actor.started, text }); }
async function close(actor) {
  if (actor.closed) return;actor.closed = true;
  await actor.page.screenshot({ path: `${out}/${actor.id}-end.png`, fullPage: true, timeout: 5000 }).catch(() => {});
  const duration = Date.now() - actor.started;
  await Promise.race([actor.context.close(), delay(20000).then(() => { throw new Error('Video context close timed out'); })]);
  await Promise.race([actor.video.saveAs(`${out}/${actor.id}.webm`), delay(20000).then(() => { throw new Error('Video save timed out'); })]);
  let captions = 'WEBVTT\n\n';for (let i = 0; i < actor.cues.length; i++) captions += `${timestamp(actor.cues[i].at)} --> ${timestamp(actor.cues[i + 1]?.at ?? duration)}\n${actor.cues[i].text}\n\n`;
  await writeFile(`${out}/${actor.id}.vtt`, captions, 'utf8');report.clips.push({ id: actor.id, file: `${actor.id}.webm`, captions: `${actor.id}.vtt`, duration_ms: duration, speed: 1, cuts: 0 });await save();
}
async function get(actor, path) { const r = await actor.page.request.get(base + path, { headers: actor.headers });if (!r.ok()) throw new Error(`Read failed ${r.status()}`);return r.json(); }
async function waitRun(actor, identifier) {
  const started = Date.now();
  while (Date.now() - started < 240000) {
    const row = await get(actor, `/api/runs/${identifier}`);
    if (!['queued', 'running', 'cancel_requested'].includes(row.run_status || row.status)) { await delay(1200);return row; }
    await delay(500);
  }
  throw new Error('Recorded run deadline exceeded; no automatic paid replay');
}
async function invoke(actor, text, id) {
  const marker = `${out}/${id}.started.json`;
  try { await readFile(marker);throw new Error('Case already attempted; retain original recording'); } catch (error) { if (error.code !== 'ENOENT') throw error; }
  await actor.page.locator('.new-conversation').click();await actor.page.getByRole('textbox', { name: '输入消息' }).fill(text);await delay(1000);
  const submitted = actor.page.waitForResponse(r => r.request().method() === 'POST' && new URL(r.url()).pathname === '/api/runs');
  await actor.page.getByRole('button', { name: '发送消息', exact: true }).click();const response = await submitted;
  if (response.status() !== 202) throw new Error('Recorded run submission failed');const row = await response.json();
  await writeFile(marker, JSON.stringify({ id, run_id: row.run_id, client_request_id: row.client_request_id, automatic_replay: false }, null, 2));
  return waitRun(actor, row.run_id);
}
async function normal() {
  const a = await open('a', '01-checkpoint-recovery-and-confirmation');
  try {
    cue(a, '回看上一次真实运行的向量加载异常；从已保存的检查点继续，未重发同一问题。');
    const original = JSON.parse(await readFile(`${out}/compound-policy-ticket.started.json`, 'utf8'));
    await a.page.locator('.conversation-select').filter({ hasText: '自动续费' }).first().click();
    await a.page.getByRole('button', { name: '恢复上轮处理', exact: true }).waitFor();await delay(1600);
    const recovery = a.page.waitForResponse(r => r.request().method() === 'POST' && /\/runs\/resume$/.test(new URL(r.url()).pathname));
    await a.page.getByRole('button', { name: '恢复上轮处理', exact: true }).click();const recovered = await (await recovery).json();
    await writeFile(`${out}/compound-recovery.started.json`, JSON.stringify({ run_id: recovered.run_id, original_run_id: original.run_id, explicit_resume: true }, null, 2));
    const row = await waitRun(a, recovered.run_id);const e = row.result_event || {};
    await writeFile(`${out}/normal-result.private.json`, JSON.stringify(row, null, 2));
    const result = { id: 'compound_policy_ticket', original_run_id: original.run_id, resumed_run_id: row.run_id, status: row.run_status, agent_steps: e.agent_steps, citations: e.citations?.length || 0, business_completed: false };
    report.cases.push(result);await save();
    if (!e.action_request?.action_id) {
      cue(a, '本次未形成可确认草稿；保留真实未完成结果，不算办理成功。');await a.page.screenshot({ path: `${out}/normal-result.png`, fullPage: true });await delay(2500);return;
    }
    const action = e.action_request;const card = a.page.getByRole('region', { name: '申请确认', exact: true });
    await card.scrollIntoViewIfNeeded();await expect(card.getByRole('button', { name: '确认申请', exact: true })).toBeDisabled();
    cue(a, '生成草稿不等于写入；未勾选核对时，确认按钮不可用。');
    const denied = await a.page.request.post(`${base}/api/action-requests/${action.action_id}/execute`, { headers: a.headers, data: { parameter_hash: action.parameter_hash } });
    result.preapproval_execution_status = denied.status();expect([403, 409]).toContain(denied.status());
    await a.page.screenshot({ path: `${out}/approval-gate.png`, fullPage: true });await delay(1800);
    await card.getByRole('checkbox').check();cue(a, '自动化脚本模拟明确的用户确认，不是模型自行授予权限。');
    await card.getByRole('button', { name: '确认申请', exact: true }).click();await card.getByRole('button', { name: '继续办理', exact: true }).waitFor();
    const resume = a.page.waitForResponse(r => r.request().method() === 'POST' && /\/runs\/resume$/.test(new URL(r.url()).pathname));
    await card.getByRole('button', { name: '继续办理', exact: true }).click();const resumed = await (await resume).json();const completed = await waitRun(a, resumed.run_id);const final = completed.result_event || {};
    result.resume_run_id = resumed.run_id;result.ticket_id = final.action_execution?.ticket_id;result.business_completed = Boolean(result.ticket_id);
    await writeFile(`${out}/normal-execution.private.json`, JSON.stringify(completed, null, 2));
    if (!result.business_completed) throw new Error('No committed receipt returned');
    cue(a, '已提交的工单回执来自数据库事务；本项目不执行资金退款。');
    await a.page.getByRole('button', { name: `${result.ticket_id} · 查看工单` }).click();await a.page.getByRole('region', { name: '工单详情' }).waitFor();
    await a.page.screenshot({ path: `${out}/committed-ticket.png`, fullPage: true });await delay(2000);
  } finally { await close(a); }
}
async function manual() {
  const a = await open('staff', '02-manual-ticket-resolved-and-closed');
  try {
    const initial = await get(a, `/api/tickets/${fixture.manual_ticket}`);
    cue(a, `人工登记示例，当前状态${initial.ticket.status}，继续解决并关闭；不是模型自动处理。`);
    await a.page.getByRole('button', { name: '客服工作台', exact: true }).click();await a.page.locator('.desk-list button').filter({ hasText: fixture.manual_ticket }).click();
    for (const status of ['processing', 'resolved', 'closed']) {
      const current = await get(a, `/api/tickets/${fixture.manual_ticket}`);
      if (['created', 'processing', 'resolved', 'closed'].indexOf(current.ticket.status) >= ['created', 'processing', 'resolved', 'closed'].indexOf(status)) continue;
      const detail = a.page.getByRole('region', { name: '工单详情' });await detail.getByLabel('目标状态').selectOption(status);
      await detail.getByLabel('处理原因').fill('合成演示：客服核对后记录处理结果。');
      const response = a.page.waitForResponse(r => r.request().method() === 'POST' && new URL(r.url()).pathname.endsWith('/transitions'));
      await detail.getByRole('button', { name: '确认更新状态', exact: true }).click();expect((await response).status()).toBe(200);cue(a, `客服提交实际状态变更：${status}；事件和版本持久化。`);await delay(1600);
    }
    const final = await get(a, `/api/tickets/${fixture.manual_ticket}`);expect(final.ticket.status).toBe('closed');
    await a.page.screenshot({ path: `${out}/manual-ticket-closed.png`, fullPage: true });report.cases.push({ id: 'manual_ticket_lifecycle', ticket_id: fixture.manual_ticket, initial_status: initial.ticket.status, status: final.ticket.status, source: 'manual_registration', llm_calls: 0 });await delay(1500);
  } finally { await close(a); }
}
async function negative() {
  const a = await open('b', '03-foreign-order-refusal');
  try {
    cue(a, '用户B尝试查询仅属于用户A的合成订单；真实服务端按主体限制访问。');
    const direct = await a.page.request.get(`${base}/api/orders/${fixture.order_a}`, { headers: a.headers });expect(direct.status()).toBe(404);
    const row = await invoke(a, fixture.negative_prompt, 'foreign-order-refusal');const e = row.result_event || {};
    await writeFile(`${out}/negative-result.private.json`, JSON.stringify(row, null, 2));
    const hidden = !(e.response || '').includes('演示订单商品') && !e.action_execution?.ticket_id;expect(hidden).toBeTruthy();
    cue(a, '服务端拒绝跨用户查单；通用核实提示属于保守处理，不冒充具体任务成功。');
    await a.page.screenshot({ path: `${out}/foreign-order-refused.png`, fullPage: true });
    report.cases.push({ id: 'foreign_order_refusal', run_id: row.run_id, direct_api_status: direct.status(), unauthorized_facts_hidden: hidden, business_execution: Boolean(e.action_execution?.ticket_id) });await delay(2500);
  } finally { await close(a); }
}
async function registration() {
  const a = await open('a', '04-agent-registration-and-consent');
  try {
    const protocol = JSON.parse(await readFile(`${out}/additional-demo-protocol.json`, 'utf8'));
    cue(a, '独立的普通工单登记案例；保留前面复合任务未完成的结果，不替换评分。');
    const row = await invoke(a, protocol.new_cases.general_registration, 'general-registration');const e = row.result_event || {};
    await writeFile(`${out}/registration-result.private.json`, JSON.stringify(row, null, 2));
    const result = { id: 'general_registration', run_id: row.run_id, agent_steps: e.agent_steps, business_completed: false };report.cases.push(result);await save();
    if (!e.action_request?.action_id) { cue(a, '这次没有形成可确认草稿，未创建工单。');await delay(2500);return; }
    const action = e.action_request;const card = a.page.getByRole('region', { name: '申请确认', exact: true });await card.scrollIntoViewIfNeeded();
    await expect(card.getByRole('button', { name: '确认申请', exact: true })).toBeDisabled();
    const denied = await a.page.request.post(`${base}/api/action-requests/${action.action_id}/execute`, { headers: a.headers, data: { parameter_hash: action.parameter_hash } });
    result.preapproval_execution_status = denied.status();expect([403, 409]).toContain(denied.status());cue(a, '未确认执行被服务器阻止；勾选并确认是脚本模拟的明确用户决定。');
    await a.page.screenshot({ path: `${out}/approval-gate.png`, fullPage: true });await delay(1500);await card.getByRole('checkbox').check();
    await card.getByRole('button', { name: '确认申请', exact: true }).click();await card.getByRole('button', { name: '继续办理', exact: true }).waitFor();
    const resumed = a.page.waitForResponse(r => r.request().method() === 'POST' && /\/runs\/resume$/.test(new URL(r.url()).pathname));
    await card.getByRole('button', { name: '继续办理', exact: true }).click();const resume = await (await resumed).json();const completed = await waitRun(a, resume.run_id);const final = completed.result_event || {};
    await writeFile(`${out}/registration-execution.private.json`, JSON.stringify(completed, null, 2));
    result.resume_run_id = resume.run_id;result.ticket_id = final.action_execution?.ticket_id;result.business_completed = Boolean(result.ticket_id);
    if (!result.business_completed) throw new Error('No committed receipt returned');
    cue(a, '确认后事务提交，返回真实工单和幂等回执；没有资金退款。');
    const duplicate = await a.page.request.post(`${base}/api/action-requests/${action.action_id}/execute`, { headers: a.headers, data: { parameter_hash: action.parameter_hash } });
    expect(duplicate.status()).toBe(200);const receipt = await duplicate.json();expect(receipt.ticket_id).toBe(result.ticket_id);result.duplicate_receipt_reused = true;
    await a.page.getByRole('button', { name: `${result.ticket_id} · 查看工单` }).click();await a.page.getByRole('region', { name: '工单详情' }).waitFor();
    await a.page.screenshot({ path: `${out}/committed-ticket.png`, fullPage: true });await delay(2300);
  } finally { await close(a); }
}
async function rag() {
  const a = await open('a', '05-rag-and-original-citation');
  try {
    const protocol = JSON.parse(await readFile(`${out}/additional-demo-protocol.json`, 'utf8'));
    cue(a, '独立政策咨询，调用真实本地向量与重排及网关模型，结果不替换前面的复合失败。');
    const row = await invoke(a, protocol.new_cases.single_rag, 'single-rag');const e = row.result_event || {};
    await writeFile(`${out}/rag-result.private.json`, JSON.stringify(row, null, 2));
    report.cases.push({ id: 'single_rag', run_id: row.run_id, status: e.knowledge_result?.status, citations: e.citations?.length || 0, agent_steps: e.agent_steps });
    if (e.citations?.length) { cue(a, '打开该回答实际引用的原文切片，保留文档版本与来源。');await a.page.getByRole('button', { name: /核对引用正文/ }).first().click();await a.page.locator('.citation-preview strong').first().waitFor(); }
    await a.page.screenshot({ path: `${out}/rag-citation.png`, fullPage: true });await delay(2300);
  } finally { await close(a); }
}
try {
  const stageIndex = process.argv.indexOf('--stage');const selected = stageIndex >= 0 ? process.argv[stageIndex + 1].split(',') : ['normal', 'manual', 'negative'];
  for (const [name, fn] of [['normal', normal], ['manual', manual], ['negative', negative], ['registration', registration], ['rag', rag]]) {
    if (!selected.includes(name)) continue;
    try { await fn(); } catch (error) { report.cases.push({ id: name, status: 'recording_error', error: error.message });await save(); }
  }
  report.completed = true;
} finally {
  for (const a of contexts) await close(a).catch(() => {});await Promise.race([browser.close(), delay(15000)]);await save();
}
console.log(JSON.stringify({ completed: report.completed, clips: report.clips.length, cases: report.cases.map(r => ({ id: r.id, status: r.status, business_completed: r.business_completed })) }));
