import type { Conversation, Message } from './workspace';
import type { WorkflowEvent } from './workflow';
import type { ActionRequest } from './product/types';

export type ServerHistory = {
  persistence?: string; can_resume?: boolean; can_continue?: boolean; recovery_reason?: string;
  active_run_id?: string; last_run_id?: string; run_status?: string; run_error_code?: string;
  action_request?: ActionRequest;
  has_more?: boolean; before_sequence?: number;
  messages: { id: string; role: 'user' | 'assistant'; content: string; metadata?: WorkflowEvent }[];
};

export function applyHistory(c: Conversation, data: ServerHistory, prepend = false): Conversation {
  if (!data.persistence) return data.messages.length ? c : { ...c, sessionId: undefined, expired: true };
  const localOnlyHistory = !data.active_run_id && !data.can_continue && !data.can_resume && !data.messages.length && !!c.messages.length;
  let previous = '';
  const messages: Message[] = data.messages.map(m => {
    if (m.role === 'user') previous = m.id;
    const meta: Partial<WorkflowEvent> = m.metadata || {};
    const stableId = m.role === 'assistant' && meta.run_id ? c.messages.find(existing => existing.role === 'assistant' && existing.runId === meta.run_id)?.id || m.id : m.id;
    return { id: stableId, role: m.role, content: m.content, status: 'done', replyTo: m.role === 'assistant' ? previous : undefined, runId: meta.run_id,
      intent: meta.intent, reviewed: meta.compliance_passed, citations: meta.compliance_passed ? meta.citations : [],
      actionRequest: meta.action_request, execution: meta.action_execution, taskPlan: meta.task_plan, knowledgeResult: meta.knowledge_result,
      suggestions: Array.isArray(meta.suggested_questions) ? meta.suggested_questions.filter((item): item is string => typeof item === 'string').slice(0, 4) : [],
      trace: meta.execution_trace?.length ? { status: 'done', steps: meta.execution_trace } : undefined };
  });
  if (data.active_run_id && !prepend) {
    const pending = c.messages.find(m => m.runId === data.active_run_id);
    messages.push({ ...pending, id: pending?.id || `run-${data.active_run_id}`, role: 'assistant', content: '', status: 'pending',
      replyTo: previous, runId: data.active_run_id, lastEventId: pending?.lastEventId ?? 0,
      runPhase: data.run_status === 'queued' ? 'queued' : 'reconnecting', trace: pending?.trace || { status: 'running', steps: [] } });
  } else if (!prepend && data.last_run_id && messages.at(-1)?.role === 'user') {
    // Failed runs have a terminal event, but no published assistant message.
    const failure = c.messages.find(m => m.role === 'assistant' && m.status === 'error' &&
      (m.runId === data.last_run_id || !m.runId && m.resumeFromRun === data.last_run_id));
    if (failure) messages.push({ ...failure, replyTo: previous });
    else if (data.run_error_code === 'RUN_QUEUE_EXPIRED') {
      messages.push({ id: `run-${data.last_run_id}`, role: 'assistant', content: '', status: 'error', replyTo: previous,
        runId: data.last_run_id, errorCode: data.run_error_code, error: '等待处理超时。你可以将已保存的问题重新排队。' });
    }
  }
  if (!prepend && !data.active_run_id) {
    for (const local of c.messages.filter(m => m.role === 'assistant' && m.status === 'error' && !m.runId && m.clientRequestId)) {
      if (messages.some(m => m.id === local.id)) continue;
      if (local.requestKind === 'resume') {
        if (data.can_resume) messages.push({ ...local, replyTo: previous });
      } else {
        const question = c.messages.find(m => m.id === local.replyTo && m.role === 'user');
        if (question && !messages.some(m => m.id === question.id)) messages.push(question);
        messages.push(local);
      }
    }
  }
  return { ...c, persistence: data.persistence, canResume: data.can_resume, canContinue: data.can_continue,
    recoveryReason: data.recovery_reason, hasMore: data.has_more, beforeSequence: data.before_sequence,
    activeRunId: data.active_run_id || undefined,
    actionRequest: data.action_request?.action_id ? data.action_request : undefined,
    expired: localOnlyHistory || !data.active_run_id && !data.can_continue && !data.can_resume && !!data.recovery_reason && !data.recovery_reason.startsWith('APPROVAL_'),
    localOnlyHistory,
    messages: localOnlyHistory ? c.messages : prepend ? [...messages, ...c.messages.filter(m => !messages.some(x => x.id === m.id))] : messages };
}
