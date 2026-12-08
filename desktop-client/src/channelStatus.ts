import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { service } from './service'
import { hasChannelAccess, type AccessUser } from './workspaceAccess'

export type ChannelId = 'youzan' | 'feishu' | 'guanjia' | 'jushuitan' | 'meituan' | 'clawbot'

export const CHANNEL_IDS: readonly ChannelId[] = ['youzan', 'feishu', 'guanjia', 'jushuitan', 'meituan', 'clawbot']

export const CHANNEL_SETTINGS_ACTIONS: Record<ChannelId, string> = {
  youzan: 'youzan.settings',
  feishu: 'feishu.settings',
  guanjia: 'guanjia.settings',
  jushuitan: 'jushuitan.settings',
  meituan: 'meituan.settings',
  clawbot: 'clawbot.settings',
}

export type YouzanCredential = {
  present: boolean
  updated_at?: number | null
  expires_at?: number | null
  expired?: boolean
}

export type YouzanVerification = {
  id: string
  kind: 'send' | 'code' | 'slider'
  rejected?: boolean
  image?: string
}

export type YouzanShopSession = {
  kdt_id: string
  name: string
  ready: boolean
  updated_at?: number | null
  error?: { code: string; message: string } | null
}

export type YouzanSettingsData = {
  verification?: YouzanVerification | null
  configured: boolean
  account: string
  kdt_id: string
  has_password: boolean
  auto_refresh: boolean
  sid: YouzanCredential
  csrf: YouzanCredential
  shops: { id: string; name: string }[]
  shops_updated_at?: number | null
  multi_shop?: boolean
  preparing_shops?: boolean
  shop_sessions?: YouzanShopSession[]
  job: {
    id?: string
    kind?: 'sid' | 'csrf' | 'shops' | 'all'
    status?: 'running' | 'success' | 'failed'
    code?: string
    message?: string
    started_at?: number
    finished_at?: number | null
  } | null
}

export type FeishuBotStatus = {
  configured: boolean
  status: string
  identity_bound: boolean
  allowed: boolean
  last_message_at?: number | null
  last_reply_at?: number | null
  error?: string | null
  required_scopes: string[]
  event: string
}

export type FeishuSettingsData = {
  bot?: FeishuBotStatus
  configured: boolean
  app_id: string
  has_app_secret?: boolean
  connected: boolean
  cli_ready: boolean
  identity: { name: string; open_id: string; tenant_key: string } | null
  expires_at: number | null
  refresh_expires_at: number | null
  scopes: string[]
  required_scopes: string[]
  authorization_mode?: 'all'
  granted_scope_count?: number
  permission_import?: { scopes: { user: string[] } }
  business_domains?: number
  business_operations?: number
  pending: { id: string; url: string; user_code: string; expires_at: number; interval: number } | null
}

export type GuanjiaSettingsData = {
  account: string
  has_password: boolean
  connected?: boolean
  cookie?: { present: boolean }
  sid?: { present: boolean }
  database: string
  database_name?: string
  last_login_at: number | null
}

export type JushuitanSettingsData = {
  account: string
  has_password: boolean
  connected: boolean
  identity: { uid: string | number; coId: string | number; user_name?: string } | null
  last_login_at: number | null
  expires_at: number | null
}

export type MeituanSessionData = MeituanSession
export type MeituanJobData = MeituanJob
export type MeituanVerificationData = MeituanVerification
export type MeituanSettingsData = MeituanSettings

export type ClawbotSettingsData = {
  connected: boolean
  status: string
  bot_id: string
  connected_at: number | null
  last_message_at: number | null
  last_reply_at: number | null
  error: string | null
}

export type ChannelSettingsMap = {
  youzan: YouzanSettingsData
  feishu: FeishuSettingsData
  guanjia: GuanjiaSettingsData
  jushuitan: JushuitanSettingsData
  meituan: MeituanSettingsData
  clawbot: ClawbotSettingsData
}

export type ChannelCacheEntry<T> = {
  data: T | null
  loading: boolean
  error: string
  updatedAt: number | null
}

export type ChannelCacheState = {
  [K in ChannelId]: ChannelCacheEntry<ChannelSettingsMap[K]>
}

