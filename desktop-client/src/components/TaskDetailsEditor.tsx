import { useEffect, useRef, useState, type FormEvent } from 'react'
import { X } from 'lucide-react'
import { priorityNames, type Task, type TaskDetailsInput } from './collaborationTypes'

export default function TaskDetailsEditor({ task, categories, close, save, busy, error }: {
  task: Task; categories: string[]; close: () => void; save: (data: TaskDetailsInput) => void; busy: boolean; error: string
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const [priority, setPriority] = useState(task.priority)
  const [category, setCategory] = useState(task.category ?? '')
  const priorityChanged = priority !== task.priority
  const categoryChanged = category.trim() !== (task.category ?? '')
  useEffect(() => { ref.current?.showModal() }, [])

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || (!priorityChanged && !categoryChanged)) return
    save({ revision: task.revision, ...(priorityChanged ? { priority } : {}),
      ...(categoryChanged ? { category: category.trim() } : {}) })
  }

  return <dialog className="collaboration-dialog" aria-labelledby="collaboration-details-title" ref={ref}
    onCancel={event => { event.preventDefault(); if (!busy) close() }}>
    <form onSubmit={submit}>
      <div className="collaboration-toolbar">
        <h2 id="collaboration-details-title">编辑优先级与分类</h2>
        <button type="button" className="collaboration-button" aria-label="关闭" onClick={close} disabled={busy}><X size={16} /></button>
      </div>
      <p>{task.title}</p>
      <div className="collaboration-form-pair">
        <label>优先级<select value={priority} onChange={event => setPriority(Number(event.target.value))} autoFocus disabled={busy}>
          {priorityNames.map((name, index) => <option key={index} value={index}>T{index} {name}</option>)}
        </select></label>
        <label>一级分类<input value={category} onChange={event => setCategory(event.target.value)} maxLength={40}
          list="collaboration-task-categories" placeholder="未分类" disabled={busy} /></label>
        <datalist id="collaboration-task-categories">
          {categories.map(name => <option key={name} value={name} />)}
        </datalist>
      </div>
      {error && <p role="alert" className="collaboration-error">{error}</p>}
      <button type="submit" className="collaboration-button primary" disabled={busy || (!priorityChanged && !categoryChanged)}>
        {busy ? '正在保存…' : '保存修改'}
      </button>
    </form>
  </dialog>
}
