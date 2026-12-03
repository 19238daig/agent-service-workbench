import { useState } from 'react';
import { label, type TaskPlan } from './types';
const fields: Record<string, string> = { order_id: '订单号', requested_amount: '申请金额', ticket_id: '工单号', reason: '处理原因', details: '问题描述', summary: '申请摘要', type: '申请类型', priority: '优先级' };
const reasons: Record<string, string> = {
  POLICY_EVIDENCE_UNAVAILABLE: '缺少可引用的有效政策依据。',
  POLICY_RETRIEVAL_UNAVAILABLE: '政策检索暂时不可用，请稍后重试。',
  TASK_DEPENDENCY_UNSATISFIED: '这项任务依赖的前置条件尚未满足。',
  TASK_CONDITION_UNVERIFIED: '尚未核实你指定的办理条件。',
  REQUIRED_SLOTS_MISSING: '还需要补充信息才能继续。',
  ORDER_NOT_ELIGIBLE: '订单未满足本次申请的办理条件。',
  TASK_VALIDATION_FAILED: '业务信息未通过核验。',
  TASK_SOURCE_AMBIGUOUS: '请说明这项任务对应的具体请求。',
  TASK_SCOPE_TOO_LARGE: '请分开提交这些请求。',
  TASK_BUDGET_EXCEEDED: '已达到本轮处理步数上限。',
  USER_CANCELLED: '你已取消这项请求。',
  CONTENT_OR_ACTION_REVIEW_BLOCKED: '本轮审查未通过。',
};

export function TaskResults({ plan }: { plan: TaskPlan }) {
  return <ol className="task-results">
    {plan.tasks?.map(task => <li key={task.id}>
      <span className="task-result-name">{label(task.kind)}</span>
      <span className="desk-status" data-state={task.status}>{label(task.status)}</span>
      {task.reason_code && <small>{reasons[task.reason_code] || '本项处理原因请参见客服回复。'}</small>}
    </li>)}
  </ol>;
}

export default function TaskCard({ plan, canFill, onFill }: { plan?: TaskPlan; canFill: boolean; onFill: (value: string) => void }) {
  const [values, setValues] = useState<Record<string, string>>({});
  if (!plan?.tasks?.length) return null;
  const missing = [...new Set(plan.missing_fields || [])];
  return <section className="task-card" aria-label="本轮任务计划"><h3>本轮任务 <span>{plan.status && label(plan.status)} · {plan.tasks.filter(t => t.status === 'completed').length}/{plan.tasks.length} 项完成</span></h3>
    <TaskResults plan={plan} />
    {canFill && plan.status === 'needs_information' && !!missing.length && <form onSubmit={e => { e.preventDefault();onFill(missing.map(key => `${fields[key] || '补充信息'}：${values[key] || ''}`).join('；')); }}>
      <p>补齐以下信息后继续原任务。</p>{missing.map(key => <label className="desk-field" key={key}>{fields[key] || '补充信息'}<input required maxLength={key === 'details' ? 2000 : 500} value={values[key] || ''} onChange={e => setValues(v => ({ ...v, [key]: e.target.value }))} /></label>)}
      <button className="desk-primary" type="submit">补充并继续</button>
    </form>}
  </section>;
}