export type ChannelStatusTone =
  | 'connected'
  | 'saved'
  | 'pending'
  | 'warning'
  | 'expired'
  | 'disconnected'
  | 'unavailable'
  | 'loading'

export type ChannelDisplayStatus = {
  tone: ChannelStatusTone
  label: string
  detail: string
}

function emptyEntry<T>(): ChannelCacheEntry<T> {
  return { data: null, loading: false, error: '', updatedAt: null }
}

function createInitialCache(): ChannelCacheState {
  return {
    youzan: emptyEntry<YouzanSettingsData>(),
    feishu: emptyEntry<FeishuSettingsData>(),
    guanjia: emptyEntry<GuanjiaSettingsData>(),
    jushuitan: emptyEntry<JushuitanSettingsData>(),
    meituan: emptyEntry<MeituanSettingsData>(),
    clawbot: emptyEntry<ClawbotSettingsData>(),
  }
}

function toEpochMs(value: number | null | undefined): number | null {
  if (typeof value !== 'number' || !Number.isFinite(value) || value <= 0) return null
  return value > 1e12 ? value : value * 1000
}

export function formatChannelTimestamp(value: number | null | undefined): string | null {
  const ms = toEpochMs(value)
  if (ms === null) return null
  return new Date(ms).toLocaleString('zh-CN', { hour12: false })
}

export function deriveYouzanStatus(data: YouzanSettingsData, nowMs = Date.now()): ChannelDisplayStatus {
  if (data.verification) {
    return { tone: 'pending', label: '待验证', detail: '需要完成有赞安全验证' }
  }
  if (data.job?.status === 'running' || data.preparing_shops === true) {
    return { tone: 'pending', label: '同步中', detail: '正在准备有赞登录会话' }
  }
  if (!data.configured || !data.sid?.present) {
    return { tone: 'disconnected', label: '未连接', detail: '尚未连接有赞账号' }
  }
  const readyShops = (data.shop_sessions ?? []).filter(shop => shop.ready)
  if (readyShops.length > 0) {
    return { tone: 'connected', label: '已连接', detail: `${readyShops.length} 家有赞店铺已就绪` }
  }
  const sidExpiresMs = toEpochMs(data.sid.expires_at)
  const sidExpired = Boolean(data.sid.expired || (sidExpiresMs !== null && sidExpiresMs <= nowMs))
  if (sidExpired) {
    return { tone: 'pending', label: '待确认', detail: '有赞 SID 缓存已到期且暂无就绪店铺' }
  }
  const csrfExpiresMs = toEpochMs(data.csrf?.expires_at)
  const csrfExpired = Boolean(data.csrf?.expired || (csrfExpiresMs !== null && csrfExpiresMs <= nowMs))
  if (data.csrf?.present && !csrfExpired) {
    return { tone: 'connected', label: '已连接', detail: '有赞会话已就绪' }
  }
  return { tone: 'pending', label: '待确认', detail: '已获取有赞会话，暂无就绪店铺' }
}

export function deriveFeishuStatus(data: FeishuSettingsData, nowMs = Date.now()): ChannelDisplayStatus {
  if (!data.connected) {
    const pendingExpiresMs = toEpochMs(data.pending?.expires_at)
    if (data.pending && (pendingExpiresMs === null || pendingExpiresMs > nowMs)) {
      return { tone: 'pending', label: '待授权', detail: '等待飞书确认授权' }
    }
    return {
      tone: 'disconnected',
      label: '未连接',
      detail: data.configured ? '尚未授权飞书账号' : '飞书企业应用尚未配置',
    }
  }
  const accessExpiresMs = toEpochMs(data.expires_at)
  const refreshExpiresMs = toEpochMs(data.refresh_expires_at)
  const accessExpired = accessExpiresMs !== null && accessExpiresMs <= nowMs
  if (accessExpired) {
    if (refreshExpiresMs !== null && refreshExpiresMs <= nowMs) {
      return { tone: 'expired', label: '已过期', detail: '飞书授权已过期，请重新连接' }
    }
    if (refreshExpiresMs === null) {
      return { tone: 'pending', label: '待确认', detail: '飞书访问凭证已到期，续期凭证有效期未知' }
    }
  }
  return {
    tone: 'connected',
    label: '已连接',
    detail: data.identity?.name ? `已连接 · ${data.identity.name}` : '飞书账号已连接',
  }
}

