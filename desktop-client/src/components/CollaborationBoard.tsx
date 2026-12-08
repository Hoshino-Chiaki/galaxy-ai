import { useEffect, useState } from 'react'
import { ArrowDownRight, ArrowLeft, ArrowRight, CheckCircle2, ChevronDown, CircleDashed, Pencil, RefreshCw, Search, SlidersHorizontal, UserRound } from 'lucide-react'
import { service } from '../service'
import MarkdownMessage from './MarkdownMessage'
import ProgressEditor from './ProgressEditor'
import TaskDetailsEditor from './TaskDetailsEditor'
import { collaborationError, displayDay, taskStates, type Person, type ProgressInput, type RoomRow, type Task, type TaskDetailsInput } from './collaborationTypes'
import './collaboration-board.css'

type ProgressPage = { tasks: Task[]; active: number; done: number; more: boolean; categories?: string[] }
type Inbox = { conversations: RoomRow[]; more: boolean }
type OpenRoom = (id: string) => void
type EditTask = (task: Task, mode: 'progress' | 'details') => void
const progressTimeFormat = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
})

export function RequestInbox({ open, onBack }: { open: OpenRoom; onBack?: () => void }) {
  const [result, setResult] = useState<Inbox | null>(null)
  const [query, setQuery] = useState('')
  const [page, setPage] = useState(0)
  const [refresh, setRefresh] = useState(0)
  const [error, setError] = useState('')
  useEffect(() => {
    let valid = true
    setResult(null)
    setError('')
    const timer = window.setTimeout(() => {
      service<Inbox>('collaboration.inbox', { q: query, offset: page * 50 }).then(value => {
        if (valid) setResult(value)
      }).catch(reason => { if (valid) setError(collaborationError(reason)) })
    }, query ? 200 : 0)
    return () => { valid = false; window.clearTimeout(timer) }
  }, [query, page, refresh])
  return <>
    <div className="collaboration-toolbar">
      {onBack && <><button type="button" className="collaboration-button" onClick={onBack}><ArrowLeft size={15} />返回 AI</button><h1>需求会话</h1></>}
      <label className="collaboration-search"><Search size={15} /><input aria-label="搜索需求或联系人" placeholder="搜索需求或联系人"
        value={query} maxLength={160} onChange={event => { setQuery(event.target.value); setPage(0) }} /></label>
      <button type="button" className="collaboration-button" aria-label="刷新需求" title="刷新需求" onClick={() => setRefresh(value => value + 1)}><RefreshCw size={16} /></button>
    </div>
    {error && <p className="collaboration-error" role="alert">{error}</p>}
    {!result && !error && <p className="collaboration-empty" role="status">正在读取需求…</p>}
    {result && <div className="collaboration-table-wrap">
      <table className="collaboration-table inbox-table">
        <thead><tr><th scope="col">需求清单</th><th scope="col">联系人</th><th scope="col">最近更新</th></tr></thead>
        <tbody>{result.conversations.map(row => <tr key={row.id}>
          <td><button className="collaboration-row-link" onClick={() => open(row.id)}><span>{row.title}</span>{!!row.unread && <small className="unread-label">未读</small>}</button>{row.latest_message && <small title={row.latest_message} className="collaboration-preview">{row.latest_message}</small>}</td>
          <td>{row.partner_name}</td><td>{displayDay(row.updated_at)}</td>
        </tr>)}</tbody>
      </table>
      {!result.conversations.length && <p className="collaboration-empty">{query ? '没有匹配的需求' : '还没有需求会话'}</p>}
    </div>}
    {result && <Pager page={page} more={result.more} move={setPage} />}
  </>
}

function Pager({ page, more, move }: { page: number; more: boolean; move: (page: number) => void }) {
  if (!page && !more) return null
  return <nav className="collaboration-pagination" aria-label="翻页">
    <button type="button" className="collaboration-button" disabled={!page} onClick={() => move(page - 1)}>上一页</button>
    <span>第 {page + 1} 页</span>
    <button type="button" className="collaboration-button" disabled={!more} onClick={() => move(page + 1)}>下一页</button>
  </nav>
}

