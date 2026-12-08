import { useEffect, useRef, useState } from 'react'
import { AlertTriangle, Archive, Clock, Download, File, FileImage, FileSpreadsheet, FileText, FolderOpen, HardDrive, LoaderCircle, RefreshCw, Search, Trash2, X } from 'lucide-react'
import { service } from '../service'
import './file-manager.css'

type PublishedScope = 'personal' | 'shared'
type StoredFile = {
  id?: string
  filename: string
  size: number
  media_type: string
  created_at: number
  path?: string
  scope?: PublishedScope
  name?: string
  temporary?: boolean
}
type Listing = {
  files: StoredFile[]
  used_bytes?: number
  reserved_bytes?: number
  quota_bytes?: number
  available_bytes?: number
  can_manage_shared?: boolean
  retention_days?: number
}
type PublishedMutationResult = { ok: true; deleted: number }
type PublishedConfirmAction =
  | { kind: 'delete'; item: StoredFile; scope: PublishedScope; name: string }
  | { kind: 'clear'; scope: PublishedScope; count: number }

export function fileSize(value: number) {
  if (value < 1024) return `${value} B`
  if (value < 1024 ** 2) return `${(value / 1024).toFixed(1)} KB`
  if (value < 1024 ** 3) return `${(value / 1024 ** 2).toFixed(1)} MB`
  return `${(value / 1024 ** 3).toFixed(2)} GB`
}

function fileKind(item: StoredFile) {
  const suffix = item.filename.split('.').pop()?.toLowerCase() || ''
  if (item.media_type.startsWith('image/') && suffix !== 'svg') return { icon: FileImage, kind: 'image', label: '图片' }
  if (['xlsx', 'xls', 'csv', 'tsv'].includes(suffix)) return { icon: FileSpreadsheet, kind: 'sheet', label: suffix.toUpperCase() }
  if (['pdf', 'docx', 'doc', 'txt', 'md', 'json'].includes(suffix)) return { icon: FileText, kind: 'document', label: suffix.toUpperCase() }
  if (['zip', 'rar', '7z', 'gz'].includes(suffix)) return { icon: Archive, kind: 'archive', label: suffix.toUpperCase() }
  return { icon: File, kind: 'other', label: suffix.toUpperCase().slice(0, 8) || '文件' }
}

function Thumbnail({ item }: { item: StoredFile }) {
  const [source, setSource] = useState('')
  const target = useRef<HTMLDivElement>(null)
  useEffect(() => {
    let valid = true
    if (!target.current || !item.id) return
    const observer = new IntersectionObserver(entries => {
      if (!entries.some(e => e.isIntersecting)) return
      observer.disconnect()
      void service<{ image: string }>('storage.thumbnail', { id: item.id }).then(value => { if (valid) setSource(value.image) }).catch(() => {})
    })
    observer.observe(target.current)
    return () => { valid = false; observer.disconnect() }
  }, [item.id])
  return <div className="file-card-preview image" ref={target}>{source ? <img src={source} alt={item.filename} /> : <FileImage size={38} strokeWidth={1.3} />}</div>
}

