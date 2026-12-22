import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { Headphones, ArrowRight, ShieldCheck, ClipboardCheck, GitBranch, Eye, EyeOff, Sparkles } from 'lucide-react';
import App from './App';
import AgentAvatar from './ui/AgentAvatar';
import { motionAllowed, pauseMotion, pressFeedback, queryTargets, revealElements, type MotionHandle } from './ui/motion';
import { authOptions, loginAccount, registerAccount, restoreAuthentication, type AuthOptions, type User } from './auth';
import { workspaceKey } from './workspace';
import './auth.css';

const DEFAULT_OPTIONS: AuthOptions = { registration_enabled: false, min_password_length: 12, max_password_length: 128 };
const DEMO_TASKS = [
  { label: '退货规则问答', question: '哪些商品不适用七日无理由退货？请说明资料来源。' },
  { label: '查订单与退款资格', question: '请帮我核对我的订单和退款申请条件。' },
  { label: '查看在办工单', question: '我有哪些在办工单？' },
];
const ACCOUNT_PATTERN = /^[a-z0-9][a-z0-9._-]{2,63}$/;

function randomToken(length: number) {
  const bytes = new Uint8Array(Math.ceil(length / 2));
  if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') crypto.getRandomValues(bytes);
  else for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
  return [...bytes].map(byte => byte.toString(16).padStart(2, '0')).join('').slice(0, length);
}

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
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirm, setShowConfirm] = useState(false);
  const [pendingQuestion, setPendingQuestion] = useState('');
  const [options, setOptions] = useState<AuthOptions>(DEFAULT_OPTIONS);
  const [optionsState, setOptionsState] = useState<'loading' | 'ready' | 'error'>('loading');
  const pageRef = useRef<HTMLElement>(null);
  const loadOptions = useCallback(() => {
    setOptionsState('loading');
    void authOptions().then(value => { setOptions(value); setOptionsState('ready'); })
      .catch(() => setOptionsState('error'));
  }, []);
  useEffect(() => {
    let alive = true;
    void restoreAuthentication().then(result => { if (alive) setUser(result?.user || null); })
      .catch(() => { if (alive) setError('暂时无法连接登录服务，请检查网络后重试。'); })
      .finally(() => { if (alive) setChecking(false); });
    void authOptions().then(value => { if (alive) { setOptions(value); setOptionsState('ready'); } })
      .catch(() => { if (alive) setOptionsState('error'); });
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
  useEffect(() => {
    if (checking || user) return;
    const root = pageRef.current;
    if (!root || !motionAllowed()) return;
    const handles: MotionHandle[] = [];
    const play = (targets: ReturnType<typeof queryTargets>, options: Parameters<typeof revealElements>[1]) => {
      const animation = revealElements(targets, options);
      if (animation) handles.push(animation);
    };
    play(queryTargets(root, '.auth-brand, .auth-copy'), { y: 10, duration: 360, stagger: 60 });
    play(queryTargets(root, '.auth-points li'), { y: 6, duration: 300, stagger: 50, delay: 120 });
    play(queryTargets(root, '.auth-preview'), { x: 10, y: 0, duration: 420, delay: 100 });
    play(queryTargets(root, '.auth-preview-body > *'), { y: 6, duration: 300, stagger: 70, delay: 200 });
    play(queryTargets(root, '.preview-cites span, .flow-step'), { y: 4, duration: 260, stagger: 45, delay: 300 });
    play(queryTargets(root, '.auth-form-panel'), { y: 12, duration: 400, delay: 140 });
    return () => { handles.forEach(pauseMotion); };
  }, [checking, user]);
  useEffect(() => {
    if (checking || user || mode !== 'login' || optionsState !== 'ready' || !options.registration_enabled) return;
    const root = pageRef.current;
    if (!root || !motionAllowed()) return;
    const handles: MotionHandle[] = [];
    const push = (animation: MotionHandle | undefined) => { if (animation) handles.push(animation); };
    push(revealElements(queryTargets(root, '.auth-demo-button'), { y: 6, duration: 300, delay: 220 }));
    push(revealElements(queryTargets(root, '.auth-demo-tasks button'), { y: 4, duration: 260, stagger: 50, delay: 280 }));
    return () => { handles.forEach(pauseMotion); };
  }, [checking, user, mode, optionsState, options.registration_enabled]);
  function switchMode() {
    setMode(current => current === 'login' ? 'register' : 'login');
    setError(''); setPassword(''); setConfirmPassword(''); setShowPassword(false); setShowConfirm(false);
  }
  async function startDemo(question?: string) {
    if (busy) return;
    setError('');
    setBusy(true);
    const loginName = `demo-${randomToken(8)}`;
    const demoPassword = `Demo-${randomToken(12)}`;
    try {
      await registerAccount(loginName, demoPassword, '体验用户');
      const demoUser = await loginAccount(loginName, demoPassword);
      setPendingQuestion(question || '');
      setUser(demoUser);
      setPassword(''); setConfirmPassword('');
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : '体验账号创建失败，请稍后重试或手动注册。');
    } finally { setBusy(false); }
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
      } catch (failure) {
        setError(failure instanceof Error ? failure.message : '注册未完成，请重试。');
        setBusy(false);
        return;
      }
      try {
        setUser(await loginAccount(name.trim(), password));
        setPassword(''); setConfirmPassword('');
      } catch {
        setMode('login'); setPassword(''); setConfirmPassword('');
        setError('账号已创建成功，自动登录失败，请使用刚设置的密码登录。');
      } finally { setBusy(false); }
      return;
    }
    setBusy(true); setError('');
    try { setUser(await loginAccount(name.trim(), password)); setPassword(''); }
    catch (failure) { setError(failure instanceof Error ? failure.message : '登录未完成，请重试。'); }
    finally { setBusy(false); }
  }
  if (checking) return <main className="auth-loading" role="status">正在恢复登录会话…</main>;
  if (user) return <App key={user.id} user={user} initialQuestion={pendingQuestion} />;
  const registering = mode === 'register';
  const accountHint = registering && name.trim() && !ACCOUNT_PATTERN.test(name.trim()) ? '账号需为 3–64 位小写字母、数字或 . _ -，且以字母或数字开头。' : '';
  const passwordTooShort = registering && password.length > 0 && password.length < options.min_password_length;
  const passwordMismatch = registering && confirmPassword.length > 0 && password !== confirmPassword;
  return <main className="auth-page" ref={pageRef}>
    <header className="auth-topbar">
      <div className="auth-brand">
        <span><Headphones size={18} /></span>
        <div><strong>售后协作台</strong><small>多 Agent 客服工作台</small></div>
      </div>
    </header>

    <div className="auth-layout">
      <section className="auth-showcase" aria-label="智能客服工作台">
        <div className="auth-copy">
          <span className="auth-kicker"><i aria-hidden="true" />售后服务工作台</span>
          <h1>政策问答、工单办理，<br /><span className="auth-title-accent">全程可追溯</span></h1>
          <p>政策答复可查看引用依据，办理进度可追踪；办理类操作需经确认与审批。</p>
          <ul className="auth-points">
            <li><ShieldCheck size={15} aria-hidden="true" />引用可溯源</li>
            <li><ClipboardCheck size={15} aria-hidden="true" />办理需确认</li>
            <li><GitBranch size={15} aria-hidden="true" />过程可追溯</li>
          </ul>
        </div>
        <div className="auth-preview" aria-hidden="true">
          <div className="auth-preview-bar">
            <span className="preview-dots"><i /><i /><i /></span>
            <strong>客服对话</strong>
            <span className="preview-status"><i />对话示例</span>
          </div>
          <div className="auth-preview-body">
            <div className="preview-q">哪些商品不适用七日无理由退货？</div>
            <div className="preview-a">
              <AgentAvatar size={26} />
              <div className="preview-a-copy">
                <strong>智能客服<em>知识答复</em></strong>
                <p>第六条列举了四类不适用商品，详见引用原文。</p>
                <div className="preview-cites"><span>[1] 第六条</span><span>[2] 第二十条</span></div>
              </div>
            </div>
          </div>
          <div className="auth-preview-flow">
            <span className="flow-step done"><i />理解问题</span>
            <span className="flow-line" />
            <span className="flow-step done"><i />检索知识</span>
            <span className="flow-line" />
            <span className="flow-step done"><i />安全审查</span>
          </div>
        </div>
      </section>

      <section className="auth-form-panel">
        <form className="auth-form" onSubmit={submit}>
          <div className="auth-form-head">
            <h2>{registering ? '注册新账号' : '登录工作台'}</h2>
            <p>{registering ? '注册后即可使用客服对话、工单查询与售后自助处理。' : '使用你的账号登录，或先体验演示账号。'}</p>
          </div>
          {!registering && optionsState === 'ready' && options.registration_enabled && <div className="auth-demo" aria-label="访客体验入口">
            <button className="auth-demo-button" type="button" onClick={() => void startDemo()} disabled={busy}>
              <Sparkles size={16} aria-hidden="true" />{busy ? '正在创建体验账号…' : '一键体验演示账号'}
            </button>
            <p className="auth-demo-note">自动创建体验账号，并生成 6 笔合成演示订单和 2 张示例工单，仅用于演示。</p>
            <div className="auth-demo-tasks" role="group" aria-label="示例体验任务">
              {DEMO_TASKS.map(task => <button key={task.label} type="button" disabled={busy} onClick={() => void startDemo(task.question)}>{task.label}</button>)}
            </div>
          </div>}
          <label htmlFor="login-name">账号</label>
          <input id="login-name" name="username" autoComplete="username" autoCapitalize="none" spellCheck={false} required minLength={3} maxLength={64} value={name} onChange={e => setName(e.target.value)} disabled={busy} aria-invalid={!!accountHint} aria-describedby={accountHint ? 'account-hint' : undefined} />
          {accountHint && <p className="auth-field-hint auth-field-error" id="account-hint">{accountHint}</p>}
          {registering && <>
            <label htmlFor="display-name">显示名称</label>
            <input id="display-name" name="nickname" autoComplete="nickname" required maxLength={40} value={displayName} onChange={e => setDisplayName(e.target.value)} disabled={busy} />
          </>}
          <label htmlFor="login-password">密码</label>
          <div className="auth-password">
            <input id="login-password" name="password" type={showPassword ? 'text' : 'password'} autoComplete={registering ? 'new-password' : 'current-password'} required minLength={registering ? options.min_password_length : undefined} maxLength={options.max_password_length} value={password} onChange={e => setPassword(e.target.value)} disabled={busy} aria-invalid={passwordTooShort} aria-describedby={registering ? 'password-hint' : undefined} />
            <button type="button" className="auth-password-toggle" aria-label={showPassword ? '隐藏密码' : '显示密码'} aria-pressed={showPassword} onClick={() => setShowPassword(value => !value)} disabled={busy}>{showPassword ? <EyeOff size={16} aria-hidden="true" /> : <Eye size={16} aria-hidden="true" />}</button>
          </div>
          {registering && <>
            <label htmlFor="confirm-password">确认密码</label>
            <div className="auth-password">
              <input id="confirm-password" name="confirm-password" type={showConfirm ? 'text' : 'password'} autoComplete="new-password" required maxLength={options.max_password_length} value={confirmPassword} onChange={e => setConfirmPassword(e.target.value)} disabled={busy} aria-invalid={passwordMismatch} aria-describedby="password-hint" />
              <button type="button" className="auth-password-toggle" aria-label={showConfirm ? '隐藏确认密码' : '显示确认密码'} aria-pressed={showConfirm} onClick={() => setShowConfirm(value => !value)} disabled={busy}>{showConfirm ? <EyeOff size={16} aria-hidden="true" /> : <Eye size={16} aria-hidden="true" />}</button>
            </div>
            <p className={`auth-field-hint ${passwordTooShort || passwordMismatch ? 'auth-field-error' : ''}`} id="password-hint">
              账号 3–64 位小写字母、数字或 . _ -；密码至少 {options.min_password_length} 位，建议包含字母与数字。
              {passwordMismatch ? ' 两次输入的密码不一致。' : passwordTooShort ? ` 还差 ${options.min_password_length - password.length} 位。` : ''}
            </p>
          </>}
          {error && <p className="auth-error" role="alert">{error}</p>}
          <button className="auth-submit" type="submit" onPointerDown={pressFeedback} disabled={busy || !name.trim() || !password || (registering && (!displayName.trim() || !confirmPassword))}>{busy ? (registering ? '正在注册…' : '正在验证…') : (registering ? '注册并登录' : '登录工作台')}<ArrowRight size={16} /></button>
          <div className="auth-form-foot">
            {registering ? <button className="auth-switch" type="button" onClick={switchMode} disabled={busy}>已有账号？返回登录</button>
              : optionsState === 'loading' ? <p className="auth-help">正在读取注册配置…</p>
              : optionsState === 'error' ? <p className="auth-options-error" role="status">暂时无法读取注册配置。<button type="button" onClick={loadOptions}>重试</button></p>
              : options.registration_enabled ? <button className="auth-switch" type="button" onClick={switchMode} disabled={busy}>没有账号？注册新账号</button>
              : <p className="auth-help">当前未开放自助注册，请使用已有账号登录，或联系演示站管理员。</p>}
          </div>
        </form>
      </section>
    </div>
  </main>;
}
