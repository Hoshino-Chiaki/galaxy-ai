import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  BookOpen,
  Check,
  Copy,
  Folder,
  LoaderCircle,
  Lock,
  RefreshCw,
  Search,
  TerminalSquare,
  X,
} from 'lucide-react'
import { copyText } from '../clipboard'
import { service, ServiceError } from '../service'
import { canAccessCliManual } from '../workspaceAccess'
import MarkdownMessage from './MarkdownMessage'
import './cli-manual.css'

type Props = { user: CurrentUser }

const GENERAL_CATEGORY = '__general__'

function categoryKey(item: Pick<CliManualToolSummary, 'category'>): string {
  return item.category ? item.category : GENERAL_CATEGORY
}

function categoryName(item: Pick<CliManualToolSummary, 'category' | 'category_label'>): string {
  if (!item.category) return item.category_label || '通用'
  return item.category_label || item.category
}

function formatErrorByStatus(reason: unknown, fallback: string, context: 'catalog' | 'detail'): string {
  const err = reason as ServiceError
  if (err?.status === 403) return err.message || '当前账号没有 Galaxy CLI 说明书读取权限（403）。'
  if (err?.status === 404) {
    return err.message || (context === 'detail' ? '该工具不存在或当前账号无权查看（404）。' : '说明书接口不可用（404）。')
  }
  return err?.message || fallback
}

