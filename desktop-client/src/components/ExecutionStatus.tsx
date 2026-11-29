import { useEffect, useRef, useState } from 'react'
import { Activity, AlertTriangle, BrainCircuit, CheckCircle2, ChevronRight, Clock3, ListChecks, LoaderCircle, Square, TerminalSquare, WifiOff, X, XCircle } from 'lucide-react'
import { service } from '../service'
import './execution-status.css'

export function executionSourceLabel(entryPoint: string): string {
  if (entryPoint === 'desktop') return '桌面'
  if (entryPoint === 'wechat' || entryPoint === 'clawbot') return '微信'
  if (entryPoint === 'feishu') return '飞书'
  if (entryPoint === 'schedule') return '定时任务'
  return '工作台'
}

export function executionStatusMeta(status: ExecutionStatus): { label: string; tone: string; active: boolean } {
  switch (status) {
    case 'queued': return { label: '等待执行', tone: 'queued', active: true }
    case 'running': return { label: '执行中', tone: 'running', active: true }
    case 'waiting': return { label: '等待你的输入', tone: 'waiting', active: true }
    case 'cancelling': return { label: '正在停止', tone: 'cancelling', active: true }
    case 'completed': return { label: '本轮已结束', tone: 'completed', active: false }
    case 'failed': return { label: '本轮执行失败', tone: 'failed', active: false }
    case 'cancelled': return { label: '已取消', tone: 'cancelled', active: false }
    case 'interrupted': return { label: '执行中断', tone: 'interrupted', active: false }
    default: return { label: '执行中', tone: 'running', active: false }
  }
}

export function executionPhaseLabel(phase: string): string {
  switch (phase) {
    case 'preparing': return '准备中'
    case 'queued': return '排队中'
    case 'model': return 'AI 思考中'
    case 'tool': return '调用工具'
    case 'waiting': return '等待输入'
    case 'stopping': return '停止中'
    case 'finishing': return '保存结果'
    case 'finished': return '已结束'
    default: return '执行中'
  }
}

export function toolStatusMeta(status: ExecutionToolStatus): { label: string; tone: string } {
  switch (status) {
    case 'queued': return { label: '等待调用', tone: 'queued' }
    case 'running': return { label: '调用中', tone: 'running' }
    case 'success': return { label: '调用成功', tone: 'success' }
    case 'partial': return { label: '部分结果', tone: 'partial' }
    case 'error': return { label: '调用失败', tone: 'error' }
    case 'denied': return { label: '调用被拒', tone: 'denied' }
    case 'cancelled': return { label: '已取消', tone: 'cancelled' }
    case 'interrupted': return { label: '已中断', tone: 'interrupted' }
    default: return { label: status, tone: 'cancelled' }
  }
}

export function formatElapsedMs(ms: number): string {
  const totalSeconds = Math.max(0, Math.floor(ms / 1000))
  if (totalSeconds < 1) return `${Math.max(0, Math.round(ms))} ms`
  if (totalSeconds < 60) return `${(ms / 1000).toFixed(1)} 秒`
  const minutes = Math.floor(totalSeconds / 60)
  const seconds = totalSeconds % 60
  return `${minutes} 分 ${seconds} 秒`
}

export function formatToolProgress(progress: ExecutionToolProgress | null): string {
  if (!progress) return ''
  const parts: string[] = []
  if (typeof progress.page === 'number') {
    parts.push(typeof progress.total_pages === 'number' ? `第 ${progress.page}/${progress.total_pages} 页` : `第 ${progress.page} 页`)
  }
  if (typeof progress.batch === 'number') {
    parts.push(typeof progress.total_batches === 'number' ? `第 ${progress.batch}/${progress.total_batches} 批` : `第 ${progress.batch} 批`)
  }
  if (typeof progress.current === 'number') {
    const unit = progress.unit === 'pages' ? '页' : progress.unit === 'batches' ? '批' : progress.unit === 'items' ? '项' : '行'
    parts.push(typeof progress.total === 'number' ? `${progress.current}/${progress.total} ${unit}` : `已处理 ${progress.current} ${unit}`)
  }
  if (typeof progress.rows === 'number') {
    parts.push(`${progress.rows} 行`)
  }
  return parts.join(' · ')
}

function displayToolLabel(tool: Pick<ExecutionTool, 'label' | 'command'>): string {
  if (tool.label) return tool.label
  if (tool.command === 'galaxy-cli skill use' || tool.command === 'skill.use') return '加载只读技能'
  return tool.command
}