export function deriveGuanjiaStatus(data: GuanjiaSettingsData): ChannelDisplayStatus {
  const hasCookieField = data.cookie != null
  const hasSidField = data.sid != null
  const cookiePresent = Boolean(data.cookie?.present)
  const sidPresent = Boolean(data.sid?.present)
  const hasAllCredentials = hasCookieField || hasSidField ? cookiePresent && sidPresent : true
  const legacyConnected =
    data.connected === undefined && hasCookieField && hasSidField && cookiePresent && sidPresent
  const isConnected = (data.connected === true && hasAllCredentials) || legacyConnected

  if (isConnected) {
    const databaseLabel = data.database_name?.trim() || data.database?.trim() || ''
    const lastLoginText = formatChannelTimestamp(data.last_login_at)
    const parts: string[] = []
    if (databaseLabel) parts.push(`账套：${databaseLabel}`)
    if (lastLoginText) parts.push(`最近登录：${lastLoginText}`)
    return {
      tone: 'connected',
      label: '已连接',
      detail: parts.length > 0 ? `已建立登录会话 · ${parts.join(' · ')}` : '已建立管家婆登录会话',
    }
  }

  if ((data.connected === true && !hasAllCredentials) || cookiePresent !== sidPresent) {
    return {
      tone: 'disconnected',
      label: '未连接',
      detail: '管家婆会话凭证不完整，请重新登录',
    }
  }

  if (data.connected === false && (cookiePresent || sidPresent)) {
    return {
      tone: 'disconnected',
      label: '未连接',
      detail: '管家婆会话未连接，请重新登录',
    }
  }

  return { tone: 'disconnected', label: '未连接', detail: '尚未登录管家婆账号' }
}

export function deriveJushuitanStatus(data: JushuitanSettingsData, nowMs = Date.now()): ChannelDisplayStatus {
  if (!data.connected) {
    return { tone: 'disconnected', label: '未连接', detail: '尚未登录聚水潭账号' }
  }
  const expiresMs = toEpochMs(data.expires_at)
  if (expiresMs !== null && expiresMs <= nowMs) {
    return { tone: 'expired', label: '已过期', detail: '聚水潭访问凭证已过期，请重新登录' }
  }
  if (expiresMs !== null) {
    return {
      tone: 'connected',
      label: '已连接',
      detail: data.identity?.user_name ? `已连接 · ${data.identity.user_name}` : '聚水潭访问凭证有效',
    }
  }
  return {
    tone: 'saved',
    label: '已保存',
    detail: data.identity?.user_name ? `已保存凭证 · ${data.identity.user_name}` : '已保存聚水潭访问凭证',
  }
}

export function deriveMeituanStatus(data: MeituanSettingsData, nowMs = Date.now()): ChannelDisplayStatus {
  const verificationExpiresMs = toEpochMs(data.verification?.expires_at)
  if (data.verification && (verificationExpiresMs === null || verificationExpiresMs > nowMs)) {
    return {
      tone: 'pending',
      label: '待验证',
      detail: data.verification.kind === 'send' ? '需要发送美团闪购短信验证码' : '需要输入美团闪购短信验证码',
    }
  }
  if (data.job?.status === 'running') {
    return {
      tone: 'pending',
      label: '登录中',
      detail: data.job.message || '正在登录美团闪购商家后台',
    }
  }
  const sessionExpiresMs = toEpochMs(data.session?.expires_at)
  const sessionExpired = Boolean(data.session?.expired || (sessionExpiresMs !== null && sessionExpiresMs <= nowMs))
  if (data.connected) {
    if (sessionExpired) {
      return { tone: 'expired', label: '已过期', detail: '美团闪购登录会话已过期，请重新登录' }
    }
    return {
      tone: 'connected',
      label: '已连接',
      detail: data.account ? `已连接 · ${data.account}` : '美团闪购商家后台已连接',
    }
  }
  if (data.session?.present && sessionExpired) {
    return { tone: 'expired', label: '已过期', detail: '美团闪购登录会话已过期，请重新登录' }
  }
  if (data.configured) {
    return {
      tone: 'disconnected',
      label: '未连接',
      detail: data.job?.status === 'failed' && data.job.message ? `未连接 · ${data.job.message}` : '已保存账号，尚未连接美团闪购',
    }
  }
  return { tone: 'disconnected', label: '未连接', detail: '尚未连接美团闪购账号' }
}

