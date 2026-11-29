import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import {
  AlertTriangle,
  ArrowLeft,
  Building2,
  Check,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  LoaderCircle,
  Mail,
  Megaphone,
  Pencil,
  Plus,
  RefreshCw,
  Reply,
  Search,
  Send,
  Trash2,
  UserRound,
  Users,
  X,
} from 'lucide-react'
import { service, ServiceError } from '../service'
import './messages.css'

type Props = {
  kind: MessageKind
  user: CurrentUser
  onBackToAi?: () => void
}

const PAGE_SIZE = 30
const TARGET_PAGE_SIZE = 50
const MAX_AUDIENCE_IDS = 500
const MAX_TITLE_LEN = 160
const MAX_CONTENT_LEN = 20000

function formatLocalDateTime(ms: number | null | undefined): string {
  if (!ms || !Number.isFinite(ms)) return '—'
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(new Date(ms))
}

function formatCompactTime(ms: number | null | undefined): string {
  if (!ms || !Number.isFinite(ms)) return ''
  const date = new Date(ms)
  const now = new Date()
  const sameYear = date.getFullYear() === now.getFullYear()
  const sameDay = sameYear && date.getMonth() === now.getMonth() && date.getDate() === now.getDate()
  if (sameDay) {
    return new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false }).format(date)
  }
  if (sameYear) {
    return new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }).format(date)
  }
  return new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit' }).format(date)
}

function hasInvalidControlChars(text: string, allowNewlines: boolean): boolean {
  for (let i = 0; i < text.length; i++) {
    const code = text.charCodeAt(i)
    if (code < 32) {
      if (allowNewlines && (code === 9 || code === 10 || code === 13)) continue
      return true
    }
  }
  return false
}

function PersonAvatar({ avatar, name, size = 'md' }: { avatar?: string | null; name: string; size?: 'sm' | 'md' }) {
  return (
    <span className={`msg-avatar size-${size}`} aria-hidden="true">
      {avatar ? <img src={avatar} alt={name} /> : <UserRound size={size === 'sm' ? 14 : 17} strokeWidth={1.6} />}
    </span>
  )
}

function formatPersonMeta(person: { account: string; department: string }): string {
  return person.department ? `${person.account} · ${person.department}` : person.account
}

function describeAudience(audience: NoticeAudience | undefined, departments: MessageDepartment[]): string {
  if (!audience) return ''
  if (audience.mode === 'all') return '全体在职账号'
  if (audience.mode === 'departments') {
    const ids = audience.department_ids || []
    if (!ids.length) return '指定部门'
    const names = ids.map(id => departments.find(item => item.id === id)?.name).filter(Boolean) as string[]
    if (names.length === ids.length && names.length <= 4) return `指定部门：${names.join('、')}`
    return `指定部门（共 ${ids.length} 个）`
  }
  const ids = audience.user_ids || []
  return `指定人员（共 ${ids.length} 位）`
}