function layerLabel(layer: ExecutionError['layer']): string {
  if (layer === 'tool') return '工具层'
  if (layer === 'runtime') return '执行器'
  if (layer === 'storage') return '记录保存'
  if (layer === 'service') return '服务中断'
  return '执行错误'
}

type PanelProps = {
  listing: ExecutionListing
  connectionLost: boolean
  selectedId: string | null
  onSelect: (requestId: string) => void
  onOpenDetail: (requestId: string) => void
  onCancel: (requestId: string) => Promise<void>
  cancellingId: string | null
  cancelError: string
}

export function ExecutionSidebarPanel({
  listing,
  connectionLost,
  selectedId,
  onSelect,
  onOpenDetail,
  onCancel,
  cancellingId,
  cancelError,
}: PanelProps) {
  const active = listing.active
  const current = active.find(item => item.request_id === selectedId) || active[0]
  if (!current) return null

  const status = executionStatusMeta(current.status)
  const phaseText = executionPhaseLabel(current.phase)
  const canCancel = ['queued', 'running', 'waiting'].includes(current.status)
  const failedCount = current.counts.error + current.counts.denied
  const completedTone = current.has_tool_errors ? 'has-warning' : ''

  return (
    <div className="personal-execution" aria-label="工具执行情况">
      <div className="personal-execution-head">
        <span className="personal-execution-title">
          <Activity size={14} className="exec-pulse-icon" />
          <strong>工具执行情况</strong>
        </span>
        {active.length > 1 && <span className="personal-execution-count">{active.length} 项进行中</span>}
      </div>

      {connectionLost && (
        <div className="execution-disconnect-banner" role="status">
          <WifiOff size={13} />
          <span>状态连接中断，正在重试…</span>
        </div>
      )}

      {active.length > 1 && (
        <div className="execution-switcher" role="tablist" aria-label="切换进行中的任务">
          {active.map((item, idx) => {
            const meta = executionStatusMeta(item.status)
            const selected = item.request_id === current.request_id
            return (
              <button
                key={item.request_id}
                type="button"
                role="tab"
                aria-selected={selected}
                className={'execution-switch-pill' + (selected ? ' selected' : '')}
                onClick={() => onSelect(item.request_id)}
              >
                <span>#{idx + 1} {executionSourceLabel(item.entry_point)}</span>
                <small>{meta.label}</small>
              </button>
            )
          })}
        </div>
      )}

      <div className={`execution-active-card ${completedTone}`}>
        <div className="execution-card-top">
          <span className="execution-source-chip">{executionSourceLabel(current.entry_point)}</span>
          <span className={`execution-status-pill tone-${status.tone}`}>{status.label}</span>
          <span className="execution-elapsed"><Clock3 size={12} />{formatElapsedMs(current.elapsed_ms)}</span>
        </div>

        <div className="execution-phase-row">
          <span>阶段：{phaseText}</span>
          {current.queue_position != null && (
            <span className="execution-queue-badge">排队第 {current.queue_position} 位</span>
          )}
        </div>

        {current.current_tools.length > 0 ? (
          <ul className="execution-live-tools" aria-label="当前执行工具">
            {current.current_tools.map(tool => {
              const tMeta = toolStatusMeta(tool.status)
              const progressText = formatToolProgress(tool.progress)
              return (
                <li key={tool.id} className={`execution-tool-item tone-${tMeta.tone}`}>
                  <div className="execution-tool-row">
                    {tool.status === 'running' ? <LoaderCircle size={13} className="spin" /> : <TerminalSquare size={13} />}
                    <strong title={tool.command}>{displayToolLabel(tool)}</strong>
                    <span className={`execution-tool-status tone-${tMeta.tone}`}>{tMeta.label}</span>
                  </div>
                  <div className="execution-tool-meta">
                    <span>{formatElapsedMs(tool.elapsed_ms)}</span>
                    {progressText && <span>{progressText}</span>}
                  </div>
                </li>
              )
            })}
          </ul>
        ) : current.phase === 'model' ? (
          <div className="execution-model-thinking">
            <BrainCircuit size={14} />
            <span>AI 思考中</span>
          </div>
        ) : (
          <div className="execution-model-thinking muted">
            <LoaderCircle size={13} className="spin" />
            <span>{phaseText}</span>
          </div>
        )}

        <div className="execution-counts-bar">
          <span>共 {current.tool_count} 项工具</span>
          <span>成功 {current.counts.success}</span>
          {current.counts.partial > 0 && <span className="count-partial">部分 {current.counts.partial}</span>}
          {failedCount > 0 && <span className="count-error">失败/拒绝 {failedCount}</span>}
        </div>

        {current.error && (
          <div className="execution-error-box" role="alert">
            <AlertTriangle size={13} />
            <span>{current.error.message}（{layerLabel(current.error.layer)} · {current.error.code}）</span>
          </div>
        )}

        {cancelError && <div className="execution-cancel-error" role="alert">{cancelError}</div>}

        <div className="execution-card-actions">
          <button type="button" className="execution-detail-btn" onClick={() => onOpenDetail(current.request_id)}>
            <ListChecks size={13} />
            <span>详情时间线</span>
            <ChevronRight size={13} />
          </button>
          {canCancel && (
            <button
              type="button"
              className="execution-stop-btn"
              disabled={cancellingId === current.request_id}
              onClick={() => { void onCancel(current.request_id) }}
            >
              {cancellingId === current.request_id ? <LoaderCircle size={12} className="spin" /> : <Square size={11} fill="currentColor" />}
              <span>{cancellingId === current.request_id ? '请求停止…' : '停止'}</span>
            </button>
          )}
        </div>
      </div>
    </div>
  )
}

