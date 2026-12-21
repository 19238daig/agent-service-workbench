import { useEffect, useRef } from 'react';
import { Activity, ChevronRight, RefreshCw } from 'lucide-react';
import { animate, cleanInlineStyles } from 'animejs';
import { useResource } from './api';
import { motionAllowed, pauseMotion, queryTargets, useRevealIn, usePageEnter, type MotionHandle } from '../ui/motion';

type Latency = { samples: number; p50: number | null; p95: number | null };
type Report = { runs: number; observed_attempts: number; retries: number; cache_hits: number; cache_misses: number;
  known_reported_tokens: number; unknown_usage_calls: number; final_reply_ms: Latency; first_execution_progress_ms: Latency;
  failures: Record<string, number>; run_failures?: Record<string, number>; nodes: { node: string; latency_ms: Latency }[];
  budget?: { attempts: number; occupied_tokens: number; unverified: number; overage_tokens: number };
  tool_calls?: { samples: number; window_hours: number; limit: number;
    operations: { operation: string; phase: string; count: number; outcomes: Record<string, number>; latency_ms: Latency }[] };
  models: { role: string; model: string; kind: string; attempts: number; failed: number; latency_ms: Latency; queue_ms: number; known_input_tokens?: number; known_output_tokens?: number; unknown_usage_calls?: number }[] };
const names: Record<string,string> = { intent_router: '意图路由', knowledge_rag: '知识检索', ticket_handler: '工单处理', compliance_checker: '合规审查', compliance_check: '合规审查', supervisor_route: '任务分派', synthesize: '回复汇总', unknown: '其他', action_review: '动作审查', approval_gate: '确认与审批', execute_action: '提交办理', execution_review: '结果核验', execution_synthesize: '执行结果汇总', task_after_review: '审查后分派', task_collect: '汇集结果', task_dispatch: '任务调度', task_initialize: '准备任务', task_planner: '任务规划' };
const ms = (value?: number | null) => value == null ? '未记录' : `${(value / 1000).toFixed(2)} 秒`;
const tools: Record<string, string> = { order_query: '查询订单', order_eligibility: '核验退款资格', ticket_query: '查询工单',
  ticket_list: '列出工单', ticket_events: '查看工单记录', ticket_create: '创建工单', ticket_transition: '变更工单状态',
  ticket_execution: '工单执行', ticket_receipt: '查询回执' };
const phases: Record<string, string> = { read: '查询', preflight: '预检', execution: '执行' };
const outcomes: Record<string, string> = { hit: '有结果', empty: '无结果', validated: '预检通过', denied: '拒绝或待补充',
  failed: '故障', committed: '首次提交', replayed: '回执重放' };

type FeedbackRow = { id: string; run_id: string; session_id?: string | null; rating: 'up' | 'down'; reasons: string[];
  reason_labels: string[]; comment: string; intent?: string | null; has_citations: boolean; created_at: string; display_name?: string };

