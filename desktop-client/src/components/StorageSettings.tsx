import { useEffect, useState, type FormEvent } from 'react'
import { Clock, HardDrive, LoaderCircle, Save } from 'lucide-react'
import { service } from '../service'
import './file-manager.css'

type StorageConfigResponse = {
  quota_mb: number
  cache_retention_days?: number
  published_retention_days?: number
}

type StorageFormState = {
  quota_mb: string
  cache_retention_days: string
  published_retention_days: string
}

const DEFAULT_RETENTION_DAYS = 3
const MAX_RETENTION_DAYS = 3650

function parsePositiveInt(raw: string): number | null {
  const trimmed = raw.trim()
  if (!/^\d+$/.test(trimmed)) return null
  const num = Number(trimmed)
  if (!Number.isSafeInteger(num) || num < 1) return null
  return num
}

export default function StorageSettings({ isAdmin = true }: { isAdmin?: boolean }) {
  const [form, setForm] = useState<StorageFormState | null>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  useEffect(() => {
    let valid = true
    void service<StorageConfigResponse>('admin.storage')
      .then(value => {
        if (!valid) return
        setForm({
          quota_mb: String(value.quota_mb),
          cache_retention_days: String(value.cache_retention_days ?? DEFAULT_RETENTION_DAYS),
          published_retention_days: String(value.published_retention_days ?? DEFAULT_RETENTION_DAYS),
        })
        setError('')
      })
      .catch(reason => {
        if (valid) setError((reason as Error).message)
      })
    return () => { valid = false }
  }, [])

  async function save(event: FormEvent) {
    event.preventDefault()
    if (!form || saving) return
    const quotaMb = parsePositiveInt(form.quota_mb)
    const cacheDays = parsePositiveInt(form.cache_retention_days)
    const publishedDays = parsePositiveInt(form.published_retention_days)
    if (!quotaMb) {
      setError('每人总容量请填写大于等于 1 的正整数（MB）。')
      setNotice('')
      return
    }
    if (!cacheDays || cacheDays > MAX_RETENTION_DAYS) {
      setError(`缓存文件保留天数请填写 1 至 ${MAX_RETENTION_DAYS} 之间的正整数（天）。`)
      setNotice('')
      return
    }
    if (!publishedDays || publishedDays > MAX_RETENTION_DAYS) {
      setError(`托管文件保留天数请填写 1 至 ${MAX_RETENTION_DAYS} 之间的正整数（天）。`)
      setNotice('')
      return
    }

    setSaving(true)
    setError('')
    setNotice('')
    try {
      const value = await service<StorageConfigResponse>('admin.storageSave', {
        quota_mb: quotaMb,
        cache_retention_days: cacheDays,
        published_retention_days: publishedDays,
      })
      setForm({
        quota_mb: String(value.quota_mb ?? quotaMb),
        cache_retention_days: String(value.cache_retention_days ?? cacheDays),
        published_retention_days: String(value.published_retention_days ?? publishedDays),
      })
      setNotice('存储与保留周期设置已保存，对所有账号立即生效。')
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <form className="console-section" id="ai-storage-panel" role="tabpanel" aria-labelledby="ai-tab-storage" onSubmit={save} noValidate>
      <div className="console-section-heading">
        <h2><HardDrive size={17} />文件存储与清理策略</h2>
        <span>所有账号通用</span>
      </div>
      <p className="console-section-description">
        每个账号独立计算 AI 上传文件总容量，默认 512 MB。解析依赖由服务器统一提供，各账号共享。
      </p>

      {form && (
        <>
          <div className="storage-settings-grid">
            <label className="console-field storage-settings-card">
              <span className="storage-field-label"><HardDrive size={14} />每人总容量（MB）</span>
              <input
                type="number"
                min={1}
                step={1}
                inputMode="numeric"
                required
                value={form.quota_mb}
                disabled={saving}
                onChange={event => {
                  setForm({ ...form, quota_mb: event.target.value })
                  setError('')
                  setNotice('')
                }}
              />
              <small>上传前预留空间，并发上传合计计算。降低额度不会删除已有文件；空间不足时会拒绝继续上传。</small>
            </label>

            <label className="console-field storage-settings-card">
              <span className="storage-field-label"><Clock size={14} />缓存文件保留天数（天）</span>
              <input
                type="number"
                min={1}
                max={MAX_RETENTION_DAYS}
                step={1}
                inputMode="numeric"
                required
                value={form.cache_retention_days}
                disabled={saving || !isAdmin}
                onChange={event => {
                  setForm({ ...form, cache_retention_days: event.target.value })
                  setError('')
                  setNotice('')
                }}
              />
              <small>默认 3 天（72 小时），接受 1 至 3650 天正整数。对所有账号生效，按缓存写入时间起算，到期后自动清理。</small>
            </label>

            <label className="console-field storage-settings-card">
              <span className="storage-field-label"><Clock size={14} />托管文件保留天数（天）</span>
              <input
                type="number"
                min={1}
                max={MAX_RETENTION_DAYS}
                step={1}
                inputMode="numeric"
                required
                value={form.published_retention_days}
                disabled={saving || !isAdmin}
                onChange={event => {
                  setForm({ ...form, published_retention_days: event.target.value })
                  setError('')
                  setNotice('')
                }}
              />
              <small>默认 3 天（72 小时），接受 1 至 3650 天正整数。对所有账号生效，按托管发布时间起算，到期后自动清理。</small>
            </label>
          </div>

          <div className="storage-retention-callout" role="note">
            <strong>清理范围说明：</strong>
            <span>两个保留周期统一适用于所有账号，分别从缓存写入和托管发布时间起算。用户上传的原件（AI 文件存储）不在自动清理范围内，仅受每人总容量配额约束，如需释放空间请由用户手动删除。</span>
          </div>

          <div className="prompt-footer">
            <span>1 MB = 1,048,576 字节 · 保留周期均为正整数（天）</span>
            <button type="submit" className="console-primary" disabled={saving}>
              {saving ? <LoaderCircle size={14} className="spin" /> : <Save size={14} />}
              保存存储设置
            </button>
          </div>
        </>
      )}

      {error && <p className="file-manager-error storage-settings-status" role="alert">{error}</p>}
      {notice && <p className="file-manager-notice storage-settings-status" role="status">{notice}</p>}
    </form>
  )
}
