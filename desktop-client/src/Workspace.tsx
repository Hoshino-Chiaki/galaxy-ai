import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AlertTriangle, CalendarClock, Building2, CheckCircle2, ChevronDown, Cpu, Info, Layers, TerminalSquare, Users, Link2, SlidersHorizontal, FolderOpen, HardDrive, Download, X, PanelsTopLeft } from 'lucide-react'
import AiWorkspace from './AiWorkspace'
import AdminConsole from './AdminConsole'
import YouzanSettingsPanel from './YouzanSettings'
import GuanjiaSettings from './GuanjiaSettings'
import FeishuSettings from './FeishuSettings'
import JushuitanSettings from './JushuitanSettings'
import MeituanSettings from './MeituanSettings'
import ClawbotSettings from './ClawbotSettings'
import AboutGalaxy from './components/AboutGalaxy'
import PersonnelManagement from './components/PersonnelManagement'
import AiUsage from './components/AiUsage'
import FileManager from './components/FileManager'
import TaskSchedule, { type ScheduleIntent } from './components/TaskSchedule'
import CollaborationBoard, { RequestInbox } from './components/CollaborationBoard'
import RequestConversation from './components/RequestConversation'
import MessagesCenter from './components/MessagesCenter'
import SkillsManager from './components/SkillsManager'
import GalaxyCliManual from './components/GalaxyCliManual'
import UpdateDialog from './components/UpdateDialog'
import PersonalCenter from './components/PersonalCenter'
import type { WorkspaceNotice } from './components/taskCompletion'
import { canAccessCliManual, hasChannelAccess, resolveAuthorizedModule, type WorkspaceModule } from './workspaceAccess'
import { canReadChannelSettings, useChannelStatus, type ChannelId, type ChannelSettingsMap } from './channelStatus'
import './console.css'
import './workspace.css'
import './workspace-shell.css'

type Props = {
  user: CurrentUser
  theme: ThemeMode
  onThemeChange: (theme: ThemeMode) => void
  onLogout: () => Promise<void>
  signingOut: boolean
  error: string
  onProfileChange: (profile: PersonalProfile) => void
}

