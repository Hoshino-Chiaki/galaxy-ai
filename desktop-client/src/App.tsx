import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ArrowRight, BarChart3, Check, Eye, EyeOff, Link2, LoaderCircle,
  LockKeyhole, Maximize2, Minus, Moon, Sparkles, Sun, TrendingUp, UserRound, X, Zap } from 'lucide-react'
import Workspace from './Workspace'
import { applyTheme, normalizeTheme, readStoredTheme } from './theme'

const preferenceKey = 'xingxu.login.preferences.v1'

async function readPreferences(): Promise<LoginPreferences> {
  if (window.desktop) return window.desktop.preferences.read()
  try {
    const stored = JSON.parse(localStorage.getItem(preferenceKey) || '{}')
    return {
      remember: stored.remember === true,
      account: stored.remember === true && typeof stored.account === 'string' ? stored.account : '',
      theme: stored.theme === 'dark' || stored.theme === 'light' ? stored.theme : readStoredTheme(),
    }
  } catch { return { remember: false, account: '', theme: readStoredTheme() } }
}

async function writePreferences(value: LoginPreferences) {
  const preferences: LoginPreferences = {
    remember: value.remember,
    account: value.remember ? value.account.trim() : '',
    ...(value.theme ? { theme: normalizeTheme(value.theme) } : {}),
  }
  if (window.desktop) return window.desktop.preferences.write(preferences)
  localStorage.setItem(preferenceKey, JSON.stringify(preferences))
}

const brandPillars = [
  { icon: Link2, title: '连接业务', desc: '打通有赞、聚水潭、飞书与管家婆' },
  { icon: BarChart3, title: '洞察经营', desc: '看清全局数据，及时发现门店机会' },
  { icon: Zap, title: '智能执行', desc: '生成任务、协同分配、高效推动落地' },
  { icon: TrendingUp, title: '持续增长', desc: '从客户、门店、员工到利润稳步提升' },
] as const