type DetailModalProps = {
  requestId: string
  onClose: () => void
  onCancel?: (requestId: string) => Promise<void>
  cancellingId?: string | null
}

export function ExecutionDetailModal({ requestId, onClose, onCancel, cancellingId }: DetailModalProps) {
  const [detail, setDetail] = useState<ExecutionDetail | null>(null)
  const [tools, setTools] = useState<ExecutionTool[]>([])
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [error, setError] = useState('')
  const dialogRef = useRef<HTMLDialogElement>(null)
  const alive = useRef(true)

  useEffect(() => {
    alive.current = true
    const el = dialogRef.current
    el?.showModal()
    return () => { alive.current = false; el?.close() }
  }, [])

  async function loadPage(offset: number, append: boolean) {
    try {
      const value = await service<ExecutionDetail>('executions.detail', { request_id: requestId, offset, limit: 100 })
      if (!alive.current) return
      setDetail(value)
      setTools(prev => append ? [...prev, ...value.tools] : value.tools)
      setError('')
    } catch (reason) {
      if (alive.current) setError((reason as Error).message)
    }
  }

  useEffect(() => {
    setLoading(true)
    setTools([])
    void loadPage(0, false).finally(() => { if (alive.current) setLoading(false) })
  }, [requestId])

  useEffect(() => {
    if (!detail || !executionStatusMeta(detail.status).active) return
    let cancelled = false
    let timer: ReturnType<typeof setTimeout>
    async function refresh() {
      await loadPage(0, false)
      if (!cancelled) timer = setTimeout(() => { void refresh() }, 1500)
    }
    timer = setTimeout(() => { void refresh() }, 1500)
    return () => { cancelled = true; clearTimeout(timer) }
  }, [detail?.status, requestId])

  async function loadMore() {
    if (!detail || loadingMore || !detail.has_more) return
    setLoadingMore(true)
    try { await loadPage(tools.length, true) }
    finally { if (alive.current) setLoadingMore(false) }
  }

  const status = detail ? executionStatusMeta(detail.status) : null
  const canCancel = detail && onCancel && ['queued', 'running', 'waiting'].includes(detail.status)

  return (
    <dialog
      ref={dialogRef}
      className="execution-detail-dialog"
      aria-labelledby="execution-detail-title"
      onCancel={event => { event.preventDefault(); onClose() }}
      onClick={event => { if (event.target === dialogRef.current) onClose() }}
    >
      <div className="execution-dialog-surface">
        <header className="execution-dialog-header">
          <div>
            <span className="execution-dialog-eyebrow">任务执行详情</span>
            <h2 id="execution-detail-title">
              {detail ? `${executionSourceLabel(detail.entry_point)} · ${status!.label}` : '正在读取执行记录'}
            </h2>
          </div>
          <button type="button" className="execution-dialog-close" aria-label="关闭执行详情" onClick={onClose}>
            <X size={18} />
          </button>
        </header>

        {loading && !detail ? (
          <div className="execution-dialog-empty" role="status">
            <LoaderCircle size={22} className="spin" />
            <span>正在读取工具执行时间线…</span>
          </div>
        ) : error && !detail ? (
          <div className="execution-dialog-error" role="alert">{error}</div>
        ) : detail && (
          <>
            <div className="execution-dialog-summary">
              <div><span>当前阶段</span><strong>{executionPhaseLabel(detail.phase)}</strong></div>
              <div><span>总耗时</span><strong>{formatElapsedMs(detail.elapsed_ms)}</strong></div>
              <div><span>模型调用</span><strong>{detail.model_calls} 次</strong></div>
              <div><span>工具计数</span><strong>成功 {detail.counts.success} · 失败 {detail.counts.error + detail.counts.denied}</strong></div>
            </div>

            {detail.status === 'completed' && (detail.has_tool_errors || detail.partial_results) && (
              <div className="execution-warning-note">
                <AlertTriangle size={14} />
                <span>本轮已结束，但过程中包含{detail.has_tool_errors ? '未成功工具调用' : ''}{detail.has_tool_errors && detail.partial_results ? '与' : ''}{detail.partial_results ? '部分结果' : ''}，请核对下方记录。</span>
              </div>
            )}

            {detail.error && (
              <div className="execution-error-box" role="alert">
                <AlertTriangle size={14} />
                <span>{detail.error.message}（{layerLabel(detail.error.layer)} · {detail.error.code}）</span>
              </div>
            )}

            <div className="execution-timeline-wrap">
              <h3>工具时间线（{detail.tool_count}）</h3>
              {tools.length === 0 ? (
                <div className="execution-timeline-empty">
                  {detail.phase === 'model' ? '当前由 AI 思考处理，暂未调用外部工具。' : '本轮尚无工具调用记录。'}
                </div>
              ) : (
                <ol className="execution-timeline">
                  {tools.map(tool => {
                    const tMeta = toolStatusMeta(tool.status)
                    const progressText = formatToolProgress(tool.progress)
                    const queueMs = tool.started_at ? Math.max(0, Math.round((tool.started_at - tool.created_at) * 1000)) : null
                    return (
                      <li key={tool.id} className={`execution-timeline-item tone-${tMeta.tone}`}>
                        <span className="timeline-icon">
                          {tool.status === 'success' ? <CheckCircle2 size={15} />
                            : tool.status === 'running' ? <LoaderCircle size={15} className="spin" />
                            : tool.status === 'error' || tool.status === 'denied' ? <XCircle size={15} />
                            : tool.status === 'partial' ? <AlertTriangle size={15} />
                            : <Clock3 size={15} />}
                        </span>
                        <div className="timeline-body">
                          <div className="timeline-row">
                            <strong>{displayToolLabel(tool)}</strong>
                            <span className={`execution-tool-status tone-${tMeta.tone}`}>{tMeta.label}</span>
                          </div>
                          <code>{tool.command}</code>
                          <div className="timeline-meta">
                            <span>耗时 {formatElapsedMs(tool.elapsed_ms)}</span>
                            {queueMs !== null && queueMs >= 500 && <span>排队 {formatElapsedMs(queueMs)}</span>}
                            {progressText && <span>进度：{progressText}</span>}
                            {tool.error && <span className="timeline-err">{tool.error.message}（{tool.error.code}）</span>}
                          </div>
                        </div>
                      </li>
                    )
                  })}
                </ol>
              )}
              {detail.has_more && (
                <button type="button" className="console-ghost execution-load-more" disabled={loadingMore} onClick={() => { void loadMore() }}>
                  {loadingMore ? <LoaderCircle size={14} className="spin" /> : null}加载更多工具记录
                </button>
              )}
            </div>

            <footer className="execution-dialog-footer">
              <span>编号：{detail.request_id.slice(0, 8)} · 第 {detail.attempt} 次尝试</span>
              <div>
                {canCancel && (
                  <button
                    type="button"
                    className="execution-stop-btn"
                    disabled={cancellingId === detail.request_id}
                    onClick={() => { void onCancel(detail.request_id) }}
                  >
                    {cancellingId === detail.request_id ? '请求停止中…' : '停止任务'}
                  </button>
                )}
                <button type="button" className="console-primary" onClick={onClose}>关闭</button>
              </div>
            </footer>
          </>
        )}
      </div>
    </dialog>
  )
}
