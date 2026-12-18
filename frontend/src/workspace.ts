import type { Trace, Citation } from './workflow';
import type { ActionRequest, Execution, TaskPlan } from './product/types';

export type Message = {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  status?: 'pending' | 'done' | 'error';
  error?: string;
  errorCode?: string;
  retryAt?: number;
  runPhase?: 'submitting' | 'queued' | 'running' | 'reconnecting';
  replyTo?: string;
  intent?: string;
  reviewed?: boolean;
  trace?: Trace;
  citations?: Citation[];
  runId?: string;
  lastEventId?: number;
  clientRequestId?: string;
  requestSessionId?: string | null;
  requestKind?: 'new' | 'resume';
  resumeFromRun?: string;
  actionRequest?: ActionRequest;
  execution?: Execution;
  taskPlan?: TaskPlan;
  knowledgeResult?: { status?: string; reason_code?: string; support_check?: string; protocol?: string };
  suggestions?: string[];
};

export type Conversation = {
  id: string;
  title: string;
  sessionId?: string;
  createdAt: number;
  updatedAt: number;
  messages: Message[];
  draft: string;
  expired?: boolean;
  persistence?: string;
  canResume?: boolean;
  canContinue?: boolean;
  recoveryReason?: string;
  hasMore?: boolean;
  beforeSequence?: number;
  localOnlyHistory?: boolean;
  activeRunId?: string;
  actionRequest?: ActionRequest;
};

export type Workspace = { userId: string; activeId: string; conversations: Conversation[] };
export const workspaceKey = (userId: string) => `smart-cs.workspace.v2:${userId}`;
export const uid = () => {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  const bytes = new Uint8Array(16);
  if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') crypto.getRandomValues(bytes);
  else for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = [...bytes].map(b => b.toString(16).padStart(2, '0')).join('');
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
};
export const checkingRunMessage = '上次连接已断开，正在核对后台运行状态。';

export function newConversation(): Conversation {
  return { id: uid(), title: '新对话', createdAt: Date.now(), updatedAt: Date.now(), messages: [], draft: '' };
}

export function loadWorkspace(userId: string): Workspace {
  try {
    const stored = JSON.parse(localStorage.getItem(workspaceKey(userId)) || 'null');
    if (stored && stored.userId === userId && Array.isArray(stored.conversations)) {
      const conversations: Conversation[] = stored.conversations
        .filter((c: Conversation) => c && typeof c.id === 'string' && typeof c.title === 'string' && Array.isArray(c.messages))
        .map((c: Conversation) => ({
          ...c,
          draft: typeof c.draft === 'string' ? c.draft : '',
          messages: c.messages
            .filter(m => m && typeof m.id === 'string' && typeof m.content === 'string' && ['user', 'assistant'].includes(m.role))
            .map(m => {
              if (m.status !== 'pending') return m;
              if (m.runId && m.runId === c.activeRunId) return { ...m, runPhase: 'reconnecting' };
              return { ...m, status: 'error', error: m.runId || m.clientRequestId ? checkingRunMessage : '上次请求已中断，你可以重试。' };
            }),
        }));
      if (conversations.length) {
        return { userId, conversations, activeId: conversations.some(c => c.id === stored.activeId) ? stored.activeId : conversations[0].id };
      }
    }
  } catch { /* Invalid or unavailable browser storage should not prevent chatting. */ }
  const conversation = newConversation();
  return { userId, activeId: conversation.id, conversations: [conversation] };
}
