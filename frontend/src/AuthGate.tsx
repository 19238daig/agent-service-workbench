import { useEffect, useState, type FormEvent } from 'react';
import { Headphones, LockKeyhole, ArrowRight } from 'lucide-react';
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
      <div className="auth-brand"><span><Headphones size={24} /></span><div><strong>智能客服</strong><small>Agent Desk</small></div><em>Local</em></div>
      <span className="auth-orb auth-orb-a" aria-hidden="true" /><span className="auth-orb auth-orb-b" aria-hidden="true" />
      <img className="acoustic-ring" src={new URL('./assets/acoustic-ring.webp', import.meta.url).href} alt="" />
      <div className="auth-intro-copy" data-reveal>
        <span className="auth-eyebrow">SERVICE INTELLIGENCE · 2026</span>
        <h1>售后协作台</h1>
        <p className="auth-description">从政策咨询到工单进展，把每一次售后对话交给可追溯的多 Agent 协作。</p>
        <div className="auth-route" aria-label="服务流程"><span>识别需求</span><ArrowRight size={15} /><span>协作处理</span><ArrowRight size={15} /><span>审查答复</span></div>
        <dl className="auth-stats">
          <div><dt>04</dt><dd>Agent 协同</dd></div>
          <div><dt>15</dt><dd>编排节点</dd></div>
          <div><dt>100%</dt><dd>合规复核</dd></div>
        </dl>
      </div>
      <p className="auth-footnote"><span aria-hidden="true" />本地部署 · 会话留痕 · 审批保护</p>
    </section>
    <section className="auth-form-panel"><form className="auth-form" onSubmit={submit} data-reveal>
      <span className="auth-lock"><LockKeyhole size={25} /></span>
      <span className="auth-form-eyebrow">WELCOME BACK</span>
      <h2>登录工作台</h2><p>使用管理员为你创建的账号继续。你的会话与草稿只属于当前账号。</p>
      <label htmlFor="login-name">账号</label><input id="login-name" name="username" autoComplete="username" autoCapitalize="none" spellCheck={false} required maxLength={64} value={name} onChange={e => setName(e.target.value)} disabled={busy} />
      <label htmlFor="login-password">密码</label><input id="login-password" name="password" type="password" autoComplete="current-password" required maxLength={128} value={password} onChange={e => setPassword(e.target.value)} disabled={busy} />
      {error && <p className="auth-error" role="alert">{error}</p>}
      <button className="auth-submit" type="submit" disabled={busy || !name.trim() || !password}>{busy ? '正在验证…' : '登录工作台'}<ArrowRight size={18} /></button>
      <div className="auth-security"><span>内容检查</span><span>审批留痕</span><span>账号隔离</span></div>
      <p className="auth-help">忘记密码或需要新账号，请联系本机管理员。</p>
    </form></section>
  </main>;
}
