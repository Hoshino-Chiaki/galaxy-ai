import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type DragEvent, type FormEvent, type KeyboardEvent, type UIEvent } from 'react'
import { ArrowUp, ArrowUpRight, BarChart3, BrainCircuit, Building2, CalendarClock, Check, ChevronDown, Download, File, FileSpreadsheet, History, Layers, Link2, ListChecks, LoaderCircle, Lock, Plus, Sparkles, Square, SquarePen, SquareTerminal, Trash2, UserRound, Users, X, Zap } from 'lucide-react'
import { service } from './service'
import MarkdownMessage from './components/MarkdownMessage'
import PendingReply, { formatDuration } from './components/PendingReply'
import ClarificationPanel from './components/ClarificationPanel'
import VerificationDialog from './components/VerificationDialog'
import UploadRequestCard from './components/UploadRequestCard'
import ChatAttachmentCard from './components/ChatAttachment'
import ChatModelPicker, { type ChatModel } from './components/ChatModelPicker'
import { ExecutionDetailModal } from './components/ExecutionStatus'
import { detectSkillMention, groupEnabledSkills, normalizeActivationSource, normalizeSkillScope, removeMentionRange, type SkillMentionTrigger } from './components/skillMention'
import { ComposerVoiceButton } from './components/ComposerVoiceBar'
import { appendSpeechDraft } from './components/speechCapture'
import { useVoiceInput, type VoiceCommitMeta } from './components/useVoiceInput'
import type { ScheduleTask, ScheduleIntent } from './components/TaskSchedule'
import type { WorkspaceNotice } from './components/taskCompletion'
import './components/schedule.css'

type ConversationIntent = { nonce: string; conversationId: string }
type Props = { user: CurrentUser; error: string; active: boolean; signingOut?: boolean; scheduleIntent?: ScheduleIntent | null; conversationIntent?: ConversationIntent | null; onOpenRequest: (id: string) => void; onNotice: (notice: WorkspaceNotice) => void; onDismissNotice: (key: string) => void }
type Availability = { available: boolean; name: string | null; model: string | null; thinking_controls?: boolean
  default_provider_id?: string | null; providers?: ChatModel[] }
type Effort = 'low' | 'high' | 'max'
type ThinkingPreferences = { thinking: boolean; effort: Effort }

function sentRequests(events: ToolEvent[] = []) {
  return events.filter(event => event.status === 'success' && event.command === 'galaxy-cli collaboration request-create'
    && event.result.sent && event.result.open_conversation !== false && typeof event.result.conversation_id === 'string')
}

const quickPrompts = [
  { icon: BarChart3, tone: 'blue', title: '洞察门店经营', desc: '汇总今日各门店销售与重点建议', prompt: '小挚，帮我看一下今天各门店的经营情况，并给出重点行动建议。' },
  { icon: Link2, tone: 'purple', title: '查询业务订单', desc: '核对有赞、聚水潭最新订单数据', prompt: '帮我查询今天有赞和聚水潭的订单汇总情况。' },
  { icon: Zap, tone: 'orange', title: '定时经营日报', desc: '自动按时汇总并发出经营报告', prompt: '每天早上九点，整理昨天指定店铺的经营日报。' },
  { icon: Users, tone: 'green', title: '团队与考勤', desc: '查看飞书考勤统计或员工授权状态', prompt: '帮我查看本周团队的飞书考勤汇总情况。' },
] as const

function readThinkingPreferences(key: string): ThinkingPreferences {
  try {
    const value = JSON.parse(localStorage.getItem(key) || '{}')
    return { thinking: value.thinking !== false, effort: ['low', 'high', 'max'].includes(value.effort) ? value.effort : 'high' }
  } catch { return { thinking: true, effort: 'high' } }
}

function readModelPreference(key: string): string | null {
  try { return localStorage.getItem(key) } catch { return null }
}