export function deriveClawbotStatus(data: ClawbotSettingsData): ChannelDisplayStatus {
  if (!data.connected) {
    return { tone: 'disconnected', label: '未连接', detail: '尚未绑定个人微信 ClawBot' }
  }
  if (data.status === 'expired') {
    return { tone: 'expired', label: '已过期', detail: data.error || 'ClawBot 登录状态已过期，请重新扫码绑定' }
  }
  if (data.status === 'connected') {
    return {
      tone: 'connected',
      label: '已连接',
      detail: data.bot_id ? `已连接 · ${data.bot_id}` : '微信 ClawBot 已连接',
    }
  }
  return { tone: 'warning', label: '需检查', detail: data.error || '需要检查 ClawBot 连接状态' }
}

function deriveLoadedStatus<K extends ChannelId>(
  channel: K,
  data: ChannelSettingsMap[K],
  nowMs: number,
): ChannelDisplayStatus {
  switch (channel) {
    case 'youzan':
      return deriveYouzanStatus(data as YouzanSettingsData, nowMs)
    case 'feishu':
      return deriveFeishuStatus(data as FeishuSettingsData, nowMs)
    case 'guanjia':
      return deriveGuanjiaStatus(data as GuanjiaSettingsData)
    case 'jushuitan':
      return deriveJushuitanStatus(data as JushuitanSettingsData, nowMs)
    case 'meituan':
      return deriveMeituanStatus(data as MeituanSettingsData, nowMs)
    case 'clawbot':
      return deriveClawbotStatus(data as ClawbotSettingsData)
  }
}

export function deriveChannelStatus<K extends ChannelId>(
  channel: K,
  entry: ChannelCacheEntry<ChannelSettingsMap[K]>,
  nowMs = Date.now(),
): ChannelDisplayStatus {
  if (!entry.data) {
    if (entry.loading) {
      return { tone: 'loading', label: '检查中', detail: '正在读取服务器状态' }
    }
    if (entry.error) {
      return { tone: 'unavailable', label: '暂不可用', detail: `暂时无法读取服务器状态：${entry.error}` }
    }
    return { tone: 'loading', label: '检查中', detail: '等待读取服务器状态' }
  }
  const base = deriveLoadedStatus(channel, entry.data, nowMs)
  if (entry.error) {
    return { tone: 'unavailable', label: '暂不可用', detail: `刷新失败：${entry.error}。上次状态：${base.label}` }
  }
  return base
}

function updateCacheEntry<K extends ChannelId>(
  state: ChannelCacheState,
  channel: K,
  updater: (entry: ChannelCacheEntry<ChannelSettingsMap[K]>) => ChannelCacheEntry<ChannelSettingsMap[K]>,
): ChannelCacheState {
  return { ...state, [channel]: updater(state[channel]) }
}

export function canReadChannelSettings(user: AccessUser, channel: ChannelId): boolean {
  return user.permissions.includes(`${channel}:configure`)
}

