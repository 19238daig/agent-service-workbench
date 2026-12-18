import CitationBlock from './product/CitationBlock';
import ActionCard from './product/ActionCard';
import TaskCard from './product/TaskCard';
import TicketsDesk from './product/TicketsDesk';
import OrdersOverview from './product/OrdersOverview';
import KnowledgeDesk from './product/KnowledgeDesk';
import PerformanceDesk from './product/PerformanceDesk';
import AdminOverview from './product/AdminOverview';
import SelfServiceDialog, { serviceIssueFromChat, type ServiceIssue } from './product/SelfServiceDialog';
import { useView } from './product/useView';
import AgentAvatar from './ui/AgentAvatar';
import type { ActionRequest } from './product/types';
import type { Order } from './product/types';
import { apiFetch, logoutAccount, isCurrentAccount, type User } from './auth';
import { safeCitationUrl } from './workflow';
import { applyHistory } from './history';
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { ArrowRight, ArrowUp, BookOpen, Check, ChevronRight, CircleAlert, ClipboardCheck, Copy, FileText,
  Headphones, LayoutDashboard, LoaderCircle, LogOut, Menu, MessageSquare, Pencil, Plus, RefreshCw, Search, ShieldCheck, ShoppingBag, Trash2, UserRound, X, GitBranch } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { checkingRunMessage, loadWorkspace, newConversation, workspaceKey, uid, type Conversation, type Message } from './workspace';
import WorkflowPanel, { WorkflowOverview } from './WorkflowPanel';
import { findRunByRequest, streamChat, subscribeRun, RunFailure, defaultNodes, facts, seconds, activityLabel, type Profile, type Step, type Trace, type WorkflowEvent } from './workflow';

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

