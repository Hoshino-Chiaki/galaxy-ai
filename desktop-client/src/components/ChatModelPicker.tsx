import { useEffect, useRef, useState } from 'react'
import { Check, ChevronDown, Sparkles } from 'lucide-react'

export type ChatModel = { id: string; name: string; model: string; thinking_controls: boolean }

export default function ChatModelPicker({ name, models, selectedId, busy, onSelect }: {
  name: string
  models: ChatModel[]
  selectedId?: string
  busy: boolean
  onSelect: (id: string) => void
}) {
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    if (!open || busy) return
    root.current?.querySelector<HTMLButtonElement>('[aria-pressed="true"]')?.focus()
    const closeOutside = (event: PointerEvent) => {
      if (event.target instanceof Node && !root.current?.contains(event.target)) setOpen(false)
    }
    document.addEventListener('pointerdown', closeOutside)
    return () => document.removeEventListener('pointerdown', closeOutside)
  }, [open, busy])

  if (!models.length) return <span className="composer-mode"><Sparkles size={14} />{name}</span>

  const expanded = open && !busy
  return <div className="composer-model-picker" ref={root} onBlur={event => {
    if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false)
  }} onKeyDown={event => {
    if (event.key === 'Escape' && expanded) {
      event.stopPropagation()
      setOpen(false)
      trigger.current?.focus()
    }
  }}>
    <button ref={trigger} type="button" className="composer-mode composer-model-trigger"
      aria-label={`选择模型，当前 ${name}`} aria-expanded={expanded} aria-controls="chat-model-options"
      disabled={busy} onClick={() => setOpen(value => !value)}>
      <Sparkles size={14} /><span>{name}</span><ChevronDown size={13} />
    </button>
    {expanded && <div className="composer-model-options" id="chat-model-options" role="group" aria-label="可用模型">
      {models.map(model => <button type="button" key={model.id} aria-pressed={model.id === selectedId}
        onClick={() => { onSelect(model.id); setOpen(false); trigger.current?.focus() }}>
        <span>{model.name}</span>{model.id === selectedId && <Check size={15} aria-hidden="true" />}
      </button>)}
    </div>}
  </div>
}
