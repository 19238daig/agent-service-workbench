import { test, expect, type Page } from '@playwright/test';

const revision = {
  id: 'rev-1', topic_id: 'topic-1', revision_no: 1, base_revision_id: null, revision_kind: 'compiled',
  index_id: 'idx-1', status: 'in_review', title: '寄回商品后如何判断退款阶段', content_hash: 'a'.repeat(64),
  input_hash: 'b'.repeat(64), compiler_hash: 'c'.repeat(64), job_id: 'job-1', created_at: '2026-12-16T08:00:00Z',
  published_at: null, claim_count: 1, document_count: 1,
};
const topic = {
  id: 'topic-1', domain: 'consumer_reference', topic_key: 'refund.after_return', scope: 'public',
  title: revision.title, status: 'in_review', active_revision_id: null, latest_revision_id: 'rev-1',
  latest_revision_no: 1, latest_status: 'in_review', source_count: 1, source_families: ['returns-policy'],
  selector: { source_families: ['returns-policy'], topic_terms: ['退货签收'] }, revision_count: 1,
  unresolved_conflicts: 0, conflict_keys: [], last_review_at: '2026-12-16T08:00:00Z',
  validity: { valid: false, reasons: ['WIKI_NOT_PUBLISHED'] }, pending_reasons: ['WIKI_NOT_PUBLISHED'], versions: [revision],
};
const quote = '消费者退回的商品完好的，网络商品销售者应当在收到退回商品之日起七日内向消费者返还已支付的商品价款。';
const detail = {
  revision, topic: { id: 'topic-1', domain: 'consumer_reference', topic_key: 'refund.after_return', scope: 'public',
    selector: topic.selector, active_revision_id: null, lock_version: 1 },
  body: { title: revision.title, aliases: ['寄回了还没退款'], related_topics: [], open_questions: ['不同支付渠道实际到账时间？'] },
  claims: [{ id: 'claim-1', key: 'refund_after_return', position: 0,
    statement: '消费者退回的商品完好的，网络商品销售者应当在收到退回商品之日起七日内返还已支付价款。',
    conditions: ['退回商品完好'], exceptions: [], conflict_state: 'none',
    evidence: [{ id: 'ev-1', chunk_id: 'chunk-21', document_id: 'doc-21', document_version: 'v1', quote,
      start_offset: 12, end_offset: 12 + quote.length, source: 'policy.html', title: '公开政策原件',
      page: 2, heading: '第十三条', locator: {} }] }],
  terms: [{ normalized_term: '退货签收', term_type: 'term' }, { normalized_term: '寄回了还没退款', term_type: 'alias' }],
  links: [],
  validation: { errors: [], warnings: [], conflict_keys: [] },
  diff: { base_revision_id: null, title: { before: null, after: revision.title, changed: false },
    aliases: { added: ['寄回了还没退款'], removed: [] },
    claims: [{ key: 'refund_after_return', change: 'added', before: null, after: '消费者退回的商品完好的…' }],
    related_topics: { added: [], removed: [] } },
  events: [{ id: 'event-1', topic_id: 'topic-1', revision_id: 'rev-1', actor_id: 'admin-1',
    event_type: 'compile_draft_created', reason_code: 'VALIDATED', request_id: 'job-1', created_at: '2026-12-16T08:00:00Z' }],
  validity: { valid: false, reasons: ['WIKI_NOT_PUBLISHED'] }, publish_blockers: [], can_publish: true,
  active_index_id: 'idx-1', active_revision_id: null, history: [revision],
};
const publishedDetail = {
  ...detail,
  revision: { ...revision, status: 'published', published_at: '2026-12-16T09:00:00Z' },
  topic: { ...detail.topic, active_revision_id: 'rev-1' },
  validity: { valid: true, reasons: [] }, can_publish: false, active_revision_id: 'rev-1',
  publish_blockers: ['WIKI_ALREADY_ACTIVE'],
  history: [{ ...revision, status: 'published', published_at: '2026-12-16T09:00:00Z' }],
};

