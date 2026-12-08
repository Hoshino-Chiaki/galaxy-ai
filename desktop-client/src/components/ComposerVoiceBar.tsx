import { memo } from 'react'
import { LoaderCircle, Mic, Square, X } from 'lucide-react'
import type { VoiceInputPhase } from './useVoiceInput'

type VoiceButtonProps = {
  phase: VoiceInputPhase
  progress?: number | null
  statusMessage?: string
  disabled: boolean
  onStart: () => void
  onStop: () => void
  onCancel: () => void
}

export const ComposerVoiceButton = memo(function ComposerVoiceButton({
  phase,
  progress = null,
  statusMessage = '',
  disabled,
  onStart,
  onStop,
  onCancel,
}: VoiceButtonProps) {
  const isIdle = phase === 'idle' || phase === 'error'
  const isListening = phase === 'listening'
  const isPreparing = phase === 'preparing'
  const isStopping = phase === 'stopping'

  const className =
    'composer-add-file composer-voice-trigger' +
    (isListening ? ' is-listening' : isPreparing || isStopping ? ' is-preparing' : '')

  const handleClick = () => {
    if (isIdle) {
      onStart()
    } else if (isListening) {
      onStop()
    } else {
      onCancel()
    }
  }

  const label = isListening
    ? '停止语音输入并填入输入框'
    : isPreparing
      ? progress !== null
        ? `正在准备语音识别 ${progress}%，点击取消`
        : '正在准备语音识别，点击取消'
      : isStopping
        ? '正在完成语音转写，点击取消'
        : '语音输入'

  const title = isListening
    ? '正在录制语音，点击停止并填入输入框；按 Enter 或点击发送可直接发送'
    : isPreparing
      ? `${statusMessage || '正在准备本地语音模型…'}${progress !== null ? ` (${progress}%)` : ''}，点击可取消`
      : isStopping
        ? `${statusMessage || '正在整理转写结果…'}，点击可取消`
        : '本地语音输入（单次最长 120 秒）'

  return (
    <>
      <button
        type="button"
        className={className}
        disabled={isIdle && disabled}
        aria-label={label}
        aria-pressed={!isIdle}
        title={title}
        onClick={handleClick}
      >
        {isListening ? (
          <>
            <Square size={11} fill="currentColor" aria-hidden="true" />
            <span>停止语音</span>
          </>
        ) : isPreparing ? (
          <>
            <span className="composer-voice-spinner" aria-hidden="true">
              <LoaderCircle size={14} />
            </span>
            <span>{progress !== null ? `准备中 ${progress}%` : '准备中…'}</span>
          </>
        ) : isStopping ? (
          <>
            <span className="composer-voice-spinner" aria-hidden="true">
              <LoaderCircle size={14} />
            </span>
            <span>转写中…</span>
          </>
        ) : (
          <>
            <Mic size={14} strokeWidth={1.9} aria-hidden="true" />
            <span>语音输入</span>
          </>
        )}
      </button>
      {isListening ? (
        <button
          type="button"
          className="composer-add-file composer-voice-cancel"
          aria-label="取消本次语音输入"
          title="取消本次语音输入，保留原输入框内容"
          onClick={onCancel}
        >
          <X size={13} aria-hidden="true" />
          <span>取消</span>
        </button>
      ) : null}
    </>
  )
})
