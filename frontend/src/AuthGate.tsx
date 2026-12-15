import { useEffect, useState, type FormEvent } from 'react';
import { Headphones, ArrowRight, ShieldCheck, ClipboardCheck, GitBranch } from 'lucide-react';
import App from './App';
import { authOptions, loginAccount, registerAccount, restoreAuthentication, type AuthOptions, type User } from './auth';
import { workspaceKey } from './workspace';
import './auth.css';

const DEFAULT_OPTIONS: AuthOptions = { registration_enabled: false, min_password_length: 12, max_password_length: 128 };

export default function AuthGate() {
  const [user, setUser] = useState<User | null>(null);
  const [checking, setChecking] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [mode, setMode] = useState<'login' | 'register'>('login');
  const [name, setName] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [options, setOptions] = useState<AuthOptions>(DEFAULT_OPTIONS);
  useEffect(() => {
    let alive = true;
    void restoreAuthentication().then(result => { if (alive) setUser(result?.user || null); })
      .catch(() => { if (alive) setError('暂时无法连接登录服务，请检查网络后重试。'); })
      .finally(() => { if (alive) setChecking(false); });
    void authOptions().then(value => { if (alive) setOptions(value); });
    return () => { alive = false; };
  }, []);
  useEffect(() => {
    const clear = () => {
      if (user) { try { localStorage.removeItem(workspaceKey(user.id)); } catch { /* restricted storage */ } }
      setUser(null); setPassword(''); setConfirmPassword(''); setError(''); setMode('login');
    };
    window.addEventListener('smartcs:logout', clear);
    return () => window.removeEventListener('smartcs:logout', clear);
  }, [user]);
  function switchMode() {
    setMode(current => current === 'login' ? 'register' : 'login');
    setError(''); setPassword(''); setConfirmPassword('');
  }
  async function submit(event: FormEvent) {
    event.preventDefault(); if (busy) return;
    setError('');
    if (mode === 'register') {
      if (!displayName.trim()) { setError('请填写显示名称。'); return; }
      if (password.length < options.min_password_length) { setError(`密码至少需要 ${options.min_password_length} 个字符。`); return; }
      if (password !== confirmPassword) { setError('两次输入的密码不一致。'); return; }
      setBusy(true);
      try {
        await registerAccount(name.trim(), password, displayName.trim());
        setUser(await loginAccount(name.trim(), password));
        setPassword(''); setConfirmPassword('');
      } catch (failure) { setError(failure instanceof Error ? failure.message : '注册未完成，请重试。'); }
      finally { setBusy(false); }
      return;
    }
    setBusy(true); setError('');
    try { setUser(await loginAccount(name.trim(), password)); setPassword(''); }
    catch (failure) { setError(failure instanceof Error ? failure.message : '登录未完成，请重试。'); }
    finally { setBusy(false); }
  }
  if (checking) return <main className="auth-loading" role="status">正在恢复登录会话…</main>;
  if (user) return <App key={user.id} user={user} />;
  const registering = mode === 'register';
  return <main className="auth-page">
    <header className="auth-topbar">
      <div className="auth-brand">
        <span><Headphones size={18} /></span>
        <div><strong>售后协作台</strong><small>多 Agent 客服工作台</small></div>
      </div>
      <span className="auth-topnote">企业售后服务 · 全链路留痕</span>
    </header>

    <div className="auth-layout">
      <section className="auth-showcase" aria-label="智能客服工作台">
        <div className="auth-copy">
          <span className="auth-kicker"><i aria-hidden="true" />售后服务工作台</span>
          <h1>政策问答、工单办理，<br />全程可追溯</h1>
          <p>每一次回复都附带可核对的知识来源；退款等办理操作需要你的确认和必要的独立审批，所有步骤留痕可查。</p>
          <ul className="auth-points">
            <li><ShieldCheck size={15} aria-hidden="true" />回答绑定逐字引用，依据不足时明确告知</li>
            <li><ClipboardCheck size={15} aria-hidden="true" />办理类操作需本人确认，重要操作另有独立审批</li>
            <li><GitBranch size={15} aria-hidden="true" />多 Agent 协作过程可在界面中逐步查看</li>
          </ul>
        </div>
        <div className="auth-preview" aria-hidden="true">
          <div className="auth-preview-bar">
            <span className="preview-dots"><i /><i /><i /></span>
            <strong>客服对话</strong>
            <span className="preview-status"><i />服务已连接</span>
          </div>
          <div className="auth-preview-body">
            <div className="preview-q">哪些商品不适用七日无理由退货？</div>
            <div className="preview-a">
              <span className="preview-avatar"><Headphones size={13} /></span>
              <div className="preview-a-copy">
                <strong>智能客服<em>知识答复</em></strong>
                <p>第六条列举了四类不适用商品：消费者定作的商品、鲜活易腐的商品、在线下载或消费者拆封的音像制品及计算机软件等数字化商品、交付的报纸和期刊。</p>
                <div className="preview-cites"><span>[1] 第六条</span><span>[2] 第二十条</span></div>
              </div>
            </div>
          </div>
          <div className="auth-preview-flow">
            <span className="flow-step done"><i />意图路由</span>
            <span className="flow-line" />
            <span className="flow-step done"><i />知识检索</span>
            <span className="flow-line" />
            <span className="flow-step idle"><i />工单处理</span>
            <span className="flow-line" />
            <span className="flow-step done"><i />合规审查</span>
          </div>
        </div>
      </section>

      <section className="auth-form-panel">
        <form className="auth-form" onSubmit={submit}>
          <div className="auth-form-head">
            <h2>{registering ? '注册新账号' : '登录工作台'}</h2>
            <p>{registering ? '注册后即可使用客服对话、工单查询和售后自助处理，账号为普通用户权限。' : '使用你的账号登录。会话记录与草稿只属于当前账号。'}</p>
          </div>
          <label htmlFor="login-name">账号</label>
          <input id="login-name" name="username" autoComplete="username" autoCapitalize="none" spellCheck={false} required minLength={3} maxLength={64} value={name} onChange={e => setName(e.target.value)} disabled={busy} />
          {registering && <>
            <label htmlFor="display-name">显示名称</label>
            <input id="display-name" name="nickname" autoComplete="nickname" required maxLength={40} value={displayName} onChange={e => setDisplayName(e.target.value)} disabled={busy} />
          </>}
          <label htmlFor="login-password">密码</label>
          <input id="login-password" name="password" type="password" autoComplete={registering ? 'new-password' : 'current-password'} required minLength={registering ? options.min_password_length : undefined} maxLength={options.max_password_length} value={password} onChange={e => setPassword(e.target.value)} disabled={busy} />
          {registering && <>
            <label htmlFor="confirm-password">确认密码</label>
            <input id="confirm-password" name="confirm-password" type="password" autoComplete="new-password" required maxLength={options.max_password_length} value={confirmPassword} onChange={e => setConfirmPassword(e.target.value)} disabled={busy} />
            <p className="auth-field-hint">账号为 3–64 位小写字母、数字或 . _ -；密码至少 {options.min_password_length} 位。</p>
          </>}
          {error && <p className="auth-error" role="alert">{error}</p>}
          <button className="auth-submit" type="submit" disabled={busy || !name.trim() || !password || (registering && (!displayName.trim() || !confirmPassword))}>{busy ? (registering ? '正在注册…' : '正在验证…') : (registering ? '注册并登录' : '登录工作台')}<ArrowRight size={16} /></button>
          <div className="auth-form-foot">
            {options.registration_enabled || registering
              ? <button className="auth-switch" type="button" onClick={switchMode} disabled={busy}>{registering ? '已有账号？返回登录' : '没有账号？注册新账号'}</button>
              : <p className="auth-help">忘记密码或需要新账号，请联系本机管理员。</p>}
          </div>
        </form>
      </section>
    </div>

    <footer className="auth-footnote"><span aria-hidden="true" />会话留痕 · 审批保护 · 账号隔离</footer>
  </main>;
}
