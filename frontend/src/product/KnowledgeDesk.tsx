import { useEffect, useRef, useState } from 'react';
import { apiFetch } from '../auth';
import { BookOpen, ChevronRight, RefreshCw, Upload, FileText } from 'lucide-react';
import type { User } from '../auth';
import { DeskError, post, request, useCommand, useResource } from './api';
import { date, label, type Document, type IndexVersion, type Job, type WikiRevisionDetail, type WikiTopic } from './types';
import { uid } from '../workspace';
import { usePageEnter, useRevealIn } from '../ui/motion';

const wikiStatusNames: Record<string, string> = {
  pending: '待构建', draft: '草稿', in_review: '待审核', published: '已发布', blocked: '已停止',
  stale: '内容已变化', withdrawn: '已撤回', superseded: '历史版本',
};
const wikiReasonNames: Record<string, string> = {
  WIKI_NOT_COMPILED: '尚未编译', WIKI_NOT_PUBLISHED: '尚未发布', WIKI_REVISION_STALE: '版本已过期',
  WIKI_REVISION_BLOCKED: '校验未通过', WIKI_REVISION_WITHDRAWN: '已撤回', WIKI_REVISION_STALE_TITLE: '版本已过期',
  WIKI_INPUT_CHANGED: '资料、版本或权限已变化', WIKI_INDEX_CHANGED: '活动索引已切换',
  WIKI_CONTENT_HASH_MISMATCH: '内容哈希不一致', WIKI_CONFLICT_UNRESOLVED: '存在未解决冲突',
  WIKI_QUOTE_NOT_FOUND: '引文未在对应切片中找到', WIKI_QUOTE_AMBIGUOUS: '引文出现多次但未给出明确位置',
  WIKI_QUOTE_OFFSET_MISMATCH: '引文偏移与原文不符', WIKI_QUOTE_INVALID: '引文偏移无效',
  WIKI_EVIDENCE_NOT_IN_INPUT: '引文不在主题选材范围内', WIKI_EVIDENCE_NOT_CURRENT: '引文来源已失效',
  WIKI_EVIDENCE_CHANGED: '引文版本或哈希已变化', WIKI_ALIAS_TOO_BROAD: '别名过于宽泛',
  WIKI_LINK_SELF: '关联主题不能指向自身', WIKI_NEGATION_REVIEW_REQUIRED: '否定语义需人工复核',
  WIKI_ALREADY_ACTIVE: '已是当前活动版本', ACTIVE_VECTOR_INDEX_MISSING: '没有活动向量索引',
  WIKI_EVIDENCE_ID_UNKNOWN: '合并阶段引用了不存在的证据编号', WIKI_CLAIM_NO_EVIDENCE: '断言缺少引文',
  WIKI_CROSS_DOCUMENT: '引文与切片文档不匹配',
};
const wikiEventNames: Record<string, string> = {
  topic_created: '创建主题页', compile_draft_created: '生成待审核版本', compile_blocked: '编译结果被拦截',
  compile_deduplicated: '命中相同输入复用版本', compile_rejected: '编译被拒绝', compile_cancelled: '编译已停止',
  compile_stale: '编译期间资料已变化', manual_revision_created: '创建人工修订', published: '发布版本',
  rolled_back: '回滚并激活历史版本', withdrawn: '撤回主题页', stale_marked: '标记为过期',
};
const wikiStatus = (status?: string) => status ? wikiStatusNames[status] || label(status) : '—';
const wikiReason = (code: string) => wikiReasonNames[code] || code;
const wikiEventName = (eventType: string) => wikiEventNames[eventType] || label(eventType);

function DocumentPanel({ id, onChanged }: { id: string; onChanged: () => void }) {
  const source = useResource<Document>(`/api/admin/knowledge/documents/${encodeURIComponent(id)}`);const command = useCommand();
  const [checked, setChecked] = useState(false);const [notice, setNotice] = useState('');const doc = source.data;
  async function change(kind: 'publish' | 'withdraw') {
    if (!doc) return;
    if (kind === 'withdraw' && !window.confirm(`确认撤回文档「${doc.title}」？撤回后检索会排除此版本。`)) return;
    await command.run(async () => {
      const result = await post<{ document?: { status?: string } }>(`/api/admin/knowledge/documents/${encodeURIComponent(id)}/${kind}`, { content_hash: doc.content_hash, version: doc.version });
      const expected = kind === 'publish' ? 'published' : 'withdrawn';
      if (!result?.document || result.document.status !== expected) throw new DeskError('服务回执异常，文档状态未确认，请刷新后核实。', 'INVALID_RECEIPT');
      setNotice(kind === 'publish' ? '文档已发布。构建并校验索引后，可启用新版本。' : '文档已撤回，后续检索会排除此版本。');onChanged();
    });setChecked(false);source.refresh();
  }
  async function openFile() {
    await command.run(async () => {
      const response = await apiFetch(`/api/admin/knowledge/documents/${encodeURIComponent(id)}/file`);
      if (!response.ok) throw new Error('原文件不可用，请刷新文档核实。');
      const url = URL.createObjectURL(await response.blob());const link = document.createElement('a');link.href = url;link.download = doc?.source || 'knowledge-file';link.click();setTimeout(() => URL.revokeObjectURL(url), 60000);
    });
  }
  return <section className="desk-card" aria-label="知识文档详情"><h2>文档详情</h2>{source.error && <p role="alert" className="desk-error">{source.error}</p>}{source.loading && !doc && <p role="status">正在读取文档…</p>}
    {doc && <><div className="desk-line"><h3>{doc.title}</h3><span className="desk-status">{label(doc.status)}</span></div><dl className="desk-facts"><div><dt>版本 / 可见范围</dt><dd>{doc.version} / {label(doc.access_scope)}</dd></div><div><dt>发布者</dt><dd>{doc.publisher || '未提供'}</dd></div><div><dt>许可</dt><dd>{doc.license || '未提供'}</dd></div><div><dt>生效日期 / 切片</dt><dd>{doc.effective_from} / {doc.chunks} 块</dd></div></dl>
      <button className="desk-secondary" disabled={command.busy} onClick={() => void openFile()}><FileText size={16} aria-hidden="true" />下载原文件</button>
      <section className="desk-form-section"><h3>切片预览</h3>{doc.preview?.map(chunk => <div className="chunk-preview" key={chunk.id}><strong>{chunk.page ? `第 ${chunk.page} 页` : chunk.heading || '文档正文'}</strong><p>{chunk.content}</p></div>)}</section>
      {['draft', 'published'].includes(doc.status) && <div className="desk-form-section"><label className="desk-check"><input type="checkbox" checked={checked} onChange={e => setChecked(e.target.checked)} disabled={command.busy} />我已核对来源、有效期和可见范围</label>
        <button className={doc.status === 'draft' ? 'desk-primary' : 'desk-secondary'} disabled={!checked || command.busy || !!source.error} onClick={() => void change(doc.status === 'draft' ? 'publish' : 'withdraw')}>{doc.status === 'draft' ? '确认发布文档' : '确认撤回文档'}</button></div>}
      {doc.status === 'withdrawn' && <p className="desk-hint">已撤回的版本不能重新发布。需要更新时，请使用新的文档版本入库。</p>}
    </>}{notice && <p className="desk-success" role="status">{notice}</p>}{command.error && <p className="desk-error" role="alert">{command.error}</p>}
  </section>;
}

