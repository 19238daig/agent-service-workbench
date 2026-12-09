import { useEffect, useState, type FormEvent } from 'react';
import { Headphones, LockKeyhole, ArrowRight, ShieldCheck, ClipboardCheck, GitBranch } from 'lucide-react';
import App from './App';
import { loginAccount, restoreAuthentication, type User } from './auth';
import { workspaceKey } from './workspace';
import './auth.css';

export default function AuthGate() {
  const [user, setUser] = useState<User | null>(null);
  const [checking, setChecking] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [name, setName] = useState('');
  const [password, setPassword] = useState('');
  useEffect(() => {
    let alive = true;
    void restoreAuthentication().then(result => { if (alive) setUser(result?.user || null); })
      .catch(() => { if (alive) setError('暂时无法连接登录服务，请检查本地服务后重试。'); })
      .finally(() => { if (alive) setChecking(false); });
    return () => { alive = false; };
  }, []);
  useEffect(() => {
    const clear = () => {
      if (user) { try { localStorage.removeItem(workspaceKey(user.id)); } catch { /* restricted storage */ } }
      setUser(null); setPassword(''); setError('');
    };
    window.addEventListener('smartcs:logout', clear);
    return () => window.removeEventListener('smartcs:logout', clear);
  }, [user]);
  async function submit(event: FormEvent) {
    event.preventDefault(); if (busy) return;
    setBusy(true); setError('');
    try { setUser(await loginAccount(name.trim(), password)); setPassword(''); }
    catch (failure) { setError(failure instanceof Error ? failure.message : '登录未完成，请重试。'); }
    finally { setBusy(false); }
  }
  if (checking) return <main className="auth-loading" role="status">正在恢复登录会话…</main>;
  if (user) return <App key={user.id} user={user} />;
  return <main className="auth-page">
    <section className="auth-intro" aria-label="智能客服工作台">
      <div className="auth-brand"><span><Headphones size={20} /></span><div><strong>售后协作台</strong><small>多 Agent 客服工作台</small></div><em>本地部署</em></div>
      <div className="auth-intro-copy">
        <span className="auth-eyebrow">智能客服 · 售后服务</span>
        <h1>政策问答、工单办理，全程可追溯</h1>
        <p className="auth-description">每一次回复都附带可核对的知识来源；退款等办理操作需要你的确认和必要的独立审批，所有步骤留痕可查。</p>
        <ul className="auth-points">
          <li><ShieldCheck size={15} aria-hidden="true" />回答绑定逐字引用，依据不足时明确告知</li>
          <li><ClipboardCheck size={15} aria-hidden="true" />办理类操作需本人确认，重要操作另有独立审批</li>
          <li><GitBranch size={15} aria-hidden="true" />多 Agent 协作过程可在界面中逐步查看</li>
        </ul>
      </div>
      <p className="auth-footnote"><span aria-hidden="true" />会话留痕 · 审批保护 · 账号隔离</p>
    </section>
    <section className="auth-form-panel"><form className="auth-form" onSubmit={submit}>
      <span className="auth-lock"><LockKeyhole size={20} /></span>
      <h2>登录工作台</h2><p>使用管理员为你创建的账号继续。你的会话与草稿只属于当前账号。</p>
      <label htmlFor="login-name">账号</label><input id="login-name" name="username" autoComplete="username" autoCapitalize="none" spellCheck={false} required maxLength={64} value={name} onChange={e => setName(e.target.value)} disabled={busy} />
      <label htmlFor="login-password">密码</label><input id="login-password" name="password" type="password" autoComplete="current-password" required maxLength={128} value={password} onChange={e => setPassword(e.target.value)} disabled={busy} />
      {error && <p className="auth-error" role="alert">{error}</p>}
      <button className="auth-submit" type="submit" disabled={busy || !name.trim() || !password}>{busy ? '正在验证…' : '登录工作台'}<ArrowRight size={16} /></button>
      <p className="auth-help">忘记密码或需要新账号，请联系本机管理员。</p>
    </form></section>
  </main>;
}