export default function MessagesCenter({ kind, user, onBackToAi }: Props) {
  const isNotice = kind === 'notice'
  const canRead = user.permissions.includes(isNotice ? 'notice:read' : 'message:read')
  const canCreate = user.permissions.includes(isNotice ? 'notice:create' : 'message:create')
  const canUpdate = isNotice && user.permissions.includes('notice:update')
  const canDelete = isNotice && user.permissions.includes('notice:delete')

  const [view, setView] = useState<'read' | 'compose' | 'edit'>(() => (!canRead && canCreate ? 'compose' : 'read'))
  const [box, setBox] = useState<MessageBox>('inbox')
  const [unreadOnly, setUnreadOnly] = useState(false)
  const [page, setPage] = useState(1)
  const [listData, setListData] = useState<MessageListResponse | null>(null)
  const [listLoading, setListLoading] = useState(false)
  const [listError, setListError] = useState('')

  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [detail, setDetail] = useState<MessageDetail | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState('')
  const [readStatusError, setReadStatusError] = useState('')
  const [versionNotice, setVersionNotice] = useState('')
  const [markingRead, setMarkingRead] = useState(false)

  // Compose state (Notice & Private)
  const [composeTitle, setComposeTitle] = useState('')
  const [composeContent, setComposeContent] = useState('')
  const [audienceMode, setAudienceMode] = useState<'all' | 'departments' | 'users'>('all')
  const [selectedDepartmentIds, setSelectedDepartmentIds] = useState<string[]>([])
  const [selectedUsers, setSelectedUsers] = useState<MessageTargetUser[]>([])
  const [selectedRecipient, setSelectedRecipient] = useState<MessageTargetUser | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [composeError, setComposeError] = useState('')
  const [composeRetryHint, setComposeRetryHint] = useState(false)
  const [bannerSuccess, setBannerSuccess] = useState('')
  const [bannerWarning, setBannerWarning] = useState('')

  // Recipient / Department picker state
  const [departments, setDepartments] = useState<MessageDepartment[]>([])
  const [departmentsLoading, setDepartmentsLoading] = useState(false)
  const [departmentsError, setDepartmentsError] = useState('')
  const [targetQuery, setTargetQuery] = useState('')
  const [debouncedQuery, setDebouncedQuery] = useState('')
  const [targetDepartmentId, setTargetDepartmentId] = useState('')
  const [targetPage, setTargetPage] = useState(1)
  const [targetsData, setTargetsData] = useState<MessageTargetsResponse | null>(null)
  const [targetsLoading, setTargetsLoading] = useState(false)
  const [targetsError, setTargetsError] = useState('')

  // Edit / Delete notice state
  const [editTitle, setEditTitle] = useState('')
  const [editContent, setEditContent] = useState('')
  const [editSubmitting, setEditSubmitting] = useState(false)
  const [editError, setEditError] = useState('')
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false)
  const [deleting, setDeleting] = useState(false)

  const aliveRef = useRef(true)
  const listSeqRef = useRef(0)
  const detailSeqRef = useRef(0)
  const targetSeqRef = useRef(0)
  const markedKeyRef = useRef<Set<string>>(new Set())
  const requireManualReadRef = useRef<Set<string>>(new Set())
  const composeRequestRef = useRef<{ signature: string; requestId: string } | null>(null)

  useEffect(() => {
    aliveRef.current = true
    return () => { aliveRef.current = false }
  }, [])

  useEffect(() => {
    if (!canRead && canCreate && view === 'read') setView('compose')
  }, [canRead, canCreate, view])

  // Debounce recipient search input
  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedQuery(targetQuery.trim())
      setTargetPage(1)
    }, 240)
    return () => clearTimeout(timer)
  }, [targetQuery])

  const loadList = useCallback(async (targetBox = box, targetUnread = unreadOnly, targetPageNum = page, quiet = false) => {
    if (!canRead) return
    const seq = ++listSeqRef.current
    if (!quiet) setListLoading(true)
    setListError('')
    try {
      const response = await service<MessageListResponse>('messages.list', {
        kind,
        box: targetBox,
        unread: targetBox === 'inbox' ? targetUnread : false,
        page: targetPageNum,
        page_size: PAGE_SIZE,
      })
      if (!aliveRef.current || seq !== listSeqRef.current) return
      setListData(response)
    } catch (reason) {
      if (!aliveRef.current || seq !== listSeqRef.current) return
      const err = reason as ServiceError
      setListError(err.message || '加载消息列表失败。')
      if (err.status === 403) window.dispatchEvent(new Event('galaxy:permissions-changed'))
    } finally {
      if (aliveRef.current && seq === listSeqRef.current) setListLoading(false)
    }
  }, [box, canRead, kind, page, unreadOnly])

  useEffect(() => {
    if (!canRead) return
    void loadList(box, unreadOnly, page)
  }, [canRead, box, unreadOnly, page, loadList])

  const loadDetail = useCallback(async (id: string, options?: { keepVersionNotice?: boolean }) => {
    if (!canRead) return
    const seq = ++detailSeqRef.current
    setDetailLoading(true)
    setDetailError('')
    setReadStatusError('')
    if (!options?.keepVersionNotice) setVersionNotice('')
    try {
      const response = await service<MessageDetail>('messages.detail', { kind, id })
      if (!aliveRef.current || seq !== detailSeqRef.current) return
      setDetail(response)
    } catch (reason) {
      if (!aliveRef.current || seq !== detailSeqRef.current) return
      const err = reason as ServiceError
      setDetail(null)
      setDetailError(err.message || '读取消息详情失败。')
      if (err.status === 403) window.dispatchEvent(new Event('galaxy:permissions-changed'))
    } finally {
      if (aliveRef.current && seq === detailSeqRef.current) setDetailLoading(false)
    }
  }, [canRead, kind])

  const markDetailRead = useCallback(async (target: MessageDetail) => {
    if (!target.is_recipient || target.read !== false) return
    const markKey = `${target.id}:${target.revision}`
    markedKeyRef.current.add(markKey)
    setMarkingRead(true)
    setReadStatusError('')
    try {
      const result = await service<MessageReadResult>('messages.read', {
        kind,
        id: target.id,
        revision: target.revision,
      })
      if (!aliveRef.current) return
      requireManualReadRef.current.delete(target.id)
      setVersionNotice('')
      setDetail(current =>
        current && current.id === target.id && current.revision === target.revision
          ? { ...current, read: true, read_at_ms: result.read_at_ms }
          : current,
      )
      setListData(current =>
        current
          ? {
              ...current,
              messages: current.messages.map(item =>
                item.id === target.id && item.revision === target.revision
                  ? { ...item, read: true, read_at_ms: result.read_at_ms }
                  : item,
              ),
            }
          : current,
      )
      window.dispatchEvent(new Event('galaxy-messages-refresh'))
    } catch (reason) {
      if (!aliveRef.current) return
      markedKeyRef.current.delete(markKey)
      const err = reason as ServiceError
      if (err.status === 409 || err.code === 'message_changed') {
        requireManualReadRef.current.add(target.id)
        setVersionNotice('公告内容已更新，已刷新最新版本，请阅读后确认已读。')
        void loadDetail(target.id, { keepVersionNotice: true })
        void loadList(box, unreadOnly, page, true)
      } else {
        setReadStatusError(err.message || '标记已读失败，请重试。')
        if (err.status === 403) window.dispatchEvent(new Event('galaxy:permissions-changed'))
      }
    } finally {
      if (aliveRef.current) setMarkingRead(false)
    }
  }, [box, kind, loadDetail, loadList, page, unreadOnly])

  // Explicit mark-read ONLY after detail content has rendered in DOM
  useEffect(() => {
    if (view !== 'read' || !detail || !detail.is_recipient || detail.read !== false) return
    if (requireManualReadRef.current.has(detail.id)) return
    const markKey = `${detail.id}:${detail.revision}`
    if (markedKeyRef.current.has(markKey)) return
    void markDetailRead(detail)
  }, [view, detail, markDetailRead])

  // Load departments for notice:create (used in compose audience/filter and audience display)
  useEffect(() => {
    if (!isNotice || !canCreate) return
    let valid = true
    setDepartmentsLoading(true)
    setDepartmentsError('')
    void service<{ departments: MessageDepartment[] }>('messages.departments')
      .then(result => {
        if (valid) setDepartments(result.departments)
      })
      .catch(reason => {
        if (valid) setDepartmentsError((reason as Error).message || '读取部门列表失败。')
      })
      .finally(() => {
        if (valid) setDepartmentsLoading(false)
      })
    return () => { valid = false }
  }, [isNotice, canCreate])

  // Load target users when in compose view and user selection is needed
  const needsTargetPicker = view === 'compose' && canCreate && (!isNotice || audienceMode === 'users')
  useEffect(() => {
    if (!needsTargetPicker) return
    const seq = ++targetSeqRef.current
    setTargetsLoading(true)
    setTargetsError('')
    void service<MessageTargetsResponse>('messages.targets', {
      kind,
      q: debouncedQuery || undefined,
      department_id: isNotice && targetDepartmentId ? targetDepartmentId : undefined,
      page: targetPage,
      page_size: TARGET_PAGE_SIZE,
    })
      .then(result => {
        if (aliveRef.current && seq === targetSeqRef.current) setTargetsData(result)
      })
      .catch(reason => {
        if (!aliveRef.current || seq !== targetSeqRef.current) return
        const err = reason as ServiceError
        setTargetsError(err.message || '读取可选接收人失败。')
        if (err.status === 403) window.dispatchEvent(new Event('galaxy:permissions-changed'))
      })
      .finally(() => {
        if (aliveRef.current && seq === targetSeqRef.current) setTargetsLoading(false)
      })
  }, [needsTargetPicker, kind, debouncedQuery, targetDepartmentId, targetPage, isNotice])

  // Close delete modal on Escape
  useEffect(() => {
    if (!deleteDialogOpen) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !deleting) setDeleteDialogOpen(false)
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [deleteDialogOpen, deleting])

  function openMessage(item: MessageSummary) {
    setBannerSuccess('')
    setBannerWarning('')
    setSelectedId(item.id)
    setView('read')
    void loadDetail(item.id)
  }

  function startCompose(replyTarget?: MessagePerson) {
    setBannerSuccess('')
    setBannerWarning('')
    setComposeError('')
    setComposeRetryHint(false)
    composeRequestRef.current = null
    setComposeTitle('')
    setComposeContent('')
    setAudienceMode('all')
    setSelectedDepartmentIds([])
    setSelectedUsers([])
    setTargetQuery('')
    setDebouncedQuery('')
    setTargetDepartmentId('')
    setTargetPage(1)
    if (!isNotice && replyTarget) {
      setSelectedRecipient({
        user_id: replyTarget.user_id,
        employee_id: null,
        account: replyTarget.account,
        name: replyTarget.name,
        avatar: replyTarget.avatar,
        department: replyTarget.department,
      })
    } else {
      setSelectedRecipient(null)
    }
    setView('compose')
  }

  function startEdit() {
    if (!detail || !isNotice || !detail.can_edit || !canUpdate) return
    setBannerSuccess('')
    setBannerWarning('')
    setEditError('')
    setEditTitle(detail.title)
    setEditContent(detail.content)
    setView('edit')
  }

  function toggleDepartment(id: string) {
    setSelectedDepartmentIds(current => {
      if (current.includes(id)) return current.filter(item => item !== id)
      if (current.length >= MAX_AUDIENCE_IDS) {
        setComposeError(`最多只能选择 ${MAX_AUDIENCE_IDS} 个部门。`)
        return current
      }
      setComposeError('')
      return [...current, id]
    })
  }

  function toggleTargetUser(target: MessageTargetUser) {
    if (!isNotice) {
      setSelectedRecipient(target)
      setComposeError('')
      return
    }
    setSelectedUsers(current => {
      if (current.some(item => item.user_id === target.user_id)) {
        return current.filter(item => item.user_id !== target.user_id)
      }
      if (current.length >= MAX_AUDIENCE_IDS) {
        setComposeError(`最多只能选择 ${MAX_AUDIENCE_IDS} 位员工。`)
        return current
      }
      setComposeError('')
      return [...current, target]
    })
  }

  const selectedUserIdSet = useMemo(() => new Set(selectedUsers.map(item => item.user_id)), [selectedUsers])

  async function submitCompose(event: FormEvent) {
    event.preventDefault()
    if (submitting || !canCreate) return
    setComposeError('')
    setComposeRetryHint(false)
    setBannerSuccess('')
    setBannerWarning('')

    if (isNotice) {
      const trimmedTitle = composeTitle.trim()
      if (!trimmedTitle || trimmedTitle.length > MAX_TITLE_LEN || hasInvalidControlChars(trimmedTitle, false)) {
        setComposeError(`公告标题需为 1–${MAX_TITLE_LEN} 个非空字符。`)
        return
      }
      if (!composeContent.trim() || composeContent.length > MAX_CONTENT_LEN || hasInvalidControlChars(composeContent, true)) {
        setComposeError(`公告正文需为 1–${MAX_CONTENT_LEN} 个非空字符。`)
        return
      }
      let audience: NoticeAudience
      if (audienceMode === 'all') {
        audience = { mode: 'all' }
      } else if (audienceMode === 'departments') {
        const uniqueDeps = Array.from(new Set(selectedDepartmentIds))
        if (!uniqueDeps.length) { setComposeError('请至少选择一个接收部门。'); return }
        if (uniqueDeps.length > MAX_AUDIENCE_IDS) { setComposeError(`最多选择 ${MAX_AUDIENCE_IDS} 个部门。`); return }
        audience = { mode: 'departments', department_ids: uniqueDeps }
      } else {
        const uniqueUsers = Array.from(new Set(selectedUsers.map(item => item.user_id)))
        if (!uniqueUsers.length) { setComposeError('请至少选择一位接收人员。'); return }
        if (uniqueUsers.length > MAX_AUDIENCE_IDS) { setComposeError(`最多选择 ${MAX_AUDIENCE_IDS} 位人员。`); return }
        audience = { mode: 'users', user_ids: uniqueUsers }
      }

      const canonicalAudience =
        audience.mode === 'departments'
          ? { mode: 'departments', department_ids: [...audience.department_ids].sort() }
          : audience.mode === 'users'
            ? { mode: 'users', user_ids: [...audience.user_ids].sort() }
            : { mode: 'all' }
      const signature = JSON.stringify(['notice', trimmedTitle, composeContent, canonicalAudience])
      const requestId =
        composeRequestRef.current && composeRequestRef.current.signature === signature
          ? composeRequestRef.current.requestId
          : crypto.randomUUID()
      composeRequestRef.current = { signature, requestId }

      setSubmitting(true)
      try {
        const result = await service<MessageCreateResult>('messages.createNotice', {
          request_id: requestId,
          title: trimmedTitle,
          content: composeContent,
          audience,
        })
        if (!aliveRef.current) return
        composeRequestRef.current = null
        window.dispatchEvent(new Event('galaxy-messages-refresh'))
        if (result.deleted) {
          setBannerWarning('该发送请求对应的旧公告已删除，不会重新恢复发送；如需发布请重新填写并发布。')
        } else if (result.request_reused) {
          setBannerSuccess(`该公告此前已发送成功（未重复发送，送达 ${result.recipient_count} 位同事）。`)
        } else {
          setBannerSuccess(`公告已发布，送达 ${result.recipient_count} 位同事。`)
        }
        setComposeTitle('')
        setComposeContent('')
        setAudienceMode('all')
        setSelectedDepartmentIds([])
        setSelectedUsers([])
        if (canRead) {
          setBox('sent')
          setUnreadOnly(false)
          setPage(1)
          setView('read')
          void loadList('sent', false, 1)
          if (!result.deleted) {
            setSelectedId(result.id)
            void loadDetail(result.id)
          }
        }
      } catch (reason) {
        if (!aliveRef.current) return
        const err = reason as ServiceError
        if (err.status === 409 && err.code === 'message_request_conflict') {
          composeRequestRef.current = null
          setComposeError(err.message || '此发送请求已用于不同内容，请重新提交。')
        } else {
          setComposeError(err.message || '发布公告失败，请稍后重试。')
          if (err.retryable) setComposeRetryHint(true)
          if (err.status === 403) window.dispatchEvent(new Event('galaxy:permissions-changed'))
        }
      } finally {
        if (aliveRef.current) setSubmitting(false)
      }
      return
    }

    // Private message submit
    if (!selectedRecipient) {
      setComposeError('请先选择一位接收人。')
      return
    }
    if (!composeContent.trim() || composeContent.length > MAX_CONTENT_LEN || hasInvalidControlChars(composeContent, true)) {
      setComposeError(`私信正文需为 1–${MAX_CONTENT_LEN} 个非空字符。`)
      return
    }
    const signature = JSON.stringify(['private', selectedRecipient.user_id, composeContent])
    const requestId =
      composeRequestRef.current && composeRequestRef.current.signature === signature
        ? composeRequestRef.current.requestId
        : crypto.randomUUID()
    composeRequestRef.current = { signature, requestId }

    setSubmitting(true)
    try {
      const result = await service<MessageCreateResult>('messages.createPrivate', {
        request_id: requestId,
        recipient_user_id: selectedRecipient.user_id,
        content: composeContent,
      })
      if (!aliveRef.current) return
      composeRequestRef.current = null
      window.dispatchEvent(new Event('galaxy-messages-refresh'))
      if (result.deleted) {
        setBannerWarning('该发送请求对应的消息已失效，未重新发送。')
      } else if (result.request_reused) {
        setBannerSuccess(`该私信此前已发送给 ${selectedRecipient.name}（未重复发送）。`)
      } else {
        setBannerSuccess(`私信已发送给 ${selectedRecipient.name}。`)
      }
      setComposeContent('')
      setSelectedRecipient(null)
      if (canRead) {
        setBox('sent')
        setUnreadOnly(false)
        setPage(1)
        setView('read')
        void loadList('sent', false, 1)
        if (!result.deleted) {
          setSelectedId(result.id)
          void loadDetail(result.id)
        }
      }
    } catch (reason) {
      if (!aliveRef.current) return
      const err = reason as ServiceError
      if (err.status === 409 && err.code === 'message_request_conflict') {
        composeRequestRef.current = null
        setComposeError(err.message || '此发送请求已用于不同内容，请重新提交。')
      } else {
        setComposeError(err.message || '发送私信失败，请稍后重试。')
        if (err.retryable) setComposeRetryHint(true)
        if (err.status === 403) window.dispatchEvent(new Event('galaxy:permissions-changed'))
      }
    } finally {
      if (aliveRef.current) setSubmitting(false)
    }
  }

  async function submitEdit(event: FormEvent) {
    event.preventDefault()
    if (!detail || !isNotice || editSubmitting) return
    setEditError('')
    const trimmedTitle = editTitle.trim()
    if (!trimmedTitle || trimmedTitle.length > MAX_TITLE_LEN || hasInvalidControlChars(trimmedTitle, false)) {
      setEditError(`公告标题需为 1–${MAX_TITLE_LEN} 个非空字符。`)
      return
    }
    if (!editContent.trim() || editContent.length > MAX_CONTENT_LEN || hasInvalidControlChars(editContent, true)) {
      setEditError(`公告正文需为 1–${MAX_CONTENT_LEN} 个非空字符。`)
      return
    }
    setEditSubmitting(true)
    try {
      await service<NoticeUpdateResult>('messages.updateNotice', {
        id: detail.id,
        revision: detail.revision,
        title: trimmedTitle,
        content: editContent,
      })
      if (!aliveRef.current) return
      setView('read')
      setBannerSuccess('公告已修改，接收人将收到新版本未读提示。')
      window.dispatchEvent(new Event('galaxy-messages-refresh'))
      void loadDetail(detail.id)
      void loadList(box, unreadOnly, page, true)
    } catch (reason) {
      if (!aliveRef.current) return
      const err = reason as ServiceError
      setEditError(err.message || '修改公告失败。')
      if (err.status === 409 || err.code === 'message_changed') {
        void loadDetail(detail.id)
        void loadList(box, unreadOnly, page, true)
      }
      if (err.status === 403) window.dispatchEvent(new Event('galaxy:permissions-changed'))
    } finally {
      if (aliveRef.current) setEditSubmitting(false)
    }
  }

  async function confirmDeleteNotice() {
    if (!detail || !isNotice || deleting) return
    setDeleting(true)
    setDetailError('')
    try {
      await service<NoticeDeleteResult>('messages.deleteNotice', {
        id: detail.id,
        revision: detail.revision,
      })
      if (!aliveRef.current) return
      setDeleteDialogOpen(false)
      setDetail(null)
      setSelectedId(null)
      setBannerSuccess('公告已删除。')
      window.dispatchEvent(new Event('galaxy-messages-refresh'))
      void loadList(box, unreadOnly, page)
    } catch (reason) {
      if (!aliveRef.current) return
      const err = reason as ServiceError
      setDeleteDialogOpen(false)
      setDetailError(err.message || '删除公告失败。')
      if (err.status === 409 || err.code === 'message_changed') {
        void loadDetail(detail.id)
        void loadList(box, unreadOnly, page, true)
      }
      if (err.status === 403) window.dispatchEvent(new Event('galaxy:permissions-changed'))
    } finally {
      if (aliveRef.current) setDeleting(false)
    }
  }

  const totalPages = Math.max(1, Math.ceil((listData?.total || 0) / PAGE_SIZE))
  const targetTotalPages = Math.max(1, Math.ceil((targetsData?.total || 0) / TARGET_PAGE_SIZE))
  const pageTitle = isNotice ? '公司公告' : '同事私信'
  const composeActionLabel = isNotice ? '发布公告' : '写私信'
  const replyPeer = detail && !isNotice
    ? (detail.sender.user_id === user.id ? detail.recipient || detail.sender : detail.sender)
    : null

  return (
    <section className="console-panel messages-panel" aria-label={pageTitle}>
      <header className="messages-topbar">
        <div className="messages-topbar-left">
          <span className={`messages-page-icon tone-${kind}`}>
            {isNotice ? <Megaphone size={18} /> : <Mail size={18} />}
          </span>
          <div>
            <h1>{pageTitle}</h1>
            <span>{isNotice ? '查看与发布公司内部通知公告' : '与公司同事一对一沟通，仅收发双方可见'}</span>
          </div>
        </div>
        <div className="messages-topbar-actions">
          {onBackToAi && (
            <button type="button" className="console-ghost" onClick={onBackToAi}>
              <ArrowLeft size={14} />返回小挚助手
            </button>
          )}
          {canRead && (
            <button
              type="button"
              className="console-ghost"
              disabled={listLoading}
              aria-label="刷新列表"
              onClick={() => {
                void loadList(box, unreadOnly, page)
                if (selectedId && view === 'read') void loadDetail(selectedId)
                window.dispatchEvent(new Event('galaxy-messages-refresh'))
              }}
            >
              <RefreshCw size={14} className={listLoading ? 'spin' : ''} />刷新
            </button>
          )}
          {canCreate && view !== 'compose' && (
            <button type="button" className="console-primary" onClick={() => startCompose()}>
              <Plus size={15} />{composeActionLabel}
            </button>
          )}
        </div>
      </header>

      {(bannerSuccess || bannerWarning) && (
        <div className="messages-banners">
          {bannerSuccess && (
            <div className="messages-banner success" role="status">
              <CheckCircle2 size={15} />
              <span>{bannerSuccess}</span>
              <button type="button" aria-label="关闭提示" onClick={() => setBannerSuccess('')}><X size={14} /></button>
            </div>
          )}
          {bannerWarning && (
            <div className="messages-banner warning" role="alert">
              <AlertTriangle size={15} />
              <span>{bannerWarning}</span>
              <button type="button" aria-label="关闭提示" onClick={() => setBannerWarning('')}><X size={14} /></button>
            </div>
          )}
        </div>
      )}

      {!canRead && !canCreate ? (
        <div className="messages-single-pane">
          <div className="console-empty">
            <div className="console-empty-icon">{isNotice ? <Megaphone size={24} /> : <Mail size={24} />}</div>
            <h2>暂无{isNotice ? '公告' : '私信'}访问权限</h2>
            <p>请联系管理员在权限管理中为您开启「消息（公告与私信）」相关权限。</p>
          </div>
        </div>
      ) : (
        <div className={`messages-workspace${!canRead ? ' compose-only' : ''}`}>
          {canRead && (
            <aside className="messages-list-pane" aria-label={`${pageTitle}列表`}>
              <div className="messages-list-controls">
                <div className="messages-box-tabs" role="tablist" aria-label="信箱分类">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={box === 'inbox'}
                    className={box === 'inbox' ? 'active' : ''}
                    onClick={() => { setBox('inbox'); setPage(1) }}
                  >
                    收件箱
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={box === 'sent'}
                    className={box === 'sent' ? 'active' : ''}
                    onClick={() => { setBox('sent'); setUnreadOnly(false); setPage(1) }}
                  >
                    {isNotice ? '已发布' : '已发送'}
                  </button>
                </div>
                {box === 'inbox' && (
                  <label className="messages-unread-filter">
                    <input
                      type="checkbox"
                      checked={unreadOnly}
                      onChange={event => { setUnreadOnly(event.target.checked); setPage(1) }}
                    />
                    <span>仅看未读</span>
                  </label>
                )}
              </div>

              {listError && <div className="messages-inline-error" role="alert">{listError}</div>}

              <div className="messages-list-scroll">
                {listLoading && !listData ? (
                  <div className="messages-pane-state" role="status">
                    <LoaderCircle size={20} className="spin" />
                    <span>正在加载列表…</span>
                  </div>
                ) : !listData?.messages.length ? (
                  <div className="messages-pane-state">
                    {isNotice ? <Megaphone size={26} strokeWidth={1.4} /> : <Mail size={26} strokeWidth={1.4} />}
                    <strong>{unreadOnly ? '没有未读消息' : box === 'sent' ? (isNotice ? '暂无已发布公告' : '暂无已发送私信') : (isNotice ? '暂无收到的公告' : '暂无收到的私信')}</strong>
                    <span>{box === 'inbox' && unreadOnly ? '取消“仅看未读”可查看全部历史记录' : '有新消息时会显示在这里'}</span>
                  </div>
                ) : (
                  <ul className="messages-card-list">
                    {listData.messages.map(item => {
                      const isUnread = item.is_recipient && item.read === false
                      const isSenderOnly = item.read === null
                      const peer = isNotice
                        ? item.sender
                        : (box === 'sent' ? (item.recipient || item.sender) : item.sender)
                      const isSelected = view !== 'compose' && selectedId === item.id
                      return (
                        <li key={item.id}>
                          <button
                            type="button"
                            className={`messages-list-card${isSelected ? ' selected' : ''}${isUnread ? ' unread' : ''}`}
                            onClick={() => openMessage(item)}
                          >
                            <div className="msg-card-top">
                              <div className="msg-card-person">
                                <PersonAvatar avatar={peer.avatar} name={peer.name} size="sm" />
                                <strong title={peer.name}>
                                  {!isNotice && box === 'sent' ? `发给 ${peer.name}` : peer.name}
                                </strong>
                                {peer.department && <span className="msg-card-dept">{peer.department}</span>}
                              </div>
                              <time className="msg-card-time">{formatCompactTime(item.created_at_ms)}</time>
                            </div>
                            {isNotice && <div className="msg-card-title">{item.title}</div>}
                            <p className="msg-card-preview">{item.preview}</p>
                            <div className="msg-card-tags">
                              {isUnread && <span className="msg-tag unread">未读</span>}
                              {item.is_recipient && item.read === true && <span className="msg-tag read">已读</span>}
                              {isSenderOnly && <span className="msg-tag neutral">仅发布人</span>}
                              {item.updated_at_ms > item.created_at_ms && <span className="msg-tag edited">已修改</span>}
                            </div>
                          </button>
                        </li>
                      )
                    })}
                  </ul>
                )}
              </div>

              {listData && listData.total > 0 && (
                <footer className="messages-pagination">
                  <span>共 {listData.total} 条 · 第 {page}/{totalPages} 页</span>
                  <div>
                    <button type="button" disabled={page <= 1 || listLoading} aria-label="上一页" onClick={() => setPage(p => Math.max(1, p - 1))}>
                      <ChevronLeft size={15} />
                    </button>
                    <button type="button" disabled={page >= totalPages || listLoading} aria-label="下一页" onClick={() => setPage(p => Math.min(totalPages, p + 1))}>
                      <ChevronRight size={15} />
                    </button>
                  </div>
                </footer>
              )}
            </aside>
          )}

          <div className="messages-main-pane">
            {view === 'compose' && canCreate ? (
              <form className="messages-editor-form" onSubmit={submitCompose} noValidate>
                <div className="messages-editor-header">
                  <div>
                    <h2>{isNotice ? '发布新公告' : '发送新私信'}</h2>
                    <p>{isNotice ? '公告按发布时的接收范围送达，支持纯文本换行显示。' : '私信仅收发双方可见，发送后不可编辑或撤回。'}</p>
                  </div>
                  {canRead && (
                    <button type="button" className="console-ghost" disabled={submitting} onClick={() => setView('read')}>
                      取消
                    </button>
                  )}
                </div>

                {isNotice ? (
                  <>
                    <div className="msg-field">
                      <label htmlFor="notice-title-input">公告标题</label>
                      <input
                        id="notice-title-input"
                        type="text"
                        maxLength={MAX_TITLE_LEN}
                        disabled={submitting}
                        placeholder="请输入清晰简洁的公告标题（1–160 字）"
                        value={composeTitle}
                        onChange={event => { setComposeTitle(event.target.value); setComposeError(''); setComposeRetryHint(false) }}
                      />
                      <span className="msg-field-hint">{composeTitle.trim().length} / {MAX_TITLE_LEN}</span>
                    </div>

                    <div className="msg-field">
                      <span className="msg-field-label">接收范围</span>
                      <div className="msg-audience-tabs" role="radiogroup" aria-label="公告接收范围">
                        {([
                          ['all', '全体在职账号', Users],
                          ['departments', '指定部门', Building2],
                          ['users', '指定人员', UserRound],
                        ] as const).map(([modeKey, label, Icon]) => (
                          <button
                            key={modeKey}
                            type="button"
                            role="radio"
                            aria-checked={audienceMode === modeKey}
                            disabled={submitting}
                            className={`msg-audience-tab${audienceMode === modeKey ? ' active' : ''}`}
                            onClick={() => { setAudienceMode(modeKey); setComposeError(''); setComposeRetryHint(false) }}
                          >
                            <Icon size={15} /><span>{label}</span>
                          </button>
                        ))}
                      </div>

                      {audienceMode === 'all' && (
                        <p className="msg-scope-note">将发送给当前公司全部有效在职账号；发布后人员调岗或入离职不会追溯改变本条公告的接收范围。</p>
                      )}

                      {audienceMode === 'departments' && (
                        <div className="msg-picker-box">
                          <div className="msg-picker-head">
                            <span>选择接收部门（已选 {selectedDepartmentIds.length} / {MAX_AUDIENCE_IDS}）</span>
                            {selectedDepartmentIds.length > 0 && (
                              <button type="button" className="msg-link-btn" onClick={() => setSelectedDepartmentIds([])}>清空已选</button>
                            )}
                          </div>
                          {departmentsError && <div className="messages-inline-error" role="alert">{departmentsError}</div>}
                          {departmentsLoading ? (
                            <div className="msg-picker-empty"><LoaderCircle size={16} className="spin" />正在加载部门…</div>
                          ) : !departments.length ? (
                            <div className="msg-picker-empty">暂无可选部门</div>
                          ) : (
                            <div className="msg-dept-grid">
                              {departments.map(dept => {
                                const checked = selectedDepartmentIds.includes(dept.id)
                                return (
                                  <button
                                    key={dept.id}
                                    type="button"
                                    className={`msg-dept-option${checked ? ' selected' : ''}`}
                                    aria-pressed={checked}
                                    disabled={submitting}
                                    onClick={() => toggleDepartment(dept.id)}
                                  >
                                    <span className="msg-check-box">{checked && <Check size={12} strokeWidth={3} />}</span>
                                    <span className="msg-dept-name">{dept.name}</span>
                                    <small>{dept.employee_count} 人</small>
                                  </button>
                                )
                              })}
                            </div>
                          )}
                        </div>
                      )}

                      {audienceMode === 'users' && (
                        <div className="msg-picker-box">
                          <div className="msg-picker-head">
                            <span>选择接收人员（已选 {selectedUsers.length} / {MAX_AUDIENCE_IDS}）</span>
                            {selectedUsers.length > 0 && (
                              <button type="button" className="msg-link-btn" onClick={() => setSelectedUsers([])}>清空已选</button>
                            )}
                          </div>
                          {selectedUsers.length > 0 && (
                            <div className="msg-selected-chips" aria-label="已选接收人员">
                              {selectedUsers.map(item => (
                                <span key={item.user_id} className="msg-chip">
                                  <span>{item.name}</span>
                                  <small>{item.account}</small>
                                  <button type="button" aria-label={`移除 ${item.name}`} onClick={() => toggleTargetUser(item)}>
                                    <X size={12} />
                                  </button>
                                </span>
                              ))}
                            </div>
                          )}
                          <div className="msg-picker-filters">
                            <label className="msg-picker-search">
                              <Search size={14} />
                              <input
                                type="search"
                                placeholder="按姓名或账号搜索在职同事"
                                value={targetQuery}
                                onChange={event => setTargetQuery(event.target.value)}
                              />
                            </label>
                            {departments.length > 0 && (
                              <select
                                aria-label="按部门筛选人员"
                                value={targetDepartmentId}
                                onChange={event => { setTargetDepartmentId(event.target.value); setTargetPage(1) }}
                              >
                                <option value="">全部部门</option>
                                {departments.map(dept => (
                                  <option key={dept.id} value={dept.id}>{dept.name}（{dept.employee_count}）</option>
                                ))}
                              </select>
                            )}
                          </div>
                          {targetsError && <div className="messages-inline-error" role="alert">{targetsError}</div>}
                          {targetsLoading ? (
                            <div className="msg-picker-empty"><LoaderCircle size={16} className="spin" />正在查询人员…</div>
                          ) : !targetsData?.users.length ? (
                            <div className="msg-picker-empty">没有匹配的可接收人员</div>
                          ) : (
                            <ul className="msg-user-list">
                              {targetsData.users.map(item => {
                                const checked = selectedUserIdSet.has(item.user_id)
                                return (
                                  <li key={item.user_id}>
                                    <button
                                      type="button"
                                      className={`msg-user-option${checked ? ' selected' : ''}`}
                                      aria-pressed={checked}
                                      disabled={submitting}
                                      onClick={() => toggleTargetUser(item)}
                                    >
                                      <span className="msg-check-box">{checked && <Check size={12} strokeWidth={3} />}</span>
                                      <PersonAvatar avatar={item.avatar} name={item.name} size="sm" />
                                      <span className="msg-user-info">
                                        <strong>{item.name}</strong>
                                        <small>{formatPersonMeta(item)}</small>
                                      </span>
                                    </button>
                                  </li>
                                )
                              })}
                            </ul>
                          )}
                          {targetsData && targetsData.total > TARGET_PAGE_SIZE && (
                            <div className="msg-picker-pager">
                              <span>共 {targetsData.total} 人 · 第 {targetPage}/{targetTotalPages} 页</span>
                              <div>
                                <button type="button" disabled={targetPage <= 1 || targetsLoading} onClick={() => setTargetPage(p => Math.max(1, p - 1))}>上一页</button>
                                <button type="button" disabled={targetPage >= targetTotalPages || targetsLoading} onClick={() => setTargetPage(p => Math.min(targetTotalPages, p + 1))}>下一页</button>
                              </div>
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  </>
                ) : (
                  <div className="msg-field">
                    <span className="msg-field-label">接收人</span>
                    {selectedRecipient && (
                      <div className="msg-selected-single">
                        <PersonAvatar avatar={selectedRecipient.avatar} name={selectedRecipient.name} size="sm" />
                        <div>
                          <strong>{selectedRecipient.name}</strong>
                          <span>{formatPersonMeta(selectedRecipient)}</span>
                        </div>
                        <button type="button" className="console-ghost" disabled={submitting} onClick={() => setSelectedRecipient(null)}>
                          更换接收人
                        </button>
                      </div>
                    )}
                    <div className="msg-picker-box">
                      <div className="msg-picker-filters">
                        <label className="msg-picker-search">
                          <Search size={14} />
                          <input
                            type="search"
                            placeholder="搜索同事姓名或账号"
                            value={targetQuery}
                            onChange={event => setTargetQuery(event.target.value)}
                          />
                        </label>
                      </div>
                      {targetsError && <div className="messages-inline-error" role="alert">{targetsError}</div>}
                      {targetsLoading ? (
                        <div className="msg-picker-empty"><LoaderCircle size={16} className="spin" />正在查询同事…</div>
                      ) : !targetsData?.users.length ? (
                        <div className="msg-picker-empty">没有匹配的可接收同事</div>
                      ) : (
                        <ul className="msg-user-list">
                          {targetsData.users.map(item => {
                            const selected = selectedRecipient?.user_id === item.user_id
                            return (
                              <li key={item.user_id}>
                                <button
                                  type="button"
                                  className={`msg-user-option${selected ? ' selected' : ''}`}
                                  aria-pressed={selected}
                                  disabled={submitting}
                                  onClick={() => toggleTargetUser(item)}
                                >
                                  <span className="msg-radio-dot">{selected && <i />}</span>
                                  <PersonAvatar avatar={item.avatar} name={item.name} size="sm" />
                                  <span className="msg-user-info">
                                    <strong>{item.name}</strong>
                                    <small>{formatPersonMeta(item)}</small>
                                  </span>
                                </button>
                              </li>
                            )
                          })}
                        </ul>
                      )}
                      {targetsData && targetsData.total > TARGET_PAGE_SIZE && (
                        <div className="msg-picker-pager">
                          <span>共 {targetsData.total} 人 · 第 {targetPage}/{targetTotalPages} 页</span>
                          <div>
                            <button type="button" disabled={targetPage <= 1 || targetsLoading} onClick={() => setTargetPage(p => Math.max(1, p - 1))}>上一页</button>
                            <button type="button" disabled={targetPage >= targetTotalPages || targetsLoading} onClick={() => setTargetPage(p => Math.min(targetTotalPages, p + 1))}>下一页</button>
                          </div>
                        </div>
                      )}
                    </div>
                  </div>
                )}

                <div className="msg-field">
                  <label htmlFor="message-content-input">{isNotice ? '公告正文' : '私信内容'}</label>
                  <textarea
                    id="message-content-input"
                    rows={8}
                    maxLength={MAX_CONTENT_LEN}
                    disabled={submitting}
                    placeholder={isNotice ? '请输入公告正文内容（支持换行，按纯文本显示）' : '请输入要发送给同事的私信内容（支持换行，按纯文本显示）'}
                    value={composeContent}
                    onChange={event => { setComposeContent(event.target.value); setComposeError(''); setComposeRetryHint(false) }}
                  />
                  <span className="msg-field-hint">{composeContent.length} / {MAX_CONTENT_LEN}</span>
                </div>

                {composeError && (
                  <div className="messages-inline-error" role="alert">
                    <AlertTriangle size={15} />
                    <div>
                      <span>{composeError}</span>
                      {composeRetryHint && <small>网络异常不会重复发送，您可以直接点击「重试发送」。</small>}
                    </div>
                  </div>
                )}

                <div className="messages-editor-footer">
                  <button type="submit" className="console-primary" disabled={submitting}>
                    {submitting ? <LoaderCircle size={15} className="spin" /> : <Send size={15} />}
                    {submitting ? '正在发送…' : composeRetryHint ? '重试发送' : isNotice ? '发布公告' : '发送私信'}
                  </button>
                </div>
              </form>
            ) : view === 'edit' && detail && isNotice ? (
              <form className="messages-editor-form" onSubmit={submitEdit} noValidate>
                <div className="messages-editor-header">
                  <div>
                    <h2>修改公告</h2>
                    <p>编辑仅修改标题和正文，原接收范围保持不变。保存后接收人将重新收到未读提示。</p>
                  </div>
                  <button type="button" className="console-ghost" disabled={editSubmitting} onClick={() => setView('read')}>
                    取消
                  </button>
                </div>

                <div className="msg-field">
                  <label htmlFor="edit-notice-title">公告标题</label>
                  <input
                    id="edit-notice-title"
                    type="text"
                    maxLength={MAX_TITLE_LEN}
                    disabled={editSubmitting}
                    value={editTitle}
                    onChange={event => { setEditTitle(event.target.value); setEditError('') }}
                  />
                  <span className="msg-field-hint">{editTitle.trim().length} / {MAX_TITLE_LEN}</span>
                </div>

                <div className="msg-field">
                  <label htmlFor="edit-notice-content">公告正文</label>
                  <textarea
                    id="edit-notice-content"
                    rows={10}
                    maxLength={MAX_CONTENT_LEN}
                    disabled={editSubmitting}
                    value={editContent}
                    onChange={event => { setEditContent(event.target.value); setEditError('') }}
                  />
                  <span className="msg-field-hint">{editContent.length} / {MAX_CONTENT_LEN}</span>
                </div>

                {editError && (
                  <div className="messages-inline-error" role="alert">
                    <AlertTriangle size={15} />
                    <span>{editError}</span>
                  </div>
                )}

                <div className="messages-editor-footer">
                  <button type="submit" className="console-primary" disabled={editSubmitting}>
                    {editSubmitting ? <LoaderCircle size={15} className="spin" /> : <Check size={15} />}
                    {editSubmitting ? '正在保存…' : '保存修改'}
                  </button>
                </div>
              </form>
            ) : detailLoading ? (
              <div className="messages-pane-state" role="status">
                <LoaderCircle size={22} className="spin" />
                <span>正在读取消息内容…</span>
              </div>
            ) : detailError ? (
              <div className="messages-pane-state error" role="alert">
                <AlertTriangle size={24} />
                <strong>无法读取消息</strong>
                <span>{detailError}</span>
              </div>
            ) : !detail ? (
              <div className="messages-pane-state">
                {isNotice ? <Megaphone size={30} strokeWidth={1.3} /> : <Mail size={30} strokeWidth={1.3} />}
                <strong>请选择左侧一条{isNotice ? '公告' : '私信'}查看详情</strong>
                <span>{canCreate ? `也可以点击右上角「${composeActionLabel}」发送新内容` : '点击列表中的消息即可阅读完整内容'}</span>
              </div>
            ) : (
              <article className="messages-detail-view" aria-label="消息详情">
                <header className="msg-detail-header">
                  <div className="msg-detail-heading">
                    {isNotice ? (
                      <h2>{detail.title}</h2>
                    ) : (
                      <h2>{detail.sender.user_id === user.id ? `发给 ${detail.recipient?.name || '同事'}` : `来自 ${detail.sender.name} 的私信`}</h2>
                    )}
                    <div className="msg-detail-meta">
                      <span className="msg-detail-person">
                        <PersonAvatar avatar={detail.sender.avatar} name={detail.sender.name} size="sm" />
                        <span>发送人：{detail.sender.name}（{formatPersonMeta(detail.sender)}）</span>
                      </span>
                      {!isNotice && detail.recipient && (
                        <span className="msg-detail-person">
                          <PersonAvatar avatar={detail.recipient.avatar} name={detail.recipient.name} size="sm" />
                          <span>接收人：{detail.recipient.name}（{formatPersonMeta(detail.recipient)}）</span>
                        </span>
                      )}
                      <span>发布时间：{formatLocalDateTime(detail.created_at_ms)}</span>
                      {detail.updated_at_ms > detail.created_at_ms && (
                        <span>最后修改：{formatLocalDateTime(detail.updated_at_ms)}（第 {detail.revision} 版）</span>
                      )}
                      {isNotice && detail.audience && (
                        <span>接收范围：{describeAudience(detail.audience, departments)}</span>
                      )}
                    </div>
                  </div>
                  <div className="msg-detail-actions">
                    {isNotice && detail.can_edit && canUpdate && (
                      <button type="button" className="console-ghost" onClick={startEdit}>
                        <Pencil size={14} />修改公告
                      </button>
                    )}
                    {isNotice && detail.can_delete && canDelete && (
                      <button type="button" className="console-ghost danger" onClick={() => setDeleteDialogOpen(true)}>
                        <Trash2 size={14} />删除
                      </button>
                    )}
                    {!isNotice && canCreate && replyPeer && (
                      <button type="button" className="console-primary" onClick={() => startCompose(replyPeer)}>
                        <Reply size={14} />回复 {replyPeer.name}
                      </button>
                    )}
                  </div>
                </header>

                <div className="msg-read-bar">
                  {detail.is_recipient ? (
                    detail.read === true ? (
                      <span className="msg-read-pill done">
                        <CheckCircle2 size={14} />已读{detail.read_at_ms ? ` · ${formatLocalDateTime(detail.read_at_ms)}` : ''}
                      </span>
                    ) : (
                      <div className="msg-read-pending">
                        <span className="msg-read-pill unread">未读（第 {detail.revision} 版）</span>
                        <button
                          type="button"
                          className="console-ghost"
                          disabled={markingRead}
                          onClick={() => { void markDetailRead(detail) }}
                        >
                          {markingRead ? <LoaderCircle size={13} className="spin" /> : <Check size={13} />}
                          确认已读
                        </button>
                      </div>
                    )
                  ) : (
                    <span className="msg-read-pill neutral">仅发布人查看（非接收人）</span>
                  )}
                </div>

                {versionNotice && (
                  <div className="messages-banner warning" role="status">
                    <AlertTriangle size={15} />
                    <span>{versionNotice}</span>
                  </div>
                )}

                {readStatusError && (
                  <div className="messages-inline-error" role="alert">
                    <span>{readStatusError}</span>
                    <button type="button" className="msg-link-btn" onClick={() => { void markDetailRead(detail) }}>重试</button>
                  </div>
                )}

                <div className="msg-detail-content">{detail.content}</div>
              </article>
            )}
          </div>
        </div>
      )}

      {deleteDialogOpen && detail && isNotice && (
        <div className="schedule-modal-backdrop" onClick={() => { if (!deleting) setDeleteDialogOpen(false) }}>
          <div className="schedule-modal" role="dialog" aria-modal="true" aria-labelledby="notice-delete-title" onClick={event => event.stopPropagation()}>
            <button className="schedule-modal-close" type="button" disabled={deleting} onClick={() => setDeleteDialogOpen(false)} aria-label="关闭删除确认">
              <X size={16} />
            </button>
            <h2 id="notice-delete-title">删除这条公告？</h2>
            <p>{detail.title}</p>
            <small>删除后，本人和接收人都将不再看到此公告，该操作不可恢复。</small>
            <div>
              <button className="console-ghost" type="button" disabled={deleting} onClick={() => setDeleteDialogOpen(false)}>取消</button>
              <button className="schedule-delete-confirm" type="button" disabled={deleting} onClick={() => { void confirmDeleteNotice() }}>
                {deleting ? <LoaderCircle size={14} className="spin" /> : <Trash2 size={14} />}确认删除
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  )
}