function UploadDocument({ user, onQueued }: { user: User; onQueued: (job: Job) => void }) {
  const [file, setFile] = useState<File>();const [title, setTitle] = useState('');const [sourceKey, setSourceKey] = useState('');const [version, setVersion] = useState('1');
  const [publisher, setPublisher] = useState('');const [license, setLicense] = useState('');const [url, setUrl] = useState('');const [scope, setScope] = useState('private');const [domain, setDomain] = useState('consumer_reference');
  const [effective, setEffective] = useState(new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Shanghai' }));const [chunker, setChunker] = useState('structural');
  const command = useCommand();const submitted = useRef<{ serial: string; key: string } | undefined>(undefined);
  async function upload() {
    await command.run(async () => {
      if (!file || !file.size || file.size > 25 * 1024 * 1024 || !/\.(pdf|html?|md|txt)$/i.test(file.name)) throw new Error('请选择25MiB以内的文本PDF、HTML、Markdown或TXT文件。');
      const artifact = await request<{ artifact_sha256: string; extension: string }>(`/api/admin/job-artifacts?filename=${encodeURIComponent(file.name)}`, { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file });
      const work = { kind: 'ingest', artifact_sha256: artifact.artifact_sha256, extension: artifact.extension, publish: false,
        document: { source_key: sourceKey, title, version, publisher, license, source_url: url || null, domain, access_scope: scope,
          owner_id: scope === 'private' ? user.id : null, effective_from: effective, source_type: 'operator_document', expected_sha256: artifact.artifact_sha256 }, options: { chunker } };
      const serial = JSON.stringify(work);if (submitted.current?.serial !== serial) submitted.current = { serial, key: uid() };
      const job = await post<Job>('/api/admin/jobs', { idempotency_key: submitted.current.key, work });
      if (!job?.id || !job.kind || !job.status) throw new DeskError('服务回执异常，任务未确认入队，请刷新后台任务核实。', 'INVALID_RECEIPT');
      onQueued(job);
    });
  }
  return <section className="desk-card upload-card"><h2>上传知识原文件</h2><p className="desk-hint">解析入库在后台运行，先保存为草稿。核对来源和切片后再发布。</p>
    <form onSubmit={e => { e.preventDefault();void upload(); }}>
      <label className="desk-file"><Upload size={26} aria-hidden="true" /><strong>{file?.name || '选择知识文件'}</strong><span>PDF / HTML / Markdown / TXT · 最大25MiB</span><input type="file" aria-label="知识原文件" required accept=".pdf,.html,.htm,.md,.txt" disabled={command.busy} onChange={e => { const value = e.target.files?.[0];setFile(value);if (value && !title) setTitle(value.name.replace(/\.[^.]+$/, ''));if (!sourceKey) setSourceKey('operator-' + uid()); }} /></label>
      <div className="desk-fields"><label className="desk-field">文档标题<input required maxLength={180} value={title} onChange={e => setTitle(e.target.value)} /></label><label className="desk-field">来源标识<input required maxLength={256} value={sourceKey} onChange={e => setSourceKey(e.target.value)} /><small>同一资料更新版本时沿用标识。公开说明书可用 manual:型号小写，例如 manual:demo-x1。</small></label>
        <label className="desk-field">版本<input required maxLength={32} value={version} onChange={e => setVersion(e.target.value)} /></label><label className="desk-field">生效日期<input required type="date" value={effective} onChange={e => setEffective(e.target.value)} /></label>
        <label className="desk-field">发布者<input required maxLength={180} value={publisher} onChange={e => setPublisher(e.target.value)} /></label><label className="desk-field">使用许可<input required maxLength={180} value={license} onChange={e => setLicense(e.target.value)} /></label>
        <label className="desk-field">可见范围<select value={scope} onChange={e => setScope(e.target.value)}>{['private', 'public', 'support', 'admin'].map(s => <option key={s} value={s}>{label(s)}</option>)}</select></label>
        <label className="desk-field">知识集合<select value={domain} onChange={e => setDomain(e.target.value)}><option value="consumer_reference">消费与售后参考</option><option value="helpdesk_reference">客服流程参考</option></select></label>
        <label className="desk-field">切分方式<select value={chunker} onChange={e => setChunker(e.target.value)}><option value="structural">按文档结构切分</option><option value="article-merge">同条款合并</option><option value="bge-semantic">本地 BGE-M3 语义切分</option></select></label>
        <label className="desk-field">原始来源网址（可选）<input type="url" maxLength={2048} value={url} onChange={e => setUrl(e.target.value)} /></label>
      </div><button className="desk-primary" disabled={!file || command.busy}>{command.busy ? '正在提交…' : '上传并后台入库'}</button>
      {command.error && <p className="desk-error" role="alert">{command.error}</p>}
    </form>
  </section>;
}

function JobEvents({ id }: { id: string }) {
  const [after, setAfter] = useState(0);const source = useResource<{ events: { version: number; type: string; payload: { stage?: string; progress?: number; total?: number }; created_at: string }[] }>(`/api/admin/jobs/${encodeURIComponent(id)}/events?after=${after}`);
  return <section className="desk-form-section"><h3>任务执行记录</h3>{source.error && <p className="desk-error" role="alert">{source.error}</p>}<ol className="desk-timeline">{source.data?.events.map(e => <li key={e.version}><div className="desk-line"><strong>{label(e.type)}</strong><time>{date(e.created_at)}</time></div>{e.payload.total ? <p>{e.payload.progress}/{e.payload.total}</p> : null}</li>)}</ol><div className="desk-pages"><button disabled={!after} onClick={() => setAfter(0)}>回到首条</button><button disabled={source.data?.events.length !== 100} onClick={() => setAfter(source.data!.events.at(-1)!.version)}>下一页记录</button></div></section>;
}
function JobsPanel({ onDocument }: { onDocument: (id: string) => void }) {
  const source = useResource<{ jobs: Job[] }>('/api/admin/jobs', 3000);const command = useCommand();const [selected, setSelected] = useState('');
  async function mutate(job: Job, action: 'cancel' | 'retry') {
    if (!window.confirm(action === 'cancel' ? '确认停止该后台任务？已保存的结果会保留。' : '确认重试原后台任务？')) return;
    await command.run(async () => { await post(`/api/admin/jobs/${encodeURIComponent(job.id)}/${action}`, action === 'retry' ? { payload_hash: job.payload_hash } : {}); });source.refresh();
  }
  return <section className="desk-card"><header className="desk-card-heading"><h2>后台任务</h2><button className="desk-icon" onClick={source.refresh} aria-label="刷新后台任务"><RefreshCw size={16} /></button></header>
    <p className="desk-hint">文档解析、索引构建和评测的状态由服务器保存。停止任务不会撤回已保存的结果。</p>{source.error && <p className="desk-error" role="alert">{source.error}</p>}{!source.data?.jobs.length && !source.loading && <p className="desk-empty">尚未提交后台任务。</p>}
    <div className="job-list">{source.data?.jobs.map(job => <article key={job.id} className="job-row"><div className="desk-line"><strong>{label(job.kind)}</strong><span className="desk-status">{label(job.status)}</span></div><small>{date(job.created_at)} · 执行 {job.attempt}/{job.max_attempts} 次</small>
      {!!job.total && <><progress value={job.progress} max={job.total} aria-label="后台任务进度" /><p className="desk-meta">已处理 {job.progress}/{job.total}</p></>}{job.error_code && <p className="desk-error">错误编号：{job.error_code}</p>}
      <div className="desk-actions">{job.result?.document_id && <button className="desk-secondary" onClick={() => onDocument(job.result!.document_id!)}>核对入库文档</button>}
        {['queued', 'running', 'retry_wait'].includes(job.status) && <button className="desk-secondary" disabled={command.busy} onClick={() => void mutate(job, 'cancel')}>停止任务</button>}
        {job.status === 'failed' && job.attempt < job.max_attempts && <button className="desk-secondary" disabled={command.busy} onClick={() => void mutate(job, 'retry')}>重试原任务</button>}
        <button className="desk-text" onClick={() => setSelected(selected === job.id ? '' : job.id)}>查看执行记录</button></div>{selected === job.id && <JobEvents key={job.id} id={job.id} />}
    </article>)}</div>{command.error && <p className="desk-error" role="alert">{command.error}</p>}
  </section>;
}

function IndexPanel({ onQueued }: { onQueued: (job: Job) => void }) {
  const source = useResource<{ active_index_id: string | null; indexes: IndexVersion[] }>('/api/admin/knowledge/indexes');
  const audit = useResource<{ events: { id: string; kind: string; resource_id: string; created_at: string }[] }>('/api/admin/knowledge/events');
  const command = useCommand();const [target, setTarget] = useState('');const [checked, setChecked] = useState(false);const [notice, setNotice] = useState('');const submitted = useRef<{ kind: string; key: string } | undefined>(undefined);
  async function queue(kind: 'index' | 'retrieval_evaluation') {
    await command.run(async () => { if (submitted.current?.kind !== kind) submitted.current = { kind, key: uid() };const job = await post<Job>('/api/admin/jobs', { idempotency_key: submitted.current.key, work: kind === 'index' ? { kind } : { kind, split: 'validation' } });if (!job?.id || !job.kind || !job.status) throw new DeskError('服务回执异常，任务未确认入队，请刷新后台任务核实。', 'INVALID_RECEIPT');submitted.current = undefined;onQueued(job); });
  }
  async function activate() {
    if (!source.data || !target) return;
    await command.run(async () => { const result = await post<{ index_id?: string; active?: boolean }>(`/api/admin/knowledge/indexes/${encodeURIComponent(target)}/activate`, { expected_active_index_id: source.data!.active_index_id });if (result?.index_id !== target || result.active !== true) throw new DeskError('服务回执异常，索引切换未确认，请刷新后核实。', 'INVALID_RECEIPT');setNotice('新索引已启用，原版本保留。'); });setChecked(false);source.refresh();audit.refresh();
  }
  return <><section className="desk-card"><header className="desk-card-heading"><h2>向量索引版本</h2><button className="desk-icon" onClick={source.refresh} aria-label="刷新索引版本"><RefreshCw size={16} /></button></header>
    <p className="desk-hint">构建完成后先保留为待校验版本。启用前会核对实际模型、文档范围和向量完整性。</p><div className="desk-actions"><button className="desk-primary" disabled={command.busy} onClick={() => void queue('index')}>后台构建新索引</button><button className="desk-secondary" disabled={command.busy} onClick={() => void queue('retrieval_evaluation')}>运行开发检索评测</button></div>
    {source.error && <p className="desk-error" role="alert">{source.error}</p>}<div className="desk-list">{source.data?.indexes.map(index => <label className="index-choice" key={index.id}><input type="radio" name="index-version" value={index.id} checked={target === index.id} disabled={index.active || index.protocol !== 'dense-exact-v1'} onChange={() => { setTarget(index.id);setChecked(false); }} /><div><div className="desk-line"><strong>{index.documents ?? '—'} 份文档 · {index.chunks ?? '—'} 个向量</strong><span className="desk-status">{index.active ? '当前启用' : '待校验版本'}</span></div><code>{index.id}</code><small>{index.model_identity.embedding || '旧版模型'} · {date(index.created_at)}</small></div></label>)}</div>
    <label className="desk-check"><input type="checkbox" checked={checked} onChange={e => setChecked(e.target.checked)} disabled={!target || command.busy} />我已核对目标索引的文档范围和模型</label><button className="desk-secondary" disabled={!target || !checked || command.busy || !!source.error} onClick={() => void activate()}>校验并启用所选索引</button>
    {notice && <p className="desk-success" role="status">{notice}</p>}{command.error && <p className="desk-error" role="alert">{command.error}</p>}</section>
    <section className="desk-card"><h2>知识管理操作记录</h2>{audit.error && <p className="desk-error" role="alert">{audit.error}</p>}<ol className="desk-timeline">{audit.data?.events.map(e => <li key={e.id}><div className="desk-line"><strong>{{ document_published: '文档已发布', document_withdrawn: '文档已撤回', index_activated: '索引已切换' }[e.kind] || e.kind}</strong><time>{date(e.created_at)}</time></div><code>{e.resource_id}</code></li>)}</ol>{!audit.data?.events.length && <p className="desk-empty">暂无管理操作记录。</p>}</section></>;
}

function WikiCreateForm({ onCreated }: { onCreated: () => void }) {
  const [topicKey, setTopicKey] = useState('');const [domain, setDomain] = useState('consumer_reference');
  const [families, setFamilies] = useState('');const [terms, setTerms] = useState('');const [notice, setNotice] = useState('');
  const command = useCommand();
  async function create() {
    await command.run(async () => {
      const split = (value: string) => value.split(/[,，\n]/).map(item => item.trim()).filter(Boolean);
      const result = await post<{ id?: string }>('/api/admin/wiki/topics', { domain, topic_key: topicKey.trim(),
        selector: { source_families: split(families), topic_terms: split(terms) } });
      if (!result?.id) throw new DeskError('服务回执异常，主题页未确认创建，请刷新后核实。', 'INVALID_RECEIPT');
      setNotice('主题页已创建。提交编译任务生成待审核草稿后再发布。');setTopicKey('');onCreated();
    });
  }
  return <section className="desk-card"><h2>创建主题页</h2><p className="desk-hint">首版只整理当前有效的公开资料。需明确领域、来源族白名单和主题词；编译结果先进入审核，不会直接上线。</p>
    <form onSubmit={e => { e.preventDefault();void create(); }}><div className="desk-fields">
      <label className="desk-field">主题键<input required maxLength={120} value={topicKey} disabled={command.busy} onChange={e => setTopicKey(e.target.value)} placeholder="refund.after_return" /></label>
      <label className="desk-field">知识集合<select value={domain} disabled={command.busy} onChange={e => setDomain(e.target.value)}><option value="consumer_reference">消费与售后参考</option><option value="helpdesk_reference">客服流程参考</option></select></label>
      <label className="desk-field">来源族白名单（逗号分隔）<input required maxLength={2048} value={families} disabled={command.busy} onChange={e => setFamilies(e.target.value)} placeholder="public-native:returns.html" /></label>
      <label className="desk-field">主题词（逗号分隔，完整短语）<input required maxLength={1024} value={terms} disabled={command.busy} onChange={e => setTerms(e.target.value)} placeholder="退货签收, 退款进度" /></label>
    </div><button className="desk-secondary" disabled={command.busy}>{command.busy ? '正在创建…' : '创建主题页'}</button></form>
    {notice && <p className="desk-success" role="status">{notice}</p>}{command.error && <p className="desk-error" role="alert">{command.error}</p>}
  </section>;
}

function WikiRevisionPanel({ revisionId, onChanged, onSelect, onQueued }: { revisionId: string; onChanged: () => void; onSelect: (id: string) => void; onQueued: (job: Job) => void }) {
  const source = useResource<WikiRevisionDetail>(`/api/admin/wiki/revisions/${encodeURIComponent(revisionId)}`);const command = useCommand();
  const [checked, setChecked] = useState(false);const [note, setNote] = useState('');const [withdrawReason, setWithdrawReason] = useState('');const [notice, setNotice] = useState('');
  const publishRef = useRef<{ serial: string; key: string } | undefined>(undefined);const withdrawRef = useRef<{ serial: string; key: string } | undefined>(undefined);const compileRef = useRef<{ serial: string; key: string } | undefined>(undefined);
  const detail = source.data;
  async function publish() {
    if (!detail) return;
    if (!detail.active_index_id) throw new DeskError('没有活动向量索引，不能发布主题页。', 'ACTIVE_VECTOR_INDEX_MISSING', 409);
    const expectedIndex = detail.active_index_id;
    const serial = JSON.stringify([detail.topic.id, revisionId, detail.active_revision_id ?? null, expectedIndex, note]);
    if (publishRef.current?.serial !== serial) publishRef.current = { serial, key: uid() };
    const body = { expected_active_revision_id: detail.active_revision_id ?? null, expected_index_id: expectedIndex, client_request_id: publishRef.current.key, review_note: note };
    try {
      const result = await post<{ status?: string; revision_id?: string; active_revision_id?: string }>(`/api/admin/wiki/revisions/${encodeURIComponent(revisionId)}/publish`, body);
      if (result?.status !== 'published' || result.revision_id !== revisionId || result.active_revision_id !== revisionId) throw new DeskError('服务回执异常，发布结果未确认，请刷新后核实。', 'INVALID_RECEIPT');
      publishRef.current = undefined;setNotice('主题页版本已发布，线上增强将仅使用新的活动版本。');setChecked(false);source.refresh();onChanged();
    } catch (error) { if (error instanceof DeskError && error.status === 409) { source.refresh();onChanged(); } throw error; }
  }
  async function withdraw() {
    if (!detail || !detail.active_revision_id || !withdrawReason.trim()) return;
    if (!window.confirm('确认撤回当前活动主题页？撤回后线上会立即停止使用该版本。')) return;
    const expected = detail.active_revision_id;const reasonText = withdrawReason.trim();
    const serial = JSON.stringify([detail.topic.id, revisionId, expected, reasonText]);
    if (withdrawRef.current?.serial !== serial) withdrawRef.current = { serial, key: uid() };
    const body = { expected_active_revision_id: expected, client_request_id: withdrawRef.current.key, reason: reasonText, reason_code: 'manual_withdraw' };
    try {
      const result = await post<{ status?: string; revision_id?: string; active_revision_id?: string | null }>(`/api/admin/wiki/topics/${encodeURIComponent(detail.topic.id)}/withdraw`, body);
      if (result?.status !== 'withdrawn' || result.revision_id !== revisionId || result.active_revision_id !== null) throw new DeskError('服务回执异常，撤回结果未确认，请刷新后核实。', 'INVALID_RECEIPT');
      withdrawRef.current = undefined;setNotice('主题页已撤回，线上会立即停止使用该版本。');setWithdrawReason('');source.refresh();onChanged();
    } catch (error) { if (error instanceof DeskError && error.status === 409) { source.refresh();onChanged(); } throw error; }
  }
  async function recompile() {
    if (!detail) return;
    const topicId = detail.topic.id;const serial = JSON.stringify([topicId]);
    if (compileRef.current?.serial !== serial) compileRef.current = { serial, key: uid() };
    const job = await post<Job>('/api/admin/jobs', { idempotency_key: compileRef.current!.key, work: { kind: 'wiki_compile', topic_id: topicId } });
    if (!job?.id || job.kind !== 'wiki_compile' || !job.status) throw new DeskError('服务回执异常，编译任务未确认入队，请刷新后台任务核实。', 'INVALID_RECEIPT');
    compileRef.current = undefined;setNotice('已登记主题页编译任务。');onChanged();onQueued(job);
  }
  const evidenceCount = detail?.claims.reduce((sum, claim) => sum + claim.evidence.length, 0) ?? 0;
  const activeNumber = detail?.history.find(item => item.id === detail.active_revision_id)?.revision_no;
  const changedClaims = detail?.diff.claims.filter(item => item.change !== 'unchanged') ?? [];
  return <section className="desk-card" aria-label="主题页版本详情"><h2>主题页版本详情</h2>
    {source.error && <p className="desk-error" role="alert">{source.error}</p>}{source.loading && !detail && <p role="status">正在读取主题页版本…</p>}
    {detail && <>
      <div className="desk-line"><h3>{detail.revision.title}</h3><span className="desk-status" data-state={detail.revision.status}>{wikiStatus(detail.revision.status)}</span></div>
      <dl className="desk-facts">
        <div><dt>主题 / 领域</dt><dd>{detail.topic.topic_key} · {label(detail.topic.domain)}</dd></div>
        <div><dt>版本 / 来源</dt><dd>版本 {detail.revision.revision_no} · {detail.revision.revision_kind === 'manual' ? '人工修订' : '离线编译'} · {detail.revision.document_count} 份文档</dd></div>
        <div><dt>索引 / 创建时间</dt><dd>{detail.revision.index_id || '—'} · {date(detail.revision.created_at)}</dd></div>
        <div><dt>当前有效性</dt><dd>{detail.validity.valid ? '依赖与原文复核有效' : detail.validity.reasons.map(wikiReason).join('、')}</dd></div>
      </dl>
      {!detail.validity.valid && <p className="desk-error" role="status">该版本当前不可用于线上增强：{detail.validity.reasons.map(wikiReason).join('、')}。{detail.publish_blockers.length > 0 && ` 发布阻塞：${detail.publish_blockers.map(wikiReason).join('、')}。`}</p>}
      {detail.validation.errors.length > 0 && <section className="desk-form-section" aria-label="校验错误"><h3>校验错误</h3><ul>{detail.validation.errors.map((item, index) => <li key={index}><code>{item.code}</code> {item.message || wikiReason(item.code)}{item.claim_key ? ` · 断言 ${item.claim_key}` : ''}{item.chunk_id ? ` · 切片 ${item.chunk_id}` : ''}</li>)}</ul></section>}
      {detail.validation.warnings.length > 0 && <section className="desk-form-section" aria-label="人工复核提示"><h3>人工复核提示</h3><ul>{detail.validation.warnings.map((item, index) => <li key={index}><code>{item.code}</code> {item.message || wikiReason(item.code)}{item.claim_key ? ` · 断言 ${item.claim_key}` : ''}</li>)}</ul></section>}
      <section className="desk-form-section" aria-label="发布影响范围"><h3>发布影响范围</h3>
        <dl className="desk-facts">
          <div><dt>当前活动版本</dt><dd>{detail.active_revision_id ? (activeNumber ? `版本 ${activeNumber}` : detail.active_revision_id) : '无'}</dd></div>
          <div><dt>目标版本</dt><dd>版本 {detail.revision.revision_no}（{wikiStatus(detail.revision.status)}）</dd></div>
          <div><dt>活动索引</dt><dd>{detail.active_index_id || '—'}</dd></div>
          <div><dt>断言 / 引文</dt><dd>{detail.claims.length} 条断言 / {evidenceCount} 条原文引文</dd></div>
        </dl>
        {detail.publish_blockers.length > 0 && <p className="desk-hint">当前不可发布：{detail.publish_blockers.map(wikiReason).join('、')}</p>}
      </section>
      <section className="desk-form-section" aria-label="断言与原文"><h3>断言与原文对照</h3>
        {!detail.claims.length && <p className="desk-empty">该版本没有可展示的断言。</p>}
        {detail.claims.map(claim => <article className="chunk-preview" key={claim.key}>
          <div className="desk-line"><strong>{claim.statement}</strong><span className="desk-status">{claim.conflict_state === 'none' ? '无冲突' : wikiStatus(claim.conflict_state)}</span></div>
          <small>键：{claim.key}{claim.conditions.length ? ` · 适用条件：${claim.conditions.join('；')}` : ''}{claim.exceptions.length ? ` · 例外：${claim.exceptions.join('；')}` : ''}</small>
          {claim.evidence.map((evidence, index) => <div className="wiki-evidence" key={`${claim.key}-${evidence.chunk_id}-${index}`}>
            <blockquote>{evidence.quote}</blockquote>
            <small>{evidence.source || String(evidence.locator?.source || '') || '来源未知'} · {evidence.title || String(evidence.locator?.title || '')} · 版本 {evidence.document_version} · {evidence.page ? `第 ${evidence.page} 页` : evidence.heading || '原文'} · 偏移 {evidence.start_offset}–{evidence.end_offset} · 切片 <code>{evidence.chunk_id}</code> · 文档 <code>{evidence.document_id}</code></small>
          </div>)}
          {claim.unresolved_evidence?.map((item, index) => <p className="desk-error" key={`unresolved-${index}`}>未绑定引文：{item.error || 'invalid'} · {item.chunk_id || '—'} · {item.quote || ''}</p>)}
        </article>)}
      </section>
      <section className="desk-form-section" aria-label="版本差异"><h3>与基础版本的差异</h3>
        {!detail.diff.base_revision_id && <p className="desk-hint">这是该主题的首个版本，没有基础版本可比较。</p>}
        {detail.diff.base_revision_id && <>
          <div className="wiki-diff"><strong>标题</strong>：{detail.diff.title.before || '—'} → {detail.diff.title.after}{detail.diff.title.changed ? '（已变化）' : '（未变化）'}</div>
          <div className="wiki-diff"><strong>别名</strong>：新增 {detail.diff.aliases.added.join('、') || '无'}；移除 {detail.diff.aliases.removed.join('、') || '无'}</div>
          {changedClaims.length ? <ul>{changedClaims.map(item => <li key={item.key} className="wiki-diff"><code>{item.change}</code> {item.key}：{item.before || '—'} → {item.after || '—'}{item.evidence_changed ? '（引文有变化）' : ''}</li>)}</ul> : <p className="desk-hint">断言内容与基础版本一致。</p>}
        </>}
      </section>
      <section className="desk-form-section" aria-label="版本历史"><h3>版本历史</h3>
        <div className="desk-list">{detail.history.map(item => <button key={item.id} className={item.id === revisionId ? 'selected' : ''} onClick={() => onSelect(item.id)}><div className="desk-line"><strong>版本 {item.revision_no} · {item.title}</strong><span className="desk-status">{wikiStatus(item.status)}</span></div><small>{item.revision_kind === 'manual' ? '人工修订' : '离线编译'} · {date(item.created_at)} · {item.claim_count} 条断言</small></button>)}</div>
      </section>
      <section className="desk-form-section" aria-label="审核记录"><h3>审核与操作记录</h3>
        <ol className="desk-timeline">{detail.events.map(event => <li key={event.id}><div className="desk-line"><strong>{wikiEventName(event.event_type)}</strong><time>{date(event.created_at)}</time></div><small>{event.reason_code ? wikiReason(event.reason_code) : '—'}{event.request_id ? ` · 请求 ${event.request_id}` : ''}</small></li>)}</ol>
      </section>
      <div className="desk-actions"><button className="desk-secondary" disabled={command.busy} onClick={() => void command.run(recompile)}>重新编译主题页</button></div>
      {(detail.revision.status !== 'published' || detail.revision.id !== detail.active_revision_id) && <section className="desk-form-section" aria-label="发布审核"><h3>审核并发布</h3>
        <label className="desk-field">审核意见<textarea maxLength={500} value={note} disabled={command.busy} onChange={e => setNote(e.target.value)} /></label>
        <p className="desk-hint">发布会把活动版本切换为版本 {detail.revision.revision_no}，仅当活动索引、资料依赖、内容哈希和冲突检查全部通过时生效。若服务回执不确定，请刷新核实，不要重复提交。</p>
        <label className="desk-check"><input type="checkbox" checked={checked} onChange={e => setChecked(e.target.checked)} disabled={!detail.can_publish || command.busy} />我已核对断言、引文、版本、影响范围和冲突状态</label>
        <button className="desk-primary" disabled={!checked || !detail.can_publish || command.busy || !!source.error} onClick={() => void command.run(publish)}>确认发布主题页</button>
      </section>}
      {detail.active_revision_id === detail.revision.id && ['published', 'stale'].includes(detail.revision.status) && <section className="desk-form-section" aria-label="撤回主题页"><h3>撤回当前活动版本</h3>
        <p className="desk-hint">撤回后活动指针立即清空，线上停止使用此版本；历史与审计记录保留。已撤回版本不能直接重新激活。</p>
        <label className="desk-field">撤回原因<input required maxLength={500} value={withdrawReason} disabled={command.busy} onChange={e => setWithdrawReason(e.target.value)} /></label>
        <button className="desk-secondary" disabled={!withdrawReason.trim() || command.busy || !!source.error} onClick={() => void command.run(withdraw)}>确认撤回主题页</button>

      </section>}
      {notice && <p className="desk-success" role="status">{notice}</p>}{command.error && <p className="desk-error" role="alert">{command.error}</p>}
    </>}
  </section>;
}

const KNOWLEDGE_TABS = ['documents', 'wiki', 'upload', 'jobs', 'indexes'];
function initialKnowledgeRoute() {
  const parts = location.hash.replace(/^#\/?/, '').split('/');
  if (parts[0] !== 'knowledge') return { tab: 'documents', doc: '', topic: '' };
  const segment = parts[1] || 'documents';
  if (segment === 'doc') return { tab: 'documents', doc: decodeURIComponent(parts[2] || ''), topic: '' };
  if (segment === 'wiki') return { tab: 'wiki', doc: '', topic: decodeURIComponent(parts[2] || '') };
  return { tab: KNOWLEDGE_TABS.includes(segment) ? segment : 'documents', doc: '', topic: '' };
}
function setKnowledgeUrl(tab: string, docId?: string, topicId?: string) {
  const target = docId ? `#/knowledge/doc/${encodeURIComponent(docId)}`
    : topicId ? `#/knowledge/wiki/${encodeURIComponent(topicId)}` : `#/knowledge/${tab}`;
  try { history.replaceState(null, '', target); } catch { /* history optional */ }
}

function WikiPanel({ onQueued, initialTopic = '' }: { onQueued: (job: Job) => void; initialTopic?: string }) {
  const [statusFilter, setStatusFilter] = useState('');const [domainFilter, setDomainFilter] = useState('');const [offset, setOffset] = useState(0);
  const [selectedTopic, setSelectedTopic] = useState(initialTopic);const [selectedRevision, setSelectedRevision] = useState('');
  const params = new URLSearchParams({ limit: '20', offset: String(offset) });if (statusFilter) params.set('status', statusFilter);if (domainFilter) params.set('domain', domainFilter);
  const source = useResource<{ topics: WikiTopic[]; total: number; has_more: boolean; offset: number }>(`/api/admin/wiki/topics?${params.toString()}`);
  function select(topic: WikiTopic) { setSelectedTopic(topic.id);setSelectedRevision(topic.latest_revision_id || topic.active_revision_id || '');setKnowledgeUrl('wiki', undefined, topic.id); }
  useEffect(() => {
    if (!initialTopic || selectedTopic !== initialTopic || selectedRevision) return;
    const topic = source.data?.topics.find(item => item.id === initialTopic);
    if (topic) setSelectedRevision(topic.latest_revision_id || topic.active_revision_id || '');
  }, [initialTopic, selectedTopic, selectedRevision, source.data]);
  return <>
    <div className="desk-toolbar">
      <label>主题页状态<select aria-label="筛选主题页状态" value={statusFilter} onChange={e => { setStatusFilter(e.target.value);setOffset(0); }}><option value="">全部状态</option>{['pending', 'in_review', 'published', 'blocked', 'stale', 'withdrawn', 'superseded'].map(value => <option key={value} value={value}>{wikiStatus(value)}</option>)}</select></label>
      <label>领域<select aria-label="筛选主题页领域" value={domainFilter} onChange={e => { setDomainFilter(e.target.value);setOffset(0); }}><option value="">全部领域</option><option value="consumer_reference">消费与售后参考</option><option value="helpdesk_reference">客服流程参考</option></select></label>
      <button className="desk-secondary" onClick={source.refresh}><RefreshCw size={15} aria-hidden="true" />刷新主题页</button>
    </div>
    <div className="desk-split">
      <section className="desk-card" aria-label="主题页列表"><h2>主题页列表</h2>
        {source.error && <p className="desk-error" role="alert">{source.error}</p>}{source.loading && <p role="status">正在读取主题页…</p>}
        <div className="desk-list">{source.data?.topics.map(topic => <button key={topic.id} className={selectedTopic === topic.id ? 'selected' : ''} onClick={() => select(topic)}>
          <div className="desk-line"><strong>{topic.title || topic.topic_key}</strong><span className="desk-status" data-state={topic.status}>{wikiStatus(topic.status)}</span></div>
          <small>{topic.topic_key} · {label(topic.domain)} · 来源 {topic.source_count} 份 · 未解决冲突 {topic.unresolved_conflicts} · 版本 {topic.revision_count}</small>
          <small>{topic.validity.valid ? '线上可用' : topic.validity.reasons.map(wikiReason).join('、')} · 最后审核 {date(topic.last_review_at || undefined)}</small>
          {!!topic.unclassified_source_families?.length && <small>待归类来源：{topic.unclassified_source_families.join('、')}</small>}
        </button>)}</div>
        {!source.loading && !source.data?.topics.length && <p className="desk-empty">暂无符合条件的主题页。</p>}
        <div className="desk-pages"><button disabled={!offset} onClick={() => setOffset(current => Math.max(0, current - 20))}>上一页</button><button disabled={!source.data?.has_more} onClick={() => setOffset(current => current + 20)}>下一页</button></div>
      </section>
      {selectedRevision ? <WikiRevisionPanel key={selectedRevision} revisionId={selectedRevision} onChanged={source.refresh} onSelect={setSelectedRevision} onQueued={onQueued} /> : <div className="desk-card desk-empty">选择主题页查看断言、逐字引文、版本差异和发布影响。</div>}
    </div>
    <WikiCreateForm onCreated={source.refresh} />
  </>;
}

export default function KnowledgeDesk({ user, blocked }: { user: User; blocked?: boolean }) {
  const initialRoute = initialKnowledgeRoute();
  const [tab, setTab] = useState(initialRoute.tab);const [filter, setFilter] = useState('');const [offset, setOffset] = useState(0);const [selected, setSelected] = useState(initialRoute.doc);const [notice, setNotice] = useState('');
  const source = useResource<{ documents: Document[]; total: number; has_more: boolean }>(`/api/admin/knowledge/documents?limit=20&offset=${offset}${filter ? '&status=' + filter : ''}`);
  const guideDocs = useResource<{ documents: Document[]; total: number }>('/api/admin/knowledge/documents?limit=100&offset=0');
  const guideJobs = useResource<{ jobs: Job[] }>('/api/admin/jobs');
  const guideIndexes = useResource<{ active_index_id: string | null; indexes: IndexVersion[] }>('/api/admin/knowledge/indexes');
  const guideDocumentCount = guideDocs.data?.total ?? guideDocs.data?.documents.length ?? 0;
  const guidePublished = guideDocs.data?.documents.filter(doc => doc.status === 'published').length ?? 0;
  const guideDrafts = guideDocs.data?.documents.filter(doc => doc.status === 'draft').length ?? 0;
  const guideIndexesCount = guideIndexes.data?.indexes.length ?? 0;
  const guideActive = guideIndexes.data?.indexes.find(index => index.active);
  const guideRunningJobs = guideJobs.data?.jobs.filter(job => ['queued', 'running', 'retry_wait'].includes(job.status)).length ?? 0;
  const guideSteps = [
    { id: 'upload', title: '上传 / 导入资料', done: guideDocumentCount > 0, meta: guideDocumentCount > 0 ? `现有 ${guideDocumentCount} 份文档` : '还没有知识文档', tab: 'upload' },
    { id: 'publish', title: '核对并发布资料', done: guidePublished > 0, meta: `已发布 ${guidePublished} 份${guideDrafts ? ` · 待核对 ${guideDrafts} 份` : ''}`, tab: 'documents' },
    { id: 'index', title: '构建向量索引', done: guideIndexesCount > 0, meta: guideIndexesCount > 0 ? `${guideIndexesCount} 个索引版本${guideRunningJobs ? ` · ${guideRunningJobs} 个任务进行中` : ''}` : '上传发布后在「索引与记录」构建', tab: 'indexes' },
    { id: 'activate', title: '校验并启用索引', done: !!guideActive, meta: guideActive ? `当前启用 ${guideActive.documents ?? '—'} 份文档` : '启用新资料后即可被问答检索', tab: 'indexes' },
  ];
  function selectTab(next: string) { setTab(next);setKnowledgeUrl(next); }
  function selectDocument(id: string) { setSelected(id);setKnowledgeUrl('documents', id); }
  function queued(job: Job) { setNotice(`已登记${label(job.kind)}任务，可在后台任务中查看进度。`);selectTab('jobs'); }
  function showDocument(id: string) { setSelected(id);setFilter('');setTab('documents');setKnowledgeUrl('documents', id);source.refresh(); }
  const pageRef = useRef<HTMLElement>(null);
  usePageEnter(pageRef, tab);
  useRevealIn(pageRef, `${tab}:${offset}:${filter}:${source.data?.documents.length ?? 0}:${selected}:${notice}`, '.desk-card, .knowledge-guide, .desk-tabs, .desk-list > button, .desk-list > .index-choice', { y: 8, duration: 300, stagger: 40 });
  return <main className="main-panel desk-main" id="product-main" ref={pageRef} inert={blocked || undefined}><header className="topbar"><div className="page-location"><BookOpen size={15} aria-hidden="true" /><span>管理控制台</span><ChevronRight size={14} aria-hidden="true" /><strong>知识与后台任务</strong></div><span className="topbar-emblem" aria-hidden="true"><BookOpen size={17} /></span></header><div className="desk-page">
    <div className="desk-page-heading"><div><p className="desk-eyebrow">知识管理</p><h1>从原文件到可追溯知识</h1><p>上传原件、核对草稿、发布资料，再校验并启用索引。</p></div></div>
    <section className="knowledge-guide" aria-label="知识入库向导">
      <div className="knowledge-guide-head"><strong>入库向导</strong><span>按顺序完成 4 步，新资料即可进入智能问答</span></div>
      <ol>{guideSteps.map((step, index) => <li key={step.id}>
        <button type="button" className={`knowledge-guide-step ${step.done ? 'done' : ''}`} onClick={() => selectTab(step.tab)} aria-label={`${step.title}：${step.meta}`}>
          <span className="guide-step-no" aria-hidden="true">{step.done ? '✓' : index + 1}</span>
          <span><strong>{step.title}</strong><small>{step.meta}</small></span>
        </button>
      </li>)}</ol>
    </section>
    <div className="desk-tabs" role="tablist" aria-label="知识管理页面">{[['documents', '知识文档'], ['wiki', '主题页'], ['upload', '上传文件'], ['jobs', '后台任务'], ['indexes', '索引与记录']].map(([id, name]) => <button key={id} role="tab" aria-selected={tab === id} onClick={() => selectTab(id)}>{name}</button>)}</div>
    {notice && <p className="desk-success" role="status">{notice}</p>}
    {tab === 'wiki' ? <WikiPanel onQueued={queued} initialTopic={initialRoute.topic} /> : tab === 'upload' ? <UploadDocument user={user} onQueued={queued} /> : tab === 'jobs' ? <JobsPanel onDocument={showDocument} /> : tab === 'indexes' ? <IndexPanel onQueued={queued} />
      : <><div className="desk-toolbar"><label>发布状态<select aria-label="筛选发布状态" value={filter} onChange={e => { setFilter(e.target.value);setOffset(0); }}><option value="">全部版本</option>{['draft', 'published', 'withdrawn'].map(s => <option key={s} value={s}>{label(s)}</option>)}</select></label><button className="desk-secondary" onClick={source.refresh}><RefreshCw size={15} aria-hidden="true" />刷新文档</button></div>
        <div className="desk-split"><section className="desk-card"><h2>知识文档</h2>{source.error && <p className="desk-error" role="alert">{source.error}</p>}{source.loading && <p role="status">正在读取…</p>}<div className="desk-list">{source.data?.documents.map(doc => <button key={doc.id} className={selected === doc.id ? 'selected' : ''} onClick={() => selectDocument(doc.id)}><div className="desk-line"><strong>{doc.title}</strong><span className="desk-status">{label(doc.status)}</span></div><small>{doc.version} · {label(doc.access_scope)} · {doc.chunks} 块</small></button>)}</div>{!source.loading && !source.data?.documents.length && <p className="desk-empty">暂无符合条件的文档。</p>}
          <div className="desk-pages"><button disabled={!offset} onClick={() => setOffset(n => Math.max(0, n - 20))}>上一页</button><button disabled={!source.data?.has_more} onClick={() => setOffset(n => n + 20)}>下一页</button></div></section>
          {selected ? <DocumentPanel key={selected} id={selected} onChanged={source.refresh} /> : <div className="desk-card desk-empty">选择文档核对原件、权限和切片。</div>}</div></>}
  </div></main>;
}
