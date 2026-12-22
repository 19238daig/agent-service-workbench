import CitationBlock from './product/CitationBlock';
import ActionCard from './product/ActionCard';
import TaskCard from './product/TaskCard';
import SelfServicePage, { serviceIssueFromChat, type ServiceIssue } from './product/SelfServicePage';
import MemoryPage from './product/MemoryPage';
import { useView, type View } from './product/useView';
import AgentAvatar from './ui/AgentAvatar';
import type { ActionRequest } from './product/types';
import type { Order } from './product/types';
import { label as statusLabel } from './product/types';
import { apiFetch, logoutAccount, isCurrentAccount, type User } from './auth';
import { safeCitationUrl } from './workflow';
import { applyHistory } from './history';
import { Suspense, lazy, useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { ArrowRight, ArrowUp, BookOpen, Check, ChevronRight, CircleAlert, ClipboardCheck, Copy, Download, FileText,
  Headphones, LayoutDashboard, LoaderCircle, LogOut, Menu, MessageSquare, Pencil, Plus, RefreshCw, Search, ShieldCheck, ShoppingBag, Sparkles, ThumbsDown, ThumbsUp, Trash2, UserRound, X, GitBranch } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { checkingRunMessage, loadWorkspace, newConversation, workspaceKey, uid, type Conversation, type Message } from './workspace';
import WorkflowPanel, { WorkflowOverview } from './WorkflowPanel';
import { findRunByRequest, streamChat, subscribeRun, RunFailure, defaultNodes, facts, seconds, activityLabel, type Profile, type Step, type Trace, type WorkflowEvent } from './workflow';
import { animate, cleanInlineStyles, stagger } from 'animejs';
import { Group, Panel, Separator, useDefaultLayout } from 'react-resizable-panels';
import { dialogOpenMotion, motionAllowed, pauseMotion, queryTargets, revealElements, staggerStep, usePageEnter, useRevealIn, type MotionHandle } from './ui/motion';

const layoutStorage = {
  getItem: (key: string) => { try { return localStorage.getItem(key); } catch { return null; } },
  setItem: (key: string, value: string) => { try { localStorage.setItem(key, value); } catch { /* storage optional */ } },
};

const TicketsDesk = lazy(() => import('./product/TicketsDesk'));
const OrdersOverview = lazy(() => import('./product/OrdersOverview'));
const KnowledgeDesk = lazy(() => import('./product/KnowledgeDesk'));
const PerformanceDesk = lazy(() => import('./product/PerformanceDesk'));
const AdminOverview = lazy(() => import('./product/AdminOverview'));

function PageLoading({ blocked }: { blocked?: boolean }) {
  return <main className="main-panel desk-main" id="product-main" inert={blocked || undefined} aria-busy="true">
    <div className="desk-page page-loading" role="status">
      <span className="page-loading-bar" aria-hidden="true"><LoaderCircle size={18} className="spinning" /></span>
      <strong>正在加载页面…</strong>
      <span className="sr-only">正在加载页面</span>
      <i className="skeleton-line w-40" /><i className="skeleton-line w-90" /><i className="skeleton-chart" />
    </div>
  </main>;
}

const topics = [
  { icon: RefreshCw, title: '退货规则查询', question: '哪些商品不适用七日无理由退货？请说明资料来源。' },
  { icon: BookOpen, title: '自动续费提醒', question: '根据消费者权益保护法实施条例，自动续费前应如何提醒？' },
  { icon: ClipboardCheck, title: '查询服务工单', question: '请帮我查询已有服务工单的处理进度。' },
];
const intentNames: Record<string, string> = { knowledge_rag: '知识答复', ticket_handler: '工单服务', compliance_checker: '内容审查' };

const pendingStepLabels: Record<string, string> = {
  memory_recall: '读取会话记忆', intent_router: '识别问题意图', supervisor_route: '分派处理分支',
  knowledge_rag: '检索知识并组织回答', ticket_handler: '核验订单与工单', compliance_check: '内容与合规检查',
  synthesize: '汇总最终答复', task_planner: '规划处理任务', task_dispatch: '分派子任务',
  action_review: '审查办理动作', approval_gate: '确认与审批检查', execute_action: '提交办理', execution_review: '核验办理结果',
};

function MarkdownText({ content, citationNumbers, onCitationClick }: {
  content: string;
  citationNumbers?: number[];
  onCitationClick?: (number: number) => void;
}) {
  const numbers = citationNumbers?.length ? new Set(citationNumbers) : undefined;
  const rendered = numbers
    ? content.replace(/\[(\d+)\]/g, (match, raw) => numbers.has(Number(raw)) ? `[\\[${raw}\\]](#citation-${raw})` : match)
    : content;
  return <ReactMarkdown remarkPlugins={[remarkGfm]} components={{
    a: ({ children, href, ...props }) => {
      const match = typeof href === 'string' ? /^#citation-(\d+)$/.exec(href) : null;
      if (match) return <a {...props} href={href} className="citation-anchor" onClick={event => {
        event.preventDefault();
        onCitationClick?.(Number(match[1]));
      }}>{children}</a>;
      return <a {...props} href={href} target="_blank" rel="noreferrer noopener">{children}</a>;
    },
    img: ({ alt }) => <span>[{alt || '图片'}]</span>,
  }}>{rendered}</ReactMarkdown>;
}

function customerStepSummary(step: Step): string {
  const summary = step.summary || {};
  switch (step.node) {
    case 'memory_recall': return '读取会话记忆与偏好';
    case 'intent_router': return '识别问题类型';
    case 'supervisor_route': return summary.route === 'clarification' ? '判断需要补充信息' : '选择处理方式';
    case 'knowledge_rag': return summary.answer_status === 'answered'
      ? `已检索 ${Number(summary.retrieved_count || 0)} 条资料，采用 ${Number(summary.used_count || 0)} 条引用`
      : '未找到足够依据，已返回安全提示';
    case 'ticket_handler': return summary.found === true ? '已核验本人订单与工单信息' : '分析办理请求或提示补充信息';
    case 'compliance_check': return step.status === 'blocked' ? '内容检查未通过，结果已拦截' : '内容与合规检查通过';
    case 'synthesize': return '回复已生成';
    case 'execute_action': return summary.committed === true ? '办理已提交' : '未提交业务办理';
    case 'execution_review': return summary.content_passed === true ? '办理结果检查通过' : '办理结果检查未通过';
    default: return '';
  }
}

function CustomerProcess({ trace }: { trace?: Trace }) {
  const steps = trace?.steps || [];
  if (!steps.length) return null;
  return <details className="customer-process">
    <summary><GitBranch size={13} aria-hidden="true" />查看处理过程<span>{steps.length} 个步骤</span></summary>
    <ol>{steps.map((step, index) => {
      const Icon = step.status === 'running' ? LoaderCircle : step.status === 'done' ? Check : CircleAlert;
      const detail = customerStepSummary(step);
      return <li key={`${step.node}-${index}`} className={`process-${step.status}`}>
        <Icon size={12} className={step.status === 'running' ? 'spinning' : undefined} aria-hidden="true" />
        <span>{pendingStepLabels[step.node] || defaultNodes.find(node => node.id === step.node)?.label.replace(' Agent', '') || step.node}{detail && <small>{detail}</small>}</span>
        {step.duration_ms !== undefined && <time>{seconds(step.duration_ms)}</time>}
      </li>;
    })}</ol>
  </details>;
}

const feedbackReasons = [
  { code: 'irrelevant_citation', label: '引用不相关' },
  { code: 'outdated_policy', label: '政策过期' },
  { code: 'not_resolved', label: '没有解决问题' },
  { code: 'misunderstood', label: '理解错问题' },
  { code: 'unsafe', label: '不安全' },
  { code: 'other', label: '其他' },
];

/** Streaming reply bubble: light entrance once, then an Anime.js caret pulse while text streams in. */
function StreamingAnswer({ content }: { content: string }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const root = ref.current;
    if (!root || !motionAllowed()) return;
    const handles: MotionHandle[] = [];
    const entrance = revealElements([root], { y: 6, duration: 260, ease: 'outCubic' });
    if (entrance) handles.push(entrance);
    const caret = root.querySelector<HTMLElement>('.stream-caret');
    if (caret) {
      handles.push(animate(caret, { opacity: [1, 0.35, 1], duration: 700, loop: true, ease: 'inOutSine' }));
    }
    return () => { handles.forEach(handle => { try { cleanInlineStyles(handle); handle.cancel(); } catch { /* detached */ } }); };
  }, []);
  return <div ref={ref} className="message-text markdown-body streaming-answer" aria-busy="true"><MarkdownText content={content} /><span className="stream-caret" aria-hidden="true" /></div>;
}

function FeedbackControls({ runId }: { runId?: string }) {
  const [open, setOpen] = useState(false);
  const [chosen, setChosen] = useState<string[]>([]);
  const [comment, setComment] = useState('');
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<'up' | 'down' | ''>('');
  const [error, setError] = useState('');
  useEffect(() => {
    if (!runId) return;
    let alive = true;
    void apiFetch(`/api/feedback/${encodeURIComponent(runId)}`, { cache: 'no-store' }).then(response => response.ok ? response.json() : null)
      .then(data => { if (alive && data?.feedback?.rating) setDone(data.feedback.rating); }).catch(() => {});
    return () => { alive = false; };
  }, [runId]);
  if (!runId) return null;
  async function send(rating: 'up' | 'down') {
    if (busy || !runId) return;
    setBusy(true); setError('');
    try {
      const response = await apiFetch('/api/feedback', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ run_id: runId, rating, reasons: rating === 'down' ? chosen : [], comment: rating === 'down' ? comment.trim() : '' }),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => null);
        throw new Error(body?.error?.message || '反馈提交失败，请稍后重试。');
      }
      setDone(rating); setOpen(false);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : '反馈提交失败，请稍后重试。');
    } finally { setBusy(false); }
  }
  function toggleReason(code: string) {
    setChosen(current => current.includes(code) ? current.filter(item => item !== code) : [...current, code]);
  }
  return <div className="feedback-controls">
    <button type="button" className={`feedback-button ${done === 'up' ? 'is-selected' : ''}`} aria-label="回答有帮助" title="回答有帮助" disabled={busy || !!done} onClick={() => void send('up')}><ThumbsUp size={13} aria-hidden="true" /></button>
    <button type="button" className={`feedback-button ${done === 'down' ? 'is-selected' : ''}`} aria-label="回答没帮助" title="回答没帮助" aria-expanded={open} disabled={busy || !!done} onClick={() => setOpen(value => !value)}><ThumbsDown size={13} aria-hidden="true" /></button>
    {done && <span className="feedback-thanks" role="status">已记录反馈，感谢你的帮助</span>}
    {open && !done && <div className="feedback-panel" role="group" aria-label="反馈原因">
      <strong>哪里需要改进？</strong>
      <div className="feedback-reasons">{feedbackReasons.map(reason => <label key={reason.code} className="feedback-reason">
        <input type="checkbox" checked={chosen.includes(reason.code)} onChange={() => toggleReason(reason.code)} disabled={busy} />{reason.label}
      </label>)}</div>
      <textarea rows={2} maxLength={500} placeholder="补充说明（选填）" aria-label="补充反馈说明" value={comment} onChange={event => setComment(event.target.value)} disabled={busy} />
      {error && <span className="feedback-error" role="alert">{error}</span>}
      <div className="feedback-actions">
        <button type="button" className="desk-text" onClick={() => setOpen(false)} disabled={busy}>取消</button>
        <button type="button" className="desk-secondary" onClick={() => void send('down')} disabled={busy}>{busy ? '正在提交…' : '提交反馈'}</button>
      </div>
    </div>}
  </div>;
}