export default function App() {
  const [account, setAccount] = useState('')
  const [password, setPassword] = useState('')
  const [remember, setRemember] = useState(false)
  const [theme, setTheme] = useState<ThemeMode>(() => readStoredTheme())
  const [ready, setReady] = useState(false)
  const [session, setSession] = useState<Session | null>(null)
  const [showPassword, setShowPassword] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  const [fieldError, setFieldError] = useState<'account' | 'password' | null>(null)
  const accountRef = useRef<HTMLInputElement>(null)
  const passwordRef = useRef<HTMLInputElement>(null)
  const mounted = useRef(true)

  function handleThemeChange(next: ThemeMode) {
    const normalized = normalizeTheme(next)
    setTheme(normalized)
    applyTheme(normalized)
    if (ready) {
      void writePreferences({ account, remember, theme: normalized }).catch(() => {})
    }
  }

  useEffect(() => {
    applyTheme(theme)
  }, [theme])

  useEffect(() => {
    mounted.current = true
    async function initialize() {
      try {
        const value = await readPreferences()
        if (mounted.current) {
          setAccount(value.account)
          setRemember(value.remember)
          if (value.theme === 'dark' || value.theme === 'light') {
            setTheme(value.theme)
            applyTheme(value.theme)
          }
        }
        if (window.desktop) {
          const result = await window.desktop.auth.current()
          if (mounted.current) {
            if (result.ok) setSession(result.data)
            else setError(result.message)
          }
        }
      } catch { if (mounted.current) setError('无法恢复登录，请稍后重试。') }
      finally { if (mounted.current) setReady(true) }
    }
    void initialize()
    return () => { mounted.current = false }
  }, [])

  useEffect(() => {
    if (!session?.user.id || !window.desktop) return
    let valid = true
    async function refreshPermissions() {
      try {
        const result = await window.desktop!.auth.current()
        if (valid && result.ok) setSession(result.data)
      } catch { /* A network failure does not discard a valid local session. */ }
    }
    const timer = setInterval(() => { void refreshPermissions() }, 30000)
    const refresh = () => { void refreshPermissions() }
    window.addEventListener('galaxy:permissions-changed', refresh)
    window.addEventListener('focus', refresh)
    return () => { valid = false; clearInterval(timer); window.removeEventListener('galaxy:permissions-changed', refresh); window.removeEventListener('focus', refresh) }
  }, [session?.user.id])

  useEffect(() => {
    if (!ready) return
    const timeout = setTimeout(() => {
      writePreferences({ account, remember, theme }).catch(() => {
        if (mounted.current) setError('无法保存登录偏好，请检查本地存储权限。')
      })
    }, 250)
    return () => clearTimeout(timeout)
  }, [account, remember, theme, ready])

  const userId = session?.user.id
  useEffect(() => {
    if (!userId || !window.desktop) return
    let active = true
    async function revalidate() {
      const result = await window.desktop!.auth.current().catch(() => null)
      if (active && result?.ok) {
        setSession(result.data)
        if (!result.data) setError('登录已失效，请重新登录。')
      }
    }
    const interval = setInterval(() => { void revalidate() }, 60000)
    window.addEventListener('focus', revalidate)
    return () => { active = false; clearInterval(interval); window.removeEventListener('focus', revalidate) }
  }, [userId])

  useEffect(() => {
    document.title = session ? '挚 AI' : '挚 AI · 登录'
  }, [userId])

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (submitting || !ready) return
    setError(''); setFieldError(null)
    if (!account.trim()) {
      setFieldError('account'); setError('请输入账号。'); accountRef.current?.focus(); return
    }
    if (!password) {
      setFieldError('password'); setError('请输入密码。'); passwordRef.current?.focus(); return
    }
    setSubmitting(true)
    try {
      await writePreferences({ account, remember, theme })
      if (!window.desktop) { setError('请在 Windows 客户端中登录。'); return }
      const result = await window.desktop.auth.login({ username: account.trim(), password, remember })
      if (result.ok && result.data) { setSession(result.data); setPassword(''); setShowPassword(false) }
      else if (!result.ok) setError(result.message)
    } catch { setError('无法连接登录服务，请稍后再试。') }
    finally { if (mounted.current) setSubmitting(false) }
  }

  async function logout() {
    if (!window.desktop || submitting) return
    setSubmitting(true); setError('')
    try {
      const result = await window.desktop.auth.logout()
      if (result.ok) { setSession(null); setPassword(''); setShowPassword(false) }
      else setError(result.message)
    } catch { setError('退出失败，请稍后重试。') }
    finally { if (mounted.current) setSubmitting(false) }
  }

  return <div className={`app-shell${session ? ' authenticated' : ''}`}>
    <header className="titlebar">
      {window.desktop && <div className="window-controls">
        <button type="button" aria-label="最小化" onClick={() => window.desktop?.minimize()}><Minus size={15} /></button>
        <button type="button" aria-label="最大化或还原" onClick={() => window.desktop?.maximize()}><Maximize2 size={12} /></button>
        <button type="button" className="window-close" aria-label="关闭窗口" onClick={() => window.desktop?.close()}><X size={16} /></button>
      </div>}
    </header>

    {session ? <Workspace key={session.user.id} user={session.user} theme={theme} onThemeChange={handleThemeChange} onLogout={logout} signingOut={submitting} error={error} onProfileChange={profile => setSession(current => current ? { ...current, user: { ...current.user, name: profile.name, avatar: profile.avatar } } : current)} /> : <div className="page">
      <main className="login-layout">
        <section className="login-showcase" aria-label="品牌介绍">
          <div className="login-showcase-top">
            <div className="login-brand-lockup">
              <img src="./brand/brand-mark-z.png" alt="" />
              <div><strong>挚 AI</strong><span>ZHI AI</span></div>
            </div>
            <span className="login-category"><Sparkles size={13} />连锁企业 AI 经营操作系统</span>
            <h2>让每一家门店，<br />都拥有智能经营伙伴。</h2>
          </div>

          <div className="login-pillars">
            {brandPillars.map(({ icon: Icon, title, desc }) => (
              <div className="login-pillar" key={title}>
                <span className="login-pillar-icon" aria-hidden="true"><Icon size={16} /></span>
                <div>
                  <strong>{title}</strong>
                  <span>{desc}</span>
                </div>
              </div>
            ))}
          </div>

          <div className="login-assistant-preview">
            <img src="./brand/assistant-avatar.png" alt="小挚" />
            <div>
              <strong>员工助手 · 小挚</strong>
              <span>“小挚，帮我查看今天各门店的经营情况，并给出重点行动建议。”</span>
            </div>
          </div>
        </section>

        <section className="login-form-stage" aria-labelledby="login-heading">
          <div className="login-card">
            <div className="login-card-topbar">
              <div className="login-card-header">
                <img className="login-card-mark" src="./brand/app-icon.png" alt="" />
                <div>
                  <h1 id="login-heading">欢迎登录挚 AI</h1>
                  <p>请使用公司分配的员工账号与密码登录工作台</p>
                </div>
              </div>
              <button
                type="button"
                className="login-theme-toggle"
                aria-label={theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'}
                aria-pressed={theme === 'dark'}
                title={theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'}
                onClick={() => handleThemeChange(theme === 'dark' ? 'light' : 'dark')}
              >
                {theme === 'dark' ? <Sun size={15} /> : <Moon size={15} />}
                <span>{theme === 'dark' ? '浅色' : '深色'}</span>
              </button>
            </div>

            <form onSubmit={submit} noValidate>
              <div className="field-group">
                <label className="field-label" htmlFor="account">员工账号</label>
                <div className={`input-wrap ${fieldError === 'account' ? 'invalid' : ''}`}>
                  <UserRound size={18} strokeWidth={1.7} />
                  <input ref={accountRef} id="account" name="account" autoComplete="username" placeholder="请输入员工账号"
                    value={account} maxLength={160} disabled={!ready || submitting} aria-invalid={fieldError === 'account'}
                    aria-describedby={error ? 'login-feedback' : undefined}
                    onChange={e => { setAccount(e.target.value); setError(''); setFieldError(null) }} />
                </div>
              </div>

              <div className="field-group">
                <label className="field-label" htmlFor="password">登录密码</label>
                <div className={`input-wrap ${fieldError === 'password' ? 'invalid' : ''}`}>
                  <LockKeyhole size={18} strokeWidth={1.7} />
                  <input ref={passwordRef} id="password" name="password" type={showPassword ? 'text' : 'password'} autoComplete="current-password"
                    placeholder="请输入登录密码" value={password} maxLength={256} disabled={submitting}
                    aria-invalid={fieldError === 'password'} aria-describedby={error ? 'login-feedback' : undefined}
                    onChange={e => { setPassword(e.target.value); setError(''); setFieldError(null) }} />
                  <button type="button" className="show-password" aria-label={showPassword ? '隐藏密码' : '显示密码'}
                    aria-pressed={showPassword} onClick={() => setShowPassword(value => !value)}>
                    {showPassword ? <EyeOff size={18} /> : <Eye size={18} />}
                  </button>
                </div>
              </div>

              <div className="form-options">
                <label className="remember">
                  <input type="checkbox" name="remember" checked={remember} disabled={!ready || submitting}
                    onChange={e => setRemember(e.target.checked)} />
                  <span className="checkbox-mark"><Check size={12} strokeWidth={3} /></span>
                  <span>记住登录账号</span>
                </label>
              </div>

              <button className="login-button" type="submit" disabled={submitting || !ready}>
                <span>{submitting ? '正在连接工作台…' : '登 录'}</span>
                {submitting ? <LoaderCircle className="spin" size={18} /> : <ArrowRight size={18} />}
              </button>

              <div id="login-feedback" className="feedback" role="status" aria-live="polite">{error}</div>
            </form>
          </div>
        </section>
      </main>
    </div>}
  </div>
}