export function TaskStatus({ task }: { task: Task }) {
  return <span className={`collaboration-status status-${task.status || 'none'}`}>{task.status ? taskStates[task.status] : '待确认'}</span>
}

function TaskRows({ tasks, open, edit }: { tasks: Task[]; open: OpenRoom; edit?: EditTask }) {
  const [expanded, setExpanded] = useState('')
  const grouped = new Map<string, Task[]>()
  for (const task of tasks) {
    const category = task.category ?? ''
    const group = grouped.get(category)
    if (group) group.push(task)
    else grouped.set(category, [task])
  }
  return <div className="collaboration-table-wrap"><table className={`collaboration-table progress-table${edit ? ' is-editable' : ''}`}>
    <colgroup><col className="collaboration-title-col" /><col className="collaboration-status-col" /><col className="collaboration-progress-col" /><col className="collaboration-date-col" />{edit && <col className="collaboration-action-col" />}</colgroup>
    <thead><tr><th scope="col">任务</th><th scope="col">状态</th><th scope="col">进度</th><th scope="col">进度更新时间</th>{edit && <th scope="col">操作</th>}</tr></thead>
    {Array.from(grouped, ([category, group]) => <tbody key={category}>
      <tr className="collaboration-category-heading"><th scope="rowgroup" colSpan={edit ? 5 : 4}>{category || '未分类'}</th></tr>
      {group.map(task => <TaskRow key={task.id} task={task} open={open} edit={edit} expanded={expanded === task.id}
        toggle={() => setExpanded(old => old === task.id ? '' : task.id)} />)}
    </tbody>)}
  </table></div>
}

function TaskRow({ task, expanded, toggle, open, edit }: { task: Task; expanded: boolean; toggle: () => void; open: OpenRoom; edit?: EditTask }) {
  return <>
    <tr>
      <td><button type="button" className="collaboration-row-link" aria-expanded={expanded} aria-controls={'task-detail-' + task.id} onClick={toggle}>
        <span className={`collaboration-priority priority-${task.priority}`}>T{task.priority}</span><span title={task.title}>{task.title}</span><ChevronDown size={14} />
      </button></td>
      <td><TaskStatus task={task} /></td>
      <td><div className="collaboration-progress-meter"><progress max={100} value={task.progress_percent} aria-label={task.title + '进度'} /><span>{task.progress_percent}%</span></div></td>
      <td className="collaboration-date">{task.progress_updated_at ? <time dateTime={new Date(task.progress_updated_at).toISOString()}>
        {progressTimeFormat.format(task.progress_updated_at)}
      </time> : '暂无记录'}</td>
      {edit && <td>{task.conversation_id && <div className="collaboration-row-actions">
        <button type="button" className="collaboration-button collaboration-progress-action"
          aria-label={`更新进度 · ${task.title}`} onClick={() => edit(task, 'progress')}><Pencil size={13} />更新进度</button>
        <button type="button" className="collaboration-button collaboration-task-options" title="编辑优先级与分类"
          aria-label={`编辑优先级与分类 · ${task.title}`} onClick={() => edit(task, 'details')}><SlidersHorizontal size={14} /></button>
      </div>}</td>}
    </tr>
    {expanded && <tr className="collaboration-detail-row"><td colSpan={edit ? 5 : 4} id={'task-detail-' + task.id}>
      <div className="collaboration-task-details">
        {task.summary && <MarkdownMessage content={task.summary} showCopy={false} />}
        {task.progress_note && <p><strong>最新备注</strong> {task.progress_note}</p>}
        {task.conversation_id && <button className="collaboration-button" onClick={() => open(task.conversation_id!)}>打开需求聊天<ArrowRight size={14} /></button>}
      </div>
    </td></tr>}
  </>
}