function PendingReply({ trace, phase, onStop, stopping }: {
  trace?: Trace; phase?: Message['runPhase']; onStop?: () => void; stopping?: boolean;
}) {
  const [elapsed, setElapsed] = useState(0);
  const cardRef = useRef<HTMLDivElement>(null);
  const barsRef = useRef<HTMLSpanElement>(null);
  const progressRef = useRef<HTMLDivElement>(null);
  const stepCount = useRef(0);
  useEffect(() => {
    const started = Date.now();
    const timer = setInterval(() => setElapsed(Math.floor((Date.now() - started) / 1000)), 500);
    return () => clearInterval(timer);
  }, []);
  const steps = trace?.steps || [];
  const running = steps.find(step => step.status === 'running');
  const activeActivity = running?.activities?.at(-1);
  const activityText = activeActivity
    ? activeActivity.status === 'running' ? `正在${activeActivity.label}…`
      : `${activeActivity.label}${activeActivity.duration_ms !== undefined ? ` · ${seconds(activeActivity.duration_ms)}` : ''}`
    : '';
  const phaseText = phase === 'submitting' ? '正在提交请求…'
    : phase === 'queued' ? '已受理，正在排队…'
    : phase === 'reconnecting' ? '正在重新连接本轮处理…'
    : '';
  const title = phaseText || '正在思考';
  const fallback = phase === 'queued' ? '等待可用执行槽位'
    : phase === 'reconnecting' ? '恢复已保存的运行进度'
    : phase === 'submitting' ? '准备问题与上下文' : '分析问题并规划处理路径';
  const waitingTrail = steps.length > 0 && !running && trace?.status === 'running';
  const stepKey = steps.length * 10 + (waitingTrail ? 1 : 0) + (elapsed >= 15 ? 2 : 0);
  // Entry motion for the card, thinking bars and progress track (Anime.js).
  useEffect(() => {
    if (!motionAllowed()) return;
    const handles: MotionHandle[] = [];
    if (cardRef.current) {
      const card = revealElements([cardRef.current], { y: 6, duration: 240 });
      if (card) handles.push(card);
    }
    const bars = barsRef.current ? queryTargets(barsRef.current, 'i') : [];
    if (bars.length) {
      const pulse = animate(bars, { scaleY: [0.45, 1, 0.45], opacity: [0.55, 1, 0.55], duration: 1100, loop: true, alternate: false, delay: stagger(160), ease: 'inOutSine' });
      handles.push(pulse);
    }
    const bar = progressRef.current?.querySelector<HTMLElement>('i');
    if (bar) {
      const loop = animate(bar, { x: ['-120%', '280%'], duration: 1500, loop: true, ease: 'inOutQuad' });
      handles.push(loop);
    }
    return () => { handles.forEach(handle => { try { cleanInlineStyles(handle); handle.cancel(); } catch { /* detached */ } }); };
  }, []);
  // Newly appended thinking steps ease in once; existing steps are left alone.
  useEffect(() => {
    const card = cardRef.current;
    if (!card || !motionAllowed()) return;
    const list = queryTargets(card, '.thinking-step');
    const total = list.length;
    if (total <= stepCount.current) { stepCount.current = total; return; }
    const fresh = list.slice(stepCount.current);
    stepCount.current = total;
    const animation = revealElements(fresh, { y: 4, duration: 220, ease: 'outCubic' });
    return () => { if (animation) { try { animation.pause(); } catch { /* detached */ } } };
  }, [stepKey]);
  return <div className="pending-reply" role="status" ref={cardRef}>
    <div className="pending-head">
      <span className="thinking-badge" aria-hidden="true"><span className="thinking-bars" ref={barsRef}><i /><i /><i /></span></span>
      <span className={`thinking-title ${phaseText ? 'plain' : 'shimmer'}`}>{title}</span>
      <span className="thinking-meta" aria-hidden="true"><i />{elapsed}s</span>
      {onStop && <button type="button" className="pending-stop" onClick={onStop} disabled={stopping}>{stopping ? '正在停止…' : '停止处理'}</button>}
    </div>
    {elapsed >= 2 && <p className="pending-hint">回答会先完成引用核验与内容检查，通过后逐字显示。</p>}
    <ol className="pending-steps">
      {!steps.length && <li className="thinking-step running">
        <LoaderCircle size={12} className="spinning" aria-hidden="true" />
        <span className="thinking-step-name">{fallback}</span>
      </li>}
      {steps.map((step, index) => {
        const Icon = step.status === 'running' ? LoaderCircle : step.status === 'done' ? Check : CircleAlert;
        const summary = facts(step).slice(0, 2).join(' · ');
        const detail = step.status === 'running' ? (activityText || summary) : '';
        const last = index === steps.length - 1;
        return <li key={`${step.node}-${index}`} className={`thinking-step ${step.status}`}>
          <Icon size={12} className={step.status === 'running' ? 'spinning' : undefined} aria-hidden="true" />
          <span className="thinking-step-name">
            {pendingStepLabels[step.node] || defaultNodes.find(node => node.id === step.node)?.label.replace(' Agent', '') || step.node}
            {last && step.status === 'running' && detail && <small className="thinking-step-detail">{detail}</small>}
          </span>
          {step.duration_ms !== undefined && <span className="thinking-step-duration">{seconds(step.duration_ms)}</span>}
        </li>;
      })}
      {waitingTrail && <li className="thinking-step running">
        <LoaderCircle size={12} className="spinning" aria-hidden="true" />
        <span className="thinking-step-name">继续整理答复…</span>
      </li>}
      {elapsed >= 15 && <li className="thinking-step waiting">
        <span className="thinking-step-name">处理时间较长，仍在继续，请稍候…</span>
      </li>}
    </ol>
    <div className="thinking-progress" aria-hidden="true" ref={progressRef}><i /></div>
  </div>;
}

function FailedReply({ message, disabled, onRetry }: { message: Message; disabled: boolean; onRetry: () => void }) {
  const [waiting, setWaiting] = useState(false);
  useEffect(() => {
    const remaining = (message.retryAt ?? 0) - Date.now();
    setWaiting(remaining > 0);
    if (remaining <= 0) return;
    const timer = setTimeout(() => setWaiting(false), remaining);
    return () => clearTimeout(timer);
  }, [message.retryAt]);
  return <div className="message-error" role="alert"><p>{message.error}</p>
    <button onClick={onRetry} disabled={disabled || waiting}><RefreshCw size={14} aria-hidden="true" />{message.errorCode === 'RUN_QUEUE_EXPIRED' ? '重新排队' : '重试'}</button>
  </div>;
}

