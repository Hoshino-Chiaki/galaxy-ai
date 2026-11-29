import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  Building2,
  Check,
  CheckCircle2,
  Download,
  Eye,
  FileArchive,
  FileCode2,
  FileText,
  Layers,
  LoaderCircle,
  Lock,
  Power,
  RefreshCw,
  Trash2,
  Upload,
  UserRound,
  X,
} from 'lucide-react'
import { service } from '../service'
import MarkdownMessage from './MarkdownMessage'
import { normalizeSkillScope } from './skillMention'
import './skills.css'

type Props = { user: CurrentUser }

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '0 KB'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 ** 2).toFixed(2)} MB`
}

function formatUnixSeconds(seconds: number | null | undefined): string {
  if (!seconds || !Number.isFinite(seconds)) return '—'
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(new Date(seconds * 1000))
}

function canManageSkill(skill: SkillRecord, userId: string): boolean {
  if (typeof skill.can_manage === 'boolean') return skill.can_manage
  return normalizeSkillScope(skill.scope) === 'personal' && skill.uploaded_by.user_id === userId
}

export default function SkillsManager({ user }: Props) {
  const [listing, setListing] = useState<SkillListResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busyId, setBusyId] = useState<string | null>(null)
  const [uploadScope, setUploadScope] = useState<SkillScope>('personal')
  const [uploading, setUploading] = useState(false)
  const [uploadProgress, setUploadProgress] = useState<UploadProgress | null>(null)
  const [cancellingUpload, setCancellingUpload] = useState(false)

  const [detailId, setDetailId] = useState<string | null>(null)
  const [detail, setDetail] = useState<SkillDetail | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState('')
  const [downloadingPath, setDownloadingPath] = useState<string | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<SkillRecord | null>(null)

  const aliveRef = useRef(true)
  const uploadingRef = useRef(false)
  const detailSeqRef = useRef(0)

  const loadSkills = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true)
    try {
      const value = await service<SkillListResponse>('skills.list')
      if (!aliveRef.current) return
      setListing(value)
      setError('')
    } catch (reason) {
      if (aliveRef.current) setError((reason as Error).message || '读取技能列表失败。')
    } finally {
      if (aliveRef.current) setLoading(false)
    }
  }, [])

  useEffect(() => {
    aliveRef.current = true
    setListing(null)
    setDetail(null)
    setDetailId(null)
    setDeleteTarget(null)
    setUploadScope('personal')
    setError('')
    setNotice('')
    void loadSkills()
    const unsubscribe = window.desktop?.service.onUploadProgress(value => {
      if (uploadingRef.current && aliveRef.current) setUploadProgress(value)
    })
    return () => {
      aliveRef.current = false
      unsubscribe?.()
    }
  }, [user.id, loadSkills])

  useEffect(() => {
    if (!detailId && !deleteTarget) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      if (deleteTarget && !busyId) { setDeleteTarget(null); return }
      if (detailId && !downloadingPath) { setDetailId(null); setDetail(null); setDetailError('') }
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [detailId, deleteTarget, busyId, downloadingPath])

  async function handleUpload() {
    if (uploading || busyId) return
    uploadingRef.current = true
    setUploading(true)
    setCancellingUpload(false)
    setUploadProgress(null)
    setError('')
    setNotice('')
    try {
      const result = await service<{
        canceled?: boolean
        files: SkillRecord[]
        failures: { filename: string; message: string }[]
      }>('skills.upload', { scope: uploadScope })
      if (!aliveRef.current) return
      if (result.canceled) return
      if (result.files.length > 0) {
        const names = result.files.map(item => item.display_name || item.filename).join('、')
        const scopeLabel = uploadScope === 'shared' ? '公共技能' : '个人技能'
        setNotice(`已上传并解析 ${result.files.length} 个${scopeLabel}：${names}`)
        window.dispatchEvent(new Event('galaxy-skills-updated'))
      }
      if (result.failures.length > 0) {
        setError(result.failures.map(item => `${item.filename}：${item.message}`).join('\n'))
      }
    } catch (reason) {
      if (aliveRef.current) setError((reason as Error).message || '技能上传失败。')
    } finally {
      uploadingRef.current = false
      if (aliveRef.current) {
        setUploading(false)
        setCancellingUpload(false)
        setUploadProgress(null)
        await loadSkills(true)
      }
    }
  }

  async function cancelUpload() {
    if (!uploadProgress?.upload_request_id || cancellingUpload) return
    setCancellingUpload(true)
    try {
      await service('skills.cancel', { id: uploadProgress.upload_request_id })
    } catch {
      /* Cleanup happens on stream abort. */
    }
  }

  async function openDetail(skill: SkillRecord) {
    const seq = ++detailSeqRef.current
    setDetailId(skill.id)
    setDetail(null)
    setDetailError('')
    setDetailLoading(true)
    try {
      const value = await service<SkillDetail>('skills.detail', { id: skill.id })
      if (!aliveRef.current || seq !== detailSeqRef.current) return
      setDetail(value)
    } catch (reason) {
      if (aliveRef.current && seq === detailSeqRef.current) {
        setDetailError((reason as Error).message || '读取技能详情失败。')
      }
    } finally {
      if (aliveRef.current && seq === detailSeqRef.current) setDetailLoading(false)
    }
  }

  async function toggleSkill(skill: SkillRecord) {
    if (busyId || uploading || !canManageSkill(skill, user.id)) return
    setBusyId(skill.id)
    setError('')
    setNotice('')
    try {
      const updated = await service<SkillRecord>('skills.toggle', { id: skill.id, enabled: !skill.enabled })
      if (!aliveRef.current) return
      setListing(current => {
        if (!current) return current
        const replace = (list?: SkillRecord[]) => list?.map(item => (item.id === updated.id ? updated : item))
        return {
          ...current,
          skills: current.skills.map(item => (item.id === updated.id ? updated : item)),
          personal_skills: replace(current.personal_skills),
          shared_skills: replace(current.shared_skills),
        }
      })
      setDetail(current => (current && current.id === updated.id ? { ...current, ...updated } : current))
      setNotice(`已${updated.enabled ? '启用' : '停用'}技能「${updated.display_name}」。`)
      window.dispatchEvent(new Event('galaxy-skills-updated'))
    } catch (reason) {
      if (aliveRef.current) setError((reason as Error).message || '更新技能状态失败。')
    } finally {
      if (aliveRef.current) setBusyId(null)
    }
  }

  async function confirmDelete() {
    if (!deleteTarget || busyId || uploading || !canManageSkill(deleteTarget, user.id)) return
    const target = deleteTarget
    setBusyId(target.id)
    setError('')
    setNotice('')
    try {
      await service('skills.delete', { id: target.id })
      if (!aliveRef.current) return
      setDeleteTarget(null)
      if (detailId === target.id) {
        setDetailId(null)
        setDetail(null)
      }
      setNotice(`已删除技能「${target.display_name}」。`)
      window.dispatchEvent(new Event('galaxy-skills-updated'))
      await loadSkills(true)
    } catch (reason) {
      if (aliveRef.current) setError((reason as Error).message || '删除技能失败。')
    } finally {
      if (aliveRef.current) setBusyId(null)
    }
  }

  async function downloadSkillFile(skillId: string, filePath: string) {
    if (downloadingPath) return
    setDownloadingPath(filePath)
    setDetailError('')
    try {
      const result = await service<{ saved?: boolean; canceled?: boolean; filename?: string }>('skills.downloadFile', {
        id: skillId,
        path: filePath,
      })
      if (aliveRef.current && result.saved) {
        setNotice(`已保存附件 ${result.filename || filePath}`)
      }
    } catch (reason) {
      if (aliveRef.current) setDetailError((reason as Error).message || '下载附件失败。')
    } finally {
      if (aliveRef.current) setDownloadingPath(null)
    }
  }

  const quotaBytes = listing?.quota_bytes || 25 * 1024 * 1024
  const usedBytes = listing?.used_bytes || 0
  const reservedBytes = listing?.reserved_bytes || 0
  const availableBytes = listing?.available_bytes ?? Math.max(0, quotaBytes - usedBytes - reservedBytes)
  const usedPercent = Math.min(100, ((usedBytes + reservedBytes) / (quotaBytes || 1)) * 100)

  const { sharedSkills, personalSkills } = useMemo(() => {
    if (!listing) return { sharedSkills: [] as SkillRecord[], personalSkills: [] as SkillRecord[] }
    if (Array.isArray(listing.shared_skills) && Array.isArray(listing.personal_skills)) {
      return {
        sharedSkills: listing.shared_skills,
        personalSkills: listing.personal_skills,
      }
    }
    const shared: SkillRecord[] = []
    const personal: SkillRecord[] = []
    for (const item of listing.skills || []) {
      if (normalizeSkillScope(item.scope) === 'shared') shared.push(item)
      else personal.push(item)
    }
    return { sharedSkills: shared, personalSkills: personal }
  }, [listing])

  function renderSkillCard(skill: SkillRecord) {
    const isBusy = busyId === skill.id
    const isZip = skill.filename.toLowerCase().endsWith('.zip')
    const scope = normalizeSkillScope(skill.scope)
    const manageable = canManageSkill(skill, user.id)
    return (
      <article key={skill.id} className={`skill-card${skill.enabled ? '' : ' disabled'}`}>
        <div className="skill-card-head">
          <span className="skill-card-icon">
            {isZip ? <FileArchive size={18} /> : <FileCode2 size={18} />}
          </span>
          <div className="skill-card-title">
            <h3 title={skill.display_name}>{skill.display_name}</h3>
            {skill.display_name !== skill.name && <span className="skill-slug">{skill.name}</span>}
          </div>
          <div className="skill-badges">
            <span className={`skill-badge scope-${scope}`}>
              {scope === 'shared' ? <Building2 size={11} /> : <UserRound size={11} />}
              {scope === 'shared' ? '公共' : '个人'}
            </span>
            <span className="skill-badge readonly" title="技能仅允许只读分析与生成文件，不可修改业务系统">
              <Lock size={11} />只读
            </span>
            <span className={`skill-badge ${skill.enabled ? 'enabled' : 'paused'}`}>
              {skill.enabled ? '已启用' : '已停用'}
            </span>
          </div>
        </div>

        <p className="skill-card-desc">{skill.description}</p>

        <dl className="skill-card-meta">
          <div>
            <dt>上传者</dt>
            <dd>{skill.uploaded_by.name}（{skill.uploaded_by.account}）</dd>
          </div>
          <div>
            <dt>上传时间</dt>
            <dd>{formatUnixSeconds(skill.created_at)}</dd>
          </div>
          <div>
            <dt>技能大小</dt>
            <dd>{formatBytes(skill.size)} · {skill.files.length} 个文件</dd>
          </div>
        </dl>

        <div className="skill-card-actions">
          <button
            type="button"
            className="console-ghost"
            disabled={uploading || isBusy}
            onClick={() => { void openDetail(skill) }}
          >
            <Eye size={14} />查看规则/附件
          </button>
          {manageable ? (
            <>
              <button
                type="button"
                className="console-ghost"
                disabled={uploading || isBusy}
                onClick={() => { void toggleSkill(skill) }}
              >
                {isBusy ? <LoaderCircle size={14} className="spin" /> : <Power size={14} />}
                {skill.enabled ? '停用' : '启用'}
              </button>
              <button
                type="button"
                className="console-ghost danger"
                disabled={uploading || isBusy}
                aria-label={`删除技能 ${skill.display_name}`}
                onClick={() => setDeleteTarget(skill)}
              >
                <Trash2 size={14} />删除
              </button>
            </>
          ) : (
            <span className="skill-readonly-maintainer">仅上传者或管理员可维护</span>
          )}
        </div>
      </article>
    )
  }

  return (
    <section className="console-panel skills-panel" aria-label="技能 Skills">
      <header className="skills-topbar">
        <div className="skills-topbar-left">
          <span className="skills-page-icon"><Layers size={18} /></span>
          <div>
            <h1>技能 Skills</h1>
            <span>管理本公司公共技能与本人个人技能（只读模式，支持聊天中 @ 快速调用）</span>
          </div>
        </div>
        <div className="skills-topbar-actions">
          <button
            type="button"
            className="console-ghost"
            disabled={loading || uploading}
            aria-label="刷新技能列表"
            onClick={() => { void loadSkills() }}
          >
            <RefreshCw size={14} className={loading ? 'spin' : ''} />刷新
          </button>
        </div>
      </header>

      <div className="console-scroll">
        <div className="console-body skills-body">
          <section className="skills-upload-panel" aria-label="上传技能与范围选择">
            <div className="skills-upload-controls">
              <div className="skills-scope-selector" role="radiogroup" aria-label="上传技能范围">
                <span className="skills-scope-label">上传范围</span>
                <button
                  type="button"
                  role="radio"
                  aria-checked={uploadScope === 'personal'}
                  disabled={uploading || !!busyId}
                  className={`skills-scope-option${uploadScope === 'personal' ? ' active' : ''}`}
                  onClick={() => setUploadScope('personal')}
                >
                  <UserRound size={14} />
                  <span>个人技能</span>
                </button>
                <button
                  type="button"
                  role="radio"
                  aria-checked={uploadScope === 'shared'}
                  disabled={uploading || !!busyId}
                  className={`skills-scope-option${uploadScope === 'shared' ? ' active' : ''}`}
                  onClick={() => setUploadScope('shared')}
                >
                  <Building2 size={14} />
                  <span>公共技能（所有人）</span>
                </button>
              </div>
              <button
                type="button"
                className="console-primary"
                disabled={uploading || !!busyId}
                onClick={() => { void handleUpload() }}
              >
                {uploading ? <LoaderCircle size={15} className="spin" /> : <Upload size={15} />}
                {uploading ? '上传解析中…' : `上传${uploadScope === 'shared' ? '公共' : '个人'} SKILL.md / ZIP`}
              </button>
            </div>
            {uploadScope === 'shared' ? (
              <div className="skills-scope-warning" role="status">
                <Building2 size={14} />
                <span>此技能及附件对本公司所有成员可见；公共技能仅共享操作规则及附件，不共享您的有赞/飞书等业务账号或权限。</span>
              </div>
            ) : (
              <p className="skills-scope-note">个人技能仅本人可见与使用；历史未标注范围的技能默认保持个人，不会自动公开。</p>
            )}
          </section>

          <section className="skills-capacity-card" aria-label="本人上传存储容量">
            <div className="skills-capacity-row">
              <strong>本人上传配额（个人提示词附件 + 本人上传的个人/公共技能）</strong>
              <span className="skills-capacity-numbers">
                已用 {formatBytes(usedBytes)}
                {reservedBytes > 0 ? ` · 预留 ${formatBytes(reservedBytes)}` : ''}
                {' · '}剩余 {formatBytes(availableBytes)} / {formatBytes(quotaBytes)}
              </span>
            </div>
            <div
              className="skills-capacity-bar"
              role="progressbar"
              aria-label="本人上传已用空间"
              aria-valuenow={Math.round(usedPercent)}
              aria-valuemin={0}
              aria-valuemax={100}
            >
              <i style={{ width: `${usedPercent}%` }} />
            </div>
            <p className="skills-capacity-hint">
              容量按上传者计算，合计 25 MB；使用其他同事上传的公共技能不占用您的额度。ZIP 技能包按解压后的文件总量计费，上传中也占用预留空间。
            </p>
          </section>

          {uploading && (
            <div className="skills-upload-bar" role="status">
              <LoaderCircle size={16} className="spin" />
              <span className="skills-upload-name">{uploadProgress?.filename || '正在选择并准备上传技能…'}</span>
              {uploadProgress && (
                <>
                  <progress max={100} value={uploadProgress.percent} />
                  <small>{uploadProgress.percent >= 99 ? '正在服务端解析校验…' : `${uploadProgress.percent}%`}</small>
                  <button
                    type="button"
                    className="console-ghost"
                    disabled={cancellingUpload}
                    onClick={() => { void cancelUpload() }}
                  >
                    <X size={13} />{cancellingUpload ? '取消中…' : '取消上传'}
                  </button>
                </>
              )}
            </div>
          )}

          {notice && (
            <div className="skills-feedback success" role="status">
              <CheckCircle2 size={15} />
              <span>{notice}</span>
              <button type="button" aria-label="关闭提示" onClick={() => setNotice('')}><X size={14} /></button>
            </div>
          )}

          {error && (
            <div className="skills-feedback error" role="alert">
              <AlertTriangle size={15} />
              <span>{error}</span>
              <button type="button" aria-label="关闭错误" onClick={() => setError('')}><X size={14} /></button>
            </div>
          )}

          {loading && !listing ? (
            <div className="console-empty" role="status">
              <LoaderCircle size={24} className="spin" />
              <p>正在读取技能列表…</p>
            </div>
          ) : (
            <div className="skills-sections">
              <section className="skills-group-section" aria-label="公共技能（所有人）">
                <div className="skills-list-head">
                  <h2><Building2 size={16} />公共技能（所有人）</h2>
                  <span>共 {sharedSkills.length} 个 · 已启用 {sharedSkills.filter(item => item.enabled).length} 个 · 本公司成员可见可用</span>
                </div>
                {sharedSkills.length ? (
                  <div className="skills-grid">{sharedSkills.map(renderSkillCard)}</div>
                ) : (
                  <div className="skills-group-empty">
                    <Building2 size={20} strokeWidth={1.5} />
                    <span>暂无公共技能。上传时选择「公共技能（所有人）」可与本公司同事共享只读规则与附件。</span>
                  </div>
                )}
              </section>

              <section className="skills-group-section" aria-label="个人技能">
                <div className="skills-list-head">
                  <h2><UserRound size={16} />个人技能</h2>
                  <span>共 {personalSkills.length} 个 · 已启用 {personalSkills.filter(item => item.enabled).length} 个 · 仅本人可见</span>
                </div>
                {personalSkills.length ? (
                  <div className="skills-grid">{personalSkills.map(renderSkillCard)}</div>
                ) : (
                  <div className="skills-group-empty">
                    <UserRound size={20} strokeWidth={1.5} />
                    <span>暂无个人技能。可上传包含有效 YAML 头的 SKILL.md 或 ZIP 技能包，在对话中输入 @ 即可选用。</span>
                  </div>
                )}
              </section>
            </div>
          )}
        </div>
      </div>

      {detailId && (
        <div className="console-modal-backdrop" onPointerDown={event => { if (event.target === event.currentTarget && !downloadingPath) { setDetailId(null); setDetail(null); setDetailError('') } }}>
          <section className="console-modal skill-detail-modal" role="dialog" aria-modal="true" aria-labelledby="skill-detail-heading">
            <header className="skill-detail-header">
              <div>
                <div className="skill-detail-eyebrow">
                  <span>技能详情</span>
                  {detail && (
                    <span className={`skill-badge scope-${normalizeSkillScope(detail.scope)}`}>
                      {normalizeSkillScope(detail.scope) === 'shared' ? '公共技能' : '个人技能'}
                    </span>
                  )}
                  <span className="skill-badge readonly"><Lock size={11} />只读</span>
                  {detail && (
                    <span className={`skill-badge ${detail.enabled ? 'enabled' : 'paused'}`}>
                      {detail.enabled ? '已启用' : '已停用'}
                    </span>
                  )}
                </div>
                <h2 id="skill-detail-heading">{detail?.display_name || '正在读取技能…'}</h2>
                {detail && (
                  <p className="skill-detail-submeta">
                    上传者：{detail.uploaded_by.name}（{detail.uploaded_by.account}） · 上传时间：{formatUnixSeconds(detail.created_at)} · 校验摘要：{detail.revision.slice(0, 12)}
                  </p>
                )}
              </div>
              <button
                type="button"
                className="chat-header-action"
                aria-label="关闭技能详情"
                disabled={!!downloadingPath}
                onClick={() => { setDetailId(null); setDetail(null); setDetailError('') }}
              >
                <X size={16} />
              </button>
            </header>

            {detailLoading ? (
              <div className="skills-detail-state" role="status">
                <LoaderCircle size={22} className="spin" />
                <span>正在读取规则与附件清单…</span>
              </div>
            ) : detailError && !detail ? (
              <div className="skills-feedback error" role="alert">
                <AlertTriangle size={15} />
                <span>{detailError}</span>
              </div>
            ) : detail && (
              <div className="skill-detail-scroll">
                {detailError && (
                  <div className="skills-feedback error" role="alert">
                    <AlertTriangle size={15} />
                    <span>{detailError}</span>
                  </div>
                )}

                {normalizeSkillScope(detail.scope) === 'shared' && (
                  <div className="skills-scope-warning">
                    <Building2 size={14} />
                    <span>公共技能对本公司所有成员可见；执行时仍使用当前聊天者自己的业务授权，不借用上传者权限。</span>
                  </div>
                )}

                <section className="skill-detail-section">
                  <h3>技能说明</h3>
                  <p className="skill-detail-description">{detail.description}</p>
                </section>

                <section className="skill-detail-section">
                  <h3>规则预览（SKILL.md）</h3>
                  <div className="skill-markdown-box">
                    <MarkdownMessage content={detail.instructions} />
                  </div>
                </section>

                <section className="skill-detail-section">
                  <h3>技能包文件（{detail.files.length} 个 · 共 {formatBytes(detail.size)}）</h3>
                  <ul className="skill-files-list">
                    {detail.files.map(file => (
                      <li key={file.path}>
                        <FileText size={16} />
                        <div className="skill-file-info">
                          <strong title={file.path}>{file.path}</strong>
                          <small>{formatBytes(file.size)} · {file.media_type}</small>
                        </div>
                        <button
                          type="button"
                          className="console-ghost"
                          disabled={!!downloadingPath}
                          onClick={() => { void downloadSkillFile(detail.id, file.path) }}
                        >
                          {downloadingPath === file.path ? <LoaderCircle size={13} className="spin" /> : <Download size={13} />}
                          {downloadingPath === file.path ? '下载中…' : '下载'}
                        </button>
                      </li>
                    ))}
                  </ul>
                </section>
              </div>
            )}
          </section>
        </div>
      )}

      {deleteTarget && (
        <div className="console-modal-backdrop" onPointerDown={event => { if (event.target === event.currentTarget && !busyId) setDeleteTarget(null) }}>
          <section className="console-modal confirm-modal" role="dialog" aria-modal="true" aria-labelledby="skill-delete-title">
            <h2 id="skill-delete-title">删除这个{normalizeSkillScope(deleteTarget.scope) === 'shared' ? '公共' : '个人'}技能？</h2>
            <p>
              将删除技能「{deleteTarget.display_name}」并释放 {formatBytes(deleteTarget.size)} 上传空间。
              {normalizeSkillScope(deleteTarget.scope) === 'shared' ? ' 删除后本公司成员将无法再使用此公共技能。' : ''}
              已完成的历史对话记录保留。
            </p>
            <div className="console-modal-footer">
              <button type="button" className="console-ghost" disabled={!!busyId} onClick={() => setDeleteTarget(null)}>取消</button>
              <button type="button" className="console-primary danger" disabled={!!busyId} onClick={() => { void confirmDelete() }}>
                {busyId === deleteTarget.id ? <LoaderCircle size={14} className="spin" /> : <Check size={14} />}
                确认删除
              </button>
            </div>
          </section>
        </div>
      )}
    </section>
  )
}
