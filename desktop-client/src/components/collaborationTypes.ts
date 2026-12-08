export type Status = 'pending' | 'in_progress' | 'done' | 'frozen'
export const taskStates: Record<Status, string> = { pending: '待定', in_progress: '进行中', done: '完成', frozen: '冻结' }
export const priorityNames = ['紧急', '高', '常规', '暂缓']

export type Task = {
  id: string; title: string; priority: number; category?: string; revision: number; status: Status | null
  progress_percent: number; progress_note: string | null; progress_updated_at?: number | null
  summary: string | null
  description?: string; milestone_id?: string | null; conversation_id?: string | null; request_title?: string
}

export type RoomRow = { id: string; title: string; updated_at: number; partner_name: string; unread: boolean; latest_message: string }
export type Person = { id: string; name: string; account: string }
export type MentionMode = 'reply' | 'summary' | 'progress'
export type ProgressInput = { revision: number; status: Status; percent: number; note: string }
export type TaskDetailsInput = { revision: number; priority?: number; category?: string }
type SummaryDraft = { type: 'summary'; items: { task_id: string; title?: string; description: string }[] }
type ProgressDraft = { type: 'progress'; change: { task_id: string; status: Status; percent?: number | null; note: string } }
export type RoomMessage = { id: string; sequence_no: number; author_id: string; kind: 'human' | 'assistant' | 'system'
  name: string; content: string; created_at: number; in_reply_to: string | null; applied_at: number | null; mention_mode: MentionMode | null; draft: SummaryDraft | ProgressDraft | null }
export type Room = { id: string; title: string; requester_id: string; recipient_id: string; partner_name: string; tasks: Task[]; messages: RoomMessage[]; more: boolean }

export const collaborationError = (error: unknown) => error instanceof Error ? error.message : '操作未完成，请稍后重试。'
export function displayDay(value: number) {
  return new Date(value).toLocaleDateString('zh-CN', { month: '2-digit', day: '2-digit' })
}
