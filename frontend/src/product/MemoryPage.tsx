import { useEffect, useRef, useState } from 'react';
import { ArrowLeft, ChevronRight, ShieldCheck } from 'lucide-react';
import { DeskError, request, useResource } from './api';
import { date } from './types';
import { uid } from '../workspace';
import { usePageEnter } from '../ui/motion';

type MemoryField = { value: string | null; version: number; valid_from: string; valid_to?: string | null; recorded_at?: string };
type ProfileData = { valid_on: string; fields: Record<string, MemoryField>; current_versions: Record<string, number> };
type SummaryRow = { event_id: string; topic: string; status: string; ticket_id?: string | null; recorded_at: string };
type SummaryData = { summaries: SummaryRow[] };

const styleLabels: Record<string, string> = { concise: '简短', detailed: '详细' };
const followLabels: Record<string, string> = { suggest: '主动提示', on_request: '仅询问时提示' };

export default function MemoryPage({ onClose, blocked = false }: { onClose: () => void; blocked?: boolean }) {
  const pageRef = useRef<HTMLElement>(null);
  usePageEnter(pageRef);
  const profile = useResource<ProfileData>('/api/memory/profile');
  const summaries = useResource<SummaryData>('/api/memory/summaries?limit=10');
  const [replyStyle, setReplyStyle] = useState('');
  const [followUp, setFollowUp] = useState('');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const today = profile.data?.valid_on || new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Shanghai' });

  useEffect(() => {
    const fields = profile.data?.fields || {};
    setReplyStyle(fields.reply_style?.value || '');
    setFollowUp(fields.follow_up?.value || '');
  }, [profile.data]);

  async function save(field: 'reply_style' | 'follow_up', value: string) {
    if (busy) return;
    setBusy(true); setError(''); setNotice('');
    try {
      await request('/api/memory/profile', {
        method: 'PUT', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          field, value: value === '' ? null : value, valid_from: today,
          expected_version: profile.data?.current_versions?.[field] ?? 0, request_id: uid(),
        }),
      });
      setNotice(value === '' ? '已清除该项偏好。' : '偏好已保存，后续对话将按新设置执行。');
      profile.refresh();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : '保存失败，请稍后重试。');
    } finally { setBusy(false); }
  }

  async function forgetSummary(eventId: string) {
    if (busy) return;
    if (!window.confirm('确认忘记这条记忆摘要？后续对话不会再使用它。')) return;
    setBusy(true); setError(''); setNotice('');
    try {
      await request(`/api/memory/summaries/${encodeURIComponent(eventId)}`, { method: 'DELETE' });
      setNotice('已忘记该记忆摘要。');
      summaries.refresh();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : '忘记摘要失败，请稍后重试。');
    } finally { setBusy(false); }
  }

  async function rebuild() {
    if (busy) return;
    setBusy(true); setError(''); setNotice('');
    try {
      await request('/api/memory/rebuild', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
      setNotice('记忆摘要已按当前账号的账本重新整理。');
      profile.refresh(); summaries.refresh();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : '重建失败，请稍后重试。');
    } finally { setBusy(false); }
  }

  const currentStyle = profile.data?.fields.reply_style?.value;
  const currentFollow = profile.data?.fields.follow_up?.value;
  return <main className="main-panel desk-main memory-main" id="product-main" ref={pageRef} inert={blocked || undefined} aria-labelledby="memory-title">
    <header className="topbar">
      <div className="page-location">
        <ShieldCheck size={15} aria-hidden="true" />
        <span>工作区</span>
        <ChevronRight size={14} className="location-parent" aria-hidden="true" />
        <strong>记忆与偏好</strong>
      </div>
      <button type="button" className="desk-secondary" onClick={onClose}><ArrowLeft size={15} aria-hidden="true" />返回对话</button>
    </header>
    <div className="desk-page memory-page">
      <div className="desk-page-heading">
        <div className="memory-heading-copy">
          <span className="memory-heading-icon" aria-hidden="true"><ShieldCheck size={24} /></span>
          <div>
            <h1 id="memory-title">记忆与偏好</h1>
            <p>仅当前账号可见，可随时纠正或清除偏好。尚未设置的偏好不会出现在对话中。</p>
          </div>
        </div>
      </div>
      {profile.error && <p className="desk-error" role="alert">{profile.error}<button type="button" className="panel-link" onClick={profile.refresh}>重试</button></p>}
      <div className="memory-page-grid">
        <div className="memory-page-main">
          {profile.loading && !profile.data && <section className="desk-card memory-card" role="status"><p className="desk-hint">正在读取记忆偏好…</p></section>}
          {profile.data && <>
            <p className="desk-hint memory-effective">生效日期：{profile.data.valid_on}</p>
            <section className="desk-card memory-card" aria-label="回复风格偏好">
              <div className="memory-card-head">
                <div>
                  <h2>回复风格</h2>
                  <p className="desk-meta">当前：{currentStyle ? styleLabels[currentStyle] || currentStyle : '未设置'}</p>
                </div>
                <span className="memory-card-icon" aria-hidden="true"><ShieldCheck size={17} /></span>
              </div>
              <div className="memory-row">
                <select aria-label="回复风格设置" value={replyStyle} onChange={event => setReplyStyle(event.target.value)} disabled={busy}>
                  <option value="">不设置</option><option value="concise">简短</option><option value="detailed">详细</option>
                </select>
                <button type="button" className="desk-secondary" disabled={busy || replyStyle === (currentStyle || '')} onClick={() => void save('reply_style', replyStyle)}>保存回复风格</button>
              </div>
            </section>
            <section className="desk-card memory-card" aria-label="工单跟进偏好">
              <div className="memory-card-head">
                <div>
                  <h2>主动工单跟进</h2>
                  <p className="desk-meta">当前：{currentFollow ? followLabels[currentFollow] || currentFollow : '未设置'}</p>
                </div>
                <span className="memory-card-icon" aria-hidden="true"><ShieldCheck size={17} /></span>
              </div>
              <div className="memory-row">
                <select aria-label="工单跟进设置" value={followUp} onChange={event => setFollowUp(event.target.value)} disabled={busy}>
                  <option value="">不设置</option><option value="suggest">主动提示</option><option value="on_request">仅询问时提示</option>
                </select>
                <button type="button" className="desk-secondary" disabled={busy || followUp === (currentFollow || '')} onClick={() => void save('follow_up', followUp)}>保存跟进偏好</button>
              </div>
            </section>
          </>}
          {notice && <p className="desk-success" role="status">{notice}</p>}
          {error && <p className="desk-error" role="alert">{error}</p>}
        </div>
        <section className="desk-card memory-card memory-summary-card" aria-label="近期记忆摘要">
          <div className="desk-card-heading">
            <h2>近期主题摘要</h2>
            <button type="button" className="desk-text" disabled={busy} onClick={() => void rebuild()}>重新整理</button>
          </div>
          {summaries.error && <p className="desk-error" role="alert">{summaries.error}</p>}
          {summaries.loading && !summaries.data && <p role="status" className="desk-hint">正在读取摘要…</p>}
          {summaries.data && summaries.data.summaries.length === 0 && <p className="desk-hint">暂无近期摘要。完成政策或工单对话后会自动记录。</p>}
          <ul className="memory-summary-list">{summaries.data?.summaries.map(row => <li key={row.event_id}>
            <span className="desk-status">{row.topic === 'policy' ? '政策' : row.topic === 'ticket' ? '工单' : row.topic}</span>
            <span>{row.ticket_id ? `关联 ${row.ticket_id} · ` : ''}{row.status}</span>
            <time dateTime={row.recorded_at}>{date(row.recorded_at)}</time>
            <button type="button" className="desk-text" aria-label={`忘记摘要 ${row.event_id}`} disabled={busy} onClick={() => void forgetSummary(row.event_id)}>忘记</button>
          </li>)}</ul>
        </section>
      </div>
    </div>
  </main>;
}
