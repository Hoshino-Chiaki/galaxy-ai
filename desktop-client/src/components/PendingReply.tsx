export function formatDuration(milliseconds: number) {
  const seconds = Math.max(0, milliseconds) / 1000
  if (seconds < 1) return '不到 1 秒'
  if (seconds < 60) return `${seconds.toFixed(1)} 秒`
  return `${Math.floor(seconds / 60)} 分 ${Math.floor(seconds % 60)} 秒`
}

type Props = { stopping: boolean; active: boolean }

export default function PendingReply({ stopping, active }: Props) {
  return <div className={'reply-pending' + (active && !stopping ? ' is-active' : '')} data-stopping={stopping} role="status" aria-live="polite">
    <span className="reply-pending-dots" aria-hidden="true">
      <i /><i /><i />
    </span>
    <span className="reply-pending-label">{stopping ? '正在停止回复…' : '小挚正在处理中…'}</span>
  </div>
}
