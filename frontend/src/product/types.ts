export type ActionRequest = { action_id: string; session_id: string; turn_id: string; tool: string; parameters: Record<string, unknown>;
  parameter_hash: string; status: string; required_approval: 'user' | 'staff'; expires_at: string; executed?: boolean;
  approvals: { stage: string; decision: string; principal_role: string; expires_at: string }[] };
export type Execution = { action_id?: string; ticket_id?: string; ticket_status?: string; status?: string; funds_refunded?: boolean; requested_amount?: string };
export type TaskPlan = { protocol?: string; status?: string; tasks?: { id: string; kind: string; status: string; depends_on: string[]; reason_code?: string }[];
  missing_fields?: string[]; steps_used?: number; max_steps?: number };
export type Ticket = { ticket_id: string; summary: string; details: string; type: string; priority: string; status: string; order_id?: string;
  requested_amount?: string; version: number; assignee_id?: string; allowed_transitions: string[]; can_assign: boolean; source: string; updated_at: string };
export type TicketEvent = { id: string; event_type: string; from_status?: string; to_status: string; actor_role?: string; created_at: string; note: string; ticket_version?: number };
export type Job = { id: string; kind: string; status: string; stage: string; progress: number; total: number; attempt: number; max_attempts: number;
  payload_hash: string; error_code?: string; result?: { document_id?: string; index_id?: string; chunks?: number; active?: boolean }; created_at: string };
export type Document = { id: string; title: string; source: string; version: string; status: string; access_scope: string; domain: string;
  content_hash: string; chunks: number; publisher: string; license: string; source_url?: string; effective_from: string; file_url: string;
  preview?: { id: string; content: string; page?: number; heading?: string }[] };
export type IndexVersion = { id: string; active: boolean; documents?: number; chunks?: number; protocol?: string; created_at: string;
  model_identity: { embedding?: string; dimensions?: number } };
export const statuses: Record<string, string> = {
  awaiting_user: '待本人确认', awaiting_staff: '待独立客服审批', approved: '已确认，可继续办理', ready: '可继续办理', executed: '已办理',
  rejected: '已拒绝', cancelled: '已取消', expired: '已过期', stale: '内容已变化', created: '待处理', processing: '处理中', pending_review: '待复核',
  resolved: '已解决', closed: '已关闭', escalated: '已升级', queued: '排队中', running: '执行中', retry_wait: '等待重试', failed: '失败',
  succeeded: '已完成', cancel_requested: '正在停止', draft: '草稿', published: '已发布', withdrawn: '已撤回', completed: '已完成',
  needs_information: '待补充', waiting_approval: '待确认 / 审批', partial: '部分完成', blocked: '已停止', pending: '待执行', interrupted: '已中断',
  pending_shipment: '待发货', shipped: '运输中', delivered: '已签收',
};

export type OrderStatus = 'pending_shipment' | 'shipped' | 'delivered' | 'cancelled';
export type Order = { order_id: string; user_id: string; product_name: string; paid_amount: string; currency: 'CNY';
  status: OrderStatus; paid_at: string; shipped_at?: string | null; delivered_at?: string | null;
  refunded_amount?: string | null; refund_reserved_amount?: string | null;
  return_policy: 'standard_7d' | 'excluded' | 'unknown'; return_condition: 'intact' | 'not_intact' | 'unknown';
  fact_version: number; source: string };
export type OrderOverview = { demo_only: boolean; currency: 'CNY'; total_orders: number; total_paid_amount: string;
  total_refunded_amount: string; total_refund_reserved_amount: string; active_orders: number; delivered_orders: number;
  cancelled_orders: number; status_summary: { status: OrderStatus; count: number; paid_amount: string }[];
  monthly_summary: { month: string; order_count: number; paid_amount: string }[]; recent_orders: Order[] };
export type RefundEligibility = { order_id: string; decision: 'allowed' | 'denied' | 'requires_review' | 'needs_information';
  can_apply: boolean; reason_codes: string[]; missing_facts: string[]; maximum_refund_amount: string;
  remaining_paid_amount?: string | null; requested_amount?: string | null; currency: 'CNY'; evaluated_at: string;
  application_deadline?: string | null; policy_version: string; fact_version: number; facts: Order; scope: string; disclaimer: string };