async function setup(page: Page, role = 'admin', current = detail) {
  await page.route('**/api/**', route => route.fulfill({ status: 404, json: { detail: 'Not mocked' } }));
  await page.route('**/api/auth/refresh', route => route.fulfill({ json: { access_token: 'fixture-token', user: { id: 'product-user', display_name: '验收用户', role } } }));
  await page.route('**/api/sessions?*', route => route.fulfill({ json: { sessions: [], has_more: false } }));
  await page.route('**/health', route => route.fulfill({ json: { chat_ready: true } }));
  await page.route('**/api/admin/knowledge/documents?*', route => route.fulfill({ json: { documents: [], total: 0, has_more: false } }));
  await page.route('**/api/admin/knowledge/events', route => route.fulfill({ json: { events: [] } }));
  await page.route('**/api/admin/wiki/topics?*', route => route.fulfill({ json: { topics: [{ ...topic, status: current.revision.status, active_revision_id: current.active_revision_id, title: current.revision.title }], total: 1, has_more: false, active_index_id: 'idx-1' } }));
  await page.route('**/api/admin/wiki/revisions/rev-1', route => route.fulfill({ json: current }));
  await page.route('**/api/admin/jobs', route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: { jobs: [] } });
    return route.fulfill({ status: 202, json: { id: 'job-wiki-1', kind: 'wiki_compile', status: 'queued' } });
  });
}

async function openRevision(page: Page) {
  await page.goto('/#/knowledge');
  await page.getByRole('tab', { name: '主题页' }).click();
  const list = page.getByRole('region', { name: '主题页列表' });
  await list.getByRole('button', { name: /寄回商品后如何判断退款阶段/ }).click();
  const panel = page.getByRole('region', { name: '主题页版本详情' });
  await expect(panel).toContainText(quote);
  return panel;
}

test('admin reviews topic evidence, versions and impact, then publishes with exact binding', async ({ page }) => {
  await setup(page);
  let body: Record<string, unknown> | undefined;
  await page.route('**/api/admin/wiki/revisions/rev-1/publish', route => {
    body = route.request().postDataJSON();
    return route.fulfill({ json: { topic_id: 'topic-1', revision_id: 'rev-1', status: 'published',
      active_revision_id: 'rev-1', revision_no: 1, previous_active_revision_id: null, index_id: 'idx-1' } });
  });
  const panel = await openRevision(page);
  await expect(panel).toContainText('公开政策原件');
  await expect(panel).toContainText('版本 v1');
  await expect(panel).toContainText('chunk-21');
  await expect(panel.getByRole('region', { name: '发布影响范围' })).toContainText('idx-1');
  await expect(panel.getByRole('region', { name: '断言与原文' })).toContainText(quote);
  await expect(panel.getByRole('button', { name: '确认发布主题页' })).toBeDisabled();
  await panel.getByLabel('审核意见').fill('已逐条核对原文、版本和例外条件');
  await panel.getByRole('checkbox', { name: '我已核对断言、引文、版本、影响范围和冲突状态' }).check();
  await panel.getByRole('button', { name: '确认发布主题页' }).click();
  await expect(panel).toContainText('主题页版本已发布');
  await expect.poll(() => body).toMatchObject({ expected_active_revision_id: null, expected_index_id: 'idx-1', review_note: '已逐条核对原文、版本和例外条件' });
  expect(body?.client_request_id).toBeTruthy();
  await expect(page.getByRole('alert')).toHaveCount(0);
});

test('publish 409 and malformed receipts never show success and refresh the detail', async ({ page }) => {
  await setup(page);
  let detailCalls = 0;
  let mode: 'conflict' | 'malformed' = 'conflict';
  await page.route('**/api/admin/wiki/revisions/rev-1', route => { detailCalls++;return route.fulfill({ json: detail }); });
  await page.route('**/api/admin/wiki/revisions/rev-1/publish', route => {
    if (mode === 'conflict') return route.fulfill({ status: 409, json: { detail: '主题页活动版本已变化，请刷新后重试。', error: { code: 'WIKI_ACTIVE_REVISION_CHANGED', message: '主题页活动版本已变化，请刷新后重试。' } } });
    return route.fulfill({ json: { status: 'published-but-missing-ids' } });
  });
  const panel = await openRevision(page);
  await panel.getByRole('checkbox', { name: '我已核对断言、引文、版本、影响范围和冲突状态' }).check();
  await panel.getByRole('button', { name: '确认发布主题页' }).click();
  await expect(panel.getByRole('alert')).toContainText('主题页活动版本已变化');
  await expect(panel).not.toContainText('主题页版本已发布');
  await expect.poll(() => detailCalls).toBeGreaterThanOrEqual(2);
  mode = 'malformed';
  await panel.getByRole('button', { name: '确认发布主题页' }).click();
  await expect(panel.getByRole('alert')).toContainText('服务回执异常');
  await expect(panel).not.toContainText('主题页版本已发布');
});

