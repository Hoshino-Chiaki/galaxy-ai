import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { ArrowLeft, ArrowUpRight, Camera, Check, ChevronRight, KeyRound, ListChecks, LoaderCircle, LogOut, Mail, MessageCircle, Megaphone, Moon, Pencil, Sun, UserRound, X } from 'lucide-react'
import { service } from '../service'
import { ExecutionDetailModal, ExecutionSidebarPanel } from './ExecutionStatus'
import { createCompletionTracker, processExecutionSnapshot, type TaskCompletionNotice, type WorkspaceNotice } from './taskCompletion'

type Props = {
  user: CurrentUser
  activeModule: string
  theme: ThemeMode
  onThemeChange: (theme: ThemeMode) => void
  onOpenChatHistory: () => void
  onOpenMessages: (kind: MessageKind) => void
  onTaskCompleted?: (notice: TaskCompletionNotice) => void
  onNotice: (notice: WorkspaceNotice) => void
  onProfileChange: (profile: PersonalProfile) => void
  onLogout: () => Promise<void>
  signingOut: boolean
}
type Draft = Pick<PersonalProfile, 'name' | 'phone' | 'avatar'>

function isAuthOrPermissionError(message: string): boolean {
  return /请先登录|登录已失效|没有访问权限|权限已失效|账号已切换/.test(message)
}

function formatBadgeCount(count: number): string {
  return count > 99 ? '99+' : String(count)
}