export const names: Record<string, string> = { ticket_create: '登记服务工单', ticket_transition: '变更工单状态', policy_lookup: '查找政策证据',
  order_query: '核对订单', order_eligibility: '核验申请条件', ticket_query: '查询工单', ticket_list: '列出我的工单', ticket_events: '查看工单进度记录', refund: '退款申请', general: '服务咨询', complaint: '投诉',
  low: '低', medium: '普通', high: '高', urgent: '紧急', public: '公开', private: '仅本人', support: '客服可见', admin: '管理员可见',
  ingest: '文档解析入库', index: '构建向量索引', retrieval_evaluation: '离线检索评测', wiki_compile: '编译主题页' };
export const label = (value?: string) => value ? statuses[value] || names[value] || value : '—';
export const date = (value?: string) => value ? new Date(value).toLocaleString('zh-CN') : '—';

export type WikiRevisionSummary = { id: string; topic_id: string; revision_no: number; base_revision_id?: string | null;
  revision_kind: string; index_id?: string | null; status: string; title: string; content_hash: string;
  input_hash: string; compiler_hash: string; job_id?: string | null; manual_request_id?: string | null;
  review_note?: string; created_by?: string | null; created_at: string; published_at?: string | null;
  validation_errors?: { code: string; message?: string; claim_key?: string; chunk_id?: string; value?: string }[];
  validation_warnings?: { code: string; message?: string; claim_key?: string; value?: string }[];
  claim_count?: number; document_count?: number };
export type WikiTopic = { id: string; domain: string; topic_key: string; scope: string; title?: string | null;
  status: string; active_revision_id?: string | null; active_revision_no?: number | null;
  latest_revision_id?: string | null; latest_revision_no?: number | null; latest_status?: string | null;
  source_count: number; source_families: string[]; selector?: { source_families: string[]; topic_terms: string[] };
  revision_count: number; unresolved_conflicts: number; conflict_keys: string[]; last_review_at?: string | null;
  validity: { valid: boolean; reasons: string[] }; pending_reasons: string[]; unclassified_source_families?: string[]; versions: WikiRevisionSummary[];
  created_at?: string; updated_at?: string; lock_version?: number };
export type WikiEvidence = { id?: string; chunk_id: string; document_id: string; document_version: string;
  document_fingerprint?: string; chunk_hash?: string; quote: string; start_offset: number; end_offset: number;
  locator?: Record<string, unknown>; source?: string; title?: string; page?: number | null; heading?: string | null };
export type WikiClaim = { id?: string | null; key: string; position?: number; statement: string; conditions: string[];
  exceptions: string[]; conflict_state: string; evidence: WikiEvidence[];
  unresolved_evidence?: { chunk_id?: string; quote?: string; error?: string; start_offset?: number | null; end_offset?: number | null }[] };
export type WikiRevisionDetail = { revision: WikiRevisionSummary;
  topic: { id: string; domain: string; topic_key: string; scope: string; selector: { source_families: string[]; topic_terms: string[] };
    active_revision_id?: string | null; lock_version?: number; created_at?: string; updated_at?: string };
  body: { title: string; aliases: string[]; related_topics: string[]; open_questions: string[] };
  claims: WikiClaim[]; terms: { normalized_term: string; term_type: string }[];
  links: { target_topic_id: string; target_topic_key?: string | null; relation: string }[];
  validation: { errors: { code: string; message?: string; claim_key?: string; chunk_id?: string; value?: string }[];
    warnings: { code: string; message?: string; claim_key?: string; value?: string }[]; conflict_keys: string[] };
  diff: { base_revision_id?: string | null; base_revision_no?: number;
    title: { before?: string | null; after: string; changed: boolean };
    aliases: { added: string[]; removed: string[] };
    claims: { key: string; change: string; before?: string | null; after?: string | null; evidence_changed?: boolean }[];
    related_topics: { added: string[]; removed: string[] } };
  events: { id: string; topic_id: string; revision_id?: string | null; actor_id?: string | null; event_type: string;
    reason_code?: string | null; request_id?: string | null; created_at: string }[];
  validity: { valid: boolean; reasons: string[] }; publish_blockers: string[]; can_publish: boolean;
  active_index_id?: string | null; active_revision_id?: string | null; history: WikiRevisionSummary[] };