export default function App({ user, initialQuestion = '' }: { user: User; initialQuestion?: string }) {
  const { view, navigate, hash } = useView(user.role);
  const canInspectWorkflow = user.role !== 'customer';
  const [focusedTicket, setFocusedTicket] = useState('');
  const [recoveryReason, setRecoveryReason] = useState('');
  const [ticketViewVersion, setTicketViewVersion] = useState(0);
  const [selfService, setSelfService] = useState<ServiceIssue>();
  const [selfServiceOrigin, setSelfServiceOrigin] = useState<View>('chat');
  const [requestedResume, setRequestedResume] = useState<{ action: ActionRequest; key: string }>();
  const [workspace, setWorkspace] = useState(() => loadWorkspace(user.id));
  const [search, setSearch] = useState('');
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [connection, setConnection] = useState<'checking' | 'online' | 'offline' | 'unconfigured' | 'unavailable'>('checking');
  const [pilot, setPilot] = useState(false);
  const [storageWarning, setStorageWarning] = useState(false);
  const [copiedId, setCopiedId] = useState('');
  const [toast, setToast] = useState('');
  const [deleteId, setDeleteId] = useState<string | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [deleteError, setDeleteError] = useState('');
  const [renameId, setRenameId] = useState<string | null>(null);
  const [renameTitle, setRenameTitle] = useState('');
  const [renameBusy, setRenameBusy] = useState(false);
  const [renameError, setRenameError] = useState('');
  const [serverOffset, setServerOffset] = useState<number | null>(null);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [isMobile, setIsMobile] = useState(() => matchMedia('(max-width: 800px)').matches);
  const [workflowDocked, setWorkflowDocked] = useState(() => {
    if (!canInspectWorkflow) return false;
    try {
      const stored = localStorage.getItem('smartcs.workflow.docked');
      if (stored === '0' || stored === '1') return stored === '1' && matchMedia('(min-width: 1180px)').matches;
    } catch { /* storage optional */ }
    return matchMedia('(min-width: 1360px)').matches;
  });
  const [workflowOpen, setWorkflowOpen] = useState(false);
  const [profile, setProfile] = useState<Profile>();
  const [selectedReply, setSelectedReply] = useState('');
  const [cancellingRunId, setCancellingRunId] = useState('');
  const [apiDocsEnabled, setApiDocsEnabled] = useState(false);
  const [pendingActionCount, setPendingActionCount] = useState(0);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [paletteQuery, setPaletteQuery] = useState('');
  const [paletteData, setPaletteData] = useState<{ orders: Order[]; tickets: { ticket_id: string; summary: string; status: string }[] }>({ orders: [], tickets: [] });
  const paletteRef = useRef<HTMLDialogElement>(null);
  const paletteInputRef = useRef<HTMLInputElement>(null);
  const [showNewContent, setShowNewContent] = useState(false);
  const [citationOpen, setCitationOpen] = useState<Record<string, boolean>>({});
  const stickToBottom = useRef(true);
  const lastActiveId = useRef(workspace.activeId);
  const initialQuestionApplied = useRef(false);
  const previousPendingActions = useRef(0);
  const workflowDialogRef = useRef<HTMLDialogElement>(null);
  const sidebarRef = useRef<HTMLElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const logRef = useRef<HTMLDivElement>(null);
  const welcomeRef = useRef<HTMLElement>(null);
  const messageRef = useRef<HTMLDivElement>(null);
  const seenMessages = useRef(new WeakSet<Element>());
  const messageAnimations = useRef<MotionHandle[]>([]);
  const dialogRef = useRef<HTMLDialogElement>(null);
  const renameDialogRef = useRef<HTMLDialogElement>(null);
  const pending = useRef(new Set<string>());
  const checkedSessions = useRef(new Set<string>());
  const activeIdRef = useRef(workspace.activeId);
  activeIdRef.current = workspace.activeId;
  const active = workspace.conversations.find(c => c.id === workspace.activeId)!;
  const isPending = active.messages.some(m => m.status === 'pending');
  const tracedReply = active.messages.find(m => m.id === selectedReply && m.role === 'assistant') || [...active.messages].reverse().find(m => m.role === 'assistant');
  const tracedQuestion = active.messages.find(m => m.id === tracedReply?.replyTo)?.content;
  const latestDoneAssistantId = [...active.messages].reverse().find(m => m.role === 'assistant' && m.status === 'done')?.id;

  const updateConversation = useCallback((id: string, change: (c: Conversation) => Conversation) => {
    setWorkspace(w => ({ ...w, conversations: w.conversations.map(c => c.id === id ? change(c) : c) }));
  }, []);

  useEffect(() => {
    if (!isCurrentAccount(user.id)) return;
    try { localStorage.setItem(workspaceKey(user.id), JSON.stringify(workspace)); setStorageWarning(false); }
    catch { setStorageWarning(true); }
  }, [workspace]);

  const checkConnection = useCallback(async () => {
    try {
      const response = await fetch('/health', { signal: AbortSignal.timeout(6000) });
      if (!response.ok) throw new Error();
      const health = await response.json();
      setPilot(health.pilot === true);
      setApiDocsEnabled(health.api_docs === true);
      setConnection(health.chat_ready ? 'online' : health.pilot || health.status === 'unavailable' ? 'unavailable' : 'unconfigured');
    } catch { setConnection('offline'); }
  }, []);
  useEffect(() => { void checkConnection(); const timer = setInterval(checkConnection, 20000); return () => clearInterval(timer); }, [checkConnection]);
  useEffect(() => {
    const controller = new AbortController();
    void apiFetch('/api/workflow', { signal: controller.signal }).then(r => r.ok ? r.json() : null)
      .then(p => { if (p && Array.isArray(p.nodes)) setProfile(p); }).catch(() => {});
    return () => controller.abort();
  }, [connection]);
  useEffect(() => {
    const media = matchMedia('(min-width: 1180px)');
    const update = () => {
      if (!canInspectWorkflow || !media.matches) { setWorkflowDocked(false); return; }
      try {
        const stored = localStorage.getItem('smartcs.workflow.docked');
        if (stored === '0' || stored === '1') { setWorkflowDocked(stored === '1'); return; }
      } catch { /* storage optional */ }
      setWorkflowDocked(matchMedia('(min-width: 1360px)').matches);
    };
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, [canInspectWorkflow]);
  useEffect(() => {
    if (!canInspectWorkflow) return;
    try { localStorage.setItem('smartcs.workflow.docked', workflowDocked ? '1' : '0'); } catch { /* storage optional */ }
  }, [workflowDocked, canInspectWorkflow]);
  useEffect(() => {
    const dialog = workflowDialogRef.current;
    if (workflowOpen && !workflowDocked) {
      dialog?.showModal();
      const animation = dialogOpenMotion(dialog, 'side');
      return () => pauseMotion(animation);
    }
    else dialog?.close();
  }, [workflowOpen, workflowDocked]);
  useEffect(() => { setSelectedReply(''); }, [workspace.activeId]);

  useEffect(() => { if (view !== 'chat') setWorkflowOpen(false); }, [view]);
  useEffect(() => {
    const match = /^#\/(tickets|support)\/([^/?#]+)$/.exec(hash);
    if (!match) return;
    if (match[1] === 'tickets' && view !== 'tickets') return;
    if (match[1] === 'support' && view !== 'support') return;
    let found = '';
    try { found = decodeURIComponent(match[2]); } catch { return; }
    if (!/^[A-Za-z0-9_-]{1,40}$/.test(found) || found === focusedTicket) return;
    setFocusedTicket(found); setTicketViewVersion(value => value + 1);
  }, [hash, view, focusedTicket]);
  useEffect(() => {
    if (user.role !== 'customer' || connection !== 'online') { setPendingActionCount(0); return; }
    let alive = true;
    const load = async () => {
      try {
        const response = await apiFetch('/api/action-requests?limit=20');
        if (!response.ok) return;
        const data = await response.json();
        if (!alive) return;
        setPendingActionCount((Array.isArray(data.items) ? data.items : []).filter((item: { status: string }) => ['awaiting_user', 'awaiting_staff', 'approved', 'ready'].includes(item.status)).length);
      } catch { /* keep previous count */ }
    };
    void load();
    const timer = setInterval(load, 15000);
    return () => { alive = false; clearInterval(timer); };
  }, [user.role, connection]);
  useEffect(() => {
    const titles: Record<string, string> = { chat: '客服对话', orders: '订单总览', tickets: '我的工单', support: '客服工作台', knowledge: '知识管理', performance: '运行观测', overview: '运营总览', 'self-service': '售后自助处理', memory: '记忆与偏好' };
    document.title = `${pendingActionCount > 0 ? `(${pendingActionCount}) ` : ''}${titles[view] || '售后协作台'} · 售后协作台`;
  }, [view, pendingActionCount]);
  useEffect(() => {
    if (pendingActionCount > previousPendingActions.current) setToast(`你有 ${pendingActionCount} 项售后待办需要处理。`);
    previousPendingActions.current = pendingActionCount;
  }, [pendingActionCount]);
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault(); setPaletteOpen(value => !value);
      } else if (event.key === 'Escape') setPaletteOpen(false);
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, []);
  useEffect(() => {
    const dialog = paletteRef.current;
    if (!dialog) return;
    if (paletteOpen) {
      if (!dialog.open) dialog.showModal();
      const animation = dialogOpenMotion(dialog, 'center');
      setPaletteQuery('');
      void Promise.all([
        apiFetch('/api/orders?limit=100').then(response => response.ok ? response.json() : null).catch(() => null),
        apiFetch(user.role === 'support' ? '/api/support/tickets?limit=50' : '/api/tickets?limit=50').then(response => response.ok ? response.json() : null).catch(() => null),
      ]).then(([orders, tickets]) => setPaletteData({
        orders: Array.isArray(orders?.orders) ? orders.orders : [],
        tickets: Array.isArray(tickets?.tickets) ? tickets.tickets : [],
      }));
      requestAnimationFrame(() => paletteInputRef.current?.focus());
      return () => { pauseMotion(animation); };
    } else if (dialog.open) dialog.close();
  }, [paletteOpen, user.role]);

  function showWorkflow(replyId?: string) {
    if (!canInspectWorkflow) return;
    if (replyId) setSelectedReply(replyId);
    if (!workflowDocked) setWorkflowOpen(true);
  }

  useEffect(() => {
    if (!inputRef.current) return;
    inputRef.current.style.height = 'auto';
    inputRef.current.style.height = `${Math.min(inputRef.current.scrollHeight, 160)}px`;
  }, [active.draft, workspace.activeId]);
  // Welcome screen: mark, heading, description, pills, workflow overview and suggestion cards ease in once per conversation.
  useEffect(() => {
    const section = welcomeRef.current;
    if (!section || active.messages.length || !motionAllowed()) return;
    const handles: MotionHandle[] = [];
    const push = (animation: MotionHandle | undefined) => { if (animation) handles.push(animation); };
    push(revealElements(queryTargets(section, '.welcome-mark'), { y: 8, duration: 340, ease: 'outCubic' }));
    push(revealElements(queryTargets(section, 'h1, .welcome-description'), { y: 8, duration: 340, stagger: 60, delay: 60 }));
    push(revealElements(queryTargets(section, '.welcome-pills span'), { y: 5, duration: 260, stagger: 55, delay: 140 }));
    push(revealElements(queryTargets(section, '.workflow-overview, .suggestions-heading'), { y: 6, duration: 300, stagger: 50, delay: 180 }));
    push(revealElements(queryTargets(section, '.suggestions > button'), { y: 10, duration: 340, stagger: 70, delay: 220 }));
    return () => { handles.forEach(pauseMotion); };
  }, [workspace.activeId, active.messages.length]);
  // Messages: only newly mounted articles animate in; existing bubbles and streaming updates stay put.
  useEffect(() => {
    const list = messageRef.current;
    if (!list || !motionAllowed()) return;
    const fresh = queryTargets(list, 'article.message').filter(node => !seenMessages.current.has(node));
    if (!fresh.length) return;
    fresh.forEach(node => seenMessages.current.add(node));
    const animation = revealElements(fresh, { y: 8, duration: 280, stagger: staggerStep(fresh.length, 40), ease: 'outCubic' });
    return () => {
      pauseMotion(animation);
      fresh.forEach(node => seenMessages.current.delete(node));
    };
  }, [workspace.activeId, active.messages.length]);
  useEffect(() => {
    const element = logRef.current;
    if (!element) return;
    const switched = lastActiveId.current !== workspace.activeId;
    lastActiveId.current = workspace.activeId;
    if (switched) {
      stickToBottom.current = true; setShowNewContent(false);
      element.scrollTop = active.messages.length ? element.scrollHeight : 0;
      return;
    }
    if (stickToBottom.current) {
      element.scrollTop = active.messages.length ? element.scrollHeight : 0;
      setShowNewContent(false);
    } else if (active.messages.length) {
      setShowNewContent(true);
    }
  }, [workspace.activeId, active.messages]);
  useEffect(() => {
    if (initialQuestionApplied.current) return;
    initialQuestionApplied.current = true;
    const question = initialQuestion.trim();
    if (!question) return;
    const target = workspace.conversations.find(conversation => !conversation.messages.length && !conversation.draft && !conversation.sessionId) || active;
    if (target.id !== active.id) setWorkspace(current => ({ ...current, activeId: target.id }));
    updateConversation(target.id, current => current.draft ? current : { ...current, draft: question });
    requestAnimationFrame(() => inputRef.current?.focus());
  }, [initialQuestion, active, updateConversation, workspace.conversations]);
  function handleChatScroll() {
    const element = logRef.current;
    if (!element) return;
    const nearBottom = element.scrollHeight - element.scrollTop - element.clientHeight < 80;
    stickToBottom.current = nearBottom;
    if (nearBottom) setShowNewContent(false);
  }
  function jumpToLatest() {
    const element = logRef.current;
    if (!element) return;
    element.scrollTop = element.scrollHeight;
    stickToBottom.current = true;
    setShowNewContent(false);
  }
  function openCitation(messageId: string, number: number) {
    const key = `${messageId}:${number}`;
    setCitationOpen(current => ({ ...current, [key]: true }));
    requestAnimationFrame(() => {
      const element = document.getElementById(`citation-${messageId}-${number}`);
      if (!element) return;
      element.scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'center' });
      element.focus({ preventScroll: true });
    });
  }
  function focusDraft(text?: string) {
    if (text !== undefined) updateConversation(active.id, current => ({ ...current, draft: text }));
    requestAnimationFrame(() => inputRef.current?.focus());
  }
  function openSelfService(issue: ServiceIssue = {}, origin: View = view) {
    setSelfService(issue);
    setSelfServiceOrigin(origin === 'self-service' || origin === 'memory' || origin === 'support' ? 'chat' : origin);
    setSidebarOpen(false);
    navigate('self-service');
  }
  function closeSelfService() {
    setSelfService(undefined);
    navigate(selfServiceOrigin);
  }
  function startHumanHandoff(issue?: string) {
    const summary = (issue || '').trim().slice(0, 500);
    openSelfService({ kind: 'other', issue: summary || undefined }, 'chat');
  }
  async function stopRun(runId?: string) {
    if (!runId || cancellingRunId === runId) return;
    setCancellingRunId(runId);
    try {
      const response = await apiFetch(`/api/runs/${encodeURIComponent(runId)}/cancel`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
      });
      if (!response.ok) throw new Error();
      setToast('已请求停止后续处理，已提交的办理结果会保留。');
    } catch {
      setCancellingRunId('');
      setToast('停止请求未确认，请刷新历史核实。');
    }
  }
  useEffect(() => { if (toast) { const timer = setTimeout(() => setToast(''), 3500); return () => clearTimeout(timer); } }, [toast]);
  useEffect(() => { if (copiedId) { const timer = setTimeout(() => setCopiedId(''), 2000); return () => clearTimeout(timer); } }, [copiedId]);
  useEffect(() => {
    if (deleteId) { dialogRef.current?.showModal(); const animation = dialogOpenMotion(dialogRef.current, 'center'); return () => pauseMotion(animation); }
    else dialogRef.current?.close();
  }, [deleteId]);
  useEffect(() => {
    if (renameId) { renameDialogRef.current?.showModal(); const animation = dialogOpenMotion(renameDialogRef.current, 'center'); return () => pauseMotion(animation); }
    else renameDialogRef.current?.close();
  }, [renameId]);
  useEffect(() => {
    const media = matchMedia('(max-width: 800px)');
    const update = () => setIsMobile(media.matches);
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, []);
  useEffect(() => {
    if (!sidebarOpen || !isMobile) return;
    sidebarRef.current?.querySelector<HTMLButtonElement>('.mobile-close')?.focus();
    const trap = (e: KeyboardEvent) => {
      if (e.key !== 'Tab' || !sidebarRef.current) return;
      const items = [...sidebarRef.current.querySelectorAll<HTMLElement>('button:not(:disabled), a[href], input')].filter(el => el.offsetParent !== null);
      if (e.shiftKey && document.activeElement === items[0]) { e.preventDefault(); items.at(-1)?.focus(); }
      else if (!e.shiftKey && document.activeElement === items.at(-1)) { e.preventDefault(); items[0]?.focus(); }
    };
    window.addEventListener('keydown', trap);
    return () => window.removeEventListener('keydown', trap);
  }, [sidebarOpen, isMobile]);
  useEffect(() => {
    if (!sidebarOpen) return;
    const close = (e: KeyboardEvent) => { if (e.key === 'Escape') setSidebarOpen(false); };
    window.addEventListener('keydown', close);
    return () => window.removeEventListener('keydown', close);
  }, [sidebarOpen]);

  const syncSessions = useCallback(async (offset = 0) => {
    try {
      const response = await apiFetch(`/api/sessions?limit=50&offset=${offset}`);
      if (!response.ok) throw new Error();
      const data = await response.json();
      if (!Array.isArray(data.sessions)) return;
      setServerOffset(data.next_offset ?? null);
      setWorkspace(w => {
        const rows: Conversation[] = data.sessions.filter((r: { status: string }) => r.status === 'active').map((r: { id: string; title: string; updated_at: string }) => {
          const existing = w.conversations.find(c => c.sessionId === r.id);
          return existing ? { ...existing, title: r.title } : { ...newConversation(), sessionId: r.id, title: r.title, updatedAt: Date.parse(r.updated_at) || 0 };
        });
        const selected = w.conversations.find(c => c.id === w.activeId)!;
        return { ...w, activeId: offset === 0 && !selected.messages.length && !selected.draft && !selected.sessionId && rows.length ? rows[0].id : w.activeId,
          conversations: [...rows, ...w.conversations.filter(c => !rows.some(r => r.id === c.id))] };
      });
    } catch { setToast('服务器历史暂时无法同步，可稍后刷新历史。'); }
  }, []);
  useEffect(() => { void syncSessions(); }, [syncSessions]);

  async function refreshHistory(older = false) {
    if (!active.sessionId || isPending) return;
    setHistoryLoading(true);
    try {
      const response = await apiFetch(`/api/history/${encodeURIComponent(active.sessionId)}?limit=100${older && active.beforeSequence ? `&before=${active.beforeSequence}` : ''}`);
      if (!response.ok) throw new Error();
      const data = await response.json();
      updateConversation(active.id, c => applyHistory(c, data, older));
      if (!older && data.recovery_reason) setRecoveryReason(data.recovery_reason);
    } catch { setToast('历史读取失败，请检查服务连接后刷新历史。'); }
    finally { setHistoryLoading(false); }
  }

  useEffect(() => {
    const { id, sessionId } = active;
    if (!sessionId || isPending || checkedSessions.current.has(sessionId)) return;
    const controller = new AbortController();
    void apiFetch(`/api/history/${encodeURIComponent(sessionId)}`, { signal: controller.signal })
      .then(r => r.ok ? r.json() : null)
      .then(data => {
        if (!data || !Array.isArray(data.messages)) return;
        checkedSessions.current.add(sessionId);
        updateConversation(id, c => c.sessionId === sessionId ? applyHistory(c, data) : c);
        if (data.recovery_reason) setRecoveryReason(data.recovery_reason);
      }).catch(() => {});
    return () => controller.abort();
  }, [workspace.activeId, active.sessionId, isPending, updateConversation]);

  async function openSource(url: string) {
    if (!safeCitationUrl(url)) return;
    const viewer = window.open('about:blank', '_blank');
    if (viewer) viewer.opener = null;
    try {
      const [path, fragment] = url.split('#');
      const response = await apiFetch(path);
      if (!response.ok) throw new Error(response.status === 404 ? '文件不存在或当前账号无权查看。' : '暂时无法打开来源文件。');
      const objectUrl = URL.createObjectURL(await response.blob());
      if (viewer) viewer.location.href = objectUrl + (fragment ? `#${fragment}` : '');
      else { URL.revokeObjectURL(objectUrl); throw new Error('请允许打开新窗口后重试。'); }
      setTimeout(() => URL.revokeObjectURL(objectUrl), 60000);
    } catch (error) { viewer?.close(); setToast(error instanceof Error ? error.message : '文件打开失败。'); }
  }

  function askAboutOrder(order: Order) {
    const question = `请帮我核对订单 ${order.order_id}（${order.product_name}）的状态和退款申请条件。`;
    if (active.messages.some(message => message.status === 'pending')) {
      const conversation = { ...newConversation(), title: `订单咨询 ${order.order_id}`, draft: question };
      setWorkspace(current => ({ ...current, activeId: conversation.id, conversations: [conversation, ...current.conversations] }));
    } else {
      updateConversation(active.id, current => ({ ...current, draft: question }));
    }
    setSidebarOpen(false);
    navigate('chat');
    requestAnimationFrame(() => inputRef.current?.focus());
  }

  function exportConversation(conversation: Conversation) {
    const lines = [`# ${conversation.title}`, '', `导出时间：${new Date().toLocaleString('zh-CN')}`, '', '> 本导出包含对话正文、引用来源与办理回执摘要，请妥善保管。', ''];
    for (const message of conversation.messages) {
      if (!message.content.trim()) continue;
      lines.push(message.role === 'user' ? '## 我' : '## 智能客服', '', message.content.trim(), '');
      if (message.citations?.length) {
        lines.push('参考来源：');
        for (const citation of message.citations) {
          lines.push(`- [${citation.number}] ${citation.source}${citation.page ? ` · 第 ${citation.page} 页` : citation.heading ? ` · ${citation.heading}` : ''}${citation.version ? `（${citation.version}）` : ''}`);
        }
        lines.push('');
      }
      if (message.execution?.ticket_id) {
        lines.push(`办理回执：${message.execution.ticket_id}${message.execution.requested_amount ? ` · 登记申请金额 ${message.execution.requested_amount} 元` : ''}`);
        lines.push('');
      }
    }
    const blob = new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `${conversation.title.replace(/[\\/:*?"<>|]/g, '_').slice(0, 60) || '对话'}.md`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    setToast('对话已导出为 Markdown 文件。');
  }
  function openTicketLink(ticketId: string) {
    setSidebarOpen(false);
    setPaletteOpen(false);
    const target = user.role === 'customer' ? 'tickets' : 'support';
    navigate(target);
    setFocusedTicket(ticketId); setTicketViewVersion(value => value + 1);
    try { history.replaceState(null, '', `#/${target}/${encodeURIComponent(ticketId)}`); } catch { /* history optional */ }
  }
  const paletteActions = (() => {
    const query = paletteQuery.trim().toLowerCase();
    const match = (text: string) => !query || text.toLowerCase().includes(query);
    const navigation: { id: string; label: string; note: string; run: () => void }[] = [
      { id: 'nav-chat', label: '客服对话', note: '进入聊天工作区', run: () => navigate('chat') },
      { id: 'nav-orders', label: '订单总览', note: '查看本人订单与退款资格', run: () => navigate('orders') },
      { id: 'nav-tickets', label: user.role === 'customer' ? '我的工单' : '客服工作台', note: '工单、待办与审批', run: () => { setFocusedTicket(''); navigate(user.role === 'customer' ? 'tickets' : 'support'); } },
      ...(user.role === 'customer' ? [{ id: 'nav-handoff', label: '售后自助处理', note: '查找说明书或转人工', run: () => openSelfService({}, view === 'self-service' ? 'chat' : view) }] : []),
      { id: 'nav-memory', label: '记忆与偏好', note: '回复风格、工单跟进与近期摘要', run: () => navigate('memory') },
      ...(user.role === 'admin' ? [
        { id: 'nav-overview', label: '运营总览', note: '管理控制台', run: () => navigate('overview') },
        { id: 'nav-knowledge', label: '知识管理', note: '文档、索引与主题页', run: () => navigate('knowledge') },
        { id: 'nav-performance', label: '运行观测', note: '模型与工具运行指标', run: () => navigate('performance') },
      ] : []),
    ].filter(item => match(`${item.label} ${item.note}`));
    const conversations = workspace.conversations.filter(item => item.messages.length && match(item.title)).slice(0, 5)
      .map(item => ({ id: `conv-${item.id}`, label: item.title, note: '历史会话', run: () => { setWorkspace(current => ({ ...current, activeId: item.id })); navigate('chat'); } }));
    const orders = paletteData.orders.filter(item => match(`${item.order_id} ${item.product_name}`)).slice(0, 5)
      .map(item => ({ id: `order-${item.order_id}`, label: `${item.order_id} · ${item.product_name}`, note: `订单 · ${statusLabel(item.status)}`, run: () => navigate('orders') }));
    const tickets = paletteData.tickets.filter(item => match(`${item.ticket_id} ${item.summary}`)).slice(0, 5)
      .map(item => ({ id: `ticket-${item.ticket_id}`, label: `${item.ticket_id} · ${item.summary}`, note: `工单 · ${statusLabel(item.status)}`, run: () => openTicketLink(item.ticket_id) }));
    return [
      ...navigation.map(item => ({ ...item, group: '功能入口' })),
      ...conversations.map(item => ({ ...item, group: '历史会话' })),
      ...orders.map(item => ({ ...item, group: '我的订单' })),
      ...tickets.map(item => ({ ...item, group: '工单' })),
    ];
  })();
  function runPaletteAction(action?: { run: () => void }) {
    if (!action) return;
    setPaletteOpen(false);
    action.run();
  }

  function createConversation() {
    setRecoveryReason('');
    navigate('chat');
    if (!active.messages.length && !active.draft.trim()) { setSidebarOpen(false); inputRef.current?.focus(); return; }
    const conversation = newConversation();
    setWorkspace(w => ({ ...w, activeId: conversation.id, conversations: [conversation, ...w.conversations] }));
    setSidebarOpen(false);
    requestAnimationFrame(() => inputRef.current?.focus());
  }

  const receiveRunEvent = useCallback((conversationId: string, replyId: string, event: WorkflowEvent) => {
    updateConversation(conversationId, c => ({ ...c,
      ...(event.type === 'session' || event.type === 'queued' ? { sessionId: event.session_id || c.sessionId, activeRunId: event.run_id,
        persistence: event.persistence || c.persistence, canResume: false, canContinue: false, expired: false } : {}),
      messages: c.messages.map(m => {
        if (m.id !== replyId) return m;
        const phase = event.type === 'queued' ? 'queued' : event.type === 'reconnecting' ? 'reconnecting'
          : ['running', 'node_start', 'node_end', 'model_call_started', 'model_call_finished', 'answer_delta'].includes(event.type) ? 'running' : m.runPhase;
        const result: Message = { ...m, runId: event.run_id || m.runId, lastEventId: event.event_id ?? m.lastEventId, runPhase: phase };
        if (event.type === 'answer_delta' && event.delta) {
          return { ...result, content: (m.content || '') + event.delta, runPhase: 'running' as const };
        }
        const currentTrace = m.trace || { status: 'running' as const, steps: [] };
        if (event.type === 'model_call_started' && event.call_id) {
          const index = currentTrace.steps.map((value, position) => value.status === 'running' ? position : -1).filter(position => position >= 0).at(-1);
          if (index === undefined) return result;
          const activity = { id: event.call_id, label: activityLabel(event), status: 'running' as const, started_at: Date.now() };
          const next = currentTrace.steps.map((value, position) => position === index
            ? { ...value, activities: [...(value.activities || []).filter(item => item.id !== activity.id), activity] } : value);
          return { ...result, trace: { status: 'running' as const, steps: next } };
        }
        if (event.type === 'model_call_finished' && event.call_id) {
          let changed = false;
          const next = currentTrace.steps.map(step => {
            if (!step.activities?.some(item => item.id === event.call_id)) return step;
            changed = true;
            return { ...step, activities: step.activities.map(item => item.id === event.call_id
              ? { ...item, status: event.status === 'succeeded' ? 'done' as const : 'error' as const, duration_ms: event.duration_ms } : item) };
          });
          return changed ? { ...result, trace: { status: 'running' as const, steps: next } } : result;
        }
        if ((event.type !== 'node_start' && event.type !== 'node_end') || !event.node) return result;
        const steps = currentTrace.steps;
        const runningIndex = steps.map((value, index) => value.node === event.node && value.status === 'running' ? index : -1).filter(index => index >= 0).at(-1);
        const previousActivities = runningIndex !== undefined ? steps[runningIndex]?.activities : undefined;
        const step: Step = { node: event.node, model: event.model, elapsed_ms: event.elapsed_ms,
          status: event.type === 'node_start' ? 'running' : event.status === 'blocked' || event.status === 'error' ? event.status : 'done',
          duration_ms: event.duration_ms, summary: event.summary,
          ...(previousActivities?.length && event.type === 'node_end' ? { activities: previousActivities } : {}) };
        const next = event.type === 'node_end' && runningIndex !== undefined ? steps.map((value, index) => index === runningIndex ? step : value) : [...steps, step];
        return { ...result, trace: { status: 'running' as const, steps: next } };
      }),
    }));
  }, [updateConversation]);

  const finishRun = useCallback((conversationId: string, replyId: string, data: WorkflowEvent) => {
    if (typeof data.response !== 'string' || !data.response.trim() || !data.session_id) throw new Error('服务未返回有效回复，请刷新历史查询运行。');
    setCancellingRunId('');
    checkedSessions.current.delete(data.session_id);
    updateConversation(conversationId, c => ({ ...c, sessionId: data.session_id, activeRunId: undefined, actionRequest: data.action_request?.action_id ? data.action_request : undefined, persistence: data.persistence || c.persistence,
      canResume: false, canContinue: true, expired: false, updatedAt: Date.now(),
      messages: c.messages.map(m => m.id === replyId ? { ...m, status: 'done', content: data.response!, error: undefined,
        runId: data.run_id || m.runId, actionRequest: data.action_request, execution: data.action_execution, taskPlan: data.task_plan, intent: data.intent, reviewed: data.compliance_passed === true, citations: data.compliance_passed ? data.citations : [],
        knowledgeResult: data.knowledge_result, suggestions: Array.isArray(data.suggested_questions) ? data.suggested_questions.slice(0, 4) : [],
        trace: data.execution_trace?.length ? { status: 'done', steps: data.execution_trace, duration_ms: data.duration_ms } : undefined } : m),
    }));
  }, [updateConversation]);

  const failRun = useCallback((conversationId: string, replyId: string, error: unknown) => {
    setCancellingRunId('');
    const reason = error instanceof Error ? error.message : '连接暂时不可用，请刷新历史查询已有运行。';
    const failure = error instanceof RunFailure ? error : undefined;
    const canReconnect = failure?.code === 'SUBSCRIPTION_DISCONNECTED' || failure?.code === 'RUN_UNAVAILABLE';
    updateConversation(conversationId, c => ({ ...c,
      activeRunId: canReconnect ? c.activeRunId : undefined,
      messages: c.messages.map(m => m.id === replyId ? { ...m, status: 'error', content: '', error: reason, errorCode: failure?.code, retryAt: failure?.retryAt,
        trace: canReconnect || !m.trace ? m.trace : { ...m.trace, status: 'error', steps: m.trace.steps.map(x => x.status === 'running' ? { ...x, status: 'error' } : x) } } : m),
    }));
  }, [updateConversation]);

  // A reload can happen after SQL accepted the POST but before its response arrived.
  // Look up the saved request key with GET; never re-send it automatically on mount.
  const missingRun = active.messages.find(m => m.role === 'assistant' && m.clientRequestId && !m.runId && m.status === 'error' && m.error === checkingRunMessage);
  useEffect(() => {
    if (!missingRun?.clientRequestId) return;
    const controller = new AbortController();
    void findRunByRequest(missingRun.clientRequestId, controller.signal).then(row => {
        if (controller.signal.aborted) return;
        if (!row) {
          updateConversation(active.id, c => ({ ...c, messages: c.messages.map(m =>
            m.id === missingRun.id && m.status === 'error' && m.error === checkingRunMessage
              ? { ...m, error: '未找到已提交的运行，可点击重试发送原请求。' } : m) }));
          return;
        }
        updateConversation(active.id, c => {
          const stillMissing = c.messages.some(m => m.id === missingRun.id && m.status === 'error' &&
            !m.runId && m.clientRequestId === missingRun.clientRequestId);
          if (!stillMissing || pending.current.has(c.id)) return c;
          return { ...c, sessionId: row.session_id, activeRunId: row.run_id, expired: false,
            messages: c.messages.map(m => m.id === missingRun.id ? { ...m, runId: row.run_id, status: 'pending', error: undefined,
              runPhase: row.status === 'queued' ? 'queued' : 'reconnecting', trace: { status: 'running', steps: [] } } : m) };
        });
      }).catch(() => { /* Keep the original error and its retry action. */ });
    return () => controller.abort();
  }, [active.id, missingRun?.id, missingRun?.clientRequestId, updateConversation]);

  const restoredReply = active.messages.find(m => m.runId === active.activeRunId && m.status === 'pending');
  useEffect(() => {
    const { id, activeRunId, sessionId } = active;
    if (!activeRunId || !restoredReply || pending.current.has(id)) return;
    const controller = new AbortController();const replyId = restoredReply.id;
    pending.current.add(id);
    void subscribeRun(activeRunId, event => { if (!controller.signal.aborted) receiveRunEvent(id, replyId, event); }, controller.signal, restoredReply.lastEventId)
      .then(data => { if (!controller.signal.aborted) finishRun(id, replyId, data); })
      .catch(error => { if (!controller.signal.aborted) failRun(id, replyId, error); })
      .finally(() => {
        if (!controller.signal.aborted) pending.current.delete(id);
        if (sessionId) checkedSessions.current.delete(sessionId);
      });
    return () => { controller.abort();pending.current.delete(id); };
  }, [active.id, active.activeRunId, restoredReply?.id, receiveRunEvent, finishRun, failRun]);

  function startDraft(text: string) {
    setWorkspace(w => {
      const c = newConversation();c.draft = text;c.title = '工单处理申请';
      return { ...w, activeId: c.id, conversations: [c, ...w.conversations] };
    });navigate('chat');
  }
  function continueAction(action: ActionRequest) {
    checkedSessions.current.delete(action.session_id);
    setWorkspace(w => {
      const existing = w.conversations.find(c => c.sessionId === action.session_id);
      if (existing) return { ...w, activeId: existing.id };
      const c = newConversation();c.sessionId = action.session_id;c.title = String(action.parameters.summary || '工单办理进度');
      return { ...w, activeId: c.id, conversations: [c, ...w.conversations] };
    });setRequestedResume({ action, key: uid() });navigate('chat');
  }
  useEffect(() => {
    if (!requestedResume || active.sessionId !== requestedResume.action.session_id || !active.messages.some(m => m.role === 'user') || isPending) return;
    const request = requestedResume;setRequestedResume(undefined);
    void sendMessage(undefined, true, { clientRequestId: request.key });
  }, [requestedResume, active.id, active.sessionId, active.messages.length, isPending]);

  async function sendMessage(retry?: Message, resume = false, options?: { content?: string; clientRequestId?: string }) {
    const conversation = active;
    if (pending.current.has(conversation.id)) return;
    if (retry?.retryAt && retry.retryAt > Date.now()) return;
    let attach: string | undefined;
    const retryingSubmission = !!(retry?.clientRequestId && !retry.runId);
    let resumeFromRun = retry?.resumeFromRun;
    if (retry?.runId && retry.errorCode === 'RUN_QUEUE_EXPIRED') {
      resume = true;
      resumeFromRun = retry.runId;
    } else if (retry?.runId) {
      try {
        const response = await apiFetch(`/api/runs/${encodeURIComponent(retry.runId)}`, { cache: 'no-store' });
        if (!response.ok) throw new Error('暂时无法查询原运行，请刷新历史。');
        const row = await response.json();
        if (['queued', 'running', 'cancel_requested', 'succeeded', 'blocked', 'waiting_approval'].includes(row.run_status || row.status)) attach = retry.runId;
        else { resume = true; resumeFromRun = retry.runId; }
      } catch (error) { setToast(error instanceof Error ? error.message : '暂时无法查询运行。');return; }
    } else if (retryingSubmission) resume = retry?.requestKind === 'resume';
    else resume = resume || !!(retry && conversation.persistence && conversation.sessionId && !conversation.expired && !retry.clientRequestId);
    if (!resume && !attach && conversation.canResume) { setToast('请先恢复上轮处理，或新建对话。');return; }
    const previous = resume ? [...conversation.messages].reverse().find(m => m.role === 'user') : retry && conversation.messages.find(m => m.id === retry.replyTo);
    const content = (options?.content ?? previous?.content ?? conversation.draft).trim();
    if (!content || connection !== 'online' || pending.current.has(conversation.id)) return;
    pending.current.add(conversation.id);
    const userId = previous?.id ?? uid();const replyId = retry?.id ?? uid();
    const clientRequestId = options?.clientRequestId || (retryingSubmission || attach ? retry?.clientRequestId : undefined) || (resume ? uid() : replyId);
    const requestSessionId = retryingSubmission && retry?.requestSessionId !== undefined ? retry.requestSessionId : conversation.expired ? null : conversation.sessionId ?? null;
    setSelectedReply(replyId);
    const initialTrace: Trace = attach && retry?.trace ? retry.trace : { status: 'running', steps: [] };
    const nextReply: Message = { id: replyId, role: 'assistant', content: '', status: 'pending', replyTo: userId,
      trace: initialTrace, clientRequestId, requestSessionId, requestKind: resume ? 'resume' : 'new', resumeFromRun,
      runPhase: attach ? 'reconnecting' : 'submitting', runId: attach, lastEventId: attach ? retry?.lastEventId : undefined };
    updateConversation(conversation.id, c => ({ ...c, actionRequest: resume ? c.actionRequest : undefined, draft: retry ? c.draft : '', title: c.messages.length ? c.title : content.slice(0, 24), updatedAt: Date.now(),
      activeRunId: attach,
      messages: retry ? c.messages.map(m => m.id === replyId ? nextReply : m)
        : [...c.messages, ...(!resume ? [{ id: userId, role: 'user' as const, content }] : []), nextReply],
    }));
    try {
      const receive = (event: WorkflowEvent) => receiveRunEvent(conversation.id, replyId, event);
      const data = attach ? await subscribeRun(attach, receive, undefined, retry?.lastEventId)
        : await streamChat(resume ? { client_request_id: clientRequestId } : { message: content, session_id: requestSessionId, client_request_id: clientRequestId },
          receive, resume ? requestSessionId ?? undefined : undefined, resumeFromRun);
      finishRun(conversation.id, replyId, data);void checkConnection();
    } catch (error) { failRun(conversation.id, replyId, error); }
    finally {
      pending.current.delete(conversation.id);
      if (conversation.sessionId) checkedSessions.current.delete(conversation.sessionId);
      if (activeIdRef.current === conversation.id) inputRef.current?.focus();
    }
  }

  function submitMessage() {
    if (isPending || connection !== 'online') return;
    const issue = user.role === 'customer' && !active.actionRequest && !active.canResume ? serviceIssueFromChat(active.draft) : undefined;
    if (issue) openSelfService(issue, 'chat');
    else void sendMessage();
  }

  async function copyMessage(message: Message) {
    try { await navigator.clipboard.writeText(message.content); setCopiedId(message.id); }
    catch { setToast('未能复制，请选择回复文字后手动复制。'); }
  }

  function closeDelete() {
    if (deleteBusy) return;
    setDeleteError(''); setDeleteId(null);
  }

  async function deleteConversation() {
    if (!deleteId || pending.current.has(deleteId) || deleteBusy) return;
    const conversation = workspace.conversations.find(c => c.id === deleteId);
    if (!conversation) { setDeleteId(null); return; }
    setDeleteBusy(true); setDeleteError('');
    try {
      if (conversation.sessionId) {
        const response = await apiFetch(`/api/sessions/${encodeURIComponent(conversation.sessionId)}`, { method: 'DELETE' });
        if (!response.ok && response.status !== 404) {
          const body = await response.json().catch(() => null);
          throw new Error(body?.error?.message || body?.detail || '删除未完成，请稍后重试。');
        }
      }
      setWorkspace(w => {
        const remaining = w.conversations.filter(c => c.id !== conversation.id);
        const conversations = remaining.length ? remaining : [newConversation()];
        return { ...w, conversations, activeId: w.activeId === conversation.id ? conversations[0].id : w.activeId };
      });
      setDeleteId(null);
    } catch (failure) { setDeleteError(failure instanceof Error ? failure.message : '删除未完成，请稍后重试。'); }
    finally { setDeleteBusy(false); }
  }

  function openRename(conversation: Conversation) {
    if (conversation.messages.some(m => m.status === 'pending')) return;
    setRenameError(''); setRenameTitle(conversation.title); setRenameId(conversation.id);
  }

  function closeRename() {
    if (renameBusy) return;
    setRenameError(''); setRenameId(null);
  }

  async function renameConversation(event: FormEvent) {
    event.preventDefault();
    if (!renameId || renameBusy) return;
    const title = renameTitle.trim();
    if (!title) { setRenameError('请输入对话标题。'); return; }
    const conversation = workspace.conversations.find(c => c.id === renameId);
    if (!conversation) { setRenameId(null); return; }
    setRenameBusy(true); setRenameError('');
    try {
      if (conversation.sessionId) {
        const response = await apiFetch(`/api/sessions/${encodeURIComponent(conversation.sessionId)}`, {
          method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title }),
        });
        if (!response.ok) {
          const body = await response.json().catch(() => null);
          throw new Error(body?.error?.message || body?.detail || '标题保存失败，请稍后重试。');
        }
      }
      setWorkspace(w => ({ ...w, conversations: w.conversations.map(c => c.id === conversation.id ? { ...c, title } : c) }));
      setRenameId(null);
    } catch (failure) { setRenameError(failure instanceof Error ? failure.message : '标题保存失败，请稍后重试。'); }
    finally { setRenameBusy(false); }
  }

  const connectionText = { checking: '连接中', online: '服务已连接', offline: '服务未连接', unconfigured: '需要配置模型', unavailable: '聊天暂不可用' }[connection];
  const conversations = [...workspace.conversations].sort((a, b) => b.updatedAt - a.updatedAt).filter(c => c.title.toLowerCase().includes(search.toLowerCase()));

  const workbenchLayout = useDefaultLayout({ id: 'smartcs-workbench', panelIds: ['chat', 'workflow'], storage: layoutStorage });
  const chatMainRef = useRef<HTMLElement>(null);
  const composerRef = useRef<HTMLDivElement>(null);
  usePageEnter(chatMainRef, view === 'chat' ? `chat:${workspace.activeId}` : 'none');
  useRevealIn(composerRef, workspace.activeId, '.composer', { y: 6, duration: 300, delay: 120 });
  return <div className="app-shell" data-view={view}>
    <a className="skip-link" href={view === 'chat' ? '#message-input' : '#product-main'}>{view === 'chat' ? '跳到消息输入框' : '跳到主内容'}</a>
    {sidebarOpen && <button className="sidebar-backdrop" aria-label="关闭会话列表" onClick={() => setSidebarOpen(false)} />}
    <aside ref={sidebarRef} className={`sidebar ${sidebarOpen ? 'sidebar-open' : ''}`} aria-label="会话列表">
      <div className="brand"><span className="brand-mark"><Headphones size={22} aria-hidden="true" /></span><div><strong>智能客服</strong><span>对话工作台</span></div><button className="icon-button mobile-close" aria-label="关闭会话列表" onClick={() => setSidebarOpen(false)}><X size={19} /></button></div>
      <nav className="desk-nav" aria-label="工作区导航">
        <button aria-current={view === 'chat' ? 'page' : undefined} onClick={() => { navigate('chat');setSidebarOpen(false); }}><MessageSquare size={16} aria-hidden="true" />客服对话</button>
        <button aria-current={view === 'orders' ? 'page' : undefined} onClick={() => { navigate('orders');setSidebarOpen(false); }}><ShoppingBag size={16} aria-hidden="true" />订单总览</button>
        <button aria-current={view === 'tickets' ? 'page' : undefined} aria-label="我的工单" title={pendingActionCount ? `${pendingActionCount} 项待办` : undefined} onClick={() => { setFocusedTicket(''); navigate('tickets');setSidebarOpen(false); }}><ClipboardCheck size={16} aria-hidden="true" />我的工单{pendingActionCount > 0 && <span className="nav-badge" aria-hidden="true">{pendingActionCount}</span>}</button>
        {user.role === 'customer' && <button aria-current={view === 'self-service' ? 'page' : undefined} onClick={() => openSelfService({}, view === 'self-service' || view === 'memory' ? 'chat' : view)}><BookOpen size={16} aria-hidden="true" />售后自助处理</button>}
        {user.role !== 'customer' && <button aria-current={view === 'support' ? 'page' : undefined} onClick={() => { setFocusedTicket(''); navigate('support');setSidebarOpen(false); }}><Headphones size={16} aria-hidden="true" />客服工作台</button>}
        <button type="button" aria-current={view === 'memory' ? 'page' : undefined} onClick={() => { setSidebarOpen(false); navigate('memory'); }}><ShieldCheck size={16} aria-hidden="true" />记忆与偏好</button>
        {user.role === 'admin' && <span className="nav-group-label">管理控制台</span>}
        {user.role === 'admin' && <button aria-current={view === 'overview' ? 'page' : undefined} onClick={() => { navigate('overview');setSidebarOpen(false); }}><LayoutDashboard size={16} aria-hidden="true" />运营总览</button>}
        {user.role === 'admin' && <button aria-current={view === 'knowledge' ? 'page' : undefined} onClick={() => { navigate('knowledge');setSidebarOpen(false); }}><BookOpen size={16} aria-hidden="true" />知识管理</button>}
        {user.role === 'admin' && <button aria-current={view === 'performance' ? 'page' : undefined} onClick={() => { navigate('performance');setSidebarOpen(false); }}><GitBranch size={16} aria-hidden="true" />运行观测</button>}
      </nav>
      <button className="new-conversation" onClick={createConversation}><Plus size={19} aria-hidden="true" />新建对话</button>
      <button className="command-trigger" type="button" onClick={() => setPaletteOpen(true)} aria-label="打开全局搜索"><Search size={15} aria-hidden="true" /><span>全局搜索</span><kbd>Ctrl K</kbd></button>
      <label className="search-box"><Search size={16} aria-hidden="true" /><input aria-label="搜索对话" placeholder="搜索对话" value={search} onChange={e => setSearch(e.target.value)} /></label>
      <div className="history-heading">最近对话<span>{workspace.conversations.filter(c => c.messages.length).length}</span></div>
      <nav className="conversation-list" aria-label="最近对话">
        {conversations.map(c => {
          const conversationPending = c.messages.some(m => m.status === 'pending');
          return <div key={c.id} className={`conversation-item ${c.id === active.id ? 'is-active' : ''}`}>
            <button className="conversation-select" aria-current={c.id === active.id ? 'page' : undefined} title={c.title} onClick={() => { setWorkspace(w => ({ ...w, activeId: c.id })); navigate('chat');setSidebarOpen(false); }}><MessageSquare size={16} aria-hidden="true" /><span>{c.title}</span>{conversationPending && <span className="pending-indicator" aria-label="正在回复" />}</button>
            <div className="conversation-actions">
              <button className="icon-button export-conversation" aria-label={`导出对话：${c.title}`} title="导出对话" onClick={() => exportConversation(c)}><Download size={14} aria-hidden="true" /></button>
              <button className="icon-button edit-conversation" disabled={conversationPending} aria-label={`编辑对话标题：${c.title}`} title="编辑标题" onClick={() => openRename(c)}><Pencil size={14} aria-hidden="true" /></button>
              <button className="icon-button delete-conversation" disabled={conversationPending} aria-label={`删除对话：${c.title}`} title="删除对话" onClick={() => { setDeleteError(''); setDeleteId(c.id); }}><Trash2 size={14} aria-hidden="true" /></button>
            </div>
          </div>;
        })}
        {!conversations.length && <p className="no-results">没有找到相关对话</p>}
      </nav>
      <div className="history-controls"><button onClick={() => { checkedSessions.current.clear(); void syncSessions(); void refreshHistory(); }}>刷新历史</button>{serverOffset !== null && <button onClick={() => void syncSessions(serverOffset)}>更多会话</button>}</div>
      <div className="sidebar-footer"><div className="workspace-label"><span className="workspace-avatar" aria-hidden="true"><UserRound size={17} /></span><div><strong>{user.display_name}</strong><span>{{ customer: '用户', support: '客服', admin: '管理员' }[user.role]} · 当前账号的会话</span></div></div><div className="footer-actions"><button className="account-logout" onClick={() => { void logoutAccount().catch(error => setToast(error.message)); }} title="退出登录" aria-label="退出登录"><LogOut size={16} aria-hidden="true" /></button></div>{apiDocsEnabled && user.role === 'admin' && <a href="/docs" target="_blank" rel="noreferrer"><FileText size={15} aria-hidden="true" />接口文档<ArrowRight size={14} aria-hidden="true" /></a>}</div>
    </aside>

    {view === 'chat' && <main className="main-panel" ref={chatMainRef} inert={sidebarOpen && isMobile ? true : undefined}>
      <header className="topbar"><div className="page-location"><button className="icon-button mobile-menu" aria-label="打开会话列表" aria-expanded={sidebarOpen} onClick={() => setSidebarOpen(true)}><Menu size={20} /></button><span className="location-parent">工作区</span><ChevronRight size={14} className="location-parent" aria-hidden="true" /><strong>客服对话</strong></div><div className="topbar-actions"><button className="search-trigger" type="button" onClick={() => setPaletteOpen(true)} aria-label="全局搜索"><Search size={14} aria-hidden="true" /><span>搜索</span><kbd>Ctrl K</kbd></button>{canInspectWorkflow && (workflowDocked
        ? <button className="workflow-toggle" onClick={() => setWorkflowDocked(false)} aria-pressed="true"><GitBranch size={15} />收起协作{isPending && <span className="pending-indicator" />}</button>
        : <button className="workflow-toggle" onClick={() => showWorkflow()} aria-haspopup="dialog"><GitBranch size={15} />协作过程{isPending && <span className="pending-indicator" />}</button>)}<button className={`connection-status connection-${connection}`} onClick={() => void checkConnection()} title="点击重新检查服务连接"><span aria-hidden="true" />{connectionText}</button></div></header>
      {storageWarning && <div className="notice" role="alert">浏览器草稿无法保存；已提交的消息可从服务器历史恢复。</div>}
      {connection === 'offline' && <div className="notice notice-error" role="status">客服服务未连接。请检查网络后<button onClick={() => void checkConnection()}>重新连接</button>。</div>}
      {connection === 'unavailable' && <div className="notice notice-error" role="status">客服暂时无法处理新消息。请稍后<button onClick={() => void checkConnection()}>重新检查</button>。</div>}
      {connection === 'unconfigured' && <div className="notice" role="status">聊天服务需要先完成模型配置，配置就绪后即可发送消息。</div>}
      <Group className="workbench" id="smartcs-workbench" orientation="horizontal" defaultLayout={workbenchLayout.defaultLayout} onLayoutChanged={workbenchLayout.onLayoutChanged} style={{ height: 'auto', minHeight: 0, flex: '1 1 auto' }}>
        <Panel id="chat" className="chat-panel" style={{ overflow: 'hidden' }}><div className="chat-column"><div className="chat-scroll" ref={logRef} onScroll={handleChatScroll}>
        {!active.messages.length ? <section className="welcome" ref={welcomeRef}>
          <div className="welcome-hero">
            <span className="welcome-eyebrow"><Sparkles size={14} aria-hidden="true" />智能售后助手</span>
            <div className="welcome-mark" aria-hidden="true"><AgentAvatar size={54} /></div>
            <h1 aria-label="你好，有什么可以帮你？">你好，有什么可以帮你？</h1>
            <p className="welcome-description">咨询售后政策、核验订单，或跟进你的服务工单。回复会附带可核对的知识来源，办理类操作需要你的确认。</p>
            <div className="welcome-pills" aria-hidden="true">
              <span><ShieldCheck size={13} />引用可溯源</span>
              <span><ClipboardCheck size={13} />办理需确认</span>
              <span><GitBranch size={13} />多 Agent 协作</span>
            </div>
          </div>
          {canInspectWorkflow && !workflowDocked && <div className="workflow-overview-wrap"><WorkflowOverview onOpen={() => showWorkflow()} /></div>}
          <div className="suggestions-head">
            <h2 className="suggestions-heading">常用咨询</h2>
            <span className="suggestions-hint">点击卡片，快速填入问题</span>
          </div>
          <div className="suggestions">{topics.map((topic) => <button key={topic.title} onClick={() => { updateConversation(active.id, c => ({ ...c, draft: topic.question })); inputRef.current?.focus(); }}><topic.icon size={18} aria-hidden="true" /><strong>{topic.title}</strong><span>{topic.question}</span><ArrowRight size={15} className="suggestion-arrow" aria-hidden="true" /></button>)}</div>
        </section> : <div className="message-list" ref={messageRef} role="log" aria-label="聊天记录" aria-live={isPending ? 'off' : 'polite'} aria-busy={isPending} aria-relevant="additions text">
          <div className="conversation-start">本次对话开始</div>
          {active.hasMore && <button className="history-more" disabled={historyLoading} onClick={() => void refreshHistory(true)}>加载更早消息</button>}
          {active.expired && <div className="session-notice">{active.localOnlyHistory ? '服务器没有此旧版消息记录，当前展示浏览器保留的旧记录。继续发送将新建会话。' : active.persistence
            ? (recoveryReason === 'RECOVERY_CONTEXT_CHANGED' || recoveryReason === 'ACTION_STALE' || recoveryReason === 'ACTION_EXPIRED'
              ? '此前的办理申请因系统更新或资料变化已失效，历史已保留；请新建对话重新发起申请。'
              : '此会话的流程或授权上下文已变化。历史已保留，继续发送将新建会话。')
            : '历史消息已保留在此浏览器。服务记录已重置，继续发送将建立新的服务会话。'}</div>}
          {active.messages.map((message, messageIndex) => {
            const citations = message.citations || [];
            const citationNumbers = citations.map(citation => citation.number);
            const needsClarification = message.role === 'assistant' && message.status === 'done'
              && (message.intent === 'clarification' || message.knowledgeResult?.status === 'clarify');
            const safetyHeld = message.reviewed && needsClarification;
            const priorQuestion = [...active.messages.slice(0, messageIndex)].reverse().find(item => item.role === 'user')?.content || '';
            return <article key={message.id} className={`message message-${message.role}`} aria-label={message.role === 'user' ? '你的消息' : '客服回复'}>
            <div className="message-avatar" aria-hidden="true">{message.role === 'assistant' ? <AgentAvatar size={28} /> : <UserRound size={18} />}</div>
            <div className="message-content"><div className="message-byline"><strong>{message.role === 'user' ? '你' : '智能客服'}</strong>{message.intent && <span>{intentNames[message.intent] || '客服答复'}</span>}</div>
              {message.status === 'pending'
                ? message.content
                  ? <StreamingAnswer content={message.content} />
                  : <PendingReply trace={message.trace} phase={message.runPhase}
                      onStop={message.runId ? () => void stopRun(message.runId) : undefined}
                      stopping={!!message.runId && cancellingRunId === message.runId} />
                : message.status === 'error' ? <FailedReply message={message} onRetry={() => void sendMessage(message)} disabled={isPending || connection !== 'online'} />
                : <div className={`message-text ${message.role === 'assistant' ? 'markdown-body' : ''}`}>{message.role === 'assistant'
                  ? <MarkdownText content={message.content} citationNumbers={citationNumbers} onCitationClick={number => openCitation(message.id, number)} />
                  : message.content}</div>}
              {message.role === 'assistant' && message.reviewed && message.status === 'done' && Array.isArray(message.citations) && message.citations.some(c => safeCitationUrl(c.url)) && <div className="source-citations" aria-label="知识来源"><span>参考原文件</span>{message.citations.filter(c => safeCitationUrl(c.url)).map(c => <button key={c.number} type="button" onClick={() => { void openSource(c.url); }} title={`${c.heading || ''} · ${c.version || ''}`}>[{c.number}] {c.source}{c.page ? ` · 第 ${c.page} 页` : c.heading ? ` · ${c.heading}` : ' · HTML'}</button>)}</div>}
              {message.role === 'assistant' && message.reviewed && message.status === 'done' && citations.map(c => {
                const key = `${message.id}:${c.number}`;
                return <CitationBlock key={c.number} citation={c} anchorId={`citation-${message.id}-${c.number}`}
                  open={!!citationOpen[key]}
                  onOpenChange={value => setCitationOpen(current => ({ ...current, [key]: value }))} />;
              })}
              {message.role === 'assistant' && message.status !== 'pending' && message.status !== 'error' && <div className="message-actions"><button className="copy-button" onClick={() => void copyMessage(message)} aria-label={copiedId === message.id ? '已复制回复' : '复制回复'}>{copiedId === message.id ? <Check size={14} /> : <Copy size={14} />}<span>{copiedId === message.id ? '已复制' : '复制'}</span></button>{!safetyHeld && <span className={`review-status ${message.reviewed ? '' : 'review-held'}`}><ShieldCheck size={13} aria-hidden="true" />{message.reviewed ? '已通过自动检查' : '需要进一步核实'}</span>}{message.role === 'assistant' && message.runId && <FeedbackControls key={message.runId} runId={message.runId} />}</div>}
              {user.role === 'customer' && message.role === 'assistant' && message.status === 'done' && message.trace?.steps?.length ? <CustomerProcess trace={message.trace} /> : null}
              {message.role === 'assistant' && message.status === 'done' && message.id === latestDoneAssistantId && !isPending && !!message.suggestions?.length && <div className="followup-suggestions" role="group" aria-label="推荐追问">
                {message.suggestions.map(question => <button key={question} type="button" className="suggestion-chip" onClick={() => /转人工|人工客服/.test(question) ? startHumanHandoff(priorQuestion) : focusDraft(question)}><Sparkles size={13} aria-hidden="true" />{question}</button>)}
              </div>}
              {message.execution?.ticket_id && message.execution.status === 'succeeded' && message.status === 'done' && <div className="execution-receipt" role="status"><Check size={16} aria-hidden="true" /><strong>办理已提交</strong><button onClick={() => { setFocusedTicket(message.execution!.ticket_id!);navigate('tickets'); }}>{message.execution.ticket_id} · 查看工单</button>{message.execution.requested_amount && <small>已登记申请金额 {message.execution.requested_amount} 元；此结果不代表资金已退回。</small>}</div>}
              {message.role === 'assistant' && message.status === 'done' && <TaskCard plan={message.taskPlan} canFill={!isPending && message.id === [...active.messages].reverse().find(m => m.role === 'assistant')?.id} onFill={value => void sendMessage(undefined, false, { content: value })} />}
              {canInspectWorkflow && message.role === 'assistant' && <button className={`trace-link ${tracedReply?.id === message.id ? 'trace-selected' : ''}`} onClick={() => showWorkflow(message.id)}><GitBranch size={14} />{message.status === 'pending' ? '查看实时协作' : message.trace ? '查看本轮协作' : '查看协作流程'}{message.trace && message.status !== 'pending' && <span>{message.trace.steps.length} 个执行节点</span>}</button>}
            </div>
          </article>;
          })}
        </div>}
        {showNewContent && <button type="button" className="jump-to-latest" onClick={jumpToLatest}>有新内容 ↓</button>}
      </div>
      {active.actionRequest?.action_id && !isPending && <div className="chat-action"><ActionCard key={active.actionRequest.action_id} actionId={active.actionRequest.action_id} onContinue={continueAction} /></div>}
      {active.canResume && !active.actionRequest?.action_id && !isPending && !active.messages.some(m => m.status === 'error' && (m.errorCode === 'RUN_QUEUE_EXPIRED' || m.requestKind === 'resume' && !m.runId)) && <div className="recovery-notice" role="status"><span>上轮处理尚未完成，可从已保存的进度继续。</span><button onClick={() => void sendMessage(undefined, true)} disabled={connection !== 'online'}><RefreshCw size={14} />恢复上轮处理</button><button onClick={createConversation}>新建对话</button></div>}
      <div className="composer-area" ref={composerRef}><div className={`composer ${isPending ? 'composer-busy' : ''}`}><form onSubmit={e => { e.preventDefault(); submitMessage(); }}>
        <label className="sr-only" htmlFor="message-input">输入消息</label>
        <textarea id="message-input" ref={inputRef} rows={1} maxLength={8000} placeholder={isPending ? '可以先写下你的下一个问题…' : '输入你的问题，例如：我想了解退款政策…'} value={active.draft} onChange={e => updateConversation(active.id, c => ({ ...c, draft: e.target.value }))} onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) { e.preventDefault(); submitMessage(); } }} aria-describedby="composer-hint" />
        <div className="composer-toolbar"><span className="composer-caption"><ShieldCheck size={14} aria-hidden="true" />{isPending ? '正在等待客服回复' : '回复经过内容检查'}</span><div className="composer-controls">{user.role === 'customer' && <button className="desk-text handoff-button" type="button" disabled={isPending || connection !== 'online'} onClick={() => startHumanHandoff(active.draft.trim() || [...active.messages].reverse().find(message => message.role === 'user')?.content)}>转人工客服</button>}{active.activeRunId && <button className="desk-text" type="button" disabled={cancellingRunId === active.activeRunId} onClick={() => void stopRun(active.activeRunId)}>{cancellingRunId === active.activeRunId ? '正在停止…' : '停止处理'}</button>}{active.draft.length > 7000 && <span className="character-count">{active.draft.length}/8000</span>}<button className="send-button" type="submit" disabled={!active.draft.trim() || isPending || connection !== 'online'} aria-label="发送消息" title="发送消息"><ArrowUp size={20} aria-hidden="true" /></button></div></div>
      </form></div><div className="composer-footer" id="composer-hint"><span>服务器保存已提交消息 · 内容由智能客服生成</span><span>Enter 发送<span className="keyboard-divider">/</span>Shift + Enter 换行</span></div></div>
      </div></Panel>
        {canInspectWorkflow && workflowDocked && <>
          <Separator className="workbench-resizer" aria-label="调整对话与协作面板宽度" />
          <Panel id="workflow" defaultSize="34%" minSize="290px" maxSize="56%" className="workflow-panel-wrap" style={{ overflow: 'hidden' }}>
            <aside className="workflow-docked" aria-label="Agent 协作侧栏"><WorkflowPanel profile={profile} trace={tracedReply?.trace} taskPlan={tracedReply?.taskPlan} action={tracedReply?.actionRequest} execution={tracedReply?.execution} historical={!!tracedReply && !tracedReply.trace} title={tracedQuestion} /></aside>
          </Panel>
        </>}
      </Group>
    </main>}
    {view !== 'chat' && <button className="product-mobile-menu" aria-label="打开会话列表" aria-expanded={sidebarOpen} onClick={() => setSidebarOpen(true)}><Menu size={20} /></button>}
    {view === 'orders' && <Suspense fallback={<PageLoading blocked={sidebarOpen && isMobile} />}><OrdersOverview blocked={sidebarOpen && isMobile}
      onAskOrder={askAboutOrder}
      onOpenTickets={() => navigate('tickets')}
      onSelfService={user.role === 'customer' ? order => openSelfService({ order_id: order.order_id }, 'orders') : undefined} /></Suspense>}
    {view === 'tickets' && <Suspense fallback={<PageLoading blocked={sidebarOpen && isMobile} />}><TicketsDesk mobile={isMobile} key={'tickets:' + focusedTicket + ':' + ticketViewVersion} initialTicket={focusedTicket} blocked={sidebarOpen && isMobile}
      onDraft={startDraft} onContinue={continueAction}
      onSelfService={user.role === 'customer' ? ticket => {
        const issue = (ticket.summary + '。' + ticket.details).slice(0, 500);
        const options = ticket.type === 'general' ? serviceIssueFromChat('找' + issue) : undefined;
        openSelfService({ ...options, kind: options?.kind || (ticket.type === 'complaint' && /破损|损坏/.test(issue) ? 'damage' : 'other'), issue, ticket, autoLookup: false }, 'tickets');
      } : undefined} /></Suspense>}
    {view === 'self-service' && user.role === 'customer' && <SelfServicePage userId={user.id} initial={selfService || {}} blocked={sidebarOpen && isMobile} onClose={closeSelfService}
      onTicket={ticket => {
        if (selfService?.issue && selfService.issue === active.draft.trim() && !selfService.ticket) updateConversation(active.id, c => ({ ...c, draft: '' }));
        setFocusedTicket(ticket); setTicketViewVersion(v => v + 1); navigate('tickets'); setSelfService(undefined);
      }} />}
    {view === 'support' && user.role !== 'customer' && <Suspense fallback={<PageLoading blocked={sidebarOpen && isMobile} />}><TicketsDesk mobile={isMobile} key={'support:' + focusedTicket + ':' + ticketViewVersion} support initialTicket={focusedTicket} blocked={sidebarOpen && isMobile} onDraft={startDraft} onContinue={continueAction} /></Suspense>}
    {view === 'knowledge' && user.role === 'admin' && <Suspense fallback={<PageLoading blocked={sidebarOpen && isMobile} />}><KnowledgeDesk user={user} blocked={sidebarOpen && isMobile} /></Suspense>}
    {view === 'performance' && user.role === 'admin' && <Suspense fallback={<PageLoading blocked={sidebarOpen && isMobile} />}><PerformanceDesk blocked={sidebarOpen && isMobile} /></Suspense>}
    {view === 'overview' && user.role === 'admin' && <Suspense fallback={<PageLoading blocked={sidebarOpen && isMobile} />}><AdminOverview onNavigate={navigate} blocked={sidebarOpen && isMobile} /></Suspense>}
    {canInspectWorkflow && view === 'chat' && !workflowDocked && <dialog ref={workflowDialogRef} className="workflow-dialog" onCancel={e => { e.preventDefault(); setWorkflowOpen(false); }} aria-label="协作过程"><WorkflowPanel profile={profile} trace={tracedReply?.trace} taskPlan={tracedReply?.taskPlan} action={tracedReply?.actionRequest} execution={tracedReply?.execution} historical={!!tracedReply && !tracedReply.trace} title={tracedQuestion} onClose={() => setWorkflowOpen(false)} /></dialog>}
    {view === 'memory' && <MemoryPage blocked={sidebarOpen && isMobile} onClose={() => navigate('chat')} />}
    {toast && <div className="toast" role="status">{toast}</div>}
    <dialog ref={paletteRef} className="command-dialog" onCancel={event => { event.preventDefault(); setPaletteOpen(false); }} aria-label="全局搜索">
      <div className="command-panel">
        <div className="command-search"><Search size={16} aria-hidden="true" /><input ref={paletteInputRef} aria-label="搜索订单、工单或功能" placeholder="搜索订单号、工单号、功能或会话…" value={paletteQuery} onChange={event => setPaletteQuery(event.target.value)} onKeyDown={event => { if (event.key === 'Enter') { event.preventDefault(); runPaletteAction(paletteActions[0]); } }} /></div>
        <div className="command-results" role="listbox" aria-label="搜索结果">
          {paletteActions.map(action => <button key={action.id} type="button" role="option" className="command-result" onClick={() => runPaletteAction(action)}>
            <span><strong>{action.label}</strong><small>{action.note}</small></span><em>{action.group}</em>
          </button>)}
          {!paletteActions.length && <p className="command-empty">没有找到匹配的订单、工单、会话或功能。</p>}
        </div>
        <div className="command-foot"><span>Enter 打开首个结果</span><span>Esc 关闭</span></div>
      </div>
    </dialog>
    <dialog ref={dialogRef} className="delete-dialog" onCancel={e => { e.preventDefault(); closeDelete(); }} aria-labelledby="delete-title"><div className="dialog-icon"><Trash2 size={22} aria-hidden="true" /></div><h2 id="delete-title">删除这段对话？</h2><p>会话将从列表移除并归档，服务端历史仍按审计要求保留。</p>{deleteError && <p className="delete-error" role="alert">{deleteError}</p>}<div className="dialog-actions"><button autoFocus disabled={deleteBusy} onClick={closeDelete}>保留对话</button><button className="danger-button" disabled={deleteBusy} onClick={() => void deleteConversation()}>{deleteBusy ? '正在删除…' : '删除对话'}</button></div></dialog>
    <dialog ref={renameDialogRef} className="delete-dialog rename-dialog" onCancel={e => { e.preventDefault(); closeRename(); }} aria-labelledby="rename-title"><div className="dialog-icon"><Pencil size={20} aria-hidden="true" /></div><h2 id="rename-title">编辑对话标题</h2><form onSubmit={renameConversation}><label className="rename-label" htmlFor="rename-title-input">对话标题</label><input id="rename-title-input" className="rename-input" value={renameTitle} onChange={e => setRenameTitle(e.target.value)} maxLength={60} required autoFocus disabled={renameBusy} placeholder="输入新的对话标题" />{renameError && <p className="delete-error" role="alert">{renameError}</p>}<div className="dialog-actions"><button type="button" disabled={renameBusy} onClick={closeRename}>取消</button><button type="submit" className="rename-save" disabled={renameBusy || !renameTitle.trim()}>{renameBusy ? '正在保存…' : '保存标题'}</button></div></form></dialog>
  </div>;
}
