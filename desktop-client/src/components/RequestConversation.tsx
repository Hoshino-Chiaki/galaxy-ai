import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { ArrowLeft, ChevronDown, History, ListChecks, Send, Sparkles } from 'lucide-react'
import { service } from '../service'
import MarkdownMessage from './MarkdownMessage'
import { TaskStatus } from './CollaborationBoard'
import ProgressEditor from './ProgressEditor'
import { collaborationError, priorityNames, taskStates, type MentionMode, type Room, type RoomMessage, type Task } from './collaborationTypes'

const mentionModes: { mode: MentionMode; label: string; prompt: string }[] = [
  { mode: 'reply', label: '提问', prompt: '' },
  { mode: 'summary', label: '整理已商定任务', prompt: '以双方已经商定的任务清单为核心，整理任务草稿和验收标准。仍在讨论的事项单独列出。' },
  { mode: 'progress', label: '辅助更新进度', prompt: '' },
]
const mentionPrefix = /^@小挚\s*/
const roomChanged = () => window.dispatchEvent(new Event('galaxy-collaboration-updated'))

function ConfirmSummary({ message, room, busy, confirm }: {
  message: RoomMessage; room: Room; busy: boolean; confirm: (selected: Record<string, null>) => void
}) {
  const items = message.draft?.type === 'summary' ? message.draft.items : []
  const [error, setError] = useState('')
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    const selected: Record<string, null> = {}
    for (const item of items) {
      if (fields.get('include-' + item.task_id)) selected[item.task_id] = null
    }
    if (!Object.keys(selected).length) {
      setError('请至少选择一项要确认的任务。')
      return
    }
    confirm(selected)
  }
  return <form className="collaboration-summary-form" onSubmit={submit} onChange={() => setError('')}>
    {items.map(item => {
      const task = room.tasks.find(candidate => candidate.id === item.task_id)
      const title = task?.title || item.title || '任务'
      return <div className="collaboration-summary-item" key={item.task_id}>
        <label><input type="checkbox" name={'include-' + item.task_id} defaultChecked />{title}</label>
        <p>{item.description}</p>
      </div>
    })}
    {error && <p className="collaboration-error" role="alert">{error}</p>}
    <button className="collaboration-button primary" disabled={busy}>确认加入任务进度</button>
  </form>
}