function PendingReply({ trace, phase, onStop, stopping }: {
  trace?: Trace; phase?: Message['runPhase']; onStop?: () => void; stopping?: boolean;
}) {
  const [elapsed, setElapsed] = useState(0);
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
  return <div className="pending-reply" role="status">
    <div className="pending-head">
      <span className="thinking-badge" aria-hidden="true"><span className="thinking-bars"><i /><i /><i /></span></span>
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
    <div className="thinking-progress" aria-hidden="true"><i /></div>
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
  const { view, navigate } = useView(user.role);
  const canInspectWorkflow = user.role !== 'customer';
  const [focusedTicket, setFocusedTicket] = useState('');
  const [ticketViewVersion, setTicketViewVersion] = useState(0);
  const [selfService, setSelfService] = useState<ServiceIssue>();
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
  const [workflowDocked, setWorkflowDocked] = useState(() => canInspectWorkflow && matchMedia('(min-width: 1180px)').matches);
  const [workflowOpen, setWorkflowOpen] = useState(false);
  const [profile, setProfile] = useState<Profile>();
  const [selectedReply, setSelectedReply] = useState('');
  const [cancellingRunId, setCancellingRunId] = useState('');
  const [showNewContent, setShowNewContent] = useState(false);
  const [citationOpen, setCitationOpen] = useState<Record<string, boolean>>({});
  const stickToBottom = useRef(true);
  const lastActiveId = useRef(workspace.activeId);
  const initialQuestionApplied = useRef(false);
  const workflowDialogRef = useRef<HTMLDialogElement>(null);
  const sidebarRef = useRef<HTMLElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const logRef = useRef<HTMLDivElement>(null);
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
    const update = () => setWorkflowDocked(canInspectWorkflow && media.matches);
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, [canInspectWorkflow]);
  useEffect(() => {
    if (workflowOpen && !workflowDocked) workflowDialogRef.current?.showModal();
    else workflowDialogRef.current?.close();
  }, [workflowOpen, workflowDocked]);
  useEffect(() => { setSelectedReply(''); }, [workspace.activeId]);

  useEffect(() => { if (view !== 'chat') setWorkflowOpen(false); }, [view]);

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
      element.scrollTop = element.scrollHeight;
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
  function startHumanHandoff(issue?: string) {
    const summary = (issue || '').trim().slice(0, 500);
    setSidebarOpen(false);
    setSelfService({ kind: 'other', issue: summary || undefined });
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
    if (deleteId) dialogRef.current?.showModal(); else dialogRef.current?.close();
  }, [deleteId]);
  useEffect(() => {
    if (renameId) renameDialogRef.current?.showModal(); else renameDialogRef.current?.close();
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

  function createConversation() {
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
        knowledgeResult: data.knowledge_result,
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
    if (issue) setSelfService(issue);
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

  return <div className="app-shell" data-view={view}>
    <a className="skip-link" href={view === 'chat' ? '#message-input' : '#product-main'}>{view === 'chat' ? '跳到消息输入框' : '跳到主内容'}</a>
    {sidebarOpen && <button className="sidebar-backdrop" aria-label="关闭会话列表" onClick={() => setSidebarOpen(false)} />}
    <aside ref={sidebarRef} className={`sidebar ${sidebarOpen ? 'sidebar-open' : ''}`} aria-label="会话列表">
      <div className="brand"><span className="brand-mark"><Headphones size={22} aria-hidden="true" /></span><div><strong>智能客服</strong><span>对话工作台</span></div><button className="icon-button mobile-close" aria-label="关闭会话列表" onClick={() => setSidebarOpen(false)}><X size={19} /></button></div>
      <nav className="desk-nav" aria-label="工作区导航">
        <button aria-current={view === 'chat' ? 'page' : undefined} onClick={() => { navigate('chat');setSidebarOpen(false); }}><MessageSquare size={16} aria-hidden="true" />客服对话</button>
        <button aria-current={view === 'orders' ? 'page' : undefined} onClick={() => { navigate('orders');setSidebarOpen(false); }}><ShoppingBag size={16} aria-hidden="true" />订单总览</button>
        <button aria-current={view === 'tickets' ? 'page' : undefined} onClick={() => { navigate('tickets');setSidebarOpen(false); }}><ClipboardCheck size={16} aria-hidden="true" />我的工单</button>
        {user.role === 'customer' && <button onClick={() => { setSidebarOpen(false); setSelfService({}); }}><BookOpen size={16} aria-hidden="true" />售后自助处理</button>}
        {user.role !== 'customer' && <button aria-current={view === 'support' ? 'page' : undefined} onClick={() => { navigate('support');setSidebarOpen(false); }}><Headphones size={16} aria-hidden="true" />客服工作台</button>}
        {user.role === 'admin' && <span className="nav-group-label">管理控制台</span>}
        {user.role === 'admin' && <button aria-current={view === 'overview' ? 'page' : undefined} onClick={() => { navigate('overview');setSidebarOpen(false); }}><LayoutDashboard size={16} aria-hidden="true" />运营总览</button>}
        {user.role === 'admin' && <button aria-current={view === 'knowledge' ? 'page' : undefined} onClick={() => { navigate('knowledge');setSidebarOpen(false); }}><BookOpen size={16} aria-hidden="true" />知识管理</button>}
        {user.role === 'admin' && <button aria-current={view === 'performance' ? 'page' : undefined} onClick={() => { navigate('performance');setSidebarOpen(false); }}><GitBranch size={16} aria-hidden="true" />运行观测</button>}
      </nav>
      <button className="new-conversation" onClick={createConversation}><Plus size={19} aria-hidden="true" />新建对话</button>
      <label className="search-box"><Search size={16} aria-hidden="true" /><input aria-label="搜索对话" placeholder="搜索对话" value={search} onChange={e => setSearch(e.target.value)} /></label>
      <div className="history-heading">最近对话<span>{workspace.conversations.filter(c => c.messages.length).length}</span></div>
      <nav className="conversation-list" aria-label="最近对话">
        {conversations.map(c => {
          const conversationPending = c.messages.some(m => m.status === 'pending');
          return <div key={c.id} className={`conversation-item ${c.id === active.id ? 'is-active' : ''}`}>
            <button className="conversation-select" aria-current={c.id === active.id ? 'page' : undefined} title={c.title} onClick={() => { setWorkspace(w => ({ ...w, activeId: c.id })); navigate('chat');setSidebarOpen(false); }}><MessageSquare size={16} aria-hidden="true" /><span>{c.title}</span>{conversationPending && <span className="pending-indicator" aria-label="正在回复" />}</button>
            <div className="conversation-actions">
              <button className="icon-button edit-conversation" disabled={conversationPending} aria-label={`编辑对话标题：${c.title}`} title="编辑标题" onClick={() => openRename(c)}><Pencil size={14} aria-hidden="true" /></button>
              <button className="icon-button delete-conversation" disabled={conversationPending} aria-label={`删除对话：${c.title}`} title="删除对话" onClick={() => { setDeleteError(''); setDeleteId(c.id); }}><Trash2 size={14} aria-hidden="true" /></button>
            </div>
          </div>;
        })}
        {!conversations.length && <p className="no-results">没有找到相关对话</p>}
      </nav>
      <div className="history-controls"><button onClick={() => { checkedSessions.current.clear(); void syncSessions(); void refreshHistory(); }}>刷新历史</button>{serverOffset !== null && <button onClick={() => void syncSessions(serverOffset)}>更多会话</button>}</div>
      <div className="sidebar-footer"><div className="workspace-label"><span className="workspace-avatar" aria-hidden="true"><UserRound size={17} /></span><div><strong>{user.display_name}</strong><span>{{ customer: '用户', support: '客服', admin: '管理员' }[user.role]} · 当前账号的会话</span></div></div><div className="footer-actions"><button className="account-logout" onClick={() => { void logoutAccount().catch(error => setToast(error.message)); }} title="退出登录" aria-label="退出登录"><LogOut size={16} aria-hidden="true" /></button></div>{!pilot && user.role === 'admin' && <a href="/docs" target="_blank" rel="noreferrer"><FileText size={15} aria-hidden="true" />接口文档<ArrowRight size={14} aria-hidden="true" /></a>}</div>
    </aside>

    {view === 'chat' && <main className="main-panel" inert={sidebarOpen && isMobile ? true : undefined}>
      <header className="topbar"><div className="page-location"><button className="icon-button mobile-menu" aria-label="打开会话列表" aria-expanded={sidebarOpen} onClick={() => setSidebarOpen(true)}><Menu size={20} /></button><span className="location-parent">工作区</span><ChevronRight size={14} className="location-parent" aria-hidden="true" /><strong>客服对话</strong></div><div className="topbar-actions">{canInspectWorkflow && !workflowDocked && <button className="workflow-toggle" onClick={() => showWorkflow()} aria-haspopup="dialog"><GitBranch size={15} />协作过程{isPending && <span className="pending-indicator" />}</button>}<button className={`connection-status connection-${connection}`} onClick={() => void checkConnection()} title="点击重新检查服务连接"><span aria-hidden="true" />{connectionText}</button></div></header>
      {storageWarning && <div className="notice" role="alert">浏览器草稿无法保存；已提交的消息可从服务器历史恢复。</div>}
      {connection === 'offline' && <div className="notice notice-error" role="status">客服服务未连接。请检查网络后<button onClick={() => void checkConnection()}>重新连接</button>。</div>}
      {connection === 'unavailable' && <div className="notice notice-error" role="status">客服暂时无法处理新消息。请稍后<button onClick={() => void checkConnection()}>重新检查</button>。</div>}
      {connection === 'unconfigured' && <div className="notice" role="status">聊天服务需要先完成模型配置，配置就绪后即可发送消息。</div>}
      <div className="workbench"><div className="chat-column"><div className="chat-scroll" ref={logRef} onScroll={handleChatScroll}>
        {!active.messages.length ? <section className="welcome">
          <div className="welcome-mark" aria-hidden="true"><AgentAvatar size={48} /></div>
          <h1 aria-label="你好，有什么可以帮你？">你好，有什么可以帮你？</h1>
          <p className="welcome-description">咨询售后政策、核验订单，或跟进你的服务工单。回复会附带可核对的知识来源，办理类操作需要你的确认。</p>
          <div className="welcome-pills" aria-hidden="true">
            <span><ShieldCheck size={13} />引用可溯源</span>
            <span><ClipboardCheck size={13} />办理需确认</span>
            <span><GitBranch size={13} />多 Agent 协作</span>
          </div>
          {canInspectWorkflow && !workflowDocked && <div className="workflow-overview-wrap"><WorkflowOverview onOpen={() => showWorkflow()} /></div>}
          <div className="suggestions-head">
            <h2 className="suggestions-heading">常用咨询</h2>
          </div>
          <div className="suggestions">{topics.map((topic) => <button key={topic.title} onClick={() => { updateConversation(active.id, c => ({ ...c, draft: topic.question })); inputRef.current?.focus(); }}><topic.icon size={18} aria-hidden="true" /><strong>{topic.title}</strong><span>{topic.question}</span><ArrowRight size={15} className="suggestion-arrow" aria-hidden="true" /></button>)}</div>
        </section> : <div className="message-list" role="log" aria-label="聊天记录" aria-live={isPending ? 'off' : 'polite'} aria-busy={isPending} aria-relevant="additions text">
          <div className="conversation-start">本次对话开始</div>
          {active.hasMore && <button className="history-more" disabled={historyLoading} onClick={() => void refreshHistory(true)}>加载更早消息</button>}
          {active.expired && <div className="session-notice">{active.localOnlyHistory ? '服务器没有此旧版消息记录，当前展示浏览器保留的旧记录。继续发送将新建会话。' : active.persistence ? '此会话的流程或授权上下文已变化。历史已保留，继续发送将新建会话。' : '历史消息已保留在此浏览器。服务记录已重置，继续发送将建立新的服务会话。'}</div>}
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
                  ? <div className="message-text markdown-body streaming-answer" aria-busy="true"><MarkdownText content={message.content} /><span className="stream-caret" aria-hidden="true" /></div>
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
              {message.role === 'assistant' && message.status !== 'pending' && message.status !== 'error' && <div className="message-actions"><button className="copy-button" onClick={() => void copyMessage(message)} aria-label={copiedId === message.id ? '已复制回复' : '复制回复'}>{copiedId === message.id ? <Check size={14} /> : <Copy size={14} />}<span>{copiedId === message.id ? '已复制' : '复制'}</span></button><span className={`review-status ${message.reviewed && !safetyHeld ? '' : 'review-held'}`}><ShieldCheck size={13} aria-hidden="true" />{message.reviewed ? (safetyHeld ? '回复已通过安全检查' : '已通过自动检查') : '需要进一步核实'}</span></div>}
              {user.role === 'customer' && message.role === 'assistant' && message.status === 'done' && message.trace?.steps?.length ? <CustomerProcess trace={message.trace} /> : null}
              {user.role === 'customer' && needsClarification && !isPending && <div className="clarify-actions" role="group" aria-label="下一步建议">
                <span>可以继续：</span>
                <button type="button" className="desk-secondary" onClick={() => focusDraft('我想咨询的商品或平台是：')}>补充商品或平台</button>
                <button type="button" className="desk-secondary" onClick={() => focusDraft('我的订单号是：')}>提供订单号</button>
                <button type="button" className="desk-secondary" onClick={() => startHumanHandoff(priorQuestion)}>转人工客服</button>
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
      <div className="composer-area"><div className={`composer ${isPending ? 'composer-busy' : ''}`}><form onSubmit={e => { e.preventDefault(); submitMessage(); }}>
        <label className="sr-only" htmlFor="message-input">输入消息</label>
        <textarea id="message-input" ref={inputRef} rows={1} maxLength={8000} placeholder={isPending ? '可以先写下你的下一个问题…' : '输入你的问题，例如：我想了解退款政策…'} value={active.draft} onChange={e => updateConversation(active.id, c => ({ ...c, draft: e.target.value }))} onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) { e.preventDefault(); submitMessage(); } }} aria-describedby="composer-hint" />
        <div className="composer-toolbar"><span className="composer-caption"><ShieldCheck size={14} aria-hidden="true" />{isPending ? '正在等待客服回复' : '回复经过内容检查'}</span><div className="composer-controls">{user.role === 'customer' && <button className="desk-text handoff-button" type="button" disabled={isPending || connection !== 'online'} onClick={() => startHumanHandoff(active.draft.trim() || [...active.messages].reverse().find(message => message.role === 'user')?.content)}>转人工客服</button>}{active.activeRunId && <button className="desk-text" type="button" disabled={cancellingRunId === active.activeRunId} onClick={() => void stopRun(active.activeRunId)}>{cancellingRunId === active.activeRunId ? '正在停止…' : '停止处理'}</button>}{active.draft.length > 7000 && <span className="character-count">{active.draft.length}/8000</span>}<button className="send-button" type="submit" disabled={!active.draft.trim() || isPending || connection !== 'online'} aria-label="发送消息" title="发送消息"><ArrowUp size={20} aria-hidden="true" /></button></div></div>
      </form></div><div className="composer-footer" id="composer-hint"><span>服务器保存已提交消息 · 内容由智能客服生成</span><span>Enter 发送<span className="keyboard-divider">/</span>Shift + Enter 换行</span></div></div>
      </div>{canInspectWorkflow && workflowDocked && <aside className="workflow-docked"><WorkflowPanel profile={profile} trace={tracedReply?.trace} taskPlan={tracedReply?.taskPlan} action={tracedReply?.actionRequest} execution={tracedReply?.execution} historical={!!tracedReply && !tracedReply.trace} title={tracedQuestion} /></aside>}</div>
    </main>}
    {view !== 'chat' && <button className="product-mobile-menu" aria-label="打开会话列表" aria-expanded={sidebarOpen} onClick={() => setSidebarOpen(true)}><Menu size={20} /></button>}
    {view === 'orders' && <OrdersOverview blocked={sidebarOpen && isMobile}
      onAskOrder={askAboutOrder}
      onOpenTickets={() => navigate('tickets')}
      onSelfService={user.role === 'customer' ? order => { setSidebarOpen(false); setSelfService({ order_id: order.order_id }); } : undefined} />}
    {view === 'tickets' && <TicketsDesk mobile={isMobile} key={'tickets:' + focusedTicket + ':' + ticketViewVersion} initialTicket={focusedTicket} blocked={sidebarOpen && isMobile}
      onDraft={startDraft} onContinue={continueAction}
      onSelfService={user.role === 'customer' ? ticket => {
        const issue = (ticket.summary + '。' + ticket.details).slice(0, 500);
        const options = ticket.type === 'general' ? serviceIssueFromChat('找' + issue) : undefined;
        setSelfService({ ...options, kind: options?.kind || (ticket.type === 'complaint' && /破损|损坏/.test(issue) ? 'damage' : 'other'), issue, ticket, autoLookup: false });
      } : undefined} />}
    {selfService && <SelfServiceDialog userId={user.id} initial={selfService} onClose={() => setSelfService(undefined)}
      onTicket={ticket => {
        if (selfService.issue === active.draft.trim() && !selfService.ticket) updateConversation(active.id, c => ({ ...c, draft: '' }));
        setFocusedTicket(ticket); setTicketViewVersion(v => v + 1); navigate('tickets'); setSelfService(undefined);
      }} />}
    {view === 'support' && user.role !== 'customer' && <TicketsDesk mobile={isMobile} key="support" support blocked={sidebarOpen && isMobile} onDraft={startDraft} onContinue={continueAction} />}
    {view === 'knowledge' && user.role === 'admin' && <KnowledgeDesk user={user} blocked={sidebarOpen && isMobile} />}
    {view === 'performance' && user.role === 'admin' && <PerformanceDesk blocked={sidebarOpen && isMobile} />}
    {view === 'overview' && user.role === 'admin' && <AdminOverview onNavigate={navigate} blocked={sidebarOpen && isMobile} />}
    {canInspectWorkflow && view === 'chat' && !workflowDocked && <dialog ref={workflowDialogRef} className="workflow-dialog" onCancel={e => { e.preventDefault(); setWorkflowOpen(false); }} aria-label="协作过程"><WorkflowPanel profile={profile} trace={tracedReply?.trace} taskPlan={tracedReply?.taskPlan} action={tracedReply?.actionRequest} execution={tracedReply?.execution} historical={!!tracedReply && !tracedReply.trace} title={tracedQuestion} onClose={() => setWorkflowOpen(false)} /></dialog>}
    {toast && <div className="toast" role="status">{toast}</div>}
    <dialog ref={dialogRef} className="delete-dialog" onCancel={e => { e.preventDefault(); closeDelete(); }} aria-labelledby="delete-title"><div className="dialog-icon"><Trash2 size={22} aria-hidden="true" /></div><h2 id="delete-title">删除这段对话？</h2><p>会话将从列表移除并归档，服务端历史仍按审计要求保留。</p>{deleteError && <p className="delete-error" role="alert">{deleteError}</p>}<div className="dialog-actions"><button autoFocus disabled={deleteBusy} onClick={closeDelete}>保留对话</button><button className="danger-button" disabled={deleteBusy} onClick={() => void deleteConversation()}>{deleteBusy ? '正在删除…' : '删除对话'}</button></div></dialog>
    <dialog ref={renameDialogRef} className="delete-dialog rename-dialog" onCancel={e => { e.preventDefault(); closeRename(); }} aria-labelledby="rename-title"><div className="dialog-icon"><Pencil size={20} aria-hidden="true" /></div><h2 id="rename-title">编辑对话标题</h2><form onSubmit={renameConversation}><label className="rename-label" htmlFor="rename-title-input">对话标题</label><input id="rename-title-input" className="rename-input" value={renameTitle} onChange={e => setRenameTitle(e.target.value)} maxLength={60} required autoFocus disabled={renameBusy} placeholder="输入新的对话标题" />{renameError && <p className="delete-error" role="alert">{renameError}</p>}<div className="dialog-actions"><button type="button" disabled={renameBusy} onClick={closeRename}>取消</button><button type="submit" className="rename-save" disabled={renameBusy || !renameTitle.trim()}>{renameBusy ? '正在保存…' : '保存标题'}</button></div></form></dialog>
  </div>;
}
