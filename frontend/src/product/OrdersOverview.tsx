import { useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowRight, BookOpen, ChevronRight, CircleAlert, CircleCheck, CircleHelp, CircleMinus,
  ClipboardList, Clock3, Hourglass, MessageSquare, Package, PackageCheck, RefreshCw, Search,
  ShieldCheck, ShoppingBag, Truck, WalletCards,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis, type TooltipContentProps } from 'recharts';
import { useResource } from './api';
import { date, label, type Order, type OrderOverview, type RefundEligibility, type Ticket } from './types';
import { animate, cleanInlineStyles } from 'animejs';
import { motionAllowed, pauseMotion, queryTargets, staggerStep, usePageEnter, useRevealIn, type MotionHandle } from '../ui/motion';

const orderStatusOrder = ['pending_shipment', 'shipped', 'delivered', 'cancelled'] as const;
const statusMeta: Record<string, { icon: LucideIcon }> = {
  pending_shipment: { icon: Clock3 },
  shipped: { icon: Truck },
  delivered: { icon: PackageCheck },
  cancelled: { icon: CircleMinus },
};
const ticketStatusMeta: Record<string, LucideIcon> = {
  created: Clock3, processing: Hourglass, pending_review: ClipboardList,
  escalated: ArrowRight, resolved: CircleCheck, closed: CircleMinus,
};
const eligibilityTitles: Record<string, string> = {
  allowed: '可登记售后申请', denied: '暂不满足申请条件',
  requires_review: '需要人工核实', needs_information: '需补充订单信息',
};
const reasonLabels: Record<string, string> = {
  BEFORE_SHIPMENT: '订单尚未发货，可登记退款申请。',
  WITHIN_RETURN_WINDOW: '已签收且在演示退货时限内。',
  ORDER_CANCELLED: '订单已取消，不接受重复的退款申请。',
  NO_REFUND_BALANCE: '当前没有可申请的退款余额。',
  IN_TRANSIT_REVIEW: '订单运输中，需要人工核实退回和交付情况。',
  EXCLUDED_POLICY_REVIEW: '此商品不适用演示的无理由退货规则，需人工核实其他申请依据。',
  WINDOW_EXPIRED: '已超出演示的七日退货申请时限。',
  CONDITION_NOT_INTACT: '商品状态不满足演示的完好条件。',
  FACTS_MISSING: '缺少必要的订单事实，需人工核实。',
  FACTS_INCONSISTENT: '订单事实时间或金额不一致，需人工核实。',
  REQUEST_EXCEEDS_MAXIMUM: '申请金额超过当前可申请上限。',
};