export default function GalaxyCliManual({ user }: Props) {
  const authorized = canAccessCliManual(user)
  const [catalog, setCatalog] = useState<CliManualCatalog | null>(null)
  const [catalogLoading, setCatalogLoading] = useState(true)
  const [catalogError, setCatalogError] = useState('')
  const [selectedCategory, setSelectedCategory] = useState<string>('__all__')
  const [search, setSearch] = useState('')

  const [selectedTool, setSelectedTool] = useState<string | null>(null)
  const [detail, setDetail] = useState<CliManualDetail | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState('')

  const [copiedIndex, setCopiedIndex] = useState(false)
  const [copiedMarkdown, setCopiedMarkdown] = useState(false)

  const aliveRef = useRef(true)
  const catalogSeqRef = useRef(0)
  const detailSeqRef = useRef(0)
  const selectedToolRef = useRef<string | null>(null)
  const copyTimersRef = useRef<{ index?: ReturnType<typeof setTimeout>; md?: ReturnType<typeof setTimeout> }>({})

  const loadDetail = useCallback(async (toolName: string) => {
    const seq = ++detailSeqRef.current
    selectedToolRef.current = toolName
    setSelectedTool(toolName)
    setDetail(null)
    setDetailError('')
    setDetailLoading(true)
    setCopiedMarkdown(false)
    try {
      const value = await service<CliManualDetail>('cliManual.detail', { tool: toolName })
      if (!aliveRef.current || seq !== detailSeqRef.current || selectedToolRef.current !== toolName) return
      setDetail(value)
    } catch (reason) {
      if (!aliveRef.current || seq !== detailSeqRef.current || selectedToolRef.current !== toolName) return
      const err = reason as ServiceError
      setDetailError(formatErrorByStatus(reason, '加载工具说明书失败，请重试。', 'detail'))
      if (err?.status === 403) window.dispatchEvent(new Event('galaxy:permissions-changed'))
    } finally {
      if (aliveRef.current && seq === detailSeqRef.current && selectedToolRef.current === toolName) {
        setDetailLoading(false)
      }
    }
  }, [])

  const loadCatalog = useCallback(async (preserveSelection = false) => {
    const seq = ++catalogSeqRef.current
    setCatalogLoading(true)
    setCatalogError('')
    try {
      const value = await service<CliManualCatalog>('cliManual.catalog')
      if (!aliveRef.current || seq !== catalogSeqRef.current) return
      if (!Array.isArray(value?.tools)) throw new Error('工具说明书目录格式异常。')
      setCatalog(value)
      const currentSelected = preserveSelection ? selectedToolRef.current : null
      if (currentSelected && value.tools.some(item => item.tool === currentSelected)) {
        void loadDetail(currentSelected)
      } else {
        selectedToolRef.current = null
        setSelectedTool(null)
        setDetail(null)
        setDetailError('')
        setDetailLoading(false)
      }
    } catch (reason) {
      if (!aliveRef.current || seq !== catalogSeqRef.current) return
      const err = reason as ServiceError
      setCatalog(null)
      selectedToolRef.current = null
      setSelectedTool(null)
      setDetail(null)
      setDetailError('')
      setCatalogError(formatErrorByStatus(reason, '读取 Galaxy CLI 说明书目录失败，请检查网络后重试。', 'catalog'))
      if (err?.status === 403) window.dispatchEvent(new Event('galaxy:permissions-changed'))
    } finally {
      if (aliveRef.current && seq === catalogSeqRef.current) setCatalogLoading(false)
    }
  }, [loadDetail])

  useEffect(() => {
    aliveRef.current = true
    catalogSeqRef.current += 1
    detailSeqRef.current += 1
    selectedToolRef.current = null
    setCatalog(null)
    setSelectedCategory('__all__')
    setSearch('')
    setSelectedTool(null)
    setDetail(null)
    setCatalogError('')
    setDetailError('')
    if (!authorized) {
      setCatalogLoading(false)
      setCatalogError('仅管理员且具备工具查看权限的账号可访问 Galaxy CLI 说明书。')
      return () => { aliveRef.current = false }
    }
    void loadCatalog(false)
    return () => {
      aliveRef.current = false
      if (copyTimersRef.current.index) clearTimeout(copyTimersRef.current.index)
      if (copyTimersRef.current.md) clearTimeout(copyTimersRef.current.md)
    }
  }, [user.id, authorized, loadCatalog])

  const categories = useMemo(() => {
    const map = new Map<string, { key: string; label: string; count: number }>()
    for (const item of catalog?.tools ?? []) {
      const key = categoryKey(item)
      const existing = map.get(key)
      if (existing) {
        existing.count += 1
      } else {
        map.set(key, { key, label: categoryName(item), count: 1 })
      }
    }
    return Array.from(map.values())
  }, [catalog])

  useEffect(() => {
    if (selectedCategory !== '__all__' && !categories.some(item => item.key === selectedCategory)) {
      setSelectedCategory('__all__')
    }
  }, [categories, selectedCategory])

  const filteredTools = useMemo(() => {
    const keyword = search.trim().toLowerCase()
    return (catalog?.tools ?? []).filter(item => {
      if (selectedCategory !== '__all__' && categoryKey(item) !== selectedCategory) return false
      if (!keyword) return true
      const haystack = `${item.tool} ${item.description} ${categoryName(item)}`.toLowerCase()
      return haystack.includes(keyword)
    })
  }, [catalog, selectedCategory, search])

  const knownToolSet = useMemo(
    () => new Set((catalog?.tools ?? []).map(item => item.tool)),
    [catalog],
  )

  const handleManualToolLink = useCallback((toolName: string) => {
    if (!knownToolSet.has(toolName)) return false
    void loadDetail(toolName)
    return true
  }, [knownToolSet, loadDetail])

  async function copyLlmsTxt() {
    if (!catalog?.llms_txt) return
    try {
      await copyText(catalog.llms_txt)
      if (!aliveRef.current) return
      setCopiedIndex(true)
      if (copyTimersRef.current.index) clearTimeout(copyTimersRef.current.index)
      copyTimersRef.current.index = setTimeout(() => {
        if (aliveRef.current) setCopiedIndex(false)
      }, 1800)
    } catch {
      /* Clipboard error is non-fatal. */
    }
  }

  async function copyDetailMarkdown() {
    if (!detail?.markdown) return
    try {
      await copyText(detail.markdown)
      if (!aliveRef.current) return
      setCopiedMarkdown(true)
      if (copyTimersRef.current.md) clearTimeout(copyTimersRef.current.md)
      copyTimersRef.current.md = setTimeout(() => {
        if (aliveRef.current) setCopiedMarkdown(false)
      }, 1800)
    } catch {
      /* Clipboard error is non-fatal. */
    }
  }

  return (
    <section className="console-panel cli-manual-panel" aria-label="Galaxy CLI 说明书">
      <header className="cli-manual-topbar">
        <div className="cli-manual-topbar-left">
          <span className="cli-manual-icon"><TerminalSquare size={18} /></span>
          <div>
            <div className="cli-manual-heading-row">
              <h1>Galaxy CLI 说明书</h1>
              {catalog?.version && (
                <span className="cli-manual-version" title="Galaxy CLI 工具版本（非客户端版本）">
                  CLI v{catalog.version}
                </span>
              )}
              <span className="cli-manual-readonly-badge"><Lock size={11} />只读</span>
            </div>
            <span>查看当前账号有权使用的真实注册工具用途、参数结构、返回结果与失败处理（阅读不会触发业务调用）</span>
          </div>
        </div>
        <div className="cli-manual-topbar-actions">
          {catalog?.llms_txt && (
            <button type="button" className="console-ghost" onClick={() => { void copyLlmsTxt() }}>
              {copiedIndex ? <Check size={14} /> : <Copy size={14} />}
              {copiedIndex ? '已复制索引' : '复制索引 (llms.txt)'}
            </button>
          )}
          <button
            type="button"
            className="console-ghost"
            disabled={catalogLoading}
            aria-label="刷新说明书目录"
            onClick={() => { void loadCatalog(true) }}
          >
            <RefreshCw size={14} className={catalogLoading ? 'spin' : ''} />刷新目录
          </button>
        </div>
      </header>

      {catalogLoading && !catalog ? (
        <div className="cli-manual-center-state" role="status">
          <LoaderCircle size={24} className="spin" />
          <strong>正在读取当前账号的 Galaxy CLI 说明书目录…</strong>
          <span>目录按当前登录账号的真实权限实时生成</span>
        </div>
      ) : catalogError && !catalog ? (
        <div className="cli-manual-center-state error" role="alert">
          <AlertTriangle size={26} />
          <strong>无法加载 Galaxy CLI 说明书</strong>
          <span>{catalogError}</span>
          <button type="button" className="console-primary" onClick={() => { void loadCatalog(false) }}>
            <RefreshCw size={14} />重新加载
          </button>
        </div>
      ) : catalog && catalog.tools.length === 0 ? (
        <div className="cli-manual-center-state">
          <BookOpen size={28} strokeWidth={1.4} />
          <strong>当前账号暂无可查看的 Galaxy CLI 工具</strong>
          <span>服务端返回的工具目录为空；如需开通业务工具权限，请联系管理员在权限管理中配置。</span>
        </div>
      ) : catalog && (
        <div className="cli-manual-workspace">
          <aside className="cli-manual-catalog" aria-label="工具目录">
            <div className="cli-manual-search-box">
              <label className="cli-manual-search-input">
                <Search size={14} />
                <input
                  type="search"
                  aria-label="搜索工具名称、用途或分类"
                  placeholder="搜索工具名、用途或分类…"
                  value={search}
                  onChange={event => setSearch(event.target.value)}
                />
                {search && (
                  <button type="button" aria-label="清空搜索" onClick={() => setSearch('')}>
                    <X size={13} />
                  </button>
                )}
              </label>
              <div className="cli-manual-categories" role="tablist" aria-label="按工具分类筛选">
                <button
                  type="button"
                  role="tab"
                  aria-selected={selectedCategory === '__all__'}
                  className={selectedCategory === '__all__' ? 'active' : ''}
                  onClick={() => setSelectedCategory('__all__')}
                >
                  <span>全部</span>
                  <small>{catalog.tools.length}</small>
                </button>
                {categories.map(item => (
                  <button
                    key={item.key}
                    type="button"
                    role="tab"
                    aria-selected={selectedCategory === item.key}
                    className={selectedCategory === item.key ? 'active' : ''}
                    onClick={() => setSelectedCategory(item.key)}
                  >
                    <span>{item.label}</span>
                    <small>{item.count}</small>
                  </button>
                ))}
              </div>
            </div>

            <div className="cli-manual-list-meta">
              <span>显示 {filteredTools.length} / {catalog.tools.length} 个工具</span>
              {(search.trim() || selectedCategory !== '__all__') && (
                <button
                  type="button"
                  className="cli-manual-clear-btn"
                  onClick={() => { setSearch(''); setSelectedCategory('__all__') }}
                >
                  清空筛选
                </button>
              )}
            </div>

            <div className="cli-manual-tool-scroll">
              {filteredTools.length === 0 ? (
                <div className="cli-manual-list-empty">
                  <Search size={20} strokeWidth={1.5} />
                  <strong>没有匹配的工具</strong>
                  <span>可尝试其他关键词，或切换回「全部」分类</span>
                </div>
              ) : (
                <ul className="cli-manual-tool-list">
                  {filteredTools.map(item => {
                    const active = selectedTool === item.tool
                    return (
                      <li key={item.tool}>
                        <button
                          type="button"
                          className={`cli-manual-tool-item${active ? ' selected' : ''}`}
                          aria-current={active ? 'true' : undefined}
                          onClick={() => { void loadDetail(item.tool) }}
                        >
                          <div className="cli-tool-item-top">
                            <code title={item.tool}>{item.tool}</code>
                            <span className="cli-tool-item-cat">
                              <Folder size={11} />{categoryName(item)}
                            </span>
                          </div>
                          <p>{item.description}</p>
                        </button>
                      </li>
                    )
                  })}
                </ul>
              )}
            </div>
          </aside>

          <div className="cli-manual-detail-pane">
            {!selectedTool ? (
              <div className="cli-manual-center-state">
                <BookOpen size={30} strokeWidth={1.4} />
                <strong>选择左侧任意工具查看完整说明书</strong>
                <span>按需加载单个工具的参数契约、示例与失败处理说明，仅用于阅读参考。</span>
              </div>
            ) : detailLoading ? (
              <div className="cli-manual-center-state" role="status">
                <LoaderCircle size={22} className="spin" />
                <strong>正在加载 {selectedTool} 说明书…</strong>
              </div>
            ) : detailError ? (
              <div className="cli-manual-center-state error" role="alert">
                <AlertTriangle size={24} />
                <strong>读取 {selectedTool} 说明书失败</strong>
                <span>{detailError}</span>
                <button type="button" className="console-primary" onClick={() => { void loadDetail(selectedTool) }}>
                  <RefreshCw size={14} />重试加载
                </button>
              </div>
            ) : detail && (
              <article className="cli-manual-article" aria-label={`${detail.tool} 说明书`}>
                <header className="cli-manual-article-header">
                  <div className="cli-manual-article-title">
                    <div className="cli-manual-article-badges">
                      <span className="cli-tool-item-cat">
                        <Folder size={11} />{detail.category ? (detail.category_label || detail.category) : (detail.category_label || '通用')}
                      </span>
                      <span className="cli-manual-version">CLI v{detail.version}</span>
                      <span className="cli-manual-readonly-badge"><Lock size={11} />只读文档</span>
                    </div>
                    <h2><code>{detail.tool}</code></h2>
                    {detail.summary && <p className="cli-manual-article-summary">{detail.summary}</p>}
                  </div>
                  <div className="cli-manual-article-actions">
                    <button type="button" className="console-ghost" onClick={() => { void copyDetailMarkdown() }}>
                      {copiedMarkdown ? <Check size={14} /> : <Copy size={14} />}
                      {copiedMarkdown ? '已复制 Markdown' : '复制 Markdown'}
                    </button>
                  </div>
                </header>

                {detail.command && (
                  <div className="cli-manual-command-box">
                    <span>命令格式</span>
                    <code>{detail.command}</code>
                  </div>
                )}

                {Array.isArray(detail.actions) && detail.actions.length > 0 && (
                  <section className="cli-manual-actions-section" aria-label="当前账号有权查看的操作清单">
                    <h3>当前账号可见操作（{detail.actions.length} 项 · 只读参考）</h3>
                    <div className="cli-manual-actions-table-wrap">
                      <table className="cli-manual-actions-table">
                        <thead>
                          <tr>
                            <th>操作（action）</th>
                            <th>说明</th>
                            <th>风险级别</th>
                          </tr>
                        </thead>
                        <tbody>
                          {detail.actions.map(item => (
                            <tr key={item.action}>
                              <td><code>{item.action}</code></td>
                              <td>{item.description}</td>
                              <td>
                                <span className={`cli-action-risk risk-${(item.risk || 'read').toLowerCase()}`}>
                                  {item.risk || 'read'}
                                </span>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </section>
                )}

                <div className="cli-manual-markdown-body">
                  <MarkdownMessage
                    content={detail.markdown}
                    showCopy={false}
                    onManualToolLink={handleManualToolLink}
                    knownManualTools={knownToolSet}
                  />
                </div>
              </article>
            )}
          </div>
        </div>
      )}
    </section>
  )
}