export default function AiWorkspace({ user, error, active, signingOut = false, scheduleIntent, conversationIntent, onOpenRequest, onNotice, onDismissNotice }: Props) {
  const [linkedTask, setLinkedTask] = useState<ScheduleTask | null>(null)
  const consumedIntent = useRef('')
  const consumedConversationIntent = useRef('')
  const [draft, setDraft] = useState('')
  const draftRef = useRef(draft)
  draftRef.current = draft
  const [notice, setNotice] = useState('')
  const [historyOpen, setHistoryOpen] = useState(false)
  const [history, setHistory] = useState<ConversationSummary[]>([])
  const [historyLoading, setHistoryLoading] = useState(false)
  const [conversationLoading, setConversationLoading] = useState<string | null>(null)
  const conversationLoadingRef = useRef(conversationLoading)
  conversationLoadingRef.current = conversationLoading
  const conversationLoadRef = useRef(0)
  const [conversation, setConversation] = useState<Conversation | null>(null)
  const [availability, setAvailability] = useState<Availability | null>(null)
  const modelPreferenceKey = 'galaxy.chat-model.v1.' + user.workspace_id + '.' + user.id
  const [preferredModelId, setPreferredModelId] = useState(() => readModelPreference(modelPreferenceKey))
  const [revealingMessageId, setRevealingMessageId] = useState<string | null>(null)
  const [pending, setPending] = useState<string | null>(null)
  const [pendingProgress, setPendingProgress] = useState<ChatProgress | null>(null)
  const [busy, setBusy] = useState(false)
  const [uploading, setUploading] = useState(false)
  const uploadingRef = useRef(false)
  const [attachments, setAttachments] = useState<ChatAttachment[]>([])
  const attachmentsRef = useRef(attachments)
  attachmentsRef.current = attachments
  const [pendingFiles, setPendingFiles] = useState<ChatAttachment[]>([])
  const [pendingSkills, setPendingSkills] = useState<MessageSelectedSkill[]>([])
  const [dropActive, setDropActive] = useState(false)
  const dragDepthRef = useRef(0)
  const [uploadProgress, setUploadProgress] = useState<UploadProgress | null>(null)
  const [availableSkills, setAvailableSkills] = useState<SkillRecord[]>([])
  const [skillsLoading, setSkillsLoading] = useState(false)
  const [skillPickerOpen, setSkillPickerOpen] = useState(false)
  const [selectedSkillIds, setSelectedSkillIds] = useState<string[]>([])
  const selectedSkillIdsRef = useRef(selectedSkillIds)
  selectedSkillIdsRef.current = selectedSkillIds
  const [voiceSending, setVoiceSending] = useState(false)
  const voiceSendingRef = useRef(false)
  const [mentionTrigger, setMentionTrigger] = useState<SkillMentionTrigger | null>(null)
  const [mentionActiveIndex, setMentionActiveIndex] = useState(0)
  const dismissedMentionStartRef = useRef<number | null>(null)
  const isComposingRef = useRef(false)
  const [stopping, setStopping] = useState(false)
  const request = useRef<{ id: string; stopping: boolean; startedAt: number } | null>(null)
  const [downloading, setDownloading] = useState<string | null>(null)
  const [executionDetailId, setExecutionDetailId] = useState<string | null>(null)
  const preferenceKey = 'galaxy.thinking.' + user.workspace_id + '.' + user.id
  const [thinkingPreferences, setThinkingPreferences] = useState<ThinkingPreferences>(() => readThinkingPreferences(preferenceKey))
  const [failure, setFailure] = useState<{ question: string; message: string; uploadId?: string; files?: ChatAttachment[]; skillIds?: string[] } | null>(null)
  const busyRef = useRef(false)
  const recoveryChecked = useRef(false)
  const followEnabled = useRef(true)
  const lastScrollTop = useRef(0)
  const [connectionPaused, setConnectionPaused] = useState(false)
  const alive = useRef(true)
  const editor = useRef<HTMLTextAreaElement>(null)
  const scroll = useRef<HTMLDivElement>(null)
  const historyButton = useRef<HTMLButtonElement>(null)
  const historyClose = useRef<HTMLButtonElement>(null)
  const skillPickerRef = useRef<HTMLDivElement>(null)
  const hasMessages = !!conversation?.messages.length || pending !== null || failure !== null
  const enabledSkills = useMemo(() => availableSkills.filter(item => item.enabled), [availableSkills])
  const pickerGroups = useMemo(() => groupEnabledSkills(enabledSkills), [enabledSkills])
  const mentionGroups = useMemo(
    () => (mentionTrigger ? groupEnabledSkills(enabledSkills, mentionTrigger.query) : null),
    [enabledSkills, mentionTrigger],
  )
  const mentionOpen = Boolean(mentionTrigger && !busy && !uploading)
  const selectedSkills = useMemo(
    () => selectedSkillIds.map(id => enabledSkills.find(item => item.id === id)).filter((item): item is SkillRecord => Boolean(item)),
    [selectedSkillIds, enabledSkills],
  )
  const activeSkills = useMemo(() => {
    const map = new Map<string, ActiveSkill>()
    for (const item of conversation?.active_skills ?? []) {
      if (item?.id) {
        map.set(item.id, {
          ...item,
          scope: normalizeSkillScope(item.scope),
          activation_source: normalizeActivationSource(item.activation_source),
        })
      }
    }
    for (const message of conversation?.messages ?? []) {
      for (const event of message.tool_events ?? []) {
        if (event.command === 'galaxy-cli skill use' && event.status === 'success' && event.result?.skill?.id) {
          const existing = map.get(event.result.skill.id)
          map.set(event.result.skill.id, {
            ...event.result.skill,
            scope: normalizeSkillScope(event.result.skill.scope ?? existing?.scope),
            activation_source: normalizeActivationSource(event.result.skill.activation_source ?? existing?.activation_source),
          })
        }
      }
    }
    return Array.from(map.values())
  }, [conversation])
  const isSkillReadonly = Boolean(conversation?.skill_readonly) || activeSkills.length > 0
  const hasSharedActiveSkill = activeSkills.some(item => normalizeSkillScope(item.scope) === 'shared')
  const models = availability?.providers ?? []
  const selectedModel = models.find(item => item.id === preferredModelId)
    ?? models.find(item => item.id === availability?.default_provider_id) ?? models[0]
  const modelName = selectedModel?.name ?? availability?.name
  const hasThinkingControls = selectedModel?.thinking_controls ?? availability?.thinking_controls
  const isKimiK3 = Boolean((selectedModel?.model ?? availability?.model)?.toLowerCase().startsWith('kimi-k3'))
  const conversationKey = conversation?.id ?? '__new__'
  const conversationKeyRef = useRef(conversationKey)
  conversationKeyRef.current = conversationKey
  const activeRef = useRef(active)
  activeRef.current = active
  const signingOutRef = useRef(signingOut)
  signingOutRef.current = signingOut
  const voiceDisabled = busy || uploading || !!conversationLoading || signingOut

  const handleVoiceCommit = useCallback((recognizedText: string, meta: VoiceCommitMeta) => {
    const preview = appendSpeechDraft(draftRef.current, recognizedText)
    setDraft(previous => appendSpeechDraft(previous, recognizedText).value)
    setMentionTrigger(null)
    dismissedMentionStartRef.current = null
    if (preview.truncated) {
      setNotice('输入框最多支持 4000 字，超出部分已自动截断。')
    } else if (meta.reachedMaxDuration) {
      setNotice('已达到 120 秒单次语音上限，转写结果已填入输入框。')
    } else if (meta.disconnected) {
      setNotice('麦克风连接已断开，已将已识别内容填入输入框。')
    } else {
      setNotice('')
    }
    requestAnimationFrame(() => {
      const element = editor.current
      if (!element) return
      element.focus()
      const end = element.value.length
      element.setSelectionRange(end, end)
    })
  }, [])

  const handleVoiceNotice = useCallback((message: string) => {
    if (alive.current) setNotice(message)
  }, [])

  const voice = useVoiceInput({
    active,
    disabled: voiceDisabled,
    signingOut,
    conversationKey,
    onCommit: handleVoiceCommit,
    onNotice: handleVoiceNotice,
  })
  const handleVoiceStart = useCallback(() => {
    setMentionTrigger(null)
    voice.start()
    requestAnimationFrame(() => editor.current?.focus())
  }, [voice.start])
  const isVoiceTranscribing = voice.phase === 'listening' || voice.phase === 'stopping'
  const editorValue = isVoiceTranscribing ? appendSpeechDraft(draft, voice.liveText).value : draft
  const hasVoiceLiveText = voice.phase === 'listening' && voice.liveText.trim().length > 0
  const canSubmit = Boolean(draft.trim() || attachments.length || hasVoiceLiveText)
  const sendDisabled = !canSubmit || uploading || !!conversationLoading || voiceSending || voice.phase === 'stopping'

  useEffect(() => {
    try { localStorage.setItem(preferenceKey, JSON.stringify(thinkingPreferences)) } catch { /* Use in-memory settings if storage is unavailable. */ }
  }, [preferenceKey, thinkingPreferences])

  useEffect(() => {
    if (!active || !scheduleIntent || consumedIntent.current === scheduleIntent.nonce || busy || uploading || conversationLoading) return
    consumedIntent.current = scheduleIntent.nonce
    voice.invalidateContext()
    setLinkedTask(scheduleIntent.task || null)
    setDraft(''); setAttachments([]); setFailure(null); setNotice(''); setHistoryOpen(false)
    if (scheduleIntent.conversationId) { void openConversation(scheduleIntent.conversationId); return }
    setConversation(null)
    if (!scheduleIntent.task) setNotice('输入任务内容和触发时间，例如：每天早上九点，整理昨天指定店铺的经营日报。执行结果将保存在挚 AI。')
    focusEditor()
  }, [active, scheduleIntent, busy, uploading, conversationLoading])

  useEffect(() => {
    if (!active || !conversationIntent || consumedConversationIntent.current === conversationIntent.nonce) return
    consumedConversationIntent.current = conversationIntent.nonce
    if (busyRef.current || uploadingRef.current) {
      setNotice('当前对话正在处理中，请等待本轮结束或停止后再切换查看该任务对话。')
      return
    }
    void openConversation(conversationIntent.conversationId, { preserveCurrent: true })
  }, [active, conversationIntent])

  async function downloadFile(id: string) {
    if (downloading) return
    setDownloading(id); setNotice('')
    try {
      const result = await service<{ saved?: boolean; canceled?: boolean; filename?: string }>('file.download', { id })
      if (alive.current && result.saved) setNotice('已保存 ' + result.filename)
    } catch (reason) { if (alive.current) setNotice((reason as Error).message) }
    finally { if (alive.current) setDownloading(null) }
  }

  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])
  useEffect(() => window.desktop?.service.onUploadProgress(value => {
    if (uploadingRef.current) setUploadProgress(value)
  }), [])

  async function attachFiles(droppedFiles?: File[]) {
    if (busyRef.current || uploadingRef.current || conversationLoading) return
    if (droppedFiles) {
      if (!user.permissions.includes('task:upload') || !droppedFiles.length) return
    }
    voice.invalidateContext()
    uploadingRef.current = true; setUploading(true); setUploadProgress(null); setNotice('')
    try {
      let result: { files: ChatAttachment[]; failures: { filename: string; message: string }[]; canceled?: boolean }
      if (droppedFiles) {
        const uploadDropped = window.desktop?.service.uploadDroppedFiles
        if (!uploadDropped) throw new Error('当前环境不支持拖拽上传文件。')
        const raw = await uploadDropped(droppedFiles)
        if (!raw.ok) throw new Error(raw.message || '文件上传失败')
        result = raw.data
      } else {
        result = await service<{ files: ChatAttachment[]; failures: { filename: string; message: string }[]; canceled?: boolean }>('storage.upload')
      }
      if (alive.current && !result.canceled) {
        setAttachments(previous => {
          const seen = new Set(previous.map(item => item.id))
          const next = [...previous]
          for (const file of result.files) {
            if (!seen.has(file.id)) {
              seen.add(file.id)
              next.push(file)
            }
          }
          return next
        })
        if (result.failures.length) setNotice(result.failures.map(file => `${file.filename}：${file.message}`).join('\n'))
      }
    } catch (reason) { if (alive.current) setNotice((reason as Error).message) }
    finally {
      uploadingRef.current = false
      if (alive.current) { setUploading(false); setUploadProgress(null); focusEditor() }
    }
  }

  function hasFilesDrag(event: DragEvent<HTMLFormElement>) {
    return Array.from(event.dataTransfer?.types ?? []).includes('Files')
  }

  function onComposerDragEnter(event: DragEvent<HTMLFormElement>) {
    if (!hasFilesDrag(event)) return
    event.preventDefault()
    if (busyRef.current || uploadingRef.current || !!conversationLoading || !user.permissions.includes('task:upload')) {
      event.dataTransfer.dropEffect = 'none'
      return
    }
    dragDepthRef.current += 1
    setDropActive(true)
  }

  function onComposerDragOver(event: DragEvent<HTMLFormElement>) {
    if (!hasFilesDrag(event)) return
    event.preventDefault()
    if (busyRef.current || uploadingRef.current || !!conversationLoading || !user.permissions.includes('task:upload')) {
      event.dataTransfer.dropEffect = 'none'
      if (dropActive) setDropActive(false)
      return
    }
    event.dataTransfer.dropEffect = 'copy'
    if (!dropActive) setDropActive(true)
  }

  function onComposerDragLeave(event: DragEvent<HTMLFormElement>) {
    if (!hasFilesDrag(event)) return
    event.preventDefault()
    dragDepthRef.current = Math.max(0, dragDepthRef.current - 1)
    if (dragDepthRef.current === 0) setDropActive(false)
  }

  function onComposerDrop(event: DragEvent<HTMLFormElement>) {
    if (!hasFilesDrag(event)) return
    event.preventDefault()
    dragDepthRef.current = 0
    setDropActive(false)
    if (busyRef.current || uploadingRef.current || !!conversationLoading) return
    if (!user.permissions.includes('task:upload')) {
      setNotice('当前账号没有上传文件权限。')
      return
    }
    const dropped = Array.from(event.dataTransfer?.files ?? [])
    if (!dropped.length) return
    void attachFiles(dropped)
  }

  useEffect(() => {
    const current = request.current
    if (!busy || !current) return
    let cancelled = false
    let failures = 0
    let timer: ReturnType<typeof setTimeout>
    async function poll() {
      try {
        const progress = await service<ChatProgress>('chat.progress', { request_id: current!.id })
        if (!cancelled && request.current?.id === current!.id) { setPendingProgress(progress); setConnectionPaused(false); failures = 0 }
      } catch { if (!cancelled && ++failures >= 2) setConnectionPaused(true) }
      if (!cancelled) timer = setTimeout(() => { void poll() }, 1000)
    }
    void poll()
    return () => { cancelled = true; clearTimeout(timer) }
  }, [busy])

  useEffect(() => {
    if (!active || recoveryChecked.current) return
    let cancelled = false
    let timer: ReturnType<typeof setTimeout>
    async function restore() {
      try {
        const value = await service<{ jobs: { request_id: string; message: string; selected_skills?: MessageSelectedSkill[] }[] }>('chat.jobs')
        if (cancelled) return
        recoveryChecked.current = true
        const job = value.jobs[0]
        if (job && !busyRef.current && !editor.current?.value) void submitText(job.message || '恢复上一项任务', undefined, [], job.request_id, [], job.selected_skills)
      } catch { if (!cancelled) timer = setTimeout(() => { void restore() }, 3000) }
    }
    void restore()
    return () => { cancelled = true; clearTimeout(timer) }
  }, [active])

  useEffect(() => {
    if (!active) return
    let valid = true
    void service<Availability>('chat.status').then(value => { if (valid) setAvailability(value) }).catch(() => {})
    return () => { valid = false }
  }, [active])

  function selectModel(id: string) {
    setPreferredModelId(id)
    try { localStorage.setItem(modelPreferenceKey, id) } catch { /* Retain the choice for this session. */ }
  }

  const loadSkills = useCallback(async () => {
    setSkillsLoading(true)
    try {
      const value = await service<SkillListResponse>('skills.list')
      if (!alive.current) return
      setAvailableSkills(value.skills)
      const enabledSet = new Set(value.skills.filter(item => item.enabled).map(item => item.id))
      setSelectedSkillIds(current => current.filter(id => enabledSet.has(id)))
    } catch {
      /* Skill listing failure must not block normal chat. */
    } finally {
      if (alive.current) setSkillsLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!active) return
    void loadSkills()
    const onSkillsUpdated = () => { void loadSkills() }
    window.addEventListener('galaxy-skills-updated', onSkillsUpdated)
    return () => { window.removeEventListener('galaxy-skills-updated', onSkillsUpdated) }
  }, [active, loadSkills])

  useEffect(() => {
    if (!skillPickerOpen) return
    const onPointerDown = (event: MouseEvent) => {
      if (skillPickerRef.current && !skillPickerRef.current.contains(event.target as Node)) {
        setSkillPickerOpen(false)
      }
    }
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === 'Escape') setSkillPickerOpen(false)
    }
    document.addEventListener('mousedown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('mousedown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [skillPickerOpen])

  function toggleSelectedSkill(skillId: string) {
    setSelectedSkillIds(current => {
      if (current.includes(skillId)) return current.filter(id => id !== skillId)
      if (current.length >= 8) {
        setNotice('单次发送最多选择 8 个技能。')
        return current
      }
      setNotice('')
      return [...current, skillId]
    })
  }

  function syncMentionTrigger(text: string, caret: number | null) {
    if (isVoiceTranscribing || isComposingRef.current || caret == null) return
    const next = detectSkillMention(text, caret)
    if (!next) {
      dismissedMentionStartRef.current = null
      setMentionTrigger(null)
      return
    }
    if (dismissedMentionStartRef.current === next.start) {
      setMentionTrigger(null)
      return
    }
    setMentionTrigger(prev => {
      if (!prev || prev.query !== next.query || prev.start !== next.start) setMentionActiveIndex(0)
      return next
    })
    setSkillPickerOpen(false)
  }

  function selectMentionSkill(skill: SkillRecord) {
    if (!mentionTrigger) return
    if (!selectedSkillIds.includes(skill.id) && selectedSkillIds.length >= 8) {
      setNotice('单次发送最多选择 8 个技能。')
      setMentionTrigger(null)
      return
    }
    const { text: nextDraft, caret: nextCaret } = removeMentionRange(draft, mentionTrigger)
    setSelectedSkillIds(current => (current.includes(skill.id) ? current : [...current, skill.id]))
    setDraft(nextDraft)
    setMentionTrigger(null)
    dismissedMentionStartRef.current = null
    setNotice('')
    requestAnimationFrame(() => {
      const element = editor.current
      if (!element) return
      element.focus()
      element.setSelectionRange(nextCaret, nextCaret)
    })
  }

  useEffect(() => {
    if (!mentionGroups) return
    setMentionActiveIndex(current => {
      if (!mentionGroups.flat.length) return 0
      return Math.min(current, mentionGroups.flat.length - 1)
    })
  }, [mentionGroups])

  useEffect(() => {
    const element = editor.current
    if (!element) return
    element.style.height = '0px'
    element.style.height = Math.min(Math.max(element.scrollHeight, 30), 144) + 'px'
    if (isVoiceTranscribing) element.scrollTop = element.scrollHeight
  }, [editorValue, hasMessages, isVoiceTranscribing])

  useLayoutEffect(() => {
    followEnabled.current = true
    if (scroll.current) { scroll.current.scrollTop = scroll.current.scrollHeight; lastScrollTop.current = scroll.current.scrollTop }
  }, [conversation, pending, busy, failure])

  const followReply = useCallback(() => {
    const element = scroll.current
    if (element && followEnabled.current) { element.scrollTop = element.scrollHeight; lastScrollTop.current = element.scrollTop }
  }, [])

  useLayoutEffect(() => { followReply() }, [pendingProgress, followReply])
  useEffect(() => {
    const element = scroll.current, content = element?.firstElementChild
    if (!element || !content) return
    const observer = new ResizeObserver(followReply)
    observer.observe(element); observer.observe(content)
    return () => observer.disconnect()
  }, [hasMessages, followReply])
  function trackScroll(event: UIEvent<HTMLDivElement>) {
    const element = event.currentTarget
    if (element.scrollTop < lastScrollTop.current - 2) followEnabled.current = false
    if (element.scrollHeight - element.clientHeight - element.scrollTop < 96) followEnabled.current = true
    lastScrollTop.current = element.scrollTop
  }

  async function loadHistory() {
    const value = await service<{ conversations: ConversationSummary[] }>('chat.list')
    if (alive.current) setHistory(value.conversations)
  }

  useEffect(() => {
    if (!historyOpen) return
    historyClose.current?.focus()
    setHistoryLoading(true)
    void loadHistory().catch(reason => { if (alive.current) setNotice((reason as Error).message) })
      .finally(() => { if (alive.current) setHistoryLoading(false) })
    const escape = (event: globalThis.KeyboardEvent) => {
      if (event.key === 'Escape') { setHistoryOpen(false); historyButton.current?.focus() }
    }
    document.addEventListener('keydown', escape)
    return () => document.removeEventListener('keydown', escape)
  }, [historyOpen])

  function focusEditor() { requestAnimationFrame(() => editor.current?.focus()) }
  function newConversation() {
    if (busyRef.current || uploadingRef.current || conversationLoading) return
    voice.invalidateContext()
    setLinkedTask(null); setAttachments([]); setSelectedSkillIds([]); setSkillPickerOpen(false); setMentionTrigger(null); dismissedMentionStartRef.current = null; setRevealingMessageId(null); setConversation(null); setDraft(''); setNotice(''); setFailure(null); setHistoryOpen(false); focusEditor()
  }

  async function openConversation(id: string, options?: { preserveCurrent?: boolean }) {
    if (busyRef.current || uploadingRef.current || (!options?.preserveCurrent && conversationLoading)) return
    voice.invalidateContext()
    const sequence = ++conversationLoadRef.current
    setRevealingMessageId(null); setConversationLoading(id); setFailure(null); setNotice('')
    if (!options?.preserveCurrent) setConversation(null)
    try {
      const value = await service<Conversation>('chat.get', { id })
      if (alive.current && conversationLoadRef.current === sequence) {
        setConversation(value); setDraft(''); setAttachments([]); setSelectedSkillIds([]); setSkillPickerOpen(false); setMentionTrigger(null); dismissedMentionStartRef.current = null; setHistoryOpen(false); focusEditor()
      }
    } catch (reason) {
      if (alive.current && conversationLoadRef.current === sequence) setNotice('打开对话失败：' + (reason as Error).message)
    } finally {
      if (alive.current && conversationLoadRef.current === sequence) setConversationLoading(null)
    }
  }

  async function deleteConversation(id: string) {
    if (busyRef.current || uploadingRef.current || !window.confirm('删除这段对话？')) return
    try {
      await service('chat.delete', { id })
      if (!alive.current) return
      if (conversation?.id === id) newConversation()
      await loadHistory()
    } catch (reason) { if (alive.current) setNotice((reason as Error).message) }
  }

  async function stopVoiceAndSend() {
    if (busyRef.current || uploadingRef.current || conversationLoadingRef.current || voiceSendingRef.current) return
    const originConversationKey = conversationKeyRef.current
    voiceSendingRef.current = true
    setVoiceSending(true)
    let pendingSend: { text: string; files: ChatAttachment[]; skillIds: string[] } | null = null
    try {
      const outcome = await voice.stopForSend()
      if (
        !alive.current ||
        !activeRef.current ||
        signingOutRef.current ||
        busyRef.current ||
        uploadingRef.current ||
        conversationLoadingRef.current ||
        conversationKeyRef.current !== originConversationKey
      ) {
        return
      }
      if (outcome.status === 'aborted' || outcome.status === 'error') {
        return
      }

      const currentDraft = draftRef.current
      const currentAttachments = attachmentsRef.current
      const currentSkillIds = selectedSkillIdsRef.current

      if (outcome.status === 'empty') {
        const fallbackText = currentDraft.trim() || (currentAttachments.length ? '请读取并分析这些附件。' : '')
        if (!fallbackText) {
          setNotice('未识别到语音内容，请靠近麦克风后重试。')
          focusEditor()
          return
        }
        pendingSend = { text: fallbackText, files: currentAttachments, skillIds: currentSkillIds }
      } else {
        const merged = appendSpeechDraft(currentDraft, outcome.text)
        const messageToSend = merged.value.trim() || (currentAttachments.length ? '请读取并分析这些附件。' : '')
        if (!messageToSend) {
          setNotice('未识别到语音内容，请靠近麦克风后重试。')
          focusEditor()
          return
        }
        setDraft(merged.value)
        pendingSend = { text: messageToSend, files: currentAttachments, skillIds: currentSkillIds }
      }
    } finally {
      voiceSendingRef.current = false
      if (alive.current) setVoiceSending(false)
    }

    if (pendingSend) {
      await submitText(pendingSend.text, undefined, pendingSend.files, undefined, pendingSend.skillIds)
    }
  }

  async function send(event: FormEvent) {
    event.preventDefault()
    if (busyRef.current || uploadingRef.current || conversationLoadingRef.current || voiceSendingRef.current) return
    if (voice.phase === 'stopping') return
    if (hasVoiceLiveText) {
      await stopVoiceAndSend()
      return
    }
    await submitText(draft.trim() || (attachments.length ? '请读取并分析这些附件。' : ''), undefined, attachments, undefined, selectedSkillIds)
  }

  async function submitText(text: string, uploadId?: string, files: ChatAttachment[] = [], resumeRequestId?: string, skillIds: string[] = [], resumedSkills?: MessageSelectedSkill[]) {
    if (!text.trim() || busyRef.current || uploadingRef.current) return
    voice.invalidateContext()
    const discussionShortcut = enabledSkills.some(item => item.activated_as_shortcut && skillIds.includes(item.id))
    if (!resumeRequestId && preferredModelId && !availability && !discussionShortcut) {
      setNotice('正在读取模型列表，请稍后发送。')
      return
    }
    if (!resumeRequestId && availability?.available === false && !discussionShortcut) {
      setNotice(user.permissions.includes('ai:configure') ? '请先在 AI 设置中添加并启用 AI 连接。' : 'AI 尚未配置，请联系管理员。')
      return
    }
    const original = text
    const validSkillIds = Array.from(new Set(skillIds.filter(id => enabledSkills.some(item => item.id === id)))).slice(0, 8)
    const snapshotSkills: MessageSelectedSkill[] = resumeRequestId
      ? (resumedSkills ? resumedSkills.map(skill => ({ id: skill.id, name: skill.name, display_name: skill.display_name })) : [])
      : validSkillIds
          .map(id => enabledSkills.find(item => item.id === id))
          .filter((item): item is SkillRecord => Boolean(item))
          .map(item => ({ id: item.id, name: item.name, display_name: item.display_name }))
    const requestId = resumeRequestId || crypto.randomUUID()
    request.current = { id: requestId, stopping: false, startedAt: performance.now() }
    busyRef.current = true
    setRevealingMessageId(null); setPendingProgress(null); setBusy(true); setStopping(false); setNotice(''); setFailure(null); setPending(original.trim()); setPendingFiles(files); setPendingSkills(snapshotSkills); setAttachments([]); setSelectedSkillIds([]); setSkillPickerOpen(false); setMentionTrigger(null); dismissedMentionStartRef.current = null; setDraft(''); setHistoryOpen(false)
    window.dispatchEvent(new Event('galaxy-executions-refresh'))
    try {
      const result = await service<{ conversation: Conversation; interrupted?: boolean }>(resumeRequestId ? 'chat.resume' : 'chat.send', resumeRequestId ? { request_id: requestId } : {
        interactive_questions: true, verification_inputs: true, message: original.trim(), conversation_id: conversation?.id ?? null, request_id: requestId,
        ...(selectedModel ? { provider_id: selectedModel.id } : {}),
        ...(uploadId ? { upload_id: uploadId } : {}),
        ...(files.length ? { file_ids: files.map(file => file.id) } : {}),
        ...(validSkillIds.length ? { skill_ids: validSkillIds } : {}),
        ...(linkedTask ? { schedule_task_id: linkedTask.id } : {}),
        ...(hasThinkingControls
          ? { thinking: thinkingPreferences.thinking, reasoning_effort: thinkingPreferences.effort }
          : isKimiK3
            ? { reasoning_effort: thinkingPreferences.effort }
            : {}),
      })
      if (alive.current) { setLinkedTask(null); setRevealingMessageId(result.conversation.messages.filter(item => item.role === 'assistant').at(-1)?.id ?? null); setConversation(result.conversation); window.dispatchEvent(new Event('galaxy-usage-updated')); window.dispatchEvent(new Event('galaxy-executions-refresh')); setNotice(result.interrupted ? '已打断' : ''); void loadHistory().catch(() => {}) }
      if (alive.current && activeRef.current && user.permissions.includes('collaboration:read')) {
        const response = result.conversation.messages.filter(item => item.role === 'assistant').at(-1)
        const conversationId = response?.collaboration_open?.conversation_id ?? sentRequests(response?.tool_events).at(-1)?.result.conversation_id
        if (conversationId) onOpenRequest(conversationId)
      }
      if (alive.current) void service('chat.ack', { request_id: requestId }).catch(() => {})
    } catch (reason) {
      if (alive.current) setFailure({ question: original.trim(), message: (reason as Error).message, uploadId, files, skillIds: validSkillIds })
      if (alive.current) void service('chat.ack', { request_id: requestId }).catch(() => {})
    } finally {
      busyRef.current = false
      if (request.current?.id === requestId) request.current = null
      if (alive.current) { setBusy(false); setConnectionPaused(false); setStopping(false); setPending(null); setPendingFiles([]); setPendingSkills([]); focusEditor() }
    }
  }

  async function stopReply() {
    const current = request.current
    if (!current || current.stopping) return
    current.stopping = true
    setStopping(true); setNotice('')
    try {
      await service('chat.cancel', { request_id: current.id })
      window.dispatchEvent(new Event('galaxy-executions-refresh'))
    } catch (reason) {
      if (alive.current && request.current?.id === current.id) {
        current.stopping = false; setStopping(false); setNotice('打断请求未成功：' + (reason as Error).message)
      }
    }
  }

  function onEditorKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (isComposingRef.current || event.nativeEvent.isComposing || event.keyCode === 229) return
    if (mentionOpen && mentionTrigger) {
      const flat = mentionGroups?.flat ?? []
      if (event.key === 'Escape') {
        event.preventDefault()
        dismissedMentionStartRef.current = mentionTrigger.start
        setMentionTrigger(null)
        return
      }
      if (event.key === 'ArrowDown' && flat.length > 0) {
        event.preventDefault()
        setMentionActiveIndex(index => (index + 1) % flat.length)
        return
      }
      if (event.key === 'ArrowUp' && flat.length > 0) {
        event.preventDefault()
        setMentionActiveIndex(index => (index - 1 + flat.length) % flat.length)
        return
      }
      if (event.key === 'Enter' && !event.shiftKey && flat.length > 0) {
        event.preventDefault()
        const target = flat[mentionActiveIndex] || flat[0]
        if (target) selectMentionSkill(target)
        return
      }
    }
    if (event.key !== 'Enter' || event.shiftKey || event.repeat) return
    event.preventDefault()
    if (!canSubmit || voiceSending || voice.phase === 'stopping' || busy || uploading || !!conversationLoading) return
    event.currentTarget.form?.requestSubmit()
  }

  const interaction = busy && !stopping ? pendingProgress?.interaction : null
  const verification = interaction?.kind === 'verification' ? interaction : null
  const clarification = interaction && interaction.kind !== 'verification' ? interaction : null
  const interactionId = interaction?.id
  const awaitingVerification = Boolean(verification)
  useEffect(() => {
    if (!interactionId) return
    const dedupeKey = `ai-input:${interactionId}`
    onNotice({ dedupeKey, destination: 'ai', conversationId: '', needsReview: true,
      title: awaitingVerification ? 'AI 等待验证码' : 'AI 等待你确认',
      body: awaitingVerification ? '点击返回对话输入验证码。' : '点击返回对话查看并回答问题。' })
    return () => onDismissNotice(dedupeKey)
  }, [interactionId, awaitingVerification, onNotice, onDismissNotice])

  async function answerVerification(code?: string) {
    const current = request.current
    if (!current || !verification) throw new Error('当前验证已结束。')
    await service('chat.verification', { request_id: current.id, challenge_id: verification.id,
      ...(code ? { code } : { cancel: true }) })
  }
  async function answerClarification(answers: { question_id: string; option_id?: string; text?: string }[]) {
    const current = request.current
    if (!current || !clarification) throw new Error('当前询问已结束。')
    await service('chat.answer', { request_id: current.id, interaction_id: clarification.id, answers })
  }

  const composer = <div className="composer-block">
    {verification && <VerificationDialog key={verification.id} request={verification} onSubmit={code => answerVerification(code)} onCancel={() => answerVerification()} />}
    {linkedTask && <div className="schedule-linked" aria-label="关联任务"><CalendarClock size={18} /><div><strong>{linkedTask.name}</strong><span>修改触发时间 · 当前：{linkedTask.time_description}</span><code>{linkedTask.id}</code></div><button type="button" aria-label="取消关联任务" disabled={busy} onClick={() => setLinkedTask(null)}><X size={15} /></button></div>}
    {clarification ? <ClarificationPanel key={clarification.id} request={clarification} stopping={stopping} onSubmit={answerClarification} onCancel={() => { void stopReply() }} /> : <form className={'chat-composer' + (busy ? ' is-busy' : '') + (dropActive ? ' is-drop-active' : '')} onSubmit={send} onDragEnter={onComposerDragEnter} onDragOver={onComposerDragOver} onDragLeave={onComposerDragLeave} onDrop={onComposerDrop} aria-busy={busy}>
      {!!selectedSkills.length && (
        <div className="composer-skills" aria-label="本次待发送技能">
          {selectedSkills.map(skill => {
            const scope = normalizeSkillScope(skill.scope)
            return (
              <span
                key={skill.id}
                className="composer-skill-chip"
                title={`${skill.display_name}（${scope === 'shared' ? '公共技能' : '个人技能'} · 上传者：${skill.uploaded_by.name}（${skill.uploaded_by.account}） · 只读）`}
              >
                <span className="composer-skill-at">@</span>
                <span>{skill.display_name}</span>
                <small className={`scope-${scope}`}>{scope === 'shared' ? '公共' : '个人'}</small>
                <small>只读</small>
                <button
                  type="button"
                  disabled={busy || uploading}
                  aria-label={`移除待发送技能 ${skill.display_name}`}
                  onClick={() => toggleSelectedSkill(skill.id)}
                >
                  <X size={12} />
                </button>
              </span>
            )
          })}
        </div>
      )}
      {mentionOpen && mentionGroups && (
        <div className="composer-mention-popover" role="listbox" aria-label="@ 选择已启用技能">
          <div className="composer-skill-popover-head">
            <strong>@ 激活技能（只读）</strong>
            <span>{mentionTrigger?.query ? `筛选：${mentionTrigger.query}` : `已选 ${selectedSkills.length} / 8`}</span>
          </div>
          {skillsLoading && !enabledSkills.length ? (
            <div className="composer-skill-empty"><LoaderCircle size={14} className="spin" />正在读取可用技能…</div>
          ) : !mentionGroups.flat.length ? (
            <div className="composer-skill-empty">没有匹配的已启用技能，按 Esc 关闭并保留原文本</div>
          ) : (
            <div className="composer-skill-groups">
              {([
                ['shared', '公共技能', mentionGroups.shared],
                ['personal', '个人技能', mentionGroups.personal],
              ] as const).map(([groupKey, groupTitle, groupItems]) => {
                if (!groupItems.length) return null
                return (
                  <div key={groupKey} className="composer-skill-group">
                    <div className="composer-skill-group-title">
                      {groupKey === 'shared' ? <Building2 size={12} /> : <UserRound size={12} />}
                      <span>{groupTitle}</span>
                    </div>
                    <ul className="composer-skill-list">
                      {groupItems.map(skill => {
                        const flatIdx = mentionGroups.flat.findIndex(item => item.id === skill.id)
                        const highlighted = flatIdx === mentionActiveIndex
                        const alreadySelected = selectedSkillIds.includes(skill.id)
                        const isDuplicate = mentionGroups.duplicateNames.has((skill.display_name || skill.name).trim().toLowerCase())
                        return (
                          <li key={skill.id}>
                            <button
                              type="button"
                              role="option"
                              aria-selected={highlighted}
                              className={`composer-skill-option${highlighted ? ' highlighted' : ''}${alreadySelected ? ' selected' : ''}`}
                              onMouseEnter={() => setMentionActiveIndex(flatIdx)}
                              onMouseDown={event => { event.preventDefault(); selectMentionSkill(skill) }}
                            >
                              <span className="composer-skill-check">{alreadySelected && <Check size={11} strokeWidth={3} />}</span>
                              <span className="composer-skill-text">
                                <strong>{skill.display_name}</strong>
                                <small>{skill.description}</small>
                                <small className={`composer-skill-uploader${isDuplicate ? ' emphasized' : ''}`}>
                                  {groupKey === 'shared' ? '公共' : '个人'} · {skill.uploaded_by.name}（{skill.uploaded_by.account}）
                                </small>
                              </span>
                              <span className="composer-skill-readonly">只读</span>
                            </button>
                          </li>
                        )
                      })}
                    </ul>
                  </div>
                )
              })}
            </div>
          )}
          <div className="composer-skill-popover-foot">
            <span>↑↓ 切换 · Enter 选用 · Esc 保留原文</span>
          </div>
        </div>
      )}
      {!!attachments.length && <div className="composer-attachments" aria-label="待发送附件">{attachments.map(file => <ChatAttachmentCard key={file.id} file={file} disabled={busy || uploading} onRemove={() => setAttachments(previous => previous.filter(item => item.id !== file.id))} />)}</div>}
      {uploading && <div className="composer-uploading" role="status"><LoaderCircle size={15} className="spin" /><span>{uploadProgress?.filename || '正在选择文件…'}</span>{uploadProgress && <><progress max={100} value={uploadProgress.percent} /><small>{uploadProgress.percent}%</small><button type="button" aria-label="取消文件上传" onClick={() => { void service('storage.cancel', { id: uploadProgress.upload_request_id }) }}><X size={14} /></button></>}</div>}
      <label className="sr-only" htmlFor="chat-message">消息</label>
      <span className="sr-only" id="composer-hint">Enter 发送，Shift + Enter 换行，输入 @ 选择已启用技能</span>
      <textarea ref={editor} id="chat-message" name="message" placeholder={linkedTask ? '输入新的执行时间，例如：每周五下午六点' : '小挚，帮我看一下今天各门店的经营情况…（输入 @ 可选用技能，按 Enter 发送）'} rows={1} maxLength={4000}
        value={editorValue} readOnly={isVoiceTranscribing} disabled={busy || uploading || voiceSending}
        onCompositionStart={() => { isComposingRef.current = true }}
        onCompositionEnd={event => {
          isComposingRef.current = false
          syncMentionTrigger(event.currentTarget.value, event.currentTarget.selectionStart)
        }}
        onChange={event => {
          if (isVoiceTranscribing) return
          const nextValue = event.target.value
          setDraft(nextValue)
          setNotice('')
          if (voice.phase === 'error') voice.dismissError()
          syncMentionTrigger(nextValue, event.target.selectionStart)
        }}
        onClick={event => syncMentionTrigger(event.currentTarget.value, event.currentTarget.selectionStart)}
        onBlur={() => { setMentionTrigger(null) }}
        onKeyUp={event => {
          if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) {
            syncMentionTrigger(event.currentTarget.value, event.currentTarget.selectionStart)
          }
        }}
        onKeyDown={onEditorKeyDown}
        aria-describedby="composer-hint" />
      <div className="composer-toolbar">
        <div className="composer-settings">
          {user.permissions.includes('task:upload') && user.permissions.includes('file:read') && <button type="button" className="composer-add-file" disabled={busy || uploading || !!conversationLoading} aria-label="上传附件" title="上传文件到本人的 AI 文件存储" onClick={() => void attachFiles()}><Plus size={16} strokeWidth={2} /><span>上传文件</span></button>}
          {voice.supported ? (
            <ComposerVoiceButton
              phase={voice.phase}
              progress={voice.progress}
              statusMessage={voice.statusMessage}
              disabled={voiceDisabled}
              onStart={handleVoiceStart}
              onStop={voice.stop}
              onCancel={voice.cancel}
            />
          ) : null}
          <div className="composer-skill-picker-wrap" ref={skillPickerRef}>
            <button
              type="button"
              className={'composer-add-file composer-skill-trigger' + (skillPickerOpen || selectedSkills.length ? ' active' : '')}
              disabled={busy || uploading || !!conversationLoading}
              aria-expanded={skillPickerOpen}
              aria-label="选择个人技能"
              title="选择本人已启用的只读技能（最多 8 个）"
              onClick={() => {
                const next = !skillPickerOpen
                setSkillPickerOpen(next)
                if (next) void loadSkills()
              }}
            >
              <Layers size={14} strokeWidth={1.9} />
              <span>{selectedSkills.length ? `技能 (${selectedSkills.length})` : '技能'}</span>
            </button>
            {skillPickerOpen && (
              <div className="composer-skill-popover" role="dialog" aria-label="选择已启用技能">
                <div className="composer-skill-popover-head">
                  <strong>选择技能（只读）</strong>
                  <span>已选 {selectedSkills.length} / 8</span>
                </div>
                {skillsLoading && !enabledSkills.length ? (
                  <div className="composer-skill-empty"><LoaderCircle size={14} className="spin" />正在读取技能…</div>
                ) : !pickerGroups.flat.length ? (
                  <div className="composer-skill-empty">暂无已启用技能，可在左侧「技能 Skills」上传并启用。</div>
                ) : (
                  <div className="composer-skill-groups">
                    {([
                      ['shared', '公共技能', pickerGroups.shared],
                      ['personal', '个人技能', pickerGroups.personal],
                    ] as const).map(([groupKey, groupTitle, groupItems]) => {
                      if (!groupItems.length) return null
                      return (
                        <div key={groupKey} className="composer-skill-group">
                          <div className="composer-skill-group-title">
                            {groupKey === 'shared' ? <Building2 size={12} /> : <UserRound size={12} />}
                            <span>{groupTitle}</span>
                          </div>
                          <ul className="composer-skill-list">
                            {groupItems.map(skill => {
                              const checked = selectedSkillIds.includes(skill.id)
                              const disabledOption = !checked && selectedSkillIds.length >= 8
                              const isDuplicate = pickerGroups.duplicateNames.has((skill.display_name || skill.name).trim().toLowerCase())
                              return (
                                <li key={skill.id}>
                                  <button
                                    type="button"
                                    className={'composer-skill-option' + (checked ? ' selected' : '')}
                                    aria-pressed={checked}
                                    disabled={disabledOption}
                                    onClick={() => toggleSelectedSkill(skill.id)}
                                  >
                                    <span className="composer-skill-check">{checked && <Check size={11} strokeWidth={3} />}</span>
                                    <span className="composer-skill-text">
                                      <strong>{skill.display_name}</strong>
                                      <small>{skill.description}</small>
                                      <small className={`composer-skill-uploader${isDuplicate ? ' emphasized' : ''}`}>
                                        {groupKey === 'shared' ? '公共' : '个人'} · {skill.uploaded_by.name}（{skill.uploaded_by.account}）
                                      </small>
                                    </span>
                                    <span className="composer-skill-readonly">只读</span>
                                  </button>
                                </li>
                              )
                            })}
                          </ul>
                        </div>
                      )
                    })}
                  </div>
                )}
                <div className="composer-skill-popover-foot">
                  <span>输入框键入 @ 也可快速筛选；取消待发送选择不影响本对话已激活技能。</span>
                  {selectedSkills.length > 0 && (
                    <button type="button" onClick={() => setSelectedSkillIds([])}>清空本次选择</button>
                  )}
                </div>
              </div>
            )}
          </div>
          <ChatModelPicker name={modelName || '小挚助手'} models={models} selectedId={selectedModel?.id}
            busy={busy || voiceSending || signingOut || !active} onSelect={selectModel} />
          {hasThinkingControls && <div className={'thinking-control' + (thinkingPreferences.thinking ? ' enabled' : '')}>
            <button type="button" role="switch" aria-label="深度思考" aria-checked={thinkingPreferences.thinking} className={'thinking-toggle' + (thinkingPreferences.thinking ? ' enabled' : '')} disabled={busy}
              onClick={() => setThinkingPreferences(value => ({ ...value, thinking: !value.thinking }))}><BrainCircuit size={14} /><span>深度思考</span><i aria-hidden="true" /></button>
            {thinkingPreferences.thinking && <div className="thinking-effort-group" role="radiogroup" aria-label="思考强度">
              {([['low', '简'], ['high', '标准'], ['max', '深度']] as const).map(([level, label]) => (
                <button key={level} type="button" role="radio" aria-checked={thinkingPreferences.effort === level}
                  title={`思考强度：${label}`}
                  className={thinkingPreferences.effort === level ? 'selected' : ''} disabled={busy}
                  onClick={() => setThinkingPreferences(value => ({ ...value, effort: level }))}>{label}</button>
              ))}
            </div>}
          </div>}
          {!hasThinkingControls && isKimiK3 && <div className="thinking-control enabled" aria-label="Kimi 深度思考强度">
            <span className="thinking-fixed-label"><BrainCircuit size={14} /><span>深度思考</span></span>
            <div className="thinking-effort-group" role="radiogroup" aria-label="思考强度">
              {([['low', '简'], ['high', '标准'], ['max', '深度']] as const).map(([level, label]) => (
                <button key={level} type="button" role="radio" aria-checked={thinkingPreferences.effort === level}
                  title={`思考强度：${label}`}
                  className={thinkingPreferences.effort === level ? 'selected' : ''} disabled={busy}
                  onClick={() => setThinkingPreferences(value => ({ ...value, effort: level }))}>{label}</button>
              ))}
            </div>
          </div>}
        </div>
        <div className="composer-actions">
          {editorValue.length > 3600 && <span className="character-count">{editorValue.length}/4000</span>}
          {busy ? <button type="button" className="send-message stop-message" aria-label="停止回复" title="停止回复" disabled={stopping} onClick={() => { void stopReply() }}>
            {stopping ? <LoaderCircle className="spin" size={17} /> : <Square size={14} fill="currentColor" strokeWidth={1.6} />}
          </button> : <button type="submit" className="send-message" aria-label={voiceSending ? '正在完成转写并发送' : hasVoiceLiveText ? '停止语音并发送消息' : '发送消息'} title={voiceSending ? '正在完成转写并发送…' : hasVoiceLiveText ? '停止语音并直接发送' : '发送消息'} disabled={sendDisabled}>
            {voiceSending ? <LoaderCircle className="spin" size={17} /> : <ArrowUp size={19} strokeWidth={2.2} />}
          </button>}
        </div>
      </div>
    </form>}
    <div className="chat-notice" role="status" aria-live="polite">{error || notice || (voice.phase === 'error' ? voice.errorMessage : '')}</div>
  </div>

  function messageRow(message: ChatMessage) {
    const assistant = message.role === 'assistant'
    const reasoning = message.reasoning_content?.trim()
    const tools = message.tool_events ?? []
    return <article key={message.id} className={'chat-message ' + (assistant ? 'assistant' : 'user')}>
      <span className="message-avatar">{assistant ? <img src="./brand/assistant-avatar.png" alt="小挚头像" /> : user.avatar ? <img src={user.avatar} alt="你的头像" /> : <UserRound size={17} strokeWidth={1.7} />}</span>
      <div className="message-body"><span className="message-author">{assistant ? '小挚' : '我'}
        {assistant && message.provider_name && <span className="message-model-name">{message.provider_name}</span>}
        {assistant && message.elapsed_ms != null && <span className="message-duration">用时 {formatDuration(message.elapsed_ms)}</span>}</span>
        {assistant && (reasoning || tools.length > 0) && <details className="reasoning-disclosure message-process">
          <summary><BrainCircuit size={14} strokeWidth={1.7} /><span>{reasoning ? '思考过程' : '执行过程'}</span>
            {reasoning && message.model_elapsed_ms != null && <span className="process-duration">耗时 {formatDuration(message.model_elapsed_ms)}</span>}
            {tools.length > 0 && <span className="process-tool-count">{tools.length} 次工具调用</span>}
            <ChevronDown className="reasoning-chevron" size={14} /></summary>
          <div className="message-process-content">
            {reasoning && <div className="reasoning-text">{message.reasoning_content}</div>}
            {tools.map(event => {
              const isSkillUse = event.command === 'galaxy-cli skill use' || event.name === 'skill.use'
              const isReadonlyDenied = Boolean(event.result?.skill_readonly || event.result?.error?.code === 'skill_readonly')
              return <details className={`tool-event ${event.status}${event.result.partial ? ' partial' : ''}`} key={event.id}>
                <summary><SquareTerminal size={14} strokeWidth={1.7} /><span className="tool-command">{isSkillUse ? `加载只读技能 · ${event.result?.skill?.display_name || event.command}` : (event.command || event.name)}</span>
                  {isReadonlyDenied && <span className="tool-readonly-badge">只读技能限制</span>}
                  <span className="tool-event-status">{event.status === 'success' ? event.result.partial ? '部分完成' : '已完成' : event.status === 'cancelled' ? '已打断' : event.status === 'denied' ? '已拒绝' : '执行失败'}</span><ChevronDown size={14} /></summary>
                <pre>{JSON.stringify(event.result, null, 2)}</pre>
              </details>
            })}
          </div>
        </details>}
        {assistant ? <MarkdownMessage content={message.content} progressive={message.id === revealingMessageId} onRevealProgress={followReply} /> : <div className="message-text">{message.content}</div>}
        {!assistant && !!message.selected_skills?.length && (
          <div className="message-selected-skills" aria-label="本次选用的技能">
            {message.selected_skills.map(skill => (
              <span key={skill.id} className="message-selected-skill-chip" title={skill.display_name || skill.name}>
                <Layers size={11} />
                <span>{skill.display_name || skill.name}</span>
              </span>
            ))}
          </div>
        )}
        {!assistant && !!message.attached_files?.length && <div className="message-attachments">{message.attached_files.map(file => <ChatAttachmentCard key={file.id} file={file} />)}</div>}
        {assistant && (message.usage || message.execution_id) && <div className="message-meta-row">
          {message.usage && <div className={'message-token-usage' + (!message.usage.complete ? ' incomplete' : '')} title="包含本轮工具往返、思考和上下文处理产生的模型请求用量，不等同于可见正文的字数。">{!message.usage.requests ? 'Token 用量未返回' : <>本次输出 {message.usage.unknown_requests ? '≥ ' : ''}{message.usage.output_tokens.toLocaleString()} Token · 输入 {message.usage.input_tokens.toLocaleString()} · 合计 {message.usage.total_tokens.toLocaleString()}{message.usage.unknown_requests ? ' · 部分用量未确认' : ''}</>}</div>}
          {message.execution_id && <button type="button" className="message-execution-link" onClick={() => setExecutionDetailId(message.execution_id!)}><ListChecks size={13} /><span>查看执行详情</span></button>}
        </div>}
        {assistant && tools.filter(event => event.status === 'success' && event.command === 'galaxy-cli task request-upload').map(event => {
          const invitation = event.result as typeof event.result & { upload_request_id?: string; purpose?: string }
          if (!invitation.upload_request_id || !invitation.purpose) return null
          return <UploadRequestCard key={event.id} id={invitation.upload_request_id} purpose={invitation.purpose}
            disabled={busy || uploading} used={!!conversation?.messages.some(item => item.uploaded_file?.file_id === invitation.upload_request_id)}
            onBusyChange={value => { uploadingRef.current = value; if (alive.current) setUploading(value) }}
            onContinue={file => submitText(`已上传“${file.filename}”，请按文件用途继续处理。`, file.file_id)} />
        })}
        {assistant && user.permissions.includes('collaboration:read') && message.collaboration_open &&
          <button type="button" className="collaboration-button" onClick={() => onOpenRequest(message.collaboration_open!.conversation_id)}>
            <ListChecks size={16} />打开需求会话<ArrowUpRight size={14} />
          </button>}
        {assistant && user.permissions.includes('collaboration:read') && sentRequests(message.tool_events).map(event =>
          <button key={event.id} type="button" className="collaboration-button" onClick={() => onOpenRequest(event.result.conversation_id!)}>
            <ListChecks size={16} />{event.result.title || '已发送的需求清单'}<ArrowUpRight size={14} />
          </button>)}
        {assistant && message.tool_events?.filter(event => event.status === 'success' && ['galaxy-cli excel create', 'galaxy-cli file publish'].includes(event.command) && event.result.file_id && event.result.filename).map(event => {
          const file = event.result
          return <div className="chat-file-card" key={event.id}>
            <span className="chat-file-icon">{file.filename?.endsWith('.xlsx') ? <FileSpreadsheet size={24} strokeWidth={1.6} /> : <File size={24} strokeWidth={1.6} />}</span>
            <div className="chat-file-info"><strong>{file.filename}</strong><span>{file.filename?.endsWith('.xlsx') ? 'Excel 工作簿' : (file.filename?.split('.').pop()?.toUpperCase() || '文件')} · {Math.max(1, Math.ceil((file.size ?? 0) / 1024))} KB{file.sheets?.length ? ` · ${file.sheets.length} 个工作表` : ''}</span></div>
            <button type="button" className="chat-file-download" disabled={downloading !== null} aria-label={'下载 ' + file.filename} onClick={() => { void downloadFile(file.file_id!) }}>
              {downloading === file.file_id ? <LoaderCircle className="spin" size={16} /> : <Download size={16} />}<span>{downloading === file.file_id ? '保存中' : '下载文件'}</span>
            </button>
          </div>
        })}
      </div>
    </article>
  }

  return <section className="chat-panel" aria-label="AI 聊天区域" hidden={!active}>
      <header className="chat-header">
        <div className="chat-breadcrumb">
          <strong>{conversation?.title || '小挚工作台'}</strong>
          <span className="breadcrumb-divider">·</span>
          <span>{modelName || '让每一家门店，都拥有智能经营伙伴'}</span>
        </div>
        <div className="chat-header-actions" aria-label="对话操作">
          <button type="button" className="chat-header-action" title="新建对话" aria-label="新建对话" disabled={busy || uploading} onClick={newConversation}>
            <SquarePen size={16} strokeWidth={1.8} /><span>新建对话</span>
          </button>
          <button ref={historyButton} type="button" className={'chat-header-action' + (historyOpen ? ' selected' : '')} title="对话记录" aria-label="对话记录" disabled={busy || uploading}
            aria-expanded={historyOpen} aria-controls="conversation-history" onClick={() => setHistoryOpen(value => !value)}>
            <History size={16} strokeWidth={1.8} /><span>历史记录</span>
          </button>
        </div>
      </header>

      {isSkillReadonly && (
        <div className="conversation-skill-readonly-bar" role="status" aria-label="当前对话已启用只读技能">
          <div className="skill-readonly-main">
            <span className="skill-readonly-pill"><Lock size={13} />只读技能模式</span>
            <div className="skill-readonly-tags">
              {activeSkills.map(skill => {
                const scope = normalizeSkillScope(skill.scope)
                const source = normalizeActivationSource(skill.activation_source)
                return (
                  <span
                    key={skill.id}
                    className="skill-active-chip"
                    title={`${scope === 'shared' ? '公共技能' : '个人技能'} · ${source === 'user' ? '用户指定' : 'AI 自动加载'} · 上传者：${skill.uploaded_by.name}（${skill.uploaded_by.account}）`}
                  >
                    <Layers size={12} />
                    <span>{skill.display_name}</span>
                    <small className={`active-scope-${scope}`}>{scope === 'shared' ? '公共' : '个人'}</small>
                    <small className="active-source">{source === 'user' ? '已指定' : '自动'}</small>
                  </span>
                )
              })}
            </div>
            <span className="skill-readonly-hint">
              此对话已使用只读技能，需要修改业务系统请新建普通对话
              {hasSharedActiveSkill ? '（公共技能仅共享规则与附件，执行仍使用本人账号授权）' : ''}
            </span>
          </div>
          <button
            type="button"
            className="skill-readonly-new-btn"
            disabled={busy || uploading || !!conversationLoading}
            onClick={newConversation}
          >
            <SquarePen size={13} />新建普通对话
          </button>
        </div>
      )}

    {!hasMessages ? <div className="conversation-layout"><div className="chat-content"><div className="chat-start">
      {conversationLoading ? <div className="conversation-loading" role="status"><LoaderCircle size={26} className="spin" /><span>正在打开对话</span><small>正在读取完整消息，请稍候</small></div> : <div className="welcome" aria-labelledby="welcome-heading">
        <div className="welcome-hero">
          <div className="welcome-symbol ai-welcome-avatar"><img src="./brand/assistant-avatar.png" alt="小挚头像" /></div>
          <div className="welcome-copy">
            <h1 id="welcome-heading">你好，<span>{user.name || user.username}</span></h1>
            <p>我是你的智能经营伙伴「小挚」。你可以直接用大白话问我门店数据、订单查询或工作安排。</p>
          </div>
        </div>
        <div className="welcome-prompts" aria-label="常用业务场景">
          {quickPrompts.map(({ icon: Icon, tone, title, desc, prompt }) => (
            <button key={title} type="button" className={`welcome-prompt-card tone-${tone}`} onClick={() => { voice.invalidateContext(); setDraft(prompt); focusEditor() }}>
              <span className="welcome-prompt-icon"><Icon size={19} /></span>
              <div className="welcome-prompt-copy">
                <strong>{title}</strong>
                <span>{desc}</span>
              </div>
              <ArrowUpRight className="welcome-prompt-arrow" size={16} aria-hidden="true" />
            </button>
          ))}
        </div>
      </div>}
    </div></div><div className="conversation-composer">{composer}</div></div> : <div className="conversation-layout">
      {conversationLoading && (
        <div className="conversation-loading-banner" role="status">
          <LoaderCircle size={15} className="spin" />
          <span>正在加载目标对话，当前对话内容已保留…</span>
        </div>
      )}
      <div className="message-scroll" ref={scroll} onScroll={trackScroll}><div className="message-list" role="log" aria-label="聊天消息" aria-live="polite">
        {conversation?.messages.map(messageRow)}
        {failure && <>
          {messageRow({ id: 'failed-user', role: 'user', content: failure.question, created_at: 0, attached_files: failure.files })}
          <div className="chat-failure" role="alert"><strong>这次处理未完成</strong><p>{failure.message}</p>
            <div><button type="button" onClick={() => { void submitText(failure.question, failure.uploadId, failure.files, undefined, failure.skillIds) }}>重试</button>
              <button type="button" onClick={() => { voice.invalidateContext(); setDraft(failure.question); setAttachments(failure.files || []); setSelectedSkillIds(failure.skillIds || []); setFailure(null); focusEditor() }}>编辑问题</button></div>
          </div>
        </>}
        {pending !== null && <>
          {messageRow({ id: 'pending-user', role: 'user', content: pending, created_at: 0, attached_files: pendingFiles, selected_skills: pendingSkills })}
          <article className="chat-message assistant pending-reply"><span className="message-avatar"><img src="./brand/assistant-avatar.png" alt="小挚头像" /></span>
            <div className="message-body"><span className="message-author">小挚</span>
              {request.current && <details key={request.current.id} className="reasoning-disclosure message-process" open>
                <summary><BrainCircuit size={14} strokeWidth={1.7} /><span>{thinkingPreferences.thinking || isKimiK3 ? '思考过程' : '执行过程'}</span><ChevronDown className="reasoning-chevron" size={14} /></summary>
                <div className="message-process-content">
                  {pendingProgress?.reasoning_content && <div className="reasoning-text">{pendingProgress.reasoning_content}</div>}
                  <div role="status">{connectionPaused ? '连接暂时中断，任务仍在服务器运行，正在重连…' : stopping ? '正在停止回复' : pendingProgress?.phase === 'waiting' ? verification ? '等待验证码' : '等待你的选择' : pendingProgress?.phase === 'tool' ? `正在执行${pendingProgress.tool_name ? '：' + pendingProgress.tool_name : '工具'}` : pendingProgress?.phase === 'summarizing' ? '正在整理上下文' : pendingProgress?.phase === 'model' ? '正在思考' : pendingProgress?.phase === 'finishing' ? '正在整理回答' : '正在准备'}</div>
                </div>
              </details>}
              <PendingReply active={active} stopping={stopping} />
            </div>
          </article>
        </>}
      </div></div>
      <div className="conversation-composer">{composer}</div>
    </div>}

    {historyOpen && <aside id="conversation-history" className="history-drawer" aria-label="对话记录">
      <div className="history-heading"><h2>历史对话记录</h2><button ref={historyClose} type="button" className="history-close-button" aria-label="关闭对话记录"
        onClick={() => { setHistoryOpen(false); historyButton.current?.focus() }}><X size={18} /></button></div>
      {historyLoading ? <div className="history-empty"><LoaderCircle size={24} className="spin" /><p>正在读取记录</p></div> : history.length ? <div className="history-list">
        {history.map(item => <div className={'history-entry' + (conversation?.id === item.id ? ' current' : '')} key={item.id}>
          <button type="button" className="history-open" disabled={!!conversationLoading} onClick={() => { void openConversation(item.id) }}><span>{item.title}</span><small>{new Date(item.updated_at * 1000).toLocaleDateString()} · {item.model}</small></button>
          <button type="button" className="history-delete" aria-label={'删除对话 ' + item.title} title="删除对话" onClick={() => { void deleteConversation(item.id) }}><Trash2 size={15} /></button>
        </div>)}
      </div> : <div className="history-empty"><History size={28} strokeWidth={1.4} /><p>暂无对话记录</p></div>}
    </aside>}
    {executionDetailId && <ExecutionDetailModal requestId={executionDetailId} onClose={() => setExecutionDetailId(null)} />}
  </section>
}