export default function PerformanceDesk({ blocked = false }: { blocked?: boolean }) {
  const source = useResource<Report>('/api/admin/performance'); const data = source.data;
  const feedback = useResource<{ items: FeedbackRow[]; total: number; has_more: boolean }>('/api/admin/feedback?rating=down&limit=20', 15000);
  const maximum = Math.max(1, ...(data?.nodes.map(n => n.latency_ms.p95 || 0) || []));
  const pageRef = useRef<HTMLElement>(null);
  const barsPlayed = useRef(false);
  usePageEnter(pageRef);
  useRevealIn(pageRef, `${!!data}:${feedback.data?.items.length ?? 0}`, '.performance-stats > div, .desk-card, .feedback-review-item', { y: 10, duration: 340, stagger: 45 });
  // Latency bars fill from the left once data arrives; transform keeps the CSS width intact for accessibility.
  useEffect(() => {
    const page = pageRef.current;
    if (!page || !data || barsPlayed.current || !motionAllowed()) return;
    barsPlayed.current = true;
    const bars = queryTargets(page, '.performance-track i');
    if (!bars.length) return;
    const animation = animate(bars, {
      scaleX: [0, 1], duration: 380, stagger: 40, ease: 'outCubic',
      onComplete: (self) => { cleanInlineStyles(self as Parameters<typeof cleanInlineStyles>[0]); },
    });
    return () => pauseMotion(animation);
  }, [!!data]);
  return <main className="desk-main performance-main" id="product-main" ref={pageRef} inert={blocked || undefined}>
    <header className="topbar"><div className="page-location"><Activity size={15} aria-hidden="true" /><span>管理控制台</span><ChevronRight size={14} aria-hidden="true" /><strong>运行观测</strong></div><span className="environment-badge">管理员</span></header>
    <div className="desk-page performance-page">
      <div className="desk-page-heading"><div><span className="desk-eyebrow"><Activity size={16} aria-hidden="true" />模型运行</span><h1>运行观测</h1><p>最近200轮的实际记录。旧记录缺少的指标显示为未记录。</p></div><button className="desk-secondary" onClick={() => { source.refresh(); feedback.refresh(); }} disabled={source.loading}><RefreshCw size={16} aria-hidden="true" />刷新记录</button></div>
      {source.error && <div className="desk-error" role="alert"><span>{source.error}</span><button type="button" className="panel-link" onClick={source.refresh}>重试</button></div>}{source.loading && !data && !source.error && <p role="status">正在读取运行记录…</p>}
      {!data && !source.loading && !source.error && <p className="desk-hint">尚无运行记录，发起一次对话后即可查看观测数据。</p>}
      {data && <>
        <dl className="performance-stats"><div><dt>首个执行进度 · p95</dt><dd>{ms(data.first_execution_progress_ms.p95)}</dd><small>{data.first_execution_progress_ms.samples}轮有记录，不是首字时间</small></div><div><dt>本轮处理耗时 · p95</dt><dd>{ms(data.final_reply_ms.p95)}</dd><small>{data.final_reply_ms.samples}轮，含中断与失败</small></div><div><dt>证据缓存命中 / 未命中</dt><dd>{data.cache_hits} / {data.cache_misses}</dd><small>答案与业务办理结果不缓存</small></div><div><dt>已报告 Token 小计</dt><dd>{data.known_reported_tokens.toLocaleString()}</dd><small>{data.unknown_usage_calls}次用量不完整</small></div></dl>
        <section className="desk-card"><h2>节点耗时</h2><p>按节点聚合p95，不能相加推算整轮耗时。</p><div className="performance-bars">{data.nodes.map(n => <div key={n.node}><span>{names[n.node] || n.node}</span><span className="performance-track"><i style={{ width: `${(n.latency_ms.p95 || 0) / maximum * 100}%` }} /></span><strong>{ms(n.latency_ms.p95)}</strong></div>)}</div>{!data.nodes.length && <p>尚无节点记录。</p>}</section>
        <section className="desk-card"><h2>模型调用</h2><p>{data.runs}轮 · {data.observed_attempts}次请求 · {data.retries}次显式重试。输入/输出为已报告Token小计。</p><div className="performance-table"><table><thead><tr><th>职责 / 模型</th><th>次数</th><th>失败</th><th>p50</th><th>p95</th><th>已报告输入 / 输出</th><th>排队总计</th></tr></thead><tbody>{data.models.map(m => <tr key={`${m.role}-${m.model}-${m.kind}`}><td><strong>{names[m.role] || m.role}</strong><small>{m.model} · {m.kind}</small></td><td>{m.attempts}</td><td>{m.failed}</td><td>{ms(m.latency_ms.p50)}</td><td>{ms(m.latency_ms.p95)}</td><td>{m.kind === 'chat' ? <>{m.known_input_tokens ?? '未记录'} / {m.known_output_tokens ?? '未记录'}{!!m.unknown_usage_calls && <small>{m.unknown_usage_calls}次用量不完整</small>}</> : '不适用'}</td><td>{ms(m.queue_ms)}</td></tr>)}</tbody></table></div></section>
        {data.budget && <section className="desk-card"><h2>模型额度</h2>{data.budget.attempts ? <p>当前范围额度占用 {data.budget.occupied_tokens.toLocaleString()} Token，其中 {data.budget.unverified} 次用量待核实，超出预留 {data.budget.overage_tokens.toLocaleString()} Token。</p> : <p>尚无额度记录。</p>}</section>}
        {data.tool_calls && <section className="desk-card"><h2>业务工具</h2><p>近 {data.tool_calls.window_hours} 小时共显示 {data.tool_calls.samples.toLocaleString()} 次，最多取最近 {data.tool_calls.limit.toLocaleString()} 条。</p>
          {data.tool_calls.operations.length > 0 && <div className="performance-table"><table><thead><tr><th>操作 / 阶段</th><th>次数</th><th>实际结果</th><th>p95</th></tr></thead><tbody>
            {data.tool_calls.operations.map(row => <tr key={`${row.operation}-${row.phase}`}><td><strong>{tools[row.operation] || row.operation}</strong><small>{phases[row.phase] || row.phase}</small></td><td>{row.count}</td><td>{Object.entries(row.outcomes).map(([reason, count]) => <small key={reason}>{outcomes[reason] || reason} {count} 次</small>)}</td><td>{ms(row.latency_ms.p95)}</td></tr>)}
          </tbody></table></div>}</section>}
        <section className="desk-card"><h2>错误分布</h2>{Object.keys(data.failures).length ? <ul>{Object.entries(data.failures).map(([code, count]) => <li key={code}>{code}：{count}次</li>)}</ul> : <p>当前范围内没有已记录的模型失败。</p>}</section>
        <section className="desk-card"><h2>运行中断</h2>{Object.keys(data.run_failures || {}).length ? <ul>{Object.entries(data.run_failures || {}).map(([code,count]) => <li key={code}>{code}：{count}轮</li>)}</ul> : <p>当前范围内没有已记录的运行中断。</p>}</section>
      </>}
      <section className="desk-card feedback-review" aria-label="低分回答反馈">
        <div className="desk-card-heading"><h2>低分回答反馈</h2><button type="button" className="panel-link" onClick={feedback.refresh} disabled={feedback.loading}>刷新反馈</button></div>
        <p className="desk-hint">用户点踩及原因仅进入评测候选池，不会修改冻结评测集或标签。</p>
        {feedback.error && <div className="desk-error" role="alert"><span>{feedback.error}</span><button type="button" className="panel-link" onClick={feedback.refresh}>重试</button></div>}
        {feedback.loading && !feedback.data && !feedback.error && <p role="status">正在读取反馈…</p>}
        {feedback.data && feedback.data.items.length === 0 && <p className="desk-hint">当前没有低分回答反馈。</p>}
        {!!feedback.data?.items.length && <div className="feedback-review-list">{feedback.data.items.map(row => <article key={row.id} className="feedback-review-item">
          <header><strong>{row.display_name || '用户'} · {names[row.intent || ''] || row.intent || '回答'}</strong><time dateTime={row.created_at}>{new Date(row.created_at).toLocaleString('zh-CN')}</time></header>
          <p className="feedback-review-reasons">{row.reason_labels.length ? row.reason_labels.join(' · ') : '未选择原因'}{row.has_citations ? ' · 含引用' : ' · 无引用'}</p>
          {row.comment && <blockquote>{row.comment}</blockquote>}
          <small>运行记录 <code>{row.run_id}</code></small>
        </article>)}</div>}
      </section>
    </div>
  </main>;
}
