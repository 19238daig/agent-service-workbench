import { useEffect, useRef, useState } from 'react';
import { ShieldCheck, X } from 'lucide-react';
import { DeskError, request, useResource } from './api';
import { date } from './types';
import { uid } from '../workspace';
import { dialogOpenMotion, pauseMotion } from '../ui/motion';

type MemoryField = { value: string | null; version: number; valid_from: string; valid_to?: string | null; recorded_at?: string };
type ProfileData = { valid_on: string; fields: Record<string, MemoryField>; current_versions: Record<string, number> };
type SummaryRow = { event_id: string; topic: string; status: string; ticket_id?: string | null; recorded_at: string };
type SummaryData = { summaries: SummaryRow[] };

const styleLabels: Record<string, string> = { concise: '简短', detailed: '详细' };
const followLabels: Record<string, string> = { suggest: '主动提示', on_request: '仅询问时提示' };

export default function MemoryDialog({ onClose }: { onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const profile = useResource<ProfileData>('/api/memory/profile');
  const summaries = useResource<SummaryData>('/api/memory/summaries?limit=10');
  const [replyStyle, setReplyStyle] = useState('');
  const [followUp, setFollowUp] = useState('');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const today = profile.data?.valid_on || new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Shanghai' });

  useEffect(() => {
    const node = dialog.current;
    node?.showModal();
    const animation = dialogOpenMotion(node, 'center');
    return () => { pauseMotion(animation); node?.close(); };
  }, []);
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
  return <dialog ref={dialog} className="memory-dialog" aria-labelledby="memory-title" onCancel={event => { event.preventDefault(); onClose(); }}>
    <div className="memory-shell">
      <header className="memory-head">
        <div><span className="memory-icon" aria-hidden="true"><ShieldCheck size={18} /></span><div><h2 id="memory-title">记忆与偏好</h2><p>仅当前账号可见，可随时纠正或清除偏好。</p></div></div>
        <button type="button" className="desk-icon" onClick={onClose} aria-label="关闭记忆与偏好"><X size={17} aria-hidden="true" /></button>
      </header>
      <div className="memory-body">
        {profile.error && <p className="desk-error" role="alert">{profile.error}<button type="button" className="panel-link" onClick={profile.refresh}>重试</button></p>}
        {profile.loading && !profile.data && <p role="status">正在读取记忆偏好…</p>}
        {profile.data && <>
          <p className="desk-hint">生效日期：{profile.data.valid_on}。尚未设置的偏好不会出现在对话中。</p>
          <section className="memory-section" aria-label="回复风格偏好">
            <h3>回复风格</h3>
            <p className="desk-meta">当前：{currentStyle ? styleLabels[currentStyle] || currentStyle : '未设置'}</p>
            <div className="memory-row">
              <select aria-label="回复风格设置" value={replyStyle} onChange={event => setReplyStyle(event.target.value)} disabled={busy}>
                <option value="">不设置</option><option value="concise">简短</option><option value="detailed">详细</option>
              </select>
              <button type="button" className="desk-secondary" disabled={busy || replyStyle === (currentStyle || '')} onClick={() => void save('reply_style', replyStyle)}>保存回复风格</button>
            </div>
          </section>
          <section className="memory-section" aria-label="工单跟进偏好">
            <h3>主动工单跟进</h3>
            <p className="desk-meta">当前：{currentFollow ? followLabels[currentFollow] || currentFollow : '未设置'}</p>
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
        <section className="memory-section" aria-label="近期记忆摘要">
          <div className="desk-line"><h3>近期主题摘要</h3><button type="button" className="desk-text" disabled={busy} onClick={() => void rebuild()}>重新整理</button></div>
          {summaries.error && <p className="desk-error" role="alert">{summaries.error}</p>}
          {summaries.loading && !summaries.data && <p role="status">正在读取摘要…</p>}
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
  </dialog>;
}
