import { useEffect, useRef, useState, type FormEvent } from 'react'
import { CheckCircle2, KeyRound, LoaderCircle, RefreshCw, Save, ShieldCheck, Smartphone, X } from 'lucide-react'
import { service } from './service'
import { deriveMeituanStatus, type ChannelCacheEntry, type MeituanSettingsData } from './channelStatus'

type Props = {
  prefetched?: ChannelCacheEntry<MeituanSettingsData>
  onDataChange?: (data: MeituanSettingsData) => void
}

const MAINLAND_PHONE_PATTERN = /^1[0-9]{10}$/

const normalizeLoginMethod = (value?: MeituanLoginMethod | null): MeituanLoginMethod =>
  value === 'sms' ? 'sms' : 'password'

const formatUnixSeconds = (value?: number | null) =>
  typeof value === 'number' && Number.isFinite(value) && value > 0
    ? new Date(value * 1000).toLocaleString('zh-CN', { hour12: false })
    : '尚未获取'

export default function MeituanSettings({ prefetched, onDataChange }: Props) {
  const [config, setConfig] = useState<MeituanSettingsData | null>(() => prefetched?.data ?? null)
  const [loginMethod, setLoginMethod] = useState<MeituanLoginMethod>(() => normalizeLoginMethod(prefetched?.data?.login_method))
  const [loginMethodDirty, setLoginMethodDirty] = useState(false)
  const [account, setAccount] = useState(() => prefetched?.data?.account ?? '')
  const [accountDirty, setAccountDirty] = useState(false)
  const [password, setPassword] = useState(() => prefetched?.data ? (prefetched.data.has_password ? '••••••••' : '') : '')
  const [passwordChanged, setPasswordChanged] = useState(false)
  const [saving, setSaving] = useState(false)
  const [savingOnly, setSavingOnly] = useState(false)
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [smsCode, setSmsCode] = useState('')
  const [blockedVerificationIds, setBlockedVerificationIds] = useState<string[]>([])
  const [nowMs, setNowMs] = useState(() => Date.now())
  const alive = useRef(false)
  const lastVerificationIdRef = useRef<string | null>(prefetched?.data?.verification?.id ?? null)
  const loginMethodDirtyRef = useRef(loginMethodDirty)
  const accountDirtyRef = useRef(accountDirty)
  const passwordChangedRef = useRef(passwordChanged)
  loginMethodDirtyRef.current = loginMethodDirty
  accountDirtyRef.current = accountDirty
  passwordChangedRef.current = passwordChanged

  const running = config?.job?.status === 'running'
  const verification = config?.verification ?? null
  const busy = saving || savingOnly || starting || running

  const savedLoginMethod = normalizeLoginMethod(config?.login_method)
  const loginMethodChanged = loginMethod !== savedLoginMethod
  const isSmsMethod = loginMethod === 'sms'
  const trimmedAccount = account.trim()
  const accountChanged = trimmedAccount !== (config?.account ?? '')
  const phoneValid = MAINLAND_PHONE_PATTERN.test(trimmedAccount)
  const accountValid = isSmsMethod ? phoneValid : trimmedAccount.length > 0
  const mustProvidePassword = !isSmsMethod && (!config?.has_password || accountChanged)
  const nextPassword = !isSmsMethod && passwordChanged ? password : ''
  const passwordReady = isSmsMethod || !mustProvidePassword || nextPassword.length > 0
  const canRefresh = Boolean(
    config?.configured
    && (savedLoginMethod === 'sms' ? Boolean(config.account) : config.has_password)
    && !loginMethodChanged
    && !accountChanged
    && !accountDirty
    && (savedLoginMethod === 'sms' || !passwordChanged),
  )

  const verificationExpiresMs =
    typeof verification?.expires_at === 'number' && Number.isFinite(verification.expires_at) && verification.expires_at > 0
      ? verification.expires_at * 1000
      : null
  const verificationExpired = Boolean(verification && verificationExpiresMs !== null && verificationExpiresMs <= nowMs)
  const verificationRemainingSec =
    verification && verificationExpiresMs !== null
      ? Math.max(0, Math.ceil((verificationExpiresMs - nowMs) / 1000))
      : null
  const verificationBlocked = Boolean(verification && blockedVerificationIds.includes(verification.id))

  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])

  useEffect(() => {
    const incoming = prefetched?.data
    if (!incoming) {
      if (!config && prefetched && !prefetched.loading && prefetched.error) setError(prefetched.error)
      return
    }
    setConfig(incoming)
    if (!loginMethodDirtyRef.current) setLoginMethod(normalizeLoginMethod(incoming.login_method))
    if (!accountDirtyRef.current) setAccount(incoming.account)
    if (!passwordChangedRef.current) setPassword(incoming.has_password ? '••••••••' : '')
    setError('')
  }, [prefetched?.data, prefetched?.updatedAt, prefetched?.loading, prefetched?.error])

  useEffect(() => {
    if (prefetched?.data || prefetched?.loading) return
    let valid = true
    void service<MeituanSettingsData>('meituan.settings').then(value => {
      if (!alive.current || !valid) return
      setConfig(value)
      if (!loginMethodDirtyRef.current) setLoginMethod(normalizeLoginMethod(value.login_method))
      if (!accountDirtyRef.current) setAccount(value.account)
      if (!passwordChangedRef.current) setPassword(value.has_password ? '••••••••' : '')
      onDataChange?.(value)
    }).catch(reason => {
      if (alive.current && valid) setError((reason as Error).message)
    })
    return () => { valid = false }
  }, [])

  useEffect(() => {
    const nextId = verification?.id ?? null
    if (lastVerificationIdRef.current !== nextId) {
      lastVerificationIdRef.current = nextId
      setSmsCode('')
    }
  }, [verification?.id])

  useEffect(() => {
    if (!verification || verificationExpiresMs === null) return
    setNowMs(Date.now())
    const timer = window.setInterval(() => {
      setNowMs(Date.now())
    }, 1000)
    return () => { window.clearInterval(timer) }
  }, [verification?.id, verificationExpiresMs])

  useEffect(() => {
    if (!running && !verification) return
    let stopped = false
    let inFlight = false
    const timer = window.setInterval(() => {
      if (inFlight) return
      inFlight = true
      void service<MeituanSettingsData>('meituan.settings').then(value => {
        if (!stopped && alive.current) {
          setConfig(value)
          if (!loginMethodDirtyRef.current) setLoginMethod(normalizeLoginMethod(value.login_method))
          if (!accountDirtyRef.current) setAccount(value.account)
          if (!passwordChangedRef.current) setPassword(value.has_password ? '••••••••' : '')
          setNowMs(Date.now())
          setError('')
          onDataChange?.(value)
        }
      }).catch(() => {
        if (!stopped && alive.current) setError('暂时无法读取登录进度，正在重试。')
      }).finally(() => { inFlight = false })
    }, 2000)
    return () => { stopped = true; window.clearInterval(timer) }
  }, [running, Boolean(verification), onDataChange])

  function applySettings(value: MeituanSettingsData, resetForm = false) {
    setConfig(value)
    setNowMs(Date.now())
    if (resetForm) {
      loginMethodDirtyRef.current = false
      accountDirtyRef.current = false
      passwordChangedRef.current = false
      setLoginMethod(normalizeLoginMethod(value.login_method))
      setLoginMethodDirty(false)
      setAccount(value.account)
      setAccountDirty(false)
      setPassword(value.has_password ? '••••••••' : '')
      setPasswordChanged(false)
    }
    onDataChange?.(value)
  }

  function selectLoginMethod(nextMethod: MeituanLoginMethod) {
    if (busy || nextMethod === loginMethod) return
    loginMethodDirtyRef.current = true
    setLoginMethod(nextMethod)
    setLoginMethodDirty(true)
    setNotice('')
    setError('')
  }

  function blockVerificationId(id: string | undefined) {
    if (!id) return
    setBlockedVerificationIds(prev => (prev.includes(id) ? prev : [...prev.slice(-19), id]))
  }

  async function connect(event: FormEvent) {
    event.preventDefault()
    if (busy || !config) return
    if (!trimmedAccount) {
      setError(isSmsMethod ? '请输入 11 位大陆手机号。' : '请输入美团闪购账号。')
      return
    }
    if (isSmsMethod && !phoneValid) {
      setError('短信验证码登录请输入 11 位大陆手机号。')
      return
    }
    if (!passwordReady) {
      setError('首次配置或更换账号必须填写密码，不支持空密码。')
      return
    }
    setSaving(true)
    setError('')
    setNotice('')
    try {
      const payload: MeituanSaveRequest = {
        login_method: loginMethod,
        account: trimmedAccount,
        ...(!isSmsMethod && nextPassword ? { password: nextPassword } : {}),
        prepare_login: true,
        interactive_verification: true,
        accept_terms: true,
      }
      const value = await service<MeituanSettingsData>('meituan.save', payload)
      if (alive.current) {
        applySettings(value, true)
      }
    } catch (reason) {
      if (alive.current) setError((reason as Error).message)
    } finally {
      if (alive.current) setSaving(false)
    }
  }

  async function saveOnly() {
    if (busy || !config) return
    if (!trimmedAccount) {
      setError(isSmsMethod ? '请输入 11 位大陆手机号。' : '请输入美团闪购账号。')
      return
    }
    if (isSmsMethod && !phoneValid) {
      setError('短信验证码登录请输入 11 位大陆手机号。')
      return
    }
    if (!passwordReady) {
      setError('首次配置或更换账号必须填写密码，不支持空密码。')
      return
    }
    setSavingOnly(true)
    setError('')
    setNotice('')
    try {
      const payload: MeituanSaveRequest = {
        login_method: loginMethod,
        account: trimmedAccount,
        ...(!isSmsMethod && nextPassword ? { password: nextPassword } : {}),
        prepare_login: false,
        interactive_verification: true,
        accept_terms: false,
      }
      const value = await service<MeituanSettingsData>('meituan.save', payload)
      if (alive.current) {
        applySettings(value, true)
        setNotice(isSmsMethod ? '美团闪购短信验证码登录配置已保存。' : '美团闪购账号配置已保存。')
      }
    } catch (reason) {
      if (alive.current) setError((reason as Error).message)
    } finally {
      if (alive.current) setSavingOnly(false)
    }
  }

  async function refresh() {
    if (busy || !config || !canRefresh) return
    setStarting(true)
    setError('')
    setNotice('')
    try {
      const payload: MeituanRefreshRequest = {
        interactive_verification: true,
        accept_terms: true,
      }
      const value = await service<MeituanSettingsData>('meituan.refresh', payload)
      if (alive.current) {
        applySettings(value)
      }
    } catch (reason) {
      if (alive.current) setError((reason as Error).message)
    } finally {
      if (alive.current) setStarting(false)
    }
  }

  async function submitVerification(kind: 'send' | 'code', code?: string) {
    if (!verification || starting || verificationExpired || verificationBlocked) return
    if (kind === 'code' && (!code || !/^[0-9]{6}$/.test(code))) return
    const targetId = verification.id
    setStarting(true)
    setError('')
    setNotice('')
    try {
      const payload: MeituanVerificationRequest =
        kind === 'code'
          ? { id: targetId, kind: 'code', code: code! }
          : { id: targetId, kind: 'send' }
      const next = await service<MeituanSettingsData>('meituan.verification', payload)
      if (alive.current) {
        blockVerificationId(targetId)
        setSmsCode('')
        applySettings(next)
      }
    } catch (reason) {
      if (alive.current) {
        setError((reason as Error).message)
        void service<MeituanSettingsData>('meituan.settings').then(latest => {
          if (alive.current) applySettings(latest)
        }).catch(() => {})
      }
    } finally {
      if (alive.current) setStarting(false)
    }
  }

  async function cancel() {
    if (starting) return
    blockVerificationId(verification?.id)
    setSmsCode('')
    setStarting(true)
    setError('')
    setNotice('')
    try {
      const value = await service<MeituanSettingsData>('meituan.cancel')
      if (alive.current) {
        applySettings(value)
      }
    } catch (reason) {
      if (alive.current) setError((reason as Error).message)
    } finally {
      if (alive.current) setStarting(false)
    }
  }

  const displayStatus = config ? deriveMeituanStatus(config, nowMs) : null
  const sessionExpiresMs =
    typeof config?.session?.expires_at === 'number' && Number.isFinite(config.session.expires_at) && config.session.expires_at > 0
      ? config.session.expires_at * 1000
      : null
  const sessionExpired = Boolean(config?.session?.expired || (sessionExpiresMs !== null && sessionExpiresMs <= nowMs))
  const badgeClass =
    displayStatus?.tone === 'connected'
      ? 'youzan-badge ready'
      : displayStatus?.tone === 'expired'
        ? 'youzan-badge expired'
        : displayStatus?.tone === 'pending'
          ? 'youzan-badge pending'
          : 'youzan-badge'

  return <div className="console-body youzan-settings meituan-settings">
    <div className="console-status-toolbar"><span className="console-status"><span className="status-dot" />个人账号</span></div>
    <div className="console-notification" role="status" aria-live="polite">
      {error ? <span className="console-error">{error}</span> : notice ? <span className="console-success"><CheckCircle2 size={14} />{notice}</span> : null}
    </div>
    {!config ? (
      <div className="console-empty"><LoaderCircle size={22} className="spin" /><p>{error ? '无法读取美团闪购配置' : '正在读取配置'}</p></div>
    ) : <>
      <form className="youzan-account-card" onSubmit={connect} aria-label="美团闪购登录">
        <div className="youzan-section-title">
          <span className="provider-symbol"><KeyRound size={18} /></span>
          <div>
            <h2>美团闪购账号</h2>
            <p>凭证保存在服务器，按当前用户独立管理，登录后可供 AI 查询和导出美团闪购经营数据。</p>
          </div>
        </div>
        <div className="meituan-method-switch" role="tablist" aria-label="美团闪购登录方式">
          <button
            type="button"
            role="tab"
            aria-selected={!isSmsMethod}
            disabled={busy}
            onClick={() => selectLoginMethod('password')}
          >
            <KeyRound size={14} />
            账号密码登录
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={isSmsMethod}
            disabled={busy}
            onClick={() => selectLoginMethod('sms')}
          >
            <Smartphone size={14} />
            短信验证码登录
          </button>
        </div>

        <div className={isSmsMethod ? 'console-form-grid meituan-sms-grid' : 'console-form-grid'}>
          <div className="console-field">
            <label htmlFor="meituan-account">
              {isSmsMethod ? '手机号' : '美团闪购账号'}
              {isSmsMethod && <span>11 位大陆手机号，无需密码</span>}
            </label>
            <input
              id="meituan-account"
              type={isSmsMethod ? 'tel' : 'text'}
              inputMode={isSmsMethod ? 'numeric' : undefined}
              autoComplete="off"
              spellCheck={false}
              maxLength={160}
              value={account}
              disabled={busy}
              required
              placeholder={isSmsMethod ? '请输入 11 位大陆手机号' : '登录手机号 / 商家账号'}
              onChange={event => {
                accountDirtyRef.current = true
                passwordChangedRef.current = true
                setAccount(event.target.value)
                setAccountDirty(true)
                setPassword('')
                setPasswordChanged(true)
                setNotice('')
                setError('')
              }}
            />
            {isSmsMethod && trimmedAccount.length > 0 && !phoneValid && (
              <span className="console-error console-field-hint">请输入 11 位大陆手机号（以 1 开头的 11 位数字）。</span>
            )}
          </div>
          {!isSmsMethod && (
            <div className="console-field">
              <label htmlFor="meituan-password">
                密码
                <span>
                  {!mustProvidePassword
                    ? (passwordChanged ? '留空将沿用已保存密码' : '已保存，不修改则沿用原密码')
                    : '必填，不支持空密码'}
                </span>
              </label>
              <input
                id="meituan-password"
                type="password"
                autoComplete="new-password"
                maxLength={256}
                value={password}
                disabled={busy}
                required={mustProvidePassword}
                placeholder={mustProvidePassword ? '请输入登录密码' : '留空沿用已保存密码'}
                onFocus={event => { if (!passwordChanged) event.currentTarget.select() }}
                onChange={event => {
                  passwordChangedRef.current = true
                  setPassword(event.target.value)
                  setPasswordChanged(true)
                  setNotice('')
                  setError('')
                }}
              />
            </div>
          )}
        </div>

        <div className="youzan-account-footer">
          <span>
            <ShieldCheck size={13} />
            {isSmsMethod ? '无需密码，连接或刷新时通过短信验证码登录' : '密码加密保存，不回显'}
          </span>
          <div className="meituan-actions">
            <button
              type="button"
              className="console-ghost"
              disabled={busy || !accountValid || !passwordReady}
              onClick={() => { void saveOnly() }}
            >
              {savingOnly ? <LoaderCircle size={14} className="spin" /> : <Save size={14} />}
              仅保存
            </button>
            {canRefresh && (
              <button
                type="button"
                className="console-ghost"
                disabled={busy}
                title={savedLoginMethod === 'sms' ? '使用已保存手机号通过短信验证码刷新美团闪购会话' : '使用已保存账号刷新美团闪购会话'}
                onClick={() => { void refresh() }}
              >
                {starting && !running ? <LoaderCircle size={14} className="spin" /> : <RefreshCw size={14} />}
                刷新会话
              </button>
            )}
            <button
              type="submit"
              className="console-primary"
              disabled={busy || !accountValid || !passwordReady}
            >
              {saving ? <LoaderCircle size={14} className="spin" /> : isSmsMethod ? <Smartphone size={14} /> : <KeyRound size={14} />}
              {config.connected ? '重新连接' : '连接美团闪购'}
            </button>
          </div>
        </div>
      </form>

      {verification && (
        <div className="youzan-account-card meituan-verification-card" key={verification.id}>
          <div className="meituan-verification-head">
            <h3>短信验证</h3>
            {verificationRemainingSec !== null && (
              <span className={'youzan-badge' + (verificationExpired ? ' expired' : ' pending')}>
                {verificationExpired ? '已过期' : `剩余 ${verificationRemainingSec} 秒`}
              </span>
            )}
          </div>

          {verificationExpired ? (
            <p className="console-section-description">当前验证步骤已过期，旧验证标识不可再提交；请等待状态更新或取消后重新发起连接。</p>
          ) : verification.kind === 'send' ? (
            <div className="meituan-verification-actions">
              <p className="console-section-description">请点击下方按钮发送短信验证码；如页面出现滑块验证，将由服务器自动处理。</p>
              <button
                type="button"
                className="console-primary"
                disabled={starting || verificationBlocked}
                onClick={() => { void submitVerification('send') }}
              >
                {starting ? <LoaderCircle size={14} className="spin" /> : null}
                发送验证码
              </button>
            </div>
          ) : (
            <form onSubmit={event => {
              event.preventDefault()
              if (/^[0-9]{6}$/.test(smsCode)) void submitVerification('code', smsCode)
            }}>
              <div className="console-field">
                <label htmlFor="meituan-sms-code">
                  {verification.rejected ? '验证码未通过，请重新输入 6 位短信验证码' : '请输入短信中的 6 位验证码'}
                </label>
                <input
                  id="meituan-sms-code"
                  autoComplete="one-time-code"
                  inputMode="numeric"
                  maxLength={6}
                  pattern="[0-9]{6}"
                  required
                  value={smsCode}
                  disabled={starting || verificationBlocked}
                  placeholder="6 位数字验证码"
                  onChange={event => setSmsCode(event.target.value.replace(/[^0-9]/g, '').slice(0, 6))}
                />
                {verification.rejected && <span className="console-error console-field-hint">上次输入的验证码未通过，已清空旧输入，请重新填写。</span>}
              </div>
              <button
                type="submit"
                className="console-primary"
                disabled={starting || verificationBlocked || smsCode.length !== 6}
              >
                {starting ? <LoaderCircle size={14} className="spin" /> : null}
                提交验证码
              </button>
            </form>
          )}
        </div>
      )}

      {config.job?.status && (
        <div className={`youzan-job ${config.job.status}`} role="status" aria-live="polite">
          <span>
            {running
              ? <LoaderCircle size={15} className="spin" />
              : config.job.status === 'success'
                ? <CheckCircle2 size={15} />
                : <X size={15} />}
          </span>
          <div>
            <p>{config.job.message || (running ? '正在登录美团闪购商家后台…' : config.job.status === 'success' ? '美团闪购登录完成。' : '美团闪购登录失败。')}</p>
            <small>
              {running
                ? (verification
                  ? '请在上方完成短信验证，滑块等页面流程由服务器处理。'
                  : `正在由服务器处理${config.job.started_at ? ` · 开始于 ${formatUnixSeconds(config.job.started_at)}` : ''}。`)
                : `完成于 ${formatUnixSeconds(config.job.finished_at)}`}
            </small>
          </div>
          {running && (
            <button type="button" className="console-ghost" disabled={starting} onClick={() => { void cancel() }}>
              取消
            </button>
          )}
        </div>
      )}

      <section className="console-section meituan-session-section" aria-label="美团闪购会话状态">
        <div className="console-section-heading">
          <h2>会话状态</h2>
          <span className={badgeClass}>{displayStatus?.label ?? '未连接'}</span>
        </div>
        <div className="youzan-account-card meituan-session-card">
          <dl className="feishu-identity meituan-session-grid">
            <div>
              <dt>配置账号</dt>
              <dd>{config.account || '尚未配置'}</dd>
            </div>
            <div>
              <dt>登录方式</dt>
              <dd>{config.configured ? (savedLoginMethod === 'sms' ? '短信验证码登录' : '账号密码登录') : '尚未配置'}</dd>
            </div>
            <div>
              <dt>会话凭证</dt>
              <dd>{config.session?.present ? (sessionExpired ? '已过期' : '已获取') : '未获取'}</dd>
            </div>
            <div>
              <dt>最近登录成功</dt>
              <dd>{formatUnixSeconds(config.last_login_at)}</dd>
            </div>
            <div>
              <dt>会话更新时间</dt>
              <dd>{formatUnixSeconds(config.session?.updated_at)}</dd>
            </div>
            <div>
              <dt>会话到期时间</dt>
              <dd>{config.session?.expires_at ? formatUnixSeconds(config.session.expires_at) : (config.session?.present ? '以商家后台会话为准' : '尚未获取')}</dd>
            </div>
          </dl>
          {config.connected && !sessionExpired && config.job?.status === 'failed' && (
            <p className="console-section-description meituan-preserved-note">
              上次刷新未成功，已保留原有登录会话；请根据上方任务提示调整后重试。
            </p>
          )}
        </div>
      </section>

      <p className="youzan-footnote">
        登录成功后，支持通过 AI 查询今日及历史经营数据，以及进行交易导出与订单商品明细导出（由 AI 直接调用，无需在此页面操作）。只有最终商家后台会话确认成功后才会显示为已连接；刷新失败不会覆盖已保存的凭证。
      </p>
    </>}
  </div>
}