const money = (value: string | number) => `¥${Number(value).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const compactMoney = (value: number) => value >= 10000 ? `¥${(value / 10000).toFixed(1)}万` : `¥${Math.round(value).toLocaleString('zh-CN')}`;
const monthLabel = (month: string) => `${Number(month.slice(5))}月`;

function niceMax(value: number) {
  if (!Number.isFinite(value) || value <= 0) return 100;
  const exponent = Math.pow(10, Math.floor(Math.log10(value)));
  const fraction = value / exponent;
  const nice = fraction <= 1 ? 1 : fraction <= 2 ? 2 : fraction <= 5 ? 5 : 10;
  const max = nice * exponent;
  return max % 4 === 0 ? max : Math.ceil(max / 4) * 4;
}

function sparklinePoints(values: number[], width = 92, height = 28, pad = 3) {
  const max = Math.max(0, ...values);
  if (values.length < 2 || max <= 0) return '';
  return values.map((value, index) => {
    const x = pad + (width - pad * 2) * (index / (values.length - 1));
    const y = height - pad - (height - pad * 2) * (value / max);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(' ');
}

function OrderStatusPill({ status }: { status: string }) {
  const Icon = statusMeta[status]?.icon || CircleHelp;
  return <span className="order-status-pill" data-status={status}><Icon size={13} aria-hidden="true" />{label(status)}</span>;
}

function TicketStatusPill({ status }: { status: string }) {
  const Icon = ticketStatusMeta[status] || CircleHelp;
  return <span className="ticket-status" data-status={status}><Icon size={13} aria-hidden="true" />{label(status)}</span>;
}

function MonthlySpendChart({ overview }: { overview: OrderOverview }) {
  const months = overview.monthly_summary;
  const [hovered, setHovered] = useState<number | null>(null);
  const values = months.map(month => Number(month.paid_amount));
  const peakValue = Math.max(0, ...values);
  const max = niceMax(peakValue);
  const peakIndex = values.reduce((best, value, index) => value > values[best] ? index : best, 0);
  const rows = months.map((month, index) => ({ ...month, label: monthLabel(month.month), value: Number(month.paid_amount), amountText: money(month.paid_amount), index }));
  const totalInWindow = values.reduce((sum, value) => sum + value, 0);
  const chartRef = useRef<HTMLDivElement>(null);
  // Bars grow from the baseline once on first load; inline transforms are cleaned so data refreshes converge.
  useEffect(() => {
    const frame = chartRef.current;
    if (!frame || !motionAllowed()) return;
    const barNodes = queryTargets(frame, '.recharts-bar-rectangle path, .recharts-bar-rectangle rect');
    if (!barNodes.length) return;
    const animation = animate(barNodes, {
      scaleY: [0.25, 1], opacity: [0, 1], duration: 420, delay: staggerStep(barNodes.length, 45), ease: 'outCubic',
      onComplete: (self) => { cleanInlineStyles(self as Parameters<typeof cleanInlineStyles>[0]); },
    });
    return () => pauseMotion(animation);
  }, [rows.length]);

  function ChartTooltip({ active, payload }: TooltipContentProps) {
    if (!active || !payload?.length) return null;
    const row = payload[0].payload as (typeof rows)[number];
    return <div className="chart-tooltip" role="status">
      <strong>{row.amountText}</strong>
      <span>{row.month} · {row.order_count} 笔订单</span>
    </div>;
  }

  return <>
    <div className="order-chart-summary">
      <strong>{money(totalInWindow)}</strong>
      <span>近 6 个月累计实付</span>
      <span className="order-chart-chip">本月 {money(months.at(-1)?.paid_amount || '0.00')}</span>
    </div>
    <div className="order-chart-frame" ref={chartRef}>
      <div className="chart-canvas" role="img" aria-label="近六个月消费趋势柱状图">
        <ResponsiveContainer width="100%" height={236}>
          <BarChart data={rows} margin={{ top: 22, right: 12, bottom: 6, left: 4 }} onMouseLeave={() => setHovered(null)}>
            <defs>
              <linearGradient id="orderBarGrad" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="#6366f1" />
                <stop offset="100%" stopColor="#a78bfa" />
              </linearGradient>
            </defs>
            <CartesianGrid vertical={false} stroke="var(--line)" />
            <XAxis dataKey="label" axisLine={false} tickLine={false} tick={{ fill: 'var(--text-3)', fontSize: 11 }} dy={6} />
            <YAxis domain={[0, max]} ticks={[0, max / 4, max / 2, max * 3 / 4, max]} width={52} axisLine={false} tickLine={false}
              tickFormatter={(value: number) => compactMoney(value)} tick={{ fill: 'var(--text-3)', fontSize: 10.5 }} />
            <Tooltip content={ChartTooltip} cursor={{ fill: 'var(--accent-soft)', opacity: 0.65 }} isAnimationActive={false} wrapperStyle={{ outline: 'none' }} />
            <Bar dataKey="value" radius={[7, 7, 3, 3]} maxBarSize={28} isAnimationActive={false}
              activeBar={{ fill: '#4338ca' }} onMouseEnter={(_, index) => setHovered(index)}>
              {rows.map((row, index) => <Cell key={row.month}
                fill={index === peakIndex && peakValue > 0 ? '#4338ca' : 'url(#orderBarGrad)'}
                opacity={hovered === null || hovered === index ? 1 : 0.55} />)}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
      {peakValue > 0 && <span className="chart-peak-label" style={{ left: `${((peakIndex + 0.5) / rows.length) * 100}%` }} aria-hidden="true">{compactMoney(peakValue)}</span>}
      {peakValue === 0 && <span className="chart-empty"><i aria-hidden="true" />近 6 个月暂无消费记录</span>}
    </div>
    <details className="order-chart-table">
      <summary>查看月度数据表</summary>
      <div className="order-chart-table-wrap">
        <table>
          <thead><tr><th>月份</th><th>订单数</th><th>实付金额</th></tr></thead>
          <tbody>{months.map(month => <tr key={month.month}>
            <td>{month.month}</td><td>{month.order_count} 笔</td><td>{money(month.paid_amount)}</td>
          </tr>)}</tbody>
        </table>
      </div>
    </details>
  </>;
}

function OrderTimeline({ order }: { order: Order }) {
  if (order.status === 'cancelled') return <p className="order-cancelled-note">该订单已取消，不再进入发货或签收流程。</p>;
  const steps = [
    { label: '已支付', done: true, at: order.paid_at },
    { label: '已发货', done: !!order.shipped_at, at: order.shipped_at },
    { label: '已签收', done: order.status === 'delivered', at: order.delivered_at },
  ];
  return <ol className="order-timeline" aria-label="订单进度">
    {steps.map(step => <li key={step.label} className={step.done ? 'done' : ''}>
      <strong>{step.label}</strong>
      <time dateTime={step.at || undefined}>{step.at ? date(step.at) : '待完成'}</time>
    </li>)}
  </ol>;
}

function OrderCard({ order, onAskOrder, onSelfService }: {
  order: Order;
  onAskOrder: (order: Order) => void;
  onSelfService?: (order: Order) => void;
}) {
  const eligibility = useResource<RefundEligibility>(`/api/orders/${encodeURIComponent(order.order_id)}/refund-eligibility`);
  const decision = eligibility.data;
  const tone = decision?.decision === 'allowed' ? 'positive'
    : decision?.decision === 'denied' ? 'muted'
      : decision?.decision === 'needs_information' ? 'muted' : 'warning';
  const DecisionIcon = tone === 'positive' ? CircleCheck : decision?.decision === 'needs_information' ? CircleHelp : CircleAlert;

  return <article className="order-card" aria-label={`订单 ${order.order_id}`}>
    <header className="order-card-head">
      <div className="order-card-id">
        <code>{order.order_id}</code>
        <span className="order-demo-tag">{order.source === 'registration_demo' || order.source === 'synthetic_fixture' ? '演示数据' : '订单'}</span>
      </div>
      <OrderStatusPill status={order.status} />
    </header>
    <div className="order-card-main">
      <span className="order-product-icon" aria-hidden="true"><Package size={21} /></span>
      <div className="order-product-copy">
        <h3 className="order-product-name">{order.product_name}</h3>
        <p className="order-product-meta">支付时间 {date(order.paid_at)} · 数量 1 件</p>
      </div>
      <div className="order-card-amount">{money(order.paid_amount)}<small>实付金额</small></div>
    </div>
    <OrderTimeline order={order} />
    {eligibility.loading && !decision && <p className="order-eligibility is-loading" role="status"><ShieldCheck size={15} aria-hidden="true" /><span>正在核验退款申请条件…</span></p>}
    {eligibility.error && <p className="order-eligibility is-error" role="alert"><CircleAlert size={15} aria-hidden="true" /><span>退款资格暂不可用：{eligibility.error}</span></p>}
    {decision && <div className={`order-eligibility tone-${tone}`}>
      <DecisionIcon size={16} aria-hidden="true" />
      <div>
        <strong>{eligibilityTitles[decision.decision] || decision.decision}</strong>
        <span>{decision.can_apply
          ? `当前可申请上限 ${money(decision.maximum_refund_amount)}${decision.application_deadline ? ` · 截止 ${date(decision.application_deadline)}` : ''}`
          : (reasonLabels[decision.reason_codes[0]] || '请咨询人工客服进一步核实。')}</span>
      </div>
    </div>}
    <div className="order-card-actions">
      <button type="button" className="desk-secondary" onClick={() => onAskOrder(order)}><MessageSquare size={15} aria-hidden="true" />咨询此订单</button>
      {onSelfService && <button type="button" className="desk-secondary" onClick={() => onSelfService(order)}><BookOpen size={15} aria-hidden="true" />售后处理</button>}
    </div>
  </article>;
}

export default function OrdersOverview({ blocked = false, onAskOrder, onSelfService, onOpenTickets }: {
  blocked?: boolean;
  onAskOrder: (order: Order) => void;
  onSelfService?: (order: Order) => void;
  onOpenTickets: () => void;
}) {
  const overview = useResource<OrderOverview>('/api/orders/overview');
  const orders = useResource<{ orders: Order[]; total: number; has_more: boolean }>('/api/orders?limit=100');
  const tickets = useResource<{ tickets: Ticket[]; total: number; has_more: boolean }>('/api/tickets?limit=50');
  const [query, setQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const listRef = useRef<HTMLElement>(null);
  const pageRef = useRef<HTMLElement>(null);
  usePageEnter(pageRef);
  useRevealIn(pageRef, `${!!overview.data}:${orders.data?.orders.length ?? 0}:${tickets.data?.tickets.length ?? 0}`,
    '.metric-card, .console-panel, .order-card', { y: 10, duration: 340, stagger: 55 });

  const refresh = () => { overview.refresh(); orders.refresh(); tickets.refresh(); };
  const allOrders = useMemo(() => [...(orders.data?.orders || [])].sort((a, b) =>
    (Date.parse(b.paid_at) || 0) - (Date.parse(a.paid_at) || 0) || a.order_id.localeCompare(b.order_id)), [orders.data]);
  const filtered = useMemo(() => allOrders.filter(order => {
    const matchStatus = !statusFilter || order.status === statusFilter;
    const needle = query.trim().toLowerCase();
    const matchQuery = !needle || order.order_id.toLowerCase().includes(needle) || order.product_name.toLowerCase().includes(needle);
    return matchStatus && matchQuery;
  }), [allOrders, query, statusFilter]);

  const summary = overview.data;
  const statusCounts = Object.fromEntries((summary?.status_summary || []).map(row => [row.status, row.count]));
  const ticketRows = tickets.data?.tickets || [];
  const openTickets = ticketRows.filter(ticket => !['resolved', 'closed'].includes(ticket.status)).length;
  const doneTickets = ticketRows.filter(ticket => ['resolved', 'closed'].includes(ticket.status)).length;
  const maxStatusCount = Math.max(1, ...(summary?.status_summary || []).map(row => row.count));
  const spendSpark = sparklinePoints((summary?.monthly_summary || []).map(month => Number(month.paid_amount)));
  const loading = overview.loading && !summary;

  function chooseStatus(status: string) {
    setStatusFilter(current => current === status ? '' : status);
    requestAnimationFrame(() => listRef.current?.scrollIntoView({ behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' }));
  }

  return <main className="main-panel desk-main orders-main" id="product-main" ref={pageRef} inert={blocked || undefined}>
    <header className="topbar">
      <div className="page-location"><ShoppingBag size={15} aria-hidden="true" /><span>工作区</span><ChevronRight size={14} className="location-parent" aria-hidden="true" /><strong>订单总览</strong></div>
      <button className="desk-secondary" type="button" onClick={refresh} disabled={overview.loading || orders.loading || tickets.loading}>
        <RefreshCw size={15} aria-hidden="true" />刷新数据
      </button>
    </header>
    <div className="desk-page orders-page">
      <div className="desk-page-heading">
        <div>
          <span className="desk-eyebrow"><ShoppingBag size={16} aria-hidden="true" />消费与售后</span>
          <h1>订单总览</h1>
          <p>查看本人订单、近 6 个月消费趋势与售后申请条件。所有数据仅当前账号可见。</p>
        </div>
        <span className="orders-demo-badge">演示环境 · 合成样例数据</span>
      </div>
      {overview.error && <p className="desk-error" role="alert">{overview.error}<button type="button" className="panel-link" onClick={overview.refresh}>重试</button></p>}
      {orders.error && <p className="desk-error" role="alert">{orders.error}</p>}
      {loading && <div className="skeleton-dashboard" role="status" aria-label="正在读取订单数据">
        <span className="sr-only">正在读取订单数据…</span>
        <div className="skeleton-metrics">{[0, 1, 2, 3].map(index => <div key={index} className="skeleton-card"><i className="skeleton-line w-40" /><i className="skeleton-block" /><i className="skeleton-line w-70" /></div>)}</div>
        <div className="skeleton-panels"><div className="skeleton-card tall"><i className="skeleton-line w-30" /><i className="skeleton-chart" /></div><div className="skeleton-card tall"><i className="skeleton-line w-40" /><i className="skeleton-line w-90" /><i className="skeleton-line w-70" /><i className="skeleton-line w-80" /></div></div>
      </div>}

      {summary && <>
        <div className="metric-grid orders-metrics" aria-label="订单关键指标">
          <article className="metric-card tone-pine">
            <header><span className="metric-icon"><ShoppingBag size={16} aria-hidden="true" /></span><span className="metric-label">订单总数</span></header>
            <strong className="metric-value">{summary.total_orders}</strong>
            <p className="metric-note">待发货 {statusCounts.pending_shipment || 0} 笔 · 运输中 {statusCounts.shipped || 0} 笔</p>
          </article>
          <article className="metric-card tone-sky metric-card-hero">
            <header><span className="metric-icon"><WalletCards size={16} aria-hidden="true" /></span><span className="metric-label">累计实付</span></header>
            <strong className="metric-value">{money(summary.total_paid_amount)}</strong>
            {spendSpark && <svg className="metric-spark" viewBox="0 0 92 28" aria-hidden="true" focusable="false"><polyline points={spendSpark} fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></svg>}
            <p className="metric-note">已退款 {money(summary.total_refunded_amount)} · 申请占用 {money(summary.total_refund_reserved_amount)}</p>
          </article>
          <article className="metric-card tone-gold">
            <header><span className="metric-icon"><Truck size={16} aria-hidden="true" /></span><span className="metric-label">在途订单</span></header>
            <strong className="metric-value">{summary.active_orders}</strong>
            <p className="metric-note">已签收 {summary.delivered_orders} 笔 · 已取消 {summary.cancelled_orders} 笔</p>
          </article>
          <article className="metric-card tone-clay">
            <header><span className="metric-icon"><ClipboardList size={16} aria-hidden="true" /></span><span className="metric-label">售后工单</span></header>
            <strong className="metric-value">{tickets.data ? openTickets : '—'}</strong>
            <p className="metric-note">{tickets.data ? `共 ${tickets.data.total} 张 · 已解决或关闭 ${doneTickets} 张` : tickets.loading ? '正在读取工单…' : '工单数据暂不可读'}</p>
          </article>
        </div>

        <div className="orders-charts">
          <section className="console-panel order-chart-panel">
            <header className="console-panel-head">
              <h2>近 6 个月消费趋势</h2>
              <span className="panel-chip">按支付时间统计</span>
            </header>
            <MonthlySpendChart overview={summary} />
          </section>
          <div className="orders-side">
            <section className="console-panel order-status-panel" aria-label="订单状态分布">
              <header className="console-panel-head">
                <h2>订单状态分布</h2>
                <span className="panel-chip">点击状态筛选订单</span>
              </header>
              <div className="order-status-list">
                {summary.status_summary.map(row => {
                  const Icon = statusMeta[row.status]?.icon || CircleHelp;
                  const active = statusFilter === row.status;
                  return <button key={row.status} type="button" className="order-status-row" data-status={row.status} aria-pressed={active}
                    aria-label={`筛选${label(row.status)}订单，共 ${row.count} 笔，实付 ${money(row.paid_amount)}`}
                    onClick={() => chooseStatus(row.status)}>
                    <span className="order-status-icon" data-status={row.status}><Icon size={14} aria-hidden="true" /></span>
                    <span className="order-status-name">{label(row.status)}</span>
                    <span className="order-status-track" aria-hidden="true"><i style={{ width: `${row.count / maxStatusCount * 100}%` }} /></span>
                    <span className="order-status-count">{row.count} 笔</span>
                    <span className="order-status-amount">{money(row.paid_amount)}</span>
                  </button>;
                })}
              </div>
              <p className="order-status-foot">共 {summary.total_orders} 笔订单 · 累计实付 {money(summary.total_paid_amount)}</p>
            </section>

            <section className="console-panel order-ticket-panel">
              <header className="console-panel-head">
                <h2>售后进度</h2>
                <button type="button" className="panel-link" onClick={onOpenTickets}>全部工单<ArrowRight size={13} aria-hidden="true" /></button>
              </header>
              {tickets.error && <p className="desk-error" role="alert">{tickets.error}</p>}
              {tickets.loading && !tickets.data && <div className="skeleton-lines" role="status"><span className="sr-only">正在读取售后工单…</span><i className="skeleton-line w-90" /><i className="skeleton-line w-70" /><i className="skeleton-line w-80" /></div>}
              {tickets.data && ticketRows.length === 0 && <div className="panel-empty compact"><ClipboardList size={20} aria-hidden="true" /><strong>暂无售后工单</strong><span>可在订单卡片中直接发起售后处理。</span></div>}
              {!!ticketRows.length && <div className="order-ticket-list">
                {ticketRows.slice(0, 2).map(ticket => <button key={ticket.ticket_id} type="button" className="order-ticket-row" onClick={onOpenTickets}>
                  <span className="order-ticket-top"><code>{ticket.ticket_id}</code><TicketStatusPill status={ticket.status} /></span>
                  <strong>{ticket.summary}</strong>
                  <small>更新于 {date(ticket.updated_at)}</small>
                </button>)}
              </div>}
            </section>
          </div>
        </div>

        <section className="console-panel orders-list-panel" ref={listRef} aria-label="我的订单列表">
          <header className="console-panel-head orders-list-head">
            <div>
              <h2>我的订单</h2>
              <p className="desk-hint">每笔订单都会自动核验当前退款申请条件；演示订单为合成数据。</p>
            </div>
            <span className="panel-chip">{filtered.length === allOrders.length ? `共 ${allOrders.length} 笔` : `筛选出 ${filtered.length} / ${allOrders.length} 笔`}</span>
          </header>
          <div className="orders-toolbar">
            <label className="orders-search">
              <Search size={15} aria-hidden="true" />
              <input type="search" aria-label="搜索订单" placeholder="搜索订单号或商品名称" value={query} onChange={event => setQuery(event.target.value)} maxLength={80} />
            </label>
            <div className="orders-filter-row" role="group" aria-label="筛选订单状态">
              <button type="button" aria-pressed={!statusFilter} onClick={() => setStatusFilter('')}>全部</button>
              {orderStatusOrder.map(status => <button key={status} type="button" aria-pressed={statusFilter === status} onClick={() => setStatusFilter(status)}>
                {label(status)}
              </button>)}
            </div>
          </div>
          {orders.loading && !orders.data && <div className="skeleton-cards" role="status"><span className="sr-only">正在读取订单列表…</span>{[0, 1, 2].map(index => <div key={index} className="skeleton-card"><i className="skeleton-line w-30" /><i className="skeleton-line w-70" /><i className="skeleton-line w-50" /></div>)}</div>}
          {orders.data && allOrders.length === 0 && <div className="panel-empty"><ShoppingBag size={22} aria-hidden="true" /><strong>暂无订单记录</strong><span>新账号在演示模式下会自动获得合成订单，你也可以先咨询智能客服。</span></div>}
          {allOrders.length > 0 && filtered.length === 0 && <div className="panel-empty"><Search size={22} aria-hidden="true" /><strong>没有符合条件的订单</strong><span>尝试清空搜索词或切换订单状态筛选。</span><button type="button" className="desk-secondary" onClick={() => { setQuery(''); setStatusFilter(''); }}>清空筛选</button></div>}
          {filtered.length > 0 && <div className="orders-list">
            {filtered.map(order => <OrderCard key={order.order_id} order={order} onAskOrder={onAskOrder} onSelfService={onSelfService} />)}
          </div>}
        </section>
      </>}

      <p className="orders-footnote">仅展示当前登录账号的订单与工单。演示数据由合成样例生成，不代表真实交易、真实支付或退款结果；退款资格以服务端规则核验为准。</p>
    </div>
  </main>;
}