export function useChannelStatus(user: AccessUser & { id: string }) {
  const [cache, setCache] = useState<ChannelCacheState>(() => createInitialCache())
  const [statusTick, setStatusTick] = useState(() => Date.now())
  const mountedRef = useRef(true)
  const seqRef = useRef<Record<ChannelId, number>>({
    youzan: 0,
    feishu: 0,
    guanjia: 0,
    jushuitan: 0,
    meituan: 0,
    clawbot: 0,
  })
  const fetchedRef = useRef<Set<ChannelId>>(new Set())

  const authorizedChannels = useMemo(
    () => CHANNEL_IDS.filter(channel => canReadChannelSettings(user, channel)),
    [user.permissions],
  )
  const authorizedKey = authorizedChannels.join(',')
  const authorizedRef = useRef<ChannelId[]>(authorizedChannels)
  authorizedRef.current = authorizedChannels

  const setChannelData = useCallback(<K extends ChannelId>(channel: K, data: ChannelSettingsMap[K]) => {
    const now = Date.now()
    seqRef.current[channel] += 1
    setCache(prev => updateCacheEntry(prev, channel, () => ({
      data,
      loading: false,
      error: '',
      updatedAt: now,
    })))
    setStatusTick(now)
  }, [])

  const fetchOneChannel = useCallback(<K extends ChannelId>(channel: K, seq: number) => {
    return service<ChannelSettingsMap[K]>(CHANNEL_SETTINGS_ACTIONS[channel]).then(
      data => {
        if (!mountedRef.current || seqRef.current[channel] !== seq) return
        const now = Date.now()
        setCache(prev => updateCacheEntry(prev, channel, () => ({
          data,
          loading: false,
          error: '',
          updatedAt: now,
        })))
        setStatusTick(now)
      },
      reason => {
        if (!mountedRef.current || seqRef.current[channel] !== seq) return
        const message = reason instanceof Error && reason.message ? reason.message : '暂时无法读取状态'
        const now = Date.now()
        setCache(prev => updateCacheEntry(prev, channel, entry => ({
          ...entry,
          loading: false,
          error: message,
        })))
        setStatusTick(now)
      },
    )
  }, [])

  const refreshChannels = useCallback((targets: readonly ChannelId[]) => {
    if (targets.length === 0) return Promise.resolve()
    const requests = targets.map(channel => {
      const seq = seqRef.current[channel] + 1
      seqRef.current[channel] = seq
      return { channel, seq }
    })

    setCache(prev => {
      let next = prev
      for (const { channel } of requests) {
        next = updateCacheEntry(next, channel, entry => ({ ...entry, loading: true }))
      }
      return next
    })

    return Promise.allSettled(
      requests.map(({ channel, seq }) => fetchOneChannel(channel, seq)),
    ).then(() => undefined)
  }, [fetchOneChannel])

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  useEffect(() => {
    const allowed = new Set<ChannelId>(authorizedChannels)
    for (const existing of Array.from(fetchedRef.current)) {
      if (!allowed.has(existing)) {
        fetchedRef.current.delete(existing)
        seqRef.current[existing] += 1
      }
    }
    const toFetch = authorizedChannels.filter(channel => !fetchedRef.current.has(channel))
    if (toFetch.length === 0) return
    for (const channel of toFetch) {
      fetchedRef.current.add(channel)
    }
    void refreshChannels(toFetch)
  }, [user.id, authorizedKey, refreshChannels])

  useEffect(() => {
    const unsubscribe = window.desktop?.lifecycle?.onReopen(() => {
      if (authorizedRef.current.length > 0) {
        void refreshChannels(authorizedRef.current)
      }
    })
    return () => {
      unsubscribe?.()
    }
  }, [user.id, refreshChannels])

  const statuses = useMemo(() => {
    const now = Math.max(statusTick, Date.now())
    return {
      youzan: deriveChannelStatus('youzan', cache.youzan, now),
      feishu: deriveChannelStatus('feishu', cache.feishu, now),
      guanjia: deriveChannelStatus('guanjia', cache.guanjia, now),
      jushuitan: deriveChannelStatus('jushuitan', cache.jushuitan, now),
      meituan: deriveChannelStatus('meituan', cache.meituan, now),
      clawbot: deriveChannelStatus('clawbot', cache.clawbot, now),
    } satisfies Record<ChannelId, ChannelDisplayStatus>
  }, [cache, statusTick])

  const summaryTone = useMemo<'expired' | 'attention' | null>(() => {
    let hasAttention = false
    for (const channel of authorizedChannels) {
      const tone = statuses[channel].tone
      if (tone === 'expired') return 'expired'
      if (tone === 'pending' || tone === 'warning') hasAttention = true
    }
    return hasAttention ? 'attention' : null
  }, [authorizedChannels, statuses])

  return {
    cache,
    statuses,
    summaryTone,
    setChannelData,
    refreshChannels,
  }
}
