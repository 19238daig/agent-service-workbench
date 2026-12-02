import { useMemo, type ReactNode } from 'react';
import {
  Activity, ArrowUpRight, BookOpen, Bot, ChevronRight, ClipboardCheck, Clock3,
  FileText, GitBranch, LayoutDashboard, RefreshCw, ShieldCheck, Sparkles, TriangleAlert,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { useResource } from './api';
import { date, label, type ActionRequest, type Document, type IndexVersion, type Job, type Ticket } from './types';
import type { View } from './useView';
import type { Profile } from '../workflow';
import { useCountUp } from '../ui/useCountUp';

type Latency = { samples: number; p50: number | null; p95: number | null };
type Report = {
  runs: number; observed_attempts: number; retries: number; cache_hits: number; cache_misses: number;
  known_reported_tokens: number; unknown_usage_calls: number; final_reply_ms: Latency;
  first_execution_progress_ms: Latency; failures: Record<string, number>; run_failures?: Record<string, number>;
  nodes: { node: string; latency_ms: Latency }[];
};
type SessionRow = { id: string; title: string; updated_at: string; status?: string };
type AuditRow = { id: string; kind: string; resource_id: string; created_at: string };
type IndexData = { active_index_id: string | null; indexes: IndexVersion[] };

const agentMeta: { id: string; name: string; note: string; icon: LucideIcon }[] = [
  { id: 'intent_router', name: '意图路由', note: '识别需求与实体', icon: GitBranch },
  { id: 'knowledge_rag', name: '知识检索', note: '检索 · 重排 · 生成', icon: BookOpen },
  { id: 'ticket_handler', name: '工单处理', note: '核验 · 草稿 · 办理', icon: ClipboardCheck },
  { id: 'compliance_check', name: '合规审查', note: '规则与模型双重审查', icon: ShieldCheck },
];

const statusOrder = ['created', 'processing', 'pending_review', 'resolved', 'escalated', 'closed'];
const dayNames = ['日', '一', '二', '三', '四', '五', '六'];

function ms(value?: number | null) {
  return value == null ? '—' : value < 1000 ? `${value}ms` : `${(value / 1000).toFixed(1)}s`;
}

function smoothPath(points: { x: number; y: number }[]) {
  if (!points.length) return '';
  return points.reduce((path, point, index, all) => {
    if (index === 0) return `M ${point.x} ${point.y}`;
    const previous = all[index - 1];
    const middle = (previous.x + point.x) / 2;
    return `${path} C ${middle} ${previous.y}, ${middle} ${point.y}, ${point.x} ${point.y}`;
  }, '');
}

function Metric({ label: heading, value, note, icon: Icon, tone, series, delay = 0 }: {
  label: string; value?: number | string; note: string; icon: LucideIcon; tone: string;
  series?: number[]; delay?: number;
}) {
  const counted = useCountUp(typeof value === 'number' ? value : undefined);
  const display = typeof value === 'number' ? counted.toLocaleString('zh-CN') : value ?? '—';
  const peak = Math.max(1, ...(series || [1]));
  const spark = (series || []).map((item, index) => {
    const x = 4 + index * (72 / Math.max(1, (series?.length || 1) - 1));
    const y = 26 - (item / peak) * 20;
    return `${x},${y}`;
  }).join(' ');
  return <article className={`metric-card tone-${tone}`} data-reveal style={{ ['--reveal-delay' as string]: `${delay}ms` }}>
    <header><span className="metric-icon"><Icon size={17} aria-hidden="true" /></span><span className="metric-label">{heading}</span></header>
    <strong className="metric-value">{display}</strong>
    <p className="metric-note">{note}</p>
    {!!series?.length && <svg className="metric-spark" viewBox="0 0 80 32" aria-hidden="true">
      <polyline points={spark} fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>}
  </article>;
}

function Panel({ title, eyebrow, action, children, className = '', delay = 0 }: {
  title: string; eyebrow?: string; action?: ReactNode; children: ReactNode; className?: string; delay?: number;
}) {
  return <section className={`console-panel ${className}`} data-reveal style={{ ['--reveal-delay' as string]: `${delay}ms` }}>
    <header className="console-panel-head">
      <div><span className="panel-eyebrow">{eyebrow}</span><h2>{title}</h2></div>
      {action}
    </header>
    {children}
  </section>;
}

export default function AdminOverview({ onNavigate, blocked = false }: { onNavigate: (view: View) => void; blocked?: boolean }) {
  const perf = useResource<Report>('/api/admin/performance');
  const tickets = useResource<{ tickets: Ticket[]; total: number; has_more: boolean }>('/api/support/tickets?limit=50&offset=0');
  const approvals = useResource<{ items: ActionRequest[] }>('/api/staff/action-requests?limit=20&offset=0');
  const documents = useResource<{ documents: Document[]; total: number; has_more: boolean }>('/api/admin/knowledge/documents?limit=50&offset=0');
  const indexes = useResource<IndexData>('/api/admin/knowledge/indexes');
  const jobs = useResource<{ jobs: Job[] }>('/api/admin/jobs');
  const sessions = useResource<{ sessions: SessionRow[] }>('/api/sessions?limit=50&offset=0');
  const audit = useResource<{ events: AuditRow[] }>('/api/admin/knowledge/events');
  const profile = useResource<Profile>('/api/workflow');

  const refreshAll = () => {
    perf.refresh(); tickets.refresh(); approvals.refresh(); documents.refresh();
    indexes.refresh(); jobs.refresh(); sessions.refresh(); audit.refresh(); profile.refresh();
  };

  const activity = useMemo(() => {
    const days = Array.from({ length: 7 }, (_, index) => {
      const day = new Date();
      day.setHours(0, 0, 0, 0);
      day.setDate(day.getDate() - (6 - index));
      return day;
    });
    const counts = days.map(day => (sessions.data?.sessions || []).filter(row => {
      const stamp = Date.parse(row.updated_at);
      return Number.isFinite(stamp) && stamp >= day.getTime() && stamp < day.getTime() + 86_400_000;
    }).length);
    return { days, counts, total: counts.reduce((sum, item) => sum + item, 0), peak: Math.max(1, ...counts) };
  }, [sessions.data]);

  const ticketRows = tickets.data?.tickets || [];
  const openTickets = ticketRows.filter(ticket => !['resolved', 'closed'].includes(ticket.status)).length;
  const pendingApprovals = (approvals.data?.items || []).filter(item => ['awaiting_user', 'awaiting_staff', 'approved', 'ready'].includes(item.status)).length;
  const openJobs = (jobs.data?.jobs || []).filter(job => ['queued', 'running', 'retry_wait'].includes(job.status)).length;
  const failedJobs = (jobs.data?.jobs || []).filter(job => job.status === 'failed').length;
  const escalated = ticketRows.filter(ticket => ticket.status === 'escalated').length;
  const publishedDocs = (documents.data?.documents || []).filter(doc => doc.status === 'published').length;
  const activeIndex = indexes.data?.indexes.find(index => index.active);
  const p95 = perf.data?.final_reply_ms.p95 ?? null;
  const cacheTotal = (perf.data?.cache_hits || 0) + (perf.data?.cache_misses || 0);
  const cacheRate = cacheTotal ? Math.round((perf.data!.cache_hits / cacheTotal) * 100) : null;
  const maxNode = Math.max(1, ...(perf.data?.nodes.map(node => node.latency_ms.p95 || 0) || []));

  const distribution = statusOrder.map(code => ({ code, count: ticketRows.filter(ticket => ticket.status === code).length }))
    .filter(item => item.count > 0);
  const distributionTotal = distribution.reduce((sum, item) => sum + item.count, 0);
  const circumference = 2 * Math.PI * 52;
  let donutOffset = 0;

  const risks = [
    ...(approvals.data?.items || []).filter(item => ['awaiting_user', 'awaiting_staff'].includes(item.status)).slice(0, 3)
      .map(item => ({ id: item.action_id, title: String(item.parameters.summary || label(item.tool)), meta: `${label(item.status)} · 有效期至 ${date(item.expires_at)}`, view: 'support' as View, icon: Clock3, tone: 'gold' })),
    ...(escalated ? [{ id: 'escalated', title: `${escalated} 张工单已升级`, meta: '需要客服主管跟进', view: 'support' as View, icon: TriangleAlert, tone: 'clay' }] : []),
    ...(failedJobs ? [{ id: 'failed-jobs', title: `${failedJobs} 个后台任务失败`, meta: '可在知识管理中重试', view: 'knowledge' as View, icon: Activity, tone: 'clay' }] : []),
    ...(openJobs ? [{ id: 'open-jobs', title: `${openJobs} 个后台任务执行中`, meta: '解析、索引或评测正在运行', view: 'knowledge' as View, icon: FileText, tone: 'sky' }] : []),
  ].slice(0, 4);

  const feed = [
    ...(audit.data?.events || []).map(event => ({
      id: event.id, at: event.created_at, tone: 'pine',
      title: ({ document_published: '文档已发布', document_withdrawn: '文档已撤回', index_activated: '索引已切换' } as Record<string, string>)[event.kind] || event.kind,
      meta: event.resource_id,
    })),
    ...(jobs.data?.jobs || []).slice(0, 4).map(job => ({
      id: job.id, at: job.created_at, tone: job.status === 'failed' ? 'clay' : 'sky',
      title: `${label(job.kind)} · ${label(job.status)}`,
      meta: `${date(job.created_at)} · 第 ${job.attempt}/${job.max_attempts} 次执行`,
    })),
  ].sort((a, b) => Date.parse(b.at) - Date.parse(a.at)).slice(0, 5);

  const chartWidth = 720;
  const chartHeight = 250;
  const pad = { left: 42, right: 18, top: 20, bottom: 34 };
  const points = activity.counts.map((count, index) => ({
    x: pad.left + ((chartWidth - pad.left - pad.right) * index) / 6,
    y: pad.top + (chartHeight - pad.top - pad.bottom) * (1 - count / activity.peak),
  }));
  const line = smoothPath(points);
  const first = points[0];
  const last = points.at(-1)!;
  const area = `${line} L ${last.x} ${chartHeight - pad.bottom} L ${first.x} ${chartHeight - pad.bottom} Z`;

  return <main className="main-panel desk-main overview-main" id="product-main" inert={blocked || undefined}>
    <header className="topbar admin-topbar">
      <div className="page-location">
        <LayoutDashboard size={15} aria-hidden="true" />
        <span>管理控制台</span><ChevronRight size={14} className="location-parent" aria-hidden="true" /><strong>运营总览</strong>
      </div>
      <div className="topbar-actions">
        <span className="live-pill"><i aria-hidden="true" />实时数据</span>
        <button className="desk-secondary topbar-refresh" onClick={refreshAll} disabled={perf.loading || sessions.loading}>
          <RefreshCw size={15} aria-hidden="true" />刷新数据
        </button>
      </div>
    </header>

    <div className="desk-page overview-page">
      <nav className="console-tabs" aria-label="管理控制台导航">
        <button type="button" aria-current="page"><LayoutDashboard size={16} aria-hidden="true" />运营总览</button>
        <button type="button" onClick={() => onNavigate('support')}><ClipboardCheck size={16} aria-hidden="true" />工单与审批</button>
        <button type="button" onClick={() => onNavigate('knowledge')}><BookOpen size={16} aria-hidden="true" />知识管理</button>
        <button type="button" onClick={() => onNavigate('performance')}><Activity size={16} aria-hidden="true" />运行观测</button>
      </nav>

      <section className="overview-hero" data-reveal>
        <div className="overview-hero-copy">
          <span className="hero-eyebrow"><Sparkles size={14} aria-hidden="true" />Service Intelligence</span>
          <h1>运营总览</h1>
          <p>把对话、工单、知识与运行数据收拢到同一个视角，让每一次服务都可被复盘、可被复用。</p>
          <div className="hero-stats">
            <div><strong>{perf.data?.runs ?? '—'}</strong><span>近 200 轮运行</span></div>
            <div><strong>{perf.data?.observed_attempts ?? '—'}</strong><span>模型请求</span></div>
            <div><strong>{p95 == null ? '—' : ms(p95)}</strong><span>处理耗时 p95</span></div>
            <div><strong>{cacheRate == null ? '—' : `${cacheRate}%`}</strong><span>证据缓存命中</span></div>
          </div>
        </div>
        <div className="overview-orbit" aria-hidden="true">
          <span className="orbit-ring orbit-ring-outer" />
          <span className="orbit-ring orbit-ring-inner" />
          <span className="orbit-core"><Bot size={26} /></span>
          {agentMeta.map((agent, index) => <span key={agent.id} className={`orbit-node orbit-node-${index}`}><agent.icon size={17} /></span>)}
          <span className="orbit-caption">4 Agents · Supervisor</span>
        </div>
      </section>

      <div className="metric-grid">
        <Metric label="活跃会话" value={sessions.data?.sessions.length} note={sessions.loading ? '正在同步会话…' : `近 7 日 ${activity.total} 次会话更新`}
          icon={Bot} tone="pine" series={activity.counts} delay={40} />
        <Metric label="待我处理工单" value={tickets.data ? openTickets : undefined} note={tickets.data ? `工单总量 ${tickets.data.total} · 已升级 ${escalated}` : '工单数据暂不可读'}
          icon={ClipboardCheck} tone="sky" delay={90} />
        <Metric label="待审批申请" value={approvals.data ? pendingApprovals : undefined} note={pendingApprovals ? '需要人工确认或独立审批' : '当前没有待审批事项'}
          icon={ShieldCheck} tone="gold" delay={140} />
        <Metric label="已发布知识" value={documents.data ? publishedDocs : undefined} note={documents.data ? `知识总量 ${documents.data.total} 份` : '知识库数据暂不可读'}
          icon={BookOpen} tone="clay" delay={190} />
      </div>

      <div className="overview-grid">
        <Panel title="服务运行态势" eyebrow="TRAFFIC" delay={60}
          action={<span className="panel-chip">近 7 日 · 按会话更新时间</span>} className="panel-chart">
          <div className="chart-summary">
            <strong>{activity.total}</strong><span>次会话更新</span>
            <span className="chart-peak">峰值 {activity.peak} 次 / 日</span>
          </div>
          <div className="chart-frame">
            <svg viewBox={`0 0 ${chartWidth} ${chartHeight}`} role="img" aria-label="近七日会话活跃度趋势">
              <defs>
                <linearGradient id="chartArea" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="var(--brand)" stopOpacity=".28" />
                  <stop offset="100%" stopColor="var(--brand)" stopOpacity="0" />
                </linearGradient>
              </defs>
              {[0, 1, 2, 3].map(level => {
                const y = pad.top + ((chartHeight - pad.top - pad.bottom) * level) / 3;
                return <line key={level} x1={pad.left} x2={chartWidth - pad.right} y1={y} y2={y} className="chart-grid" />;
              })}
              <path d={area} fill="url(#chartArea)" className="chart-area" />
              <path d={line} className="chart-line" pathLength="1" />
              {points.map((point, index) => <g key={index} className="chart-dot">
                <circle cx={point.x} cy={point.y} r="7" className="chart-dot-hit" />
                <circle cx={point.x} cy={point.y} r="3.2" />
                <title>{`${dayNames[activity.days[index].getDay()]} · ${activity.counts[index]} 次会话更新`}</title>
              </g>)}
              {activity.days.map((day, index) => {
                const x = pad.left + ((chartWidth - pad.left - pad.right) * index) / 6;
                return <text key={index} x={x} y={chartHeight - 10} textAnchor="middle" className="chart-label">{day.getMonth() + 1}/{day.getDate()}</text>;
              })}
            </svg>
            {!sessions.data && !sessions.error && <span className="chart-empty">正在读取会话数据…</span>}
            {sessions.data && activity.total === 0 && <span className="chart-empty"><i aria-hidden="true" />近 7 日暂无会话更新</span>}
            {sessions.error && <span className="chart-empty">会话数据暂不可读</span>}
          </div>
          <div className="chart-legend">
            <span><i className="legend-dot" />会话更新</span>
            <span className="chart-footnote">数据来自当前工作区最近 50 条会话</span>
          </div>
        </Panel>

        <Panel title="Agent 健康度" eyebrow="AGENTS" delay={110}
          action={<button className="panel-link" type="button" onClick={() => onNavigate('performance')}>运行观测<ArrowUpRight size={14} /></button>}>
          <div className="agent-health">
            {agentMeta.map(agent => {
              const node = perf.data?.nodes.find(item => item.node === agent.id || (agent.id === 'compliance_check' && item.node === 'compliance_checker'));
              const value = node?.latency_ms.p95 ?? null;
              const tone = value == null ? 'idle' : value < 1200 ? 'ok' : value < 3000 ? 'warn' : 'slow';
              const model = profile.data?.nodes.find(item => item.id === agent.id)?.model;
              return <div key={agent.id} className="agent-row" data-tone={tone}>
                <span className="agent-avatar"><agent.icon size={16} aria-hidden="true" /></span>
                <div className="agent-copy"><strong>{agent.name}</strong><small>{model || agent.note}</small></div>
                <div className="agent-meter"><i style={{ width: `${Math.max(6, ((value || 0) / maxNode) * 100)}%` }} /></div>
                <span className="agent-latency">{value == null ? '待观测' : ms(value)}</span>
                <span className="agent-dot" aria-label={tone === 'ok' ? '健康' : tone === 'idle' ? '待观测' : '需关注'} />
              </div>;
            })}
          </div>
          <div className="agent-foot">
            <span><i className="legend-dot" />p95 节点耗时</span>
            <span>{profile.data ? `${profile.data.nodes.length} 个编排节点` : '编排信息读取中'}</span>
          </div>
        </Panel>
      </div>

      <div className="overview-grid overview-grid-secondary">
        <Panel title="待办与风险" eyebrow="QUEUE" delay={80}
          action={<span className="panel-chip">{risks.length} 项</span>}>
          {risks.length ? <div className="risk-list">{risks.map(risk => <button key={risk.id} type="button" className={`risk-item tone-${risk.tone}`} onClick={() => onNavigate(risk.view)}>
            <span className="risk-icon"><risk.icon size={16} aria-hidden="true" /></span>
            <span className="risk-copy"><strong>{risk.title}</strong><small>{risk.meta}</small></span>
            <ArrowUpRight size={15} className="risk-arrow" aria-hidden="true" />
          </button>)}</div> : <div className="panel-empty"><ShieldCheck size={22} /><strong>当前没有待处理风险</strong><span>审批、任务与工单队列均已清空。</span></div>}
        </Panel>

        <Panel title="工单状态分布" eyebrow="TICKETS" delay={130}
          action={<button className="panel-link" type="button" onClick={() => onNavigate('support')}>工单台<ArrowUpRight size={14} /></button>}>
          {distributionTotal ? <div className="donut-layout">
            <svg viewBox="0 0 140 140" className="donut" role="img" aria-label="工单状态分布">
              <circle cx="70" cy="70" r="52" className="donut-track" />
              {distribution.map(item => {
                const length = (item.count / distributionTotal) * circumference;
                const offset = donutOffset;
                donutOffset += length;
                return <circle key={item.code} cx="70" cy="70" r="52" className={`donut-seg donut-${item.code}`}
                  strokeDasharray={`${Math.max(0, length - 4)} ${circumference}`} strokeDashoffset={-offset} />;
              })}
              <text x="70" y="66" textAnchor="middle" className="donut-value">{distributionTotal}</text>
              <text x="70" y="84" textAnchor="middle" className="donut-label">张工单</text>
            </svg>
            <ul className="donut-legend">{distribution.map(item => <li key={item.code}>
              <i className={`donut-key donut-${item.code}`} /><span>{label(item.code)}</span><strong>{item.count}</strong>
            </li>)}</ul>
          </div> : <div className="panel-empty"><ClipboardCheck size={22} /><strong>暂无工单数据</strong><span>工单列表为空或当前账号无读取权限。</span></div>}
        </Panel>
      </div>

      <div className="overview-grid overview-grid-secondary">
        <Panel title="最近工单" eyebrow="LATEST" delay={60}
          action={<button className="panel-link" type="button" onClick={() => onNavigate('support')}>查看全部<ArrowUpRight size={14} /></button>}>
          {ticketRows.length ? <div className="overview-table-wrap"><table className="overview-table">
            <thead><tr><th>工单</th><th>摘要</th><th>状态</th><th>更新</th></tr></thead>
            <tbody>{ticketRows.slice(0, 5).map(ticket => <tr key={ticket.ticket_id}>
              <td><code>{ticket.ticket_id}</code></td>
              <td className="cell-summary">{ticket.summary}</td>
              <td><span className={`status-chip status-${ticket.status}`}>{label(ticket.status)}</span></td>
              <td className="cell-time">{date(ticket.updated_at)}</td>
            </tr>)}</tbody>
          </table></div> : <div className="panel-empty"><ClipboardCheck size={22} /><strong>暂无最近工单</strong><span>新工单会在这里按更新时间出现。</span></div>}
        </Panel>

        <Panel title="知识运营" eyebrow="KNOWLEDGE" delay={110}
          action={<button className="panel-link" type="button" onClick={() => onNavigate('knowledge')}>知识管理<ArrowUpRight size={14} /></button>}>
          <div className="index-banner">
            <div><span>当前启用索引</span><strong>{activeIndex ? `${activeIndex.documents ?? '—'} 文档 · ${activeIndex.chunks ?? '—'} 向量` : '尚未读取到索引'}</strong></div>
            <span className={`index-state ${activeIndex ? 'is-live' : ''}`}><i />{activeIndex ? '已启用' : '待校验'}</span>
          </div>
          <code className="index-id">{activeIndex?.id || indexes.data?.active_index_id || '—'}</code>
          <div className="knowledge-list">
            {(documents.data?.documents || []).slice(0, 3).map(doc => <div key={doc.id} className="doc-line">
              <FileText size={15} aria-hidden="true" />
              <span>{doc.title}</span><small>{doc.version}</small><em className={`doc-status doc-${doc.status}`}>{label(doc.status)}</em>
            </div>)}
            {!documents.data?.documents.length && <p className="panel-empty-inline">暂无知识文档。</p>}
          </div>
          <div className="knowledge-foot"><span>{activeIndex?.model_identity.embedding || 'Embedding 待读取'}</span><span>{documents.data ? `共 ${documents.data.total} 份文档` : ''}</span></div>
        </Panel>
      </div>

      <Panel title="最近动态" eyebrow="ACTIVITY" delay={60} className="panel-feed"
        action={<span className="panel-chip">知识 · 任务</span>}>
        {feed.length ? <ol className="activity-feed">{feed.map(item => <li key={item.id} className={`tone-${item.tone}`}>
          <span className="feed-dot" /><div><strong>{item.title}</strong><small>{item.meta}</small></div><time>{date(item.at)}</time>
        </li>)}</ol> : <div className="panel-empty"><Activity size={22} /><strong>暂无运营动态</strong><span>发布文档、构建索引或执行任务后会记录在这里。</span></div>}
      </Panel>

      <p className="overview-footnote">数据来自当前部署的实时接口 · 指标为工程观测值，不代表业务准确率或生产 SLA。</p>
    </div>
  </main>;
}