export default function Workspace({ user, theme, onThemeChange, onLogout, signingOut, error, onProfileChange }: Props) {
  const [module, setModule] = useState<WorkspaceModule>('ai')
  const [roomId, setRoomId] = useState('')
  const openRoom = useCallback((id: string) => {
    setRoomId(id)
    setModule('collaboration-conversation')
  }, [])
  const returnToAi = () => setModule('ai')
  const openRoomHistory = () => setModule('collaboration-history')
  const [scheduleIntent, setScheduleIntent] = useState<ScheduleIntent | null>(null)
  const [conversationIntent, setConversationIntent] = useState<{ nonce: string; conversationId: string } | null>(null)
  const [completionToasts, setCompletionToasts] = useState<WorkspaceNotice[]>([])
  const toastTimers = useRef<Map<string, ReturnType<typeof setTimeout>>>(new Map())
  function scheduleChat(intent: ScheduleIntent) { setScheduleIntent(intent); setModule('ai') }
  const openTaskConversation = useCallback((conversationId: string, dedupeKey?: string) => {
    setCompletionToasts(current => {
      for (const item of current) {
        if (dedupeKey ? item.dedupeKey === dedupeKey : item.conversationId === conversationId) {
          const timer = toastTimers.current.get(item.dedupeKey)
          if (timer) { clearTimeout(timer); toastTimers.current.delete(item.dedupeKey) }
        }
      }
      return current.filter(item =>
        dedupeKey ? item.dedupeKey !== dedupeKey : item.conversationId !== conversationId,
      )
    })
    if (!conversationId) return
    setConversationIntent({ nonce: crypto.randomUUID(), conversationId })
    setModule('ai')
  }, [])
  const dismissToast = useCallback((dedupeKey: string) => {
    const timer = toastTimers.current.get(dedupeKey)
    if (timer) { clearTimeout(timer); toastTimers.current.delete(dedupeKey) }
    setCompletionToasts(current => current.filter(item => item.dedupeKey !== dedupeKey))
  }, [])
  const handleNotice = useCallback((notice: WorkspaceNotice) => {
    const windowInBackground = document.visibilityState !== 'visible' || !document.hasFocus()
    setCompletionToasts(current => {
      if (current.some(item => item.dedupeKey === notice.dedupeKey)) return current
      return [notice, ...current].slice(0, 3)
    })
    const existing = toastTimers.current.get(notice.dedupeKey)
    if (existing) clearTimeout(existing)
    const timer = setTimeout(() => {
      toastTimers.current.delete(notice.dedupeKey)
      setCompletionToasts(current => current.filter(item => item.dedupeKey !== notice.dedupeKey))
    }, 10000)
    toastTimers.current.set(notice.dedupeKey, timer)
    if (windowInBackground) {
      void window.desktop?.notifications?.showTaskCompleted({
        title: notice.title,
        body: notice.body,
        conversationId: notice.conversationId,
        destination: notice.destination,
      }).catch(() => {})
    }
  }, [])
  const openNotification = useCallback(({ destination, conversationId }: NotificationTarget, dedupeKey?: string) => {
    if (dedupeKey) dismissToast(dedupeKey)
    if (destination === 'notice' || destination === 'private') setModule(`messages-${destination}`)
    else if (destination === 'request') {
      if (conversationId) openRoom(conversationId)
      else setModule('collaboration-history')
    } else if (conversationId) openTaskConversation(conversationId, dedupeKey)
    else if (destination === 'ai') setModule('ai')
  }, [dismissToast, openRoom, openTaskConversation])
  useEffect(() => {
    const unsubscribe = window.desktop?.notifications?.onOpenConversation(openNotification)
    return () => {
      unsubscribe?.()
      for (const timer of toastTimers.current.values()) clearTimeout(timer)
      toastTimers.current.clear()
      window.desktop?.notifications?.clear()
    }
  }, [user.id, openNotification])
  const canCollaborate = user.permissions.includes('collaboration:read')
  const [consoleOpen, setConsoleOpen] = useState(false)
  const [poolOpen, setPoolOpen] = useState(false)
  const [erpOpen, setErpOpen] = useState(false)
  const [filesOpen, setFilesOpen] = useState(false)
  const canConfigure = user.permissions.includes('ai:configure')
  const canPersonalPrompt = user.permissions.includes('ai:prompt:configure')
  const canAI = user.permissions.includes('ai:chat')
  const canCliManual = canAccessCliManual(user)
  const canManagePeople = user.permissions.includes('users:manage')
  const canUsage = user.permissions.includes('ai:usage:read')
  const canERP = canManagePeople || canUsage
  const canFiles = user.permissions.includes('file:read')
  const hasChannel = (channel: string) => hasChannelAccess(user, channel)
  const { cache: channelCache, statuses: channelStatuses, summaryTone: channelSummaryTone, setChannelData } = useChannelStatus(user)
  const updateChannel = useMemo(() => ({
    youzan: (data: ChannelSettingsMap['youzan']) => setChannelData('youzan', data),
    feishu: (data: ChannelSettingsMap['feishu']) => setChannelData('feishu', data),
    guanjia: (data: ChannelSettingsMap['guanjia']) => setChannelData('guanjia', data),
    jushuitan: (data: ChannelSettingsMap['jushuitan']) => setChannelData('jushuitan', data),
    meituan: (data: ChannelSettingsMap['meituan']) => setChannelData('meituan', data),
    clawbot: (data: ChannelSettingsMap['clawbot']) => setChannelData('clawbot', data),
  }), [setChannelData])
  const channelNavItems: { id: ChannelId; module: WorkspaceModule; label: string }[] = [
    { id: 'youzan', module: 'console-youzan', label: '有赞' },
    { id: 'feishu', module: 'console-feishu', label: '飞书' },
    { id: 'guanjia', module: 'console-guanjia', label: '管家婆' },
    { id: 'jushuitan', module: 'console-jushuitan', label: '聚水潭' },
    { id: 'meituan', module: 'console-meituan', label: '美团闪购' },
    { id: 'clawbot', module: 'console-clawbot', label: 'ClawBot' },
  ]
  const firstChannelNav = channelNavItems.find(item => hasChannel(item.id))
  useEffect(() => {
    const authorized = resolveAuthorizedModule(module, user)
    if (authorized !== module) setModule(authorized)
  }, [module, user.role, user.permissions])
  const [updates, setUpdates] = useState<UpdateStatus | null>(null)
  const [updateOpen, setUpdateOpen] = useState(false)
  const promptedVersion = useRef('')
  useEffect(() => {
    let valid = true
    const api = window.desktop?.updates
    if (!api) return
    const accept = (status: UpdateStatus) => {
      if (!valid) return
      setUpdates(status)
      if (status.phase === 'available' && status.release?.version !== promptedVersion.current) {
        promptedVersion.current = status.release!.version
        setUpdateOpen(true)
      }
    }
    const unsubscribe = api.onStatus(accept)
    void api.state().then(accept).catch(() => {})
    return () => { valid = false; unsubscribe() }
  }, [])
  async function checkUpdate() {
    const state = await window.desktop?.updates.check()
    if (state) { setUpdates(state); if (state.phase === 'available') setUpdateOpen(true) }
  }
  async function installUpdate() {
    setUpdateOpen(true)
    const state = await window.desktop?.updates.install()
    if (state) setUpdates(state)
  }
  return <main className="workspace-page" aria-label="工作空间">
    <aside className="workspace-sidebar" aria-label="模块导航">
      <div className="workspace-brand">
        <img className="workspace-brand-icon" src="./brand/app-icon.png" alt="" />
        <div className="workspace-brand-text">
          <strong>挚 AI</strong>
          <span>ZHI AI</span>
        </div>
      </div>

      <div className="module-caption">工作台功能</div>
      <nav className="workspace-nav" aria-label="功能导航">
        {canAI && <button type="button" className={`nav-item${module === 'ai' ? ' active' : ''}`} aria-current={module === 'ai' ? 'page' : undefined}
          aria-label="小挚助手" title="小挚助手" onClick={() => setModule('ai')}>
          <span className="nav-icon ai-nav-avatar"><img src="./brand/assistant-avatar.png" alt="" /></span>
          <span className="nav-label">小挚助手</span>
          {module === 'ai' && <span className="active-indicator" />}
        </button>}
        {canAI && <button type="button" className={`nav-item${module === 'skills' ? ' active' : ''}`} aria-current={module === 'skills' ? 'page' : undefined}
          aria-label="技能 Skills" title="技能 Skills" onClick={() => setModule('skills')}>
          <span className="nav-icon"><Layers size={18} /></span>
          <span className="nav-label">技能 Skills</span>
          {module === 'skills' && <span className="active-indicator" />}
        </button>}
        {user.permissions.includes('schedule:read') && <button type="button" className={`nav-item${module === 'schedule' ? ' active' : ''}`} aria-label="任务调度" aria-current={module === 'schedule' ? 'page' : undefined} onClick={() => setModule('schedule')}><span className="nav-icon"><CalendarClock size={18} /></span><span className="nav-label">任务调度</span></button>}
        {canCollaborate && <button type="button" className={`nav-item${module === 'collaboration-board' ? ' active' : ''}`}
          aria-label="协作" aria-current={module === 'collaboration-board' ? 'page' : undefined} onClick={() => setModule('collaboration-board')}>
          <span className="nav-icon"><PanelsTopLeft size={18} /></span><span className="nav-label">协作</span>
        </button>}
        {canCliManual && <button type="button" className={`nav-item${module === 'cli-manual' ? ' active' : ''}`} aria-label="Galaxy CLI" title="Galaxy CLI 说明书" aria-current={module === 'cli-manual' ? 'page' : undefined} onClick={() => setModule('cli-manual')}>
          <span className="nav-icon"><TerminalSquare size={18} /></span>
          <span className="nav-label">Galaxy CLI</span>
          {module === 'cli-manual' && <span className="active-indicator" />}
        </button>}
        {(canConfigure || canPersonalPrompt) && <button type="button" className={`nav-item${module === 'ai-settings' ? ' active' : ''}`} onClick={() => setModule('ai-settings')} aria-label="AI 设置">
          <span className="nav-icon"><Cpu size={18} /></span><span className="nav-label">AI 设置</span></button>}
        {firstChannelNav && <>
          <button type="button" className={`nav-item console-nav${module.startsWith('console-') ? ' console-active' : ''}`} aria-label="我的账号" title={channelSummaryTone === 'expired' ? '我的账号（有渠道凭证已过期）' : channelSummaryTone === 'attention' ? '我的账号（有渠道状态待确认）' : '我的账号'} aria-expanded={consoleOpen}
            onClick={() => { setConsoleOpen(value => !value); if (!consoleOpen) setModule(firstChannelNav.module) }}>
            <span className="nav-icon"><SlidersHorizontal size={18} strokeWidth={1.7} /></span><span className="nav-label">我的账号</span>{channelSummaryTone && <span className={`channel-summary-dot tone-${channelSummaryTone}`} aria-hidden="true" />}<ChevronDown size={14} className={consoleOpen ? 'chevron open' : 'chevron'} />
          </button>
          {consoleOpen && <div className="console-subnav channel-subnav">
            {channelNavItems.map(item => hasChannel(item.id) && (
              <button
                key={item.id}
                type="button"
                className={module === item.module ? 'selected' : ''}
                onClick={() => setModule(item.module)}
                aria-label={`我的账号 ${item.label}`}
                title={canReadChannelSettings(user, item.id) ? `${item.label}：${channelStatuses[item.id].detail}` : item.label}
              >
                <span className="subnav-label">{item.label}</span>
                {canReadChannelSettings(user, item.id) && (
                  <span className={`channel-nav-status tone-${channelStatuses[item.id].tone}`}>
                    {channelStatuses[item.id].label}
                  </span>
                )}
              </button>
            ))}
          </div>}
        </>}
        {user.permissions.includes('feishu:app:configure') && <>
          <button type="button" className={`nav-item console-nav${module.startsWith('pool-') ? ' console-active' : ''}`} aria-label="账号池" title="账号池" aria-expanded={poolOpen} aria-controls="account-pool-subnav" onClick={() => { setPoolOpen(value => !value); if (!poolOpen) setModule('pool-feishu') }}>
            <span className="nav-icon"><Building2 size={18} strokeWidth={1.7} /></span><span className="nav-label">账号池</span><ChevronDown size={14} className={poolOpen ? 'chevron open' : 'chevron'} />
          </button>
          {poolOpen && <div id="account-pool-subnav" className="console-subnav"><button type="button" className={module === 'pool-feishu' ? 'selected' : ''} aria-label="账号池 飞书设置" onClick={() => setModule('pool-feishu')}><Link2 size={14} /><span className="subnav-label">飞书设置</span></button></div>}
        </>}
        {canERP && <button type="button" className={`nav-item console-nav${module.startsWith('erp-') ? ' console-active' : ''}`} aria-expanded={erpOpen} aria-controls="erp-subnav" aria-label="ERP"
          onClick={() => { setErpOpen(value => !value); if (!erpOpen) setModule(canManagePeople ? 'erp-personnel' : 'erp-ai-usage') }}>
          <span className="nav-icon"><Building2 size={18} strokeWidth={1.7} aria-hidden="true" /></span><span className="nav-label">ERP</span><ChevronDown size={14} className={erpOpen ? 'chevron open' : 'chevron'} aria-hidden="true" />
        </button>}
        {canERP && erpOpen && <div id="erp-subnav" className="console-subnav">{canManagePeople && <button type="button" className={module === 'erp-personnel' ? 'selected' : ''} aria-current={module === 'erp-personnel' ? 'page' : undefined} aria-label="ERP 人员管理" onClick={() => setModule('erp-personnel')}><Users size={14} aria-hidden="true" /><span className="subnav-label">人员管理</span></button>}{canUsage && <button type="button" className={module === 'erp-ai-usage' ? 'selected' : ''} aria-current={module === 'erp-ai-usage' ? 'page' : undefined} aria-label="ERP AI 用量" onClick={() => setModule('erp-ai-usage')}><Cpu size={14} /><span className="subnav-label">AI 用量</span></button>}</div>}
        {canFiles && <><button type="button" className={`nav-item console-nav${module.startsWith('files-') ? ' console-active' : ''}`} aria-label="文件管理" aria-expanded={filesOpen} onClick={() => { setFilesOpen(v => !v); if (!filesOpen) setModule('files-library') }}><span className="nav-icon"><FolderOpen size={18} /></span><span className="nav-label">文件管理</span><ChevronDown size={14} className={filesOpen ? 'chevron open' : 'chevron'} /></button>{filesOpen && <div className="console-subnav file-subnav"><button type="button" className={module === 'files-library' ? 'selected' : ''} aria-label="文件管理 AI 文件存储" title="AI 文件存储" onClick={() => setModule('files-library')}><HardDrive size={14} /><span className="subnav-label">AI 文件存储</span></button><button type="button" className={module === 'files-published' ? 'selected' : ''} aria-label="文件管理 托管文件" title="托管文件" onClick={() => setModule('files-published')}><Download size={14} /><span className="subnav-label">托管文件</span></button></div>}</>}
        <button type="button" className={`nav-item${module === 'about' ? ' active' : ''}`} aria-current={module === 'about' ? 'page' : undefined} aria-label="关于挚 AI" title="关于挚 AI" onClick={() => setModule('about')}>
          <span className="nav-icon"><Info size={18} aria-hidden="true" /></span><span className="nav-label">关于挚 AI</span></button>
      </nav>

      <div className="sidebar-brand">
        <img className="brand-mark-img" src="./brand/brand-mark-z.png" alt="" />
        <span>挚 AI · 经营伙伴</span>
      </div>
    </aside>

    <div className="workspace-main">
      {canAI && <AiWorkspace key={user.id} user={user} error={error} active={module === 'ai'} signingOut={signingOut} scheduleIntent={scheduleIntent} conversationIntent={conversationIntent} onOpenRequest={openRoom} onNotice={handleNotice} onDismissNotice={dismissToast} />}
      {module === 'ai' && !canAI && <div className="console-empty"><p>当前账号尚未开通 AI 对话，请选择已开通的功能。</p></div>}
      {canAI && module === 'skills' && <SkillsManager key={user.id} user={user} />}
      {canCliManual && module === 'cli-manual' && <GalaxyCliManual key={user.id} user={user} />}
      {canCollaborate && module === 'collaboration-board' && <CollaborationBoard key={user.id} userId={user.id} open={openRoom} />}
      {canCollaborate && module === 'collaboration-history' && <section className="collaboration-view" aria-label="需求会话">
        <RequestInbox open={openRoom} onBack={returnToAi} />
      </section>}
      {canCollaborate && module === 'collaboration-conversation' && roomId &&
        <RequestConversation key={roomId} id={roomId} user={user} back={returnToAi} history={openRoomHistory} />}
      {module === 'schedule' && user.permissions.includes('schedule:read') && <TaskSchedule user={user} onChat={scheduleChat} />}
      {(module === 'messages-notice' || module === 'messages-private') && (
        <MessagesCenter
          key={`${user.id}:${module}`}
          kind={module === 'messages-notice' ? 'notice' : 'private'}
          user={user}
          onBackToAi={canAI ? () => setModule('ai') : undefined}
        />
      )}
      {canManagePeople && module === 'erp-personnel' && <PersonnelManagement user={user} />}
      {canUsage && module === 'erp-ai-usage' && <AiUsage />}
      {canFiles && module.startsWith('files-') && <FileManager key={module} mode={module === 'files-library' ? 'library' : 'published'} user={user} />}
      {module === 'about' && <AboutGalaxy status={updates} theme={theme} onThemeChange={onThemeChange} onCheck={() => { void checkUpdate() }} onInstall={() => { void installUpdate() }} />}
      {(canConfigure || canPersonalPrompt) && module === 'ai-settings' && <AdminConsole key={`${user.id}:${canConfigure}:${canPersonalPrompt}`} personalOnly={!canConfigure} canPersonalPrompt={canPersonalPrompt} isAdmin={user.role === 'admin'} />}
      {module.startsWith('console-') && <section className="console-panel" aria-label="我的账号">
        <div className="console-scroll">{module === 'console-youzan' && hasChannel('youzan') ? <YouzanSettingsPanel prefetched={channelCache.youzan} onDataChange={updateChannel.youzan} /> : module === 'console-clawbot' && hasChannel('clawbot') ? <ClawbotSettings prefetched={channelCache.clawbot} onDataChange={updateChannel.clawbot} /> : module === 'console-guanjia' && hasChannel('guanjia') ? <GuanjiaSettings prefetched={channelCache.guanjia} onDataChange={updateChannel.guanjia} /> : module === 'console-jushuitan' && hasChannel('jushuitan') ? <JushuitanSettings prefetched={channelCache.jushuitan} onDataChange={updateChannel.jushuitan} /> : module === 'console-meituan' && hasChannel('meituan') ? <MeituanSettings prefetched={channelCache.meituan} onDataChange={updateChannel.meituan} /> : module === 'console-feishu' && hasChannel('feishu') ? <FeishuSettings key="personal" user={user} mode="personal" prefetched={channelCache.feishu} onDataChange={updateChannel.feishu} /> : null}</div>
      </section>}
      {module === 'pool-feishu' && user.permissions.includes('feishu:app:configure') && <section className="console-panel" aria-label="账号池飞书设置"><div className="console-scroll"><FeishuSettings key="application" user={user} mode="application" prefetched={channelCache.feishu} onDataChange={updateChannel.feishu} /></div></section>}
    </div>

    <PersonalCenter
      user={user}
      activeModule={module}
      theme={theme}
      onThemeChange={onThemeChange}
      onOpenChatHistory={openRoomHistory}
      onOpenMessages={kind => setModule(kind === 'notice' ? 'messages-notice' : 'messages-private')}
      onTaskCompleted={handleNotice}
      onNotice={handleNotice}
      onProfileChange={onProfileChange}
      onLogout={onLogout}
      signingOut={signingOut}
    />
    {completionToasts.length > 0 && (
      <div className="completion-toast-stack" aria-label="工作台提醒" aria-live="polite">
        {completionToasts.map(toast => (
          <div key={toast.dedupeKey} className={`completion-toast${toast.needsReview ? ' warning' : ''}`} role="status">
            <button
              type="button"
              className="completion-toast-body"
              onClick={() => openNotification(toast, toast.dedupeKey)}
            >
              <span className="completion-toast-icon">
                {toast.needsReview ? <AlertTriangle size={18} /> : <CheckCircle2 size={18} />}
              </span>
              <span className="completion-toast-copy">
                <strong>{toast.title}</strong>
                <span>{toast.body}</span>
              </span>
            </button>
            <button
              type="button"
              className="completion-toast-close"
              aria-label="关闭提醒"
              onClick={() => dismissToast(toast.dedupeKey)}
            >
              <X size={14} />
            </button>
          </div>
        ))}
      </div>
    )}
    {updateOpen && updates && <UpdateDialog status={updates} onClose={() => setUpdateOpen(false)} onInstall={() => { void installUpdate() }} />}
  </main>
}