export default function FileManager({ mode, user }: { mode: 'library' | 'published'; user: CurrentUser }) {
  const [listing, setListing] = useState<Listing | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [search, setSearch] = useState('')
  const [busy, setBusy] = useState('')
  const [confirm, setConfirm] = useState('')
  const [pendingAction, setPendingAction] = useState<PublishedConfirmAction | null>(null)
  const alive = useRef(true)
  const library = mode === 'library'
  const canUpload = user.permissions.includes('task:upload')

  async function load(options?: { showRefreshNotice?: boolean }) {
    setLoading(true)
    try {
      const value = await service<Listing>(library ? 'storage.list' : 'storage.published')
      if (alive.current) {
        setListing(value)
        setError('')
        if (options?.showRefreshNotice) setNotice('文件列表已刷新。')
      }
    } catch (reason) {
      if (alive.current) setError((reason as Error).message)
    } finally {
      if (alive.current) setLoading(false)
    }
  }

  useEffect(() => {
    alive.current = true
    setConfirm('')
    setPendingAction(null)
    setError('')
    setNotice('')
    void load()
    return () => { alive.current = false }
  }, [mode])

  useEffect(() => {
    if (!pendingAction) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !busy) setPendingAction(null)
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [pendingAction, busy])

  async function download(item: StoredFile) {
    const scope: PublishedScope = item.scope === 'shared' ? 'shared' : 'personal'
    const key = item.id || `${scope}:${item.name}`
    setBusy(key)
    setError('')
    setNotice('')
    try {
      const value = await service<{ saved?: boolean }>(
        'storage.download',
        library ? { id: item.id } : { kind: 'published', scope, name: item.name },
      )
      if (alive.current && value.saved) setNotice(`已下载「${item.filename}」。`)
    } catch (reason) {
      if (alive.current) setError((reason as Error).message)
    } finally {
      if (alive.current) setBusy('')
    }
  }

  async function removeLibraryFile(item: StoredFile) {
    if (!item.id) return
    setBusy(item.id)
    setError('')
    setNotice('')
    try {
      await service('storage.delete', { id: item.id })
      if (alive.current) {
        setConfirm('')
        await load()
        setNotice('文件已删除，空间已释放。')
      }
    } catch (reason) {
      if (alive.current) setError((reason as Error).message)
    } finally {
      if (alive.current) setBusy('')
    }
  }

  async function executePublishedAction() {
    if (!pendingAction || busy) return
    const actionKey = pendingAction.kind === 'delete'
      ? `delete:${pendingAction.scope}:${pendingAction.name}`
      : `clear:${pendingAction.scope}`
    setBusy(actionKey)
    setError('')
    setNotice('')
    try {
      if (pendingAction.kind === 'delete') {
        const result = await service<PublishedMutationResult>('storage.publishedDelete', {
          scope: pendingAction.scope,
          name: pendingAction.name,
        })
        if (!alive.current) return
        setPendingAction(null)
        await load()
        const scopeLabel = pendingAction.scope === 'shared' ? '共享托管' : '本人托管'
        setNotice(
          result.deleted > 0
            ? `已删除${scopeLabel}文件「${pendingAction.item.filename}」。`
            : `${scopeLabel}文件「${pendingAction.item.filename}」不存在或已被清理，列表已刷新。`,
        )
      } else {
        const result = await service<PublishedMutationResult>('storage.publishedClear', {
          scope: pendingAction.scope,
        })
        if (!alive.current) return
        setPendingAction(null)
        await load()
        const scopeLabel = pendingAction.scope === 'shared' ? '共享托管' : '本人托管'
        setNotice(
          result.deleted > 0
            ? `已清空 ${result.deleted} 个${scopeLabel}文件。`
            : `没有需要清空的${scopeLabel}文件，列表已刷新。`,
        )
      }
    } catch (reason) {
      if (alive.current) {
        setPendingAction(null)
        setError((reason as Error).message)
      }
    } finally {
      if (alive.current) setBusy('')
    }
  }

  const allFiles = listing?.files || []
  const items = allFiles.filter(item => item.filename.toLocaleLowerCase().includes(search.toLocaleLowerCase()))
  const percent = listing?.quota_bytes
    ? Math.min(100, ((listing.used_bytes || 0) + (listing.reserved_bytes || 0)) * 100 / listing.quota_bytes)
    : 0
  const canManageShared = listing?.can_manage_shared === true
  const personalCount = allFiles.filter(item => item.scope !== 'shared').length
  const sharedCount = allFiles.filter(item => item.scope === 'shared').length
  const retentionDays = typeof listing?.retention_days === 'number' && listing.retention_days > 0
    ? listing.retention_days
    : null

  return (
    <section className="file-manager" aria-label={library ? 'AI 文件存储' : '托管文件'}>
      <header className="file-manager-header">
        <div>
          <span className="file-eyebrow">我的文件 · {user.name || user.username}</span>
          <h1>{library ? 'AI 文件存储' : '托管文件'}</h1>
          <p>{library ? '在聊天输入框的「＋」或拖拽上传文件，这里管理本人的资料。' : '下载与管理本人已发布的附件，管理员可管理托管目录中的共享文件。'}</p>
        </div>
        {!library && listing && (
          <div className="published-scope-actions" aria-label="按范围清空托管文件">
            <button
              type="button"
              className="console-ghost published-clear-btn"
              disabled={personalCount === 0 || !!busy || loading}
              onClick={() => setPendingAction({ kind: 'clear', scope: 'personal', count: personalCount })}
            >
              {busy === 'clear:personal' ? <LoaderCircle size={14} className="spin" /> : <Trash2 size={14} />}
              <span>{busy === 'clear:personal' ? '清空中…' : `清空本人托管 (${personalCount})`}</span>
            </button>
            {canManageShared && (
              <button
                type="button"
                className="console-ghost published-clear-btn shared"
                disabled={sharedCount === 0 || !!busy || loading}
                onClick={() => setPendingAction({ kind: 'clear', scope: 'shared', count: sharedCount })}
              >
                {busy === 'clear:shared' ? <LoaderCircle size={14} className="spin" /> : <Trash2 size={14} />}
                <span>{busy === 'clear:shared' ? '清空中…' : `清空共享托管 (${sharedCount})`}</span>
              </button>
            )}
          </div>
        )}
      </header>

      {library && listing && (
        <div className="file-capacity">
          <div className="file-capacity-icon"><HardDrive size={24} /></div>
          <div className="file-capacity-detail">
            <div>
              <strong>{fileSize(listing.used_bytes || 0)} <span>/ {fileSize(listing.quota_bytes || 0)}</span></strong>
              <span>剩余 {fileSize(listing.available_bytes || 0)}</span>
            </div>
            <div className="file-capacity-track"><i style={{ width: `${percent}%` }} /></div>
            <small>{listing.reserved_bytes ? `上传中已预留 ${fileSize(listing.reserved_bytes)}` : '容量按所有上传文件合计，包含未过期的任务上传文件。上传原件不在自动清理范围内。'}</small>
          </div>
        </div>
      )}

      {!library && listing && (
        <div className="file-retention-banner" role="note">
          <Clock size={16} aria-hidden="true" />
          <span>
            {retentionDays
              ? `有效期提示：托管文件自发布起保留 ${retentionDays} 天，到期将自动清理；如需长期保存请及时下载。`
              : '有效期提示：托管文件按系统设置的保留天数自动清理；如需长期保存请及时下载。'}
          </span>
        </div>
      )}

      <div className="file-manager-toolbar">
        <label>
          <Search size={15} />
          <input aria-label="搜索文件" placeholder="搜索文件名称" value={search} onChange={event => setSearch(event.target.value)} />
        </label>
        <span>{allFiles.length} 个文件</span>
        <button
          type="button"
          className="console-ghost"
          aria-label="刷新文件列表"
          disabled={loading || !!busy}
          onClick={() => { void load({ showRefreshNotice: true }) }}
        >
          <RefreshCw size={15} className={loading ? 'spin' : ''} />
        </button>
      </div>

      {error && <p className="file-manager-error" role="alert">{error}</p>}
      {notice && <p className="file-manager-notice" role="status">{notice}</p>}

      {loading && !listing ? (
        <div className="console-empty"><LoaderCircle className="spin" />正在读取文件</div>
      ) : items.length ? (
        <div className="file-card-grid">
          {items.map(item => {
            const kind = fileKind(item)
            const Icon = kind.icon
            const scope: PublishedScope = item.scope === 'shared' ? 'shared' : 'personal'
            const key = item.id || `${scope}:${item.name}`
            const canDeletePublished = !library && Boolean(item.name) && (scope === 'personal' || canManageShared)
            const isDownloading = busy === key
            const isDeletingPublished = busy === `delete:${scope}:${item.name}`
            return (
              <article className={`file-card ${kind.kind}`} key={key}>
                {library && kind.kind === 'image' ? (
                  <Thumbnail item={item} />
                ) : (
                  <div className={`file-card-preview ${kind.kind}`}>
                    <Icon size={36} strokeWidth={1.3} />
                    <span>{kind.label}</span>
                  </div>
                )}
                <div className="file-card-content">
                  <h3 title={item.filename}>{item.filename}</h3>
                  <p>
                    <span>{fileSize(item.size)}</span>
                    <span>{new Date(item.created_at * 1000).toLocaleDateString('zh-CN')}</span>
                  </p>
                  {!library && (
                    <small className={scope === 'shared' ? 'file-scope-tag shared' : 'file-scope-tag personal'}>
                      {scope === 'shared' ? '共享托管' : '本人附件'}
                    </small>
                  )}
                  {item.temporary && <small>任务临时上传</small>}
                </div>
                <div className="file-card-actions">
                  {library && confirm === key ? (
                    <>
                      <button type="button" className="file-delete-confirm" disabled={!!busy} onClick={() => { void removeLibraryFile(item) }}>确认删除</button>
                      <button type="button" disabled={!!busy} onClick={() => setConfirm('')}>取消</button>
                    </>
                  ) : (
                    <>
                      <button type="button" disabled={!!busy} onClick={() => { void download(item) }}>
                        {isDownloading ? <LoaderCircle size={14} className="spin" /> : <Download size={14} />}
                        {isDownloading ? '下载中' : '下载'}
                      </button>
                      {library && canUpload && (
                        <button
                          type="button"
                          className="file-delete-button"
                          aria-label={`删除 ${item.filename}`}
                          disabled={!!busy}
                          onClick={() => setConfirm(key)}
                        >
                          <Trash2 size={14} />
                        </button>
                      )}
                      {canDeletePublished && (
                        <button
                          type="button"
                          className="file-delete-button"
                          aria-label={`删除托管文件 ${item.filename}`}
                          title={scope === 'shared' ? '删除共享托管文件' : '删除本人托管文件'}
                          disabled={!!busy}
                          onClick={() => setPendingAction({ kind: 'delete', item, scope, name: item.name! })}
                        >
                          {isDeletingPublished ? <LoaderCircle size={14} className="spin" /> : <Trash2 size={14} />}
                        </button>
                      )}
                    </>
                  )}
                </div>
              </article>
            )
          })}
        </div>
      ) : (
        <div className="file-empty">
          <FolderOpen size={42} strokeWidth={1.2} />
          <h3>{search ? '没有找到这个文件' : '这里还没有文件'}</h3>
          <p>{library ? '点击聊天输入框的「＋」或拖拽文件到输入框，上传文档、表格或图片。' : '发布后的附件将显示在这里。'}</p>
        </div>
      )}

      {pendingAction && (
        <div
          className="file-confirm-backdrop"
          onPointerDown={event => { if (event.target === event.currentTarget && !busy) setPendingAction(null) }}
        >
          <section className="console-modal confirm-modal file-confirm-dialog" role="dialog" aria-modal="true" aria-labelledby="published-confirm-title">
            <div className="file-confirm-header">
              <span className="file-confirm-icon" aria-hidden="true"><AlertTriangle size={18} /></span>
              <div>
                <h2 id="published-confirm-title">
                  {pendingAction.kind === 'delete'
                    ? (pendingAction.scope === 'shared' ? '删除共享托管文件？' : '删除本人托管文件？')
                    : (pendingAction.scope === 'shared' ? '一键清空共享托管文件？' : '一键清空本人托管文件？')}
                </h2>
                <span className="file-confirm-scope-pill">
                  影响范围：{pendingAction.scope === 'shared' ? '共享托管（公司全体成员）' : '本人托管（仅当前账号）'}
                </span>
              </div>
              <button
                type="button"
                className="file-confirm-close"
                aria-label="关闭确认窗口"
                disabled={!!busy}
                onClick={() => setPendingAction(null)}
              >
                <X size={16} />
              </button>
            </div>
            <p className="file-confirm-copy">
              {pendingAction.kind === 'delete'
                ? (pendingAction.scope === 'shared'
                  ? `即将永久删除共享托管文件「${pendingAction.item.filename}」，本公司所有成员将无法继续下载该文件，且操作不可撤销。`
                  : `即将永久删除本人托管文件「${pendingAction.item.filename}」，操作不可撤销；不会影响 AI 文件存储中的上传原件。`)
                : (pendingAction.scope === 'shared'
                  ? `即将永久清空全部 ${pendingAction.count} 个共享托管文件，会影响本公司所有成员的共享文件下载，且操作不可撤销。本人托管文件与上传原件不受影响。`
                  : `即将永久清空你的全部 ${pendingAction.count} 个本人托管文件，操作不可撤销。共享托管文件与 AI 文件存储中的上传原件不受影响。`)}
            </p>
            <div className="console-modal-footer">
              <button type="button" className="console-ghost" disabled={!!busy} onClick={() => setPendingAction(null)}>取消</button>
              <button type="button" className="console-primary danger" disabled={!!busy} onClick={() => { void executePublishedAction() }}>
                {busy ? <LoaderCircle size={14} className="spin" /> : <Trash2 size={14} />}
                {busy
                  ? (pendingAction.kind === 'clear' ? '正在清空…' : '正在删除…')
                  : (pendingAction.kind === 'clear' ? '确认清空' : '确认删除')}
              </button>
            </div>
          </section>
        </div>
      )}
    </section>
  )
}
