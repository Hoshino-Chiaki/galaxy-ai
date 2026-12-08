import { useEffect, useRef, useState, type FormEvent } from 'react'
import { X } from 'lucide-react'
import { taskStates, type ProgressInput, type Status, type Task } from './collaborationTypes'

export default function ProgressEditor({ task, close, save, busy, error }: {
  task: Task; close: () => void; save: (data: ProgressInput) => void; busy: boolean; error: string
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const [status, setStatus] = useState<Status>(task.status || 'pending')
  useEffect(() => { ref.current?.showModal() }, [])
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const values = new FormData(event.currentTarget)
    save({ status, revision: task.revision, percent: status === 'done' ? 100 : Number(values.get('percent')),
      note: String(values.get('note') || '') })
  }
  return <dialog className="collaboration-dialog" aria-labelledby="collaboration-progress-title" ref={ref}
    onCancel={event => { event.preventDefault(); if (!busy) close() }}>
    <form onSubmit={submit}>
      <div className="collaboration-toolbar"><h2 id="collaboration-progress-title">更新进度</h2><button type="button" className="collaboration-button" aria-label="关闭" onClick={close} disabled={busy}><X size={16} /></button></div>
      <p>{task.title}</p>
      <div className="collaboration-form-pair">
        <label>状态<select value={status} onChange={event => setStatus(event.target.value as Status)}>
          {Object.entries(taskStates).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select></label>
        <label>进度 %<input type="number" key={status === 'done' ? 'complete' : 'active'} name="percent"
          min={status === 'done' ? 100 : 0} max={status === 'done' ? 100 : 99}
          defaultValue={status === 'done' ? 100 : Math.min(task.progress_percent, 99)} readOnly={status === 'done'} required /></label>
      </div>
      <label>进展说明<textarea name="note" rows={3} maxLength={1500} defaultValue={task.progress_note || ''}
        placeholder="可填写已完成事项、下一步或遇到的阻碍" /></label>
      {error && <p role="alert" className="collaboration-error">{error}</p>}
      <button type="submit" className="collaboration-button primary" disabled={busy}>{busy ? '正在保存…' : '保存进度'}</button>
    </form>
  </dialog>
}