export default function PersonalCenter({ user, activeModule, theme, onThemeChange, onOpenChatHistory, onOpenMessages, onTaskCompleted, onNotice, onProfileChange, onLogout, signingOut }: Props) {
  const [usage, setUsage] = useState<{today:TokenUsage;month:TokenUsage;all:TokenUsage} | null>(null)
  const canChat = user.permissions.includes('ai:chat')
  const hasChatHistory = user.permissions.includes('collaboration:read')
  const [collaborationUnread, setCollaborationUnread] = useState(0)
  const notifyInbox = useCallback((destination: 'notice' | 'private' | 'request', id: string, version: number, updatedAt: number) => {
    const key = `galaxy-inbox-notified:${user.id}:${destination}`
    const dedupeKey = `${destination}:${id}:${version}`
    try {
      const previous = JSON.parse(localStorage.getItem(key) || 'null')
      if (previous && (updatedAt < previous.updatedAt || dedupeKey === previous.dedupeKey)) return
      localStorage.setItem(key, JSON.stringify({ updatedAt, dedupeKey }))
    } catch { /* The in-app toast still works if local storage is unavailable. */ }
    onNotice({ dedupeKey, destination, conversationId: destination === 'request' ? id : '', needsReview: false,
      title: { notice: '有新公告', private: '收到新私信', request: '需求会话有新消息' }[destination],
      body: '点击查看。' })
  }, [user.id, onNotice])
  useEffect(() => {
    if (!hasChatHistory) return
    let active = true
    function refresh() {
      service<{ unread: number; latest?: { id: string; last_sequence: number; updated_at: number } | null }>('collaboration.unread').then(value => {
        if (!active) return
        setCollaborationUnread(value.unread)
        if (value.latest) notifyInbox('request', value.latest.id, value.latest.last_sequence, value.latest.updated_at)
      }).catch(() => {})
    }
    refresh()
    const timer = window.setInterval(refresh, 18000)
    window.addEventListener('galaxy-collaboration-updated', refresh)
    return () => {
      active = false
      window.clearInterval(timer)
      window.removeEventListener('galaxy-collaboration-updated', refresh)
    }
  }, [hasChatHistory, user.id, notifyInbox])
  const inChatHistory = activeModule === 'collaboration-history' || activeModule === 'collaboration-conversation'
  const hasNoticeEntry = user.permissions.some(code => ['notice:read', 'notice:create', 'notice:update', 'notice:delete'].includes(code))
  const hasPrivateEntry = user.permissions.some(code => ['message:read', 'message:create'].includes(code))
  const [messageSummary, setMessageSummary] = useState<MessageCountsSummary | null>(null)
  const [executions, setExecutions] = useState<ExecutionListing | null>(null)
  const [selectedExecutionId, setSelectedExecutionId] = useState<string | null>(null)
  const [detailRequestId, setDetailRequestId] = useState<string | null>(null)
  const [connectionLost, setConnectionLost] = useState(false)
  const [cancellingId, setCancellingId] = useState<string | null>(null)
  const [cancelError, setCancelError] = useState('')
  const previousDisplay = useRef<'usage' | 'execution' | null>(null)
  const onTaskCompletedRef = useRef(onTaskCompleted)
  onTaskCompletedRef.current = onTaskCompleted

  useEffect(() => {
    setMessageSummary(null)
    if (!hasNoticeEntry && !hasPrivateEntry) return
    let active = true
    let inFlight = false
    let timer: ReturnType<typeof setTimeout> | null = null

    const clearTimer = () => {
      if (timer) { clearTimeout(timer); timer = null }
    }

    const scheduleNext = () => {
      clearTimer()
      if (active) {
        timer = setTimeout(() => { void loadSummary() }, 12000)
      }
    }

    const loadSummary = async () => {
      if (!active || inFlight) return
      inFlight = true
      clearTimer()
      try {
        const value = await service<MessageCountsSummary>('messages.summary')
        if (active) {
          setMessageSummary(value)
          for (const kind of ['notice', 'private'] as const) {
            const latest = value[kind].latest
            if (value[kind].enabled && latest) notifyInbox(kind, latest.id, latest.revision, latest.updated_at_ms)
          }
        }
      } catch (reason) {
        if (!active) return
        if (isAuthOrPermissionError((reason as Error).message || '')) {
          setMessageSummary(null)
          return
        }
      } finally {
        inFlight = false
        if (active) scheduleNext()
      }
    }

    const onVisibility = () => {
      if (document.visibilityState === 'visible') void loadSummary()
    }
    const onRefresh = () => { void loadSummary() }

    void loadSummary()
    document.addEventListener('visibilitychange', onVisibility)
    window.addEventListener('focus', onRefresh)
    window.addEventListener('galaxy-messages-refresh', onRefresh)
    return () => {
      active = false
      clearTimer()
      document.removeEventListener('visibilitychange', onVisibility)
      window.removeEventListener('focus', onRefresh)
      window.removeEventListener('galaxy-messages-refresh', onRefresh)
    }
  }, [user.id, hasNoticeEntry, hasPrivateEntry, notifyInbox])

  useEffect(() => {
    let valid = true, pending = false
    setUsage(null)
    const load = async () => {
      if (pending) return
      pending = true
      try { const value = await service<{today:TokenUsage;month:TokenUsage;all:TokenUsage}>('usage.mine'); if (valid) setUsage(value) }
      catch { /* Missing usage must not block profile management. */ }
      finally { pending = false }
    }
    void load(); window.addEventListener('galaxy-usage-updated', load)
    return () => { valid = false; window.removeEventListener('galaxy-usage-updated', load) }
  }, [user.id])

  useEffect(() => {
    setExecutions(null)
    setSelectedExecutionId(null)
    setDetailRequestId(null)
    setConnectionLost(false)
    setCancellingId(null)
    setCancelError('')
    previousDisplay.current = null
    if (!canChat) return

    let active = true
    let inFlight = false
    let queuedImmediate = false
    let timer: ReturnType<typeof setTimeout> | null = null
    const tracker = createCompletionTracker(user.id)

    const clearTimer = () => {
      if (timer) { clearTimeout(timer); timer = null }
    }

    const scheduleNext = (ms: number) => {
      clearTimer()
      if (active) timer = setTimeout(() => { void poll() }, ms)
    }

    const poll = async () => {
      if (!active) return
      if (inFlight) { queuedImmediate = true; return }
      inFlight = true
      clearTimer()
      let nextDelay = 4000
      try {
        const snapshot = await service<ExecutionListing>('executions.list', { limit: 10 })
        if (!active) return
        setConnectionLost(false)
        setExecutions(snapshot)
        setSelectedExecutionId(current =>
          snapshot.active.some(item => item.request_id === current) ? current : (snapshot.active[0]?.request_id ?? null)
        )
        const completedNotices = processExecutionSnapshot(tracker, snapshot)
        for (const item of completedNotices) {
          onTaskCompletedRef.current?.(item)
        }
        if (previousDisplay.current === 'execution' && snapshot.display === 'usage') {
          window.dispatchEvent(new Event('galaxy-usage-updated'))
        }
        previousDisplay.current = snapshot.display
        nextDelay = snapshot.display === 'execution' || snapshot.active.length > 0 ? 1000 : 4000
      } catch (reason) {
        if (!active) return
        const msg = (reason as Error).message || ''
        if (isAuthOrPermissionError(msg)) {
          setExecutions(null)
          setSelectedExecutionId(null)
          setDetailRequestId(null)
          setConnectionLost(false)
          previousDisplay.current = null
          window.dispatchEvent(new Event('galaxy:permissions-changed'))
          return
        }
        setConnectionLost(true)
        nextDelay = previousDisplay.current === 'execution' ? 1500 : 4000
      } finally {
        inFlight = false
        if (active) {
          if (queuedImmediate) { queuedImmediate = false; void poll() }
          else scheduleNext(nextDelay)
        }
      }
    }

    const triggerRefresh = () => { void poll() }
    void poll()
    window.addEventListener('galaxy-executions-refresh', triggerRefresh)
    return () => {
      active = false
      clearTimer()
      window.removeEventListener('galaxy-executions-refresh', triggerRefresh)
    }
  }, [user.id, canChat])

  async function cancelExecution(requestId: string) {
    if (cancellingId) return
    setCancellingId(requestId)
    setCancelError('')
    try {
      await service('chat.cancel', { request_id: requestId })
      window.dispatchEvent(new Event('galaxy-executions-refresh'))
    } catch (reason) {
      if (alive.current) setCancelError('停止请求未成功：' + (reason as Error).message)
    } finally {
      if (alive.current) setCancellingId(null)
    }
  }

  const [profile, setProfile] = useState<PersonalProfile | null>(null)
  const [mode, setMode] = useState<'overview' | 'edit' | 'password'>('overview')
  const [draft, setDraft] = useState<Draft>({ name: '', phone: '', avatar: null })
  const [passwords, setPasswords] = useState({ current: '', next: '', confirm: '' })
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [processing, setProcessing] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [retry, setRetry] = useState(0)
  const alive = useRef(true)
  const imageInput = useRef<HTMLInputElement>(null)
  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])
  useEffect(() => {
    let valid = true
    setLoading(true); setError('')
    void service<PersonalProfile>('profile.get').then(value => {
      if (valid) setProfile(value)
    }).catch(reason => { if (valid) setError((reason as Error).message) })
      .finally(() => { if (valid) setLoading(false) })
    return () => { valid = false }
  }, [user.id, retry])
  function changeMode(next: typeof mode) {
    setError(''); setNotice(''); setPasswords({ current: '', next: '', confirm: '' })
    if (next === 'edit' && profile) setDraft({ name: profile.name || user.username, phone: profile.phone, avatar: profile.avatar })
    setMode(next)
  }
  async function selectAvatar(file?: File) {
    if (!file) return
    if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type) || file.size > 5 * 1024 * 1024) {
      setError('请选择 5 MB 以内的 PNG、JPEG 或 WebP 图片。'); return
    }
    setProcessing(true)
    const source = URL.createObjectURL(file)
    try {
      const image = new Image(); image.src = source; await image.decode()
      const canvas = document.createElement('canvas'); canvas.width = 128; canvas.height = 128
      const size = Math.min(image.naturalWidth, image.naturalHeight)
      canvas.getContext('2d')!.drawImage(image, (image.naturalWidth - size) / 2, (image.naturalHeight - size) / 2, size, size, 0, 0, 128, 128)
      if (alive.current) { setDraft(value => ({ ...value, avatar: canvas.toDataURL('image/webp', .85) })); setError('') }
    } catch { if (alive.current) setError('图片无法读取，请换一张图片。') }
    finally { URL.revokeObjectURL(source); if (imageInput.current) imageInput.current.value = ''; if (alive.current) setProcessing(false) }
  }
  async function saveProfile(event: FormEvent) {
    event.preventDefault(); if (saving || processing) return
    setSaving(true); setError(''); setNotice('')
    try {
      const value = await service<PersonalProfile>('profile.save', draft)
      if (alive.current) { setProfile(value); onProfileChange(value); setMode('overview'); setNotice('个人资料已更新') }
    } catch (reason) { if (alive.current) setError((reason as Error).message) }
    finally { if (alive.current) setSaving(false) }
  }
  async function savePassword(event: FormEvent) {
    event.preventDefault(); if (saving) return
    if (passwords.next !== passwords.confirm) { setError('两次输入的新密码不一致。'); return }
    setSaving(true); setError(''); setNotice('')
    try {
      await service('profile.password', { current_password: passwords.current, new_password: passwords.next })
      if (alive.current) { setPasswords({ current: '', next: '', confirm: '' }); setMode('overview'); setNotice('密码已修改，其他登录会话已失效。') }
    } catch (reason) { if (alive.current) setError((reason as Error).message) }
    finally { if (alive.current) setSaving(false) }
  }
  const avatar = mode === 'edit' ? draft.avatar : profile?.avatar ?? user.avatar
  const name = profile?.name || user.name || user.username
  const busy = saving || processing
  const showExecution = canChat && executions?.display === 'execution' && executions.active.length > 0
  const noticeUnread = messageSummary?.notice.enabled ? messageSummary.notice.unread : 0
  const privateUnread = messageSummary?.private.enabled ? messageSummary.private.unread : 0
  return <aside className="personal-center" aria-label="个人中心">
    <div className="personal-scroll">
      <div className="personal-identity">
        <div className="personal-avatar">{avatar ? <img src={avatar} alt="个人头像" /> : <UserRound size={28} strokeWidth={1.3} />}</div>
        <strong title={name}>{name}</strong><span className="personal-role"><span />{user.role === 'admin' ? '管理员' : '员工'}</span>
      </div>
      {(hasNoticeEntry || hasPrivateEntry || hasChatHistory) && (
        <div className="personal-message-entries" data-count={Number(hasNoticeEntry) + Number(hasPrivateEntry) + Number(hasChatHistory)} aria-label="消息和聊天入口">
          {hasNoticeEntry && (
            <button
              type="button"
              className={`personal-message-btn${activeModule === 'messages-notice' ? ' active' : ''}`}
              aria-current={activeModule === 'messages-notice' ? 'page' : undefined}
              aria-label={noticeUnread > 0 ? `公告，${noticeUnread} 条未读` : '公告'}
              onClick={() => onOpenMessages('notice')}
            >
              <span className="personal-message-icon tone-notice"><Megaphone size={16} /></span>
              <span className="personal-message-label">公告</span>
              {noticeUnread > 0 && <span className="personal-message-badge">{formatBadgeCount(noticeUnread)}</span>}
            </button>
          )}
          {hasPrivateEntry && (
            <button
              type="button"
              className={`personal-message-btn${activeModule === 'messages-private' ? ' active' : ''}`}
              aria-current={activeModule === 'messages-private' ? 'page' : undefined}
              aria-label={privateUnread > 0 ? `私信，${privateUnread} 条未读` : '私信'}
              onClick={() => onOpenMessages('private')}
            >
              <span className="personal-message-icon tone-private"><Mail size={16} /></span>
              <span className="personal-message-label">私信</span>
              {privateUnread > 0 && <span className="personal-message-badge">{formatBadgeCount(privateUnread)}</span>}
            </button>
          )}
          {hasChatHistory && <button type="button"
            className={`personal-message-btn${inChatHistory ? ' active' : ''}`}
            aria-current={inChatHistory ? 'page' : undefined}
            aria-label={collaborationUnread ? `需求会话，${collaborationUnread} 个会话未读` : '需求会话'}
            onClick={onOpenChatHistory}>
            <span className="personal-message-icon tone-collaboration"><MessageCircle size={16} /></span>
            <span className="personal-message-label">需求会话</span>
            {collaborationUnread > 0 && <span className="personal-message-badge">{formatBadgeCount(collaborationUnread)}</span>}
          </button>}
        </div>
      )}
      {mode === 'overview' ? <>
        <div className="personal-section-heading"><span>账户资料</span><button type="button" className="personal-icon-button" title="编辑个人资料" aria-label="编辑个人资料" disabled={loading || !profile} onClick={() => changeMode('edit')}><Pencil size={14} /></button></div>
        {loading ? <div className="personal-loading" role="status"><LoaderCircle className="spin" size={16} />正在读取资料</div> : profile && <dl className="personal-details">
          {([['账户', profile.account], ['姓名', profile.name], ['手机', profile.phone], ['部门', profile.department], ['岗位', profile.job_title], ['在职状态', profile.employment_status === 'active' ? '在职' : '离职']] as const).map(([label, value]) => <div key={label}><dt>{label}</dt><dd title={value}>{value || '未填写'}</dd></div>)}
        </dl>}
        <div className="personal-actions"><button type="button" disabled={loading || !profile} onClick={() => changeMode('edit')}><Pencil size={15} /><span>编辑资料</span><ArrowUpRight size={14} /></button><button type="button" onClick={() => changeMode('password')}><KeyRound size={15} /><span>修改密码</span><ArrowUpRight size={14} /></button></div>
        <div className="personal-theme-row">
          <span>外观主题</span>
          <div className="theme-segmented" role="group" aria-label="切换浅色或深色模式">
            <button type="button" className={theme === 'light' ? 'active' : ''} aria-pressed={theme === 'light'} onClick={() => onThemeChange('light')}>
              <Sun size={13} aria-hidden="true" />
              <span>浅色</span>
            </button>
            <button type="button" className={theme === 'dark' ? 'active' : ''} aria-pressed={theme === 'dark'} onClick={() => onThemeChange('dark')}>
              <Moon size={13} aria-hidden="true" />
              <span>深色</span>
            </button>
          </div>
        </div>
      </> : <form className="personal-form" onSubmit={mode === 'edit' ? saveProfile : savePassword}>
        <div className="personal-form-heading"><button type="button" className="personal-icon-button" aria-label="返回个人资料" disabled={busy} onClick={() => changeMode('overview')}><ArrowLeft size={16} /></button><span>{mode === 'edit' ? '编辑资料' : '修改密码'}</span></div>
        {mode === 'edit' ? <>
          <div className="personal-avatar-actions"><input ref={imageInput} type="file" accept="image/png,image/jpeg,image/webp" hidden onChange={event => { void selectAvatar(event.target.files?.[0]) }} /><button type="button" disabled={busy} onClick={() => imageInput.current?.click()}><Camera size={14} />{processing ? '正在处理…' : '上传头像'}</button>{draft.avatar && <button type="button" className="personal-icon-button" title="移除头像" aria-label="移除头像" disabled={busy} onClick={() => setDraft(value => ({ ...value, avatar: null }))}><X size={14} /></button>}</div>
          <label><span>姓名</span><input name="name" autoComplete="name" required maxLength={80} disabled={busy} value={draft.name} onChange={event => setDraft({ ...draft, name: event.target.value })} /></label>
          <label><span>手机号</span><input name="phone" type="tel" autoComplete="tel" maxLength={32} disabled={busy} placeholder="填写手机号" value={draft.phone} onChange={event => setDraft({ ...draft, phone: event.target.value })} /></label>
        </> : <>
          <label><span>当前密码</span><input type="password" autoComplete="current-password" required maxLength={256} disabled={busy} value={passwords.current} onChange={event => setPasswords({ ...passwords, current: event.target.value })} /></label>
          <label><span>新密码</span><input type="password" autoComplete="new-password" required minLength={8} maxLength={256} disabled={busy} placeholder="至少 8 位" value={passwords.next} onChange={event => setPasswords({ ...passwords, next: event.target.value })} /></label>
          <label><span>确认新密码</span><input type="password" autoComplete="new-password" required minLength={8} maxLength={256} disabled={busy} value={passwords.confirm} onChange={event => setPasswords({ ...passwords, confirm: event.target.value })} /></label>
        </>}
        <button type="submit" className="personal-save" disabled={busy}>{saving ? <LoaderCircle size={15} className="spin" /> : <Check size={15} />}{saving ? '正在保存…' : '保存修改'}</button>
      </form>}
      {mode === 'overview' && (showExecution && executions ? (
        <ExecutionSidebarPanel
          listing={executions}
          connectionLost={connectionLost}
          selectedId={selectedExecutionId}
          onSelect={setSelectedExecutionId}
          onOpenDetail={setDetailRequestId}
          onCancel={cancelExecution}
          cancellingId={cancellingId}
          cancelError={cancelError}
        />
      ) : usage && (
        <div className="personal-usage">
          <span>我的 AI 用量 · Token</span>
          {([['today','今日'],['month','本月'],['all','累计']] as const).map(([key,label]) => <div key={key}><span>{label}</span><strong>{usage[key].unknown_requests ? '≥ ' : ''}{usage[key].total_tokens.toLocaleString()}</strong></div>)}
          <small>按账号统计，含桌面、微信、飞书和定时任务。</small>
          {connectionLost && <div className="execution-disconnect-banner" role="status"><span>状态连接中断，正在重试…</span></div>}
          {canChat && !!executions?.recent.length && (
            <button type="button" className="personal-recent-link" onClick={() => setDetailRequestId(executions.recent[0].request_id)}>
              <ListChecks size={13} />
              <span>最近一次执行记录</span>
              <ChevronRight size={13} />
            </button>
          )}
        </div>
      ))}
      {error && <div className="personal-feedback error" role="alert">{error}{!profile && mode === 'overview' && <button type="button" disabled={loading} onClick={() => setRetry(value => value + 1)}>重试</button>}</div>}
      {notice && <div className="personal-feedback success" role="status"><Check size={14} />{notice}</div>}
    </div>
    <footer className="personal-footer"><button type="button" disabled={signingOut || busy} onClick={() => { void onLogout() }}><LogOut size={16} /><span>{signingOut ? '正在退出…' : '退出登录'}</span></button></footer>
    {detailRequestId && <ExecutionDetailModal requestId={detailRequestId} onClose={() => setDetailRequestId(null)} onCancel={cancelExecution} cancellingId={cancellingId} />}
  </aside>
}