export default function CollaborationBoard({ userId, open }: { userId: string; open: OpenRoom }) {
  const [tab, setTab] = useState<'mine' | 'team' | 'requests'>('mine')
  const [personQuery, setPersonQuery] = useState('')
  const [people, setPeople] = useState<{ people: Person[]; more: boolean } | null>(null)
  const [person, setPerson] = useState<Person | null>(null)
  const [personOpen, setPersonOpen] = useState(false)
  const [state, setState] = useState<'active' | 'done'>('active')
  const [query, setQuery] = useState('')
  const [category, setCategory] = useState<string | null>(null)
  const [categories, setCategories] = useState<string[]>([])
  const [page, setPage] = useState(0)
  const [result, setResult] = useState<ProgressPage | null>(null)
  const [counts, setCounts] = useState({ active: 0, done: 0 })
  const [error, setError] = useState('')
  const [refresh, setRefresh] = useState(0)
  const [editor, setEditor] = useState<{ task: Task; mode: 'progress' | 'details' } | null>(null)
  const [saving, setSaving] = useState(false)
  const [editError, setEditError] = useState('')
  const [feedback, setFeedback] = useState('')
  const personId = tab === 'mine' ? userId : tab === 'team' ? person?.id : undefined

  function switchTab(value: typeof tab) {
    if (value === tab) return
    setTab(value); setPersonOpen(false); setQuery(''); setCategory(null); setCategories([]); setPage(0); setState('active')
    setCounts({ active: 0, done: 0 }); setResult(null); setError(''); setFeedback('')
  }

  async function saveTask(body: ProgressInput | TaskDetailsInput) {
    if (saving || !editor?.task.conversation_id) return
    const { task, mode } = editor
    setSaving(true)
    setEditError('')
    try {
      await service(mode === 'progress' ? 'collaboration.updateProgress' : 'collaboration.editTask',
        { id: task.conversation_id, taskId: task.id, ...body })
      setEditor(null)
      setFeedback(`已保存「${task.title}」的${mode === 'progress' ? '进度' : '任务设置'}`)
      window.dispatchEvent(new Event('galaxy-collaboration-updated'))
      setRefresh(value => value + 1)
    } catch (reason) {
      setEditError(collaborationError(reason))
    } finally { setSaving(false) }
  }
  useEffect(() => {
    if (!personOpen) return
    let valid = true
    setPeople(null)
    const timer = window.setTimeout(() => {
      service<{ people: Person[]; more: boolean }>('collaboration.people', { q: personQuery })
        .then(value => { if (valid) setPeople(value) })
        .catch(reason => { if (valid) setError(collaborationError(reason)) })
    }, personQuery ? 180 : 0)
    return () => { valid = false; window.clearTimeout(timer) }
  }, [personQuery, personOpen])
  useEffect(() => {
    if (!personId) return
    let valid = true
    setError('')
    setResult(null)
    const timer = window.setTimeout(() => {
      service<ProgressPage>('collaboration.progress', { person: personId, state, q: query, category, offset: page * 25 })
        .then(value => {
          if (valid) {
            setResult(value); setCounts({ active: value.active, done: value.done }); setCategories(value.categories ?? [])
          }
        }).catch(reason => { if (valid) setError(collaborationError(reason)) })
    }, query ? 180 : 0)
    return () => { valid = false; window.clearTimeout(timer) }
  }, [personId, state, query, category, page, refresh])

  useEffect(() => {
    if (result && !result.tasks.length && page > 0 && !result.more) setPage(page - 1)
  }, [page, result])

  return <section className="collaboration-view" aria-label="协作">
    <nav className="collaboration-tabs" aria-label="协作页面">
      <button type="button" aria-pressed={tab === 'mine'} onClick={() => switchTab('mine')}>我的任务</button>
      <button type="button" aria-pressed={tab === 'team'} onClick={() => switchTab('team')}>团队进度</button>
      <button type="button" aria-pressed={tab === 'requests'} onClick={() => switchTab('requests')}>需求汇总</button>
    </nav>
    {tab === 'requests' ? <RequestInbox open={open} /> : <>
      <div className="collaboration-toolbar">
        {tab === 'team' && <div className="collaboration-person">
          <button type="button" className="collaboration-button collaboration-person-button" aria-expanded={personOpen}
            aria-controls="collaboration-people-picker" onClick={() => { setPersonOpen(!personOpen); setError('') }}>
            <UserRound size={16} />{person?.name || '选择人员'}<ChevronDown size={14} />
          </button>
          {personOpen && <div id="collaboration-people-picker" className="collaboration-person-menu" onKeyDown={event => {
            if (event.key === 'Escape') {
              event.currentTarget.parentElement?.querySelector('button')?.focus()
              setPersonOpen(false)
            }
          }}>
            <label className="collaboration-search"><Search size={15} /><input aria-label="按姓名或账号找人" placeholder="搜索姓名或账号" autoFocus
              value={personQuery} maxLength={160} onChange={event => setPersonQuery(event.target.value)} /></label>
            <ul>{people?.people.map(item => <li key={item.id}><button type="button" onClick={() => {
              setPerson(item); setPersonOpen(false); setPersonQuery(''); setPage(0); setQuery('')
              setCategory(null); setCategories([]); setCounts({ active: 0, done: 0 })
            }}><strong>{item.name}</strong><small>{item.account}</small></button></li>)}</ul>
            {people && !people.people.length && <p className="collaboration-empty">没有匹配人员</p>}
            {people?.more && <p className="collaboration-muted">继续输入姓名以缩小范围</p>}
          </div>}
        </div>}
        {personId && <>
          <label className="collaboration-search"><Search size={15} /><input aria-label="搜索任务" placeholder="搜索任务、分类或需求清单"
            value={query} maxLength={160} onChange={event => { setQuery(event.target.value); setPage(0) }} /></label>
          {(categories.length > 0 || category !== null) && <select className="collaboration-category-filter" aria-label="按一级分类筛选"
            value={category === null ? '' : ':' + category}
            onChange={event => { setCategory(event.target.value === '' ? null : event.target.value.slice(1)); setPage(0) }}>
            <option value="">所有分类</option>
            {[...new Set(category === null ? categories : [...categories, category])].map(name =>
              <option key={name} value={':' + name}>{name || '未分类'}</option>)}
          </select>}
          <button type="button" className="collaboration-button" aria-label="刷新进度" title="刷新进度" onClick={() => setRefresh(value => value + 1)}><RefreshCw size={16} /></button>
        </>}
      </div>
      {error && <p className="collaboration-error" role="alert">{error}</p>}
      {feedback && <p className="collaboration-progress-feedback" role="status">{feedback}</p>}
      {personId ? <>
        <div className="collaboration-status-tabs" aria-label="任务汇总">
          <button type="button" aria-pressed={state === 'active'} onClick={() => { setState('active'); setPage(0) }}><CircleDashed size={15} />未完成 <strong>{counts.active}</strong></button>
          <button type="button" aria-pressed={state === 'done'} onClick={() => { setState('done'); setPage(0) }}><CheckCircle2 size={15} />已完成 <strong>{counts.done}</strong></button>
        </div>
        {!result && !error && <p className="collaboration-empty" role="status">正在读取任务…</p>}
        {result && (result.tasks.length ? <TaskRows tasks={result.tasks} open={open}
          edit={tab === 'mine' ? (task, mode) => { setEditError(''); setEditor({ task, mode }) } : undefined} /> :
          <div className="collaboration-empty">{query || category !== null ? '没有匹配的任务' : state === 'done' ? '暂无已完成任务' : '暂无待推进任务'}</div>)}
        {result && <Pager page={page} more={result.more} move={setPage} />}
      </> : <div className="collaboration-empty"><ArrowDownRight size={20} /><p>选择一位同事，查看任务进度。</p></div>}
    </>}
    {editor?.mode === 'progress' && <ProgressEditor key={editor.task.id} task={editor.task}
      busy={saving} error={editError} close={() => setEditor(null)} save={body => { void saveTask(body) }} />}
    {editor?.mode === 'details' && <TaskDetailsEditor key={editor.task.id} task={editor.task}
      categories={categories.filter(Boolean)}
      busy={saving} error={editError} close={() => setEditor(null)} save={body => { void saveTask(body) }} />}
  </section>
}