export default function RequestConversation({ id, user, back, history }: { id: string; user: CurrentUser; back: () => void; history: () => void }) {
  const [room, setRoom] = useState<Room | null>(null)
  const [hasOlder, setHasOlder] = useState(false)
  const [draft, setDraft] = useState('')
  const [mode, setMode] = useState<MentionMode>('reply')
  const [expandedTasks, setExpandedTasks] = useState(false)
  const [expandedTask, setExpandedTask] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [asking, setAsking] = useState('')
  const [editor, setEditor] = useState<Task | null>(null)
  const alive = useRef(false)
  const latest = useRef(0)
  const received = useRef(0)
  const viewport = useRef<HTMLDivElement>(null)
  const input = useRef<HTMLTextAreaElement>(null)
  const retry = useRef<{ content: string; id: string; mode: MentionMode | null } | null>(null)
  const [atBottom, setAtBottom] = useState(true)
  const canAsk = user.permissions.includes('ai:chat')
  const recipient = room?.recipient_id === user.id
  const reports = new Set(room?.messages.flatMap(message => message.in_reply_to ? [message.in_reply_to] : []))

  const load = useCallback(async (append = false) => {
    const current = await service<Room>('collaboration.detail', { id, ...(append && latest.current ? { after: latest.current } : {}) })
    if (!alive.current) return
    const end = current.messages.at(-1)?.sequence_no || 0
    latest.current = Math.max(latest.current, end)
    if (!append) setHasOlder(current.more)
    setRoom(previous => {
      if (!previous) return current
      const merged = new Map(previous.messages.map(message => [message.sequence_no, message]))
      for (const message of current.messages) merged.set(message.sequence_no, message)
      return { ...current, messages: [...merged.values()].sort((a, b) => a.sequence_no - b.sequence_no) }
    })
  }, [id])

  useEffect(() => {
    alive.current = true
    void load().catch(reason => { if (alive.current) setError(collaborationError(reason)) })
    const timer = window.setInterval(() => { void load(true).catch(() => {}) }, 4500)
    return () => { alive.current = false; window.clearInterval(timer) }
  }, [load])

  const displayed = room?.messages.at(-1)?.sequence_no || 0
  useEffect(() => {
    if (!atBottom || !displayed) return
    const node = viewport.current
    if (node) node.scrollTop = node.scrollHeight
    if (displayed > received.current) {
      service('collaboration.read', { id, sequence_no: displayed }).then(() => {
        received.current = Math.max(received.current, displayed); roomChanged()
      }).catch(() => {})
    }
  }, [atBottom, displayed, id])

  async function action(run: () => Promise<void>) {
    if (busy) return
    setBusy(true); setError('')
    try { await run() } catch (reason) { if (alive.current) setError(collaborationError(reason)) }
    finally { if (alive.current) setBusy(false) }
  }

  async function ask(messageId: string) {
    setAsking(messageId)
    setError('')
    try {
      await service('collaboration.reply', { id, messageId })
      await load()
      window.dispatchEvent(new Event('galaxy-usage-updated'))
    } catch (reason) { if (alive.current) setError(collaborationError(reason)) }
    finally { if (alive.current) setAsking('') }
  }

  function modeFor(text: string): MentionMode {
    if (/总结|归纳|生成任务|整理.*(?:事项|任务)|规划任务/.test(text)) return 'summary'
    if (recipient && /更新.*进度|把.*进度.*(?:设|改)|标为完成|改为完成/.test(text)) return 'progress'
    return 'reply'
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    const raw = draft.trim()
    if (!raw || busy) return
    const requested = mentionPrefix.test(raw)
    if (requested && (!canAsk || !raw.replace(mentionPrefix, '').trim())) {
      setError(canAsk ? '请在 @小挚 后写下问题。' : '当前账号还没有 AI 对话权限。')
      return
    }
    if (requested && asking) return
    const content = requested ? '@小挚 ' + raw.replace(mentionPrefix, '').trim() : raw
    const kind = mode === 'reply' ? modeFor(content) : mode
    let posted = ''
    await action(async () => {
      const entry = retry.current?.content === content ? retry.current : { content, id: crypto.randomUUID(), mode: requested ? kind : null }
      retry.current = entry
      posted = (await service<{ id: string }>('collaboration.post', { id, messageId: entry.id, content, mention_mode: entry.mode })).id
      retry.current = null
      setDraft(''); setMode('reply'); setAtBottom(true)
      roomChanged()
      await load()
    })
    if (requested && posted) await ask(posted)
  }

  return <section className="collaboration-view collaboration-room" aria-label="双人需求会话">
    <header className="collaboration-room-header">
      <button className="collaboration-button" onClick={back}><ArrowLeft size={16} />返回 AI</button>
      <div><h1>{room?.title || '需求聊天'}</h1>{room && <small>{room.partner_name}</small>}</div>
      <button className="collaboration-button" onClick={history}><History size={16} />需求会话</button>
    </header>
    {!!room?.tasks.length && <div className="collaboration-room-tasks">
      <button type="button" className="collaboration-toggle" aria-expanded={expandedTasks} onClick={() => setExpandedTasks(!expandedTasks)}><ListChecks size={16} />需求清单 · {room.tasks.length} 项<ChevronDown size={15} /></button>
      {expandedTasks && <ul>{room.tasks.map(task => <li key={task.id}>
        <button type="button" className="collaboration-row-link" aria-expanded={expandedTask === task.id}
          onClick={() => setExpandedTask(expandedTask === task.id ? null : task.id)}>
          <span className={`collaboration-priority priority-${task.priority}`}>T{task.priority}</span><span>{task.title}</span>
          <TaskStatus task={task} />{task.status && <span>{task.progress_percent}%</span>}<ChevronDown size={14} />
        </button>
        {expandedTask === task.id && <div>
          {task.description && <MarkdownMessage content={task.description} showCopy={false} />}
          <div className="collaboration-task-actions">
            <label>优先级 <select value={task.priority} disabled={busy} onChange={event => void action(async () => {
              await service('collaboration.updatePriority', { id, taskId: task.id, revision: task.revision, priority: Number(event.target.value) })
              await load()
            })}>{priorityNames.map((name, priority) => <option value={priority} key={priority}>T{priority} {name}</option>)}</select></label>
            {task.category && <span>分类 · {task.category}</span>}
            {recipient && task.status && <button className="collaboration-button" onClick={() => { setError(''); setEditor(task) }}>更新进度</button>}
          </div>
        </div>}
      </li>)}</ul>}
    </div>}
    <div className="collaboration-chat-log" ref={viewport} onScroll={event => {
      const node = event.currentTarget
      setAtBottom(node.scrollHeight - node.scrollTop - node.clientHeight < 48)
    }}>
      {hasOlder && <button className="collaboration-button collaboration-older" disabled={busy} onClick={() => void action(async () => {
        const before = room?.messages[0]?.sequence_no
        if (!before) return
        const earlier = await service<Room>('collaboration.detail', { id, before })
        setAtBottom(false)
        const node = viewport.current
        const height = node?.scrollHeight || 0
        setRoom(current => current && ({ ...current, messages: [...earlier.messages, ...current.messages] }))
        setHasOlder(earlier.more)
        if (node) requestAnimationFrame(() => { node.scrollTop += node.scrollHeight - height })
      })}>加载更早消息</button>}
      {!room && !error && <p className="collaboration-empty" role="status">正在打开会话…</p>}
      {room && room.messages.map(message => <article key={message.id} className={`collaboration-chat-message ${message.kind}${message.kind === 'human' && message.author_id === user.id ? ' mine' : ''}`}>
        <div className="collaboration-message-meta"><strong>{message.name}</strong><time>{new Date(message.created_at).toLocaleString('zh-CN', { hour12: false })}</time></div>
        <div className="collaboration-bubble">
          <MarkdownMessage content={message.content} showCopy={false} />
          {canAsk && message.kind === 'human' && message.author_id === user.id && message.mention_mode && !reports.has(message.id)
            && <button className="collaboration-button" disabled={!!asking || busy} onClick={() => void ask(message.id)}>
              <Sparkles size={14} />{asking === message.id ? '小挚正在回复…' : '请小挚回复'}
            </button>}
          {message.applied_at && <small>已确认</small>}
          {recipient && message.draft && !message.applied_at && (message.draft.type === 'summary'
            ? <ConfirmSummary message={message} room={room} busy={busy} confirm={dates => void action(async () => {
              await service('collaboration.confirmSummary', { id, messageId: message.id, dates }); await load(); roomChanged()
            })} />
            : <button type="button" className="collaboration-button primary" disabled={busy} onClick={() => void action(async () => {
              await service('collaboration.confirmProgress', { id, messageId: message.id }); await load(); roomChanged()
            })}>确认更新进度</button>)}
        </div>
      </article>)}
    </div>
    {error && !editor && <p className="collaboration-error" role="alert">{error}</p>}
    {room && <form className="collaboration-composer" onSubmit={event => void submit(event)}>
      <textarea aria-label="发送给对方" ref={input} value={draft} maxLength={2500} rows={2} placeholder="发送给对方，@小挚才会请 AI 参与"
        onChange={event => setDraft(event.target.value)} onKeyDown={event => {
          if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); event.currentTarget.form?.requestSubmit() }
        }} />
      <div className="collaboration-compose-actions">
        {canAsk && mentionModes.filter(item => item.mode !== 'progress' || recipient).map(item =>
          <button type="button" className="collaboration-button" key={item.mode} disabled={!!asking || busy}
            onClick={() => {
              setMode(item.mode)
              setDraft(value => '@小挚 ' + (value.replace(mentionPrefix, '').trim() || item.prompt))
              input.current?.focus()
            }}><Sparkles size={14} />{item.label}</button>)}
        <button className="collaboration-button primary" disabled={!draft.trim() || busy || (!!asking && mentionPrefix.test(draft))}><Send size={15} />发送</button>
      </div>
    </form>}
    {editor && <ProgressEditor task={editor} busy={busy} error={error} close={() => setEditor(null)} save={body => void action(async () => {
      await service('collaboration.updateProgress', { id, taskId: editor.id, ...body })
      setEditor(null); await load(); roomChanged()
    })} />}
  </section>
}