test('lost publish receipt keeps the same request id on retry and never duplicates success', async ({ page }) => {
  await setup(page);
  const requests: Record<string, unknown>[] = [];
  await page.route('**/api/admin/wiki/revisions/rev-1/publish', route => {
    requests.push(route.request().postDataJSON());
    if (requests.length === 1) return route.abort('failed');
    return route.fulfill({ json: { topic_id: 'topic-1', revision_id: 'rev-1', status: 'published', active_revision_id: 'rev-1', revision_no: 1, previous_active_revision_id: null, index_id: 'idx-1' } });
  });
  const panel = await openRevision(page);
  await panel.getByRole('checkbox', { name: '我已核对断言、引文、版本、影响范围和冲突状态' }).check();
  await panel.getByRole('button', { name: '确认发布主题页' }).click();
  await expect(panel.getByRole('alert')).toContainText('提交结果暂未确认');
  await expect(panel).not.toContainText('主题页版本已发布');
  await panel.getByRole('button', { name: '确认发布主题页' }).click();
  await expect(panel).toContainText('主题页版本已发布');
  await expect.poll(() => requests.length).toBe(2);
  expect(requests[0].client_request_id).toBeTruthy();
  expect(requests[1].client_request_id).toBe(requests[0].client_request_id);
  await expect(panel.getByRole('alert')).toHaveCount(0);
});

test('active topic can be withdrawn with reason and recompiled through a wiki_compile job', async ({ page }) => {
  await setup(page, 'admin', publishedDetail);
  let withdrawBody: Record<string, unknown> | undefined;
  await page.route('**/api/admin/wiki/topics/topic-1/withdraw', route => {
    withdrawBody = route.request().postDataJSON();
    return route.fulfill({ json: { topic_id: 'topic-1', revision_id: 'rev-1', status: 'withdrawn', active_revision_id: null } });
  });
  let jobBody: Record<string, unknown> | undefined;
  await page.route('**/api/admin/jobs', route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: { jobs: [] } });
    jobBody = route.request().postDataJSON();
    return route.fulfill({ status: 202, json: { id: 'job-wiki-1', kind: 'wiki_compile', status: 'queued' } });
  });
  const panel = await openRevision(page);
  page.on('dialog', dialog => void dialog.accept());
  await panel.getByLabel('撤回原因').fill('政策复核撤回');
  await panel.getByRole('button', { name: '确认撤回主题页' }).click();
  await expect(panel).toContainText('主题页已撤回');
  await expect.poll(() => withdrawBody).toMatchObject({ expected_active_revision_id: 'rev-1', reason: '政策复核撤回', reason_code: 'manual_withdraw' });
  expect(withdrawBody?.client_request_id).toBeTruthy();
  await panel.getByRole('button', { name: '重新编译主题页' }).click();
  await expect(page.getByRole('tab', { name: '后台任务' })).toHaveAttribute('aria-selected', 'true');
  await expect.poll(() => jobBody).toMatchObject({ work: { kind: 'wiki_compile', topic_id: 'topic-1' } });
  expect(jobBody?.idempotency_key).toBeTruthy();
});

test('customer role cannot see the wiki tab or reach the admin desk', async ({ page }) => {
  await setup(page, 'customer');
  await page.goto('/#/knowledge');
  await expect(page.getByRole('textbox', { name: '输入消息' })).toBeVisible();
  await expect(page.getByRole('tab', { name: '主题页' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '知识管理', exact: true })).toHaveCount(0);
});
