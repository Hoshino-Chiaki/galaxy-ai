export type TaskCompletionNotice = {
  dedupeKey: string
  requestId: string
  conversationId: string
  attempt: number
  entryPoint: string
  needsReview: boolean
  title: string
  body: string
}

export type WorkspaceNotice = Pick<TaskCompletionNotice, 'dedupeKey' | 'title' | 'body' | 'needsReview' | 'conversationId'> & {
  destination?: 'ai' | 'notice' | 'private' | 'request'
}

export type CompletionTracker = {
  userId: string
  initialized: boolean
  baselineFinishedAt: number
  seenActive: Set<string>
  notified: Set<string>
}

const SOURCE_LABELS: Record<string, string> = {
  desktop: '桌面',
  wechat: '微信',
  clawbot: '微信',
  feishu: '飞书',
  schedule: '定时任务',
}

export function taskDedupeKey(userId: string, item: Pick<ExecutionSummary, 'request_id' | 'attempt'>): string {
  return `${userId}:${item.request_id}:${item.attempt}`
}

export function createCompletionTracker(userId: string): CompletionTracker {
  return {
    userId,
    initialized: false,
    baselineFinishedAt: 0,
    seenActive: new Set(),
    notified: new Set(),
  }
}

export function formatCompletionNotice(userId: string, item: ExecutionSummary): TaskCompletionNotice {
  const needsReview = Boolean(item.has_tool_errors || item.partial_results)
  const source = SOURCE_LABELS[item.entry_point] || '工作台'
  return {
    dedupeKey: taskDedupeKey(userId, item),
    requestId: item.request_id,
    conversationId: item.conversation_id,
    attempt: item.attempt,
    entryPoint: item.entry_point,
    needsReview,
    title: needsReview ? '处理已结束，部分步骤需核对' : 'AI 任务已完成',
    body: needsReview
      ? `${source}任务处理已结束，包含未成功步骤或部分结果，点击查看对应对话。`
      : `${source}任务已完成并保存结果，点击打开对应对话。`,
  }
}

export function processExecutionSnapshot(
  tracker: CompletionTracker,
  snapshot: ExecutionListing,
): TaskCompletionNotice[] {
  if (!tracker.initialized) {
    tracker.initialized = true
    let baseline = Number.isFinite(snapshot.server_now_ms) ? Math.floor(snapshot.server_now_ms / 1000) : 0
    for (const item of snapshot.recent) {
      tracker.notified.add(taskDedupeKey(tracker.userId, item))
      if (typeof item.finished_at === 'number' && item.finished_at > baseline) {
        baseline = item.finished_at
      }
    }
    tracker.baselineFinishedAt = baseline
    for (const item of snapshot.active) {
      tracker.seenActive.add(taskDedupeKey(tracker.userId, item))
    }
    return []
  }

  for (const item of snapshot.active) {
    tracker.seenActive.add(taskDedupeKey(tracker.userId, item))
  }

  const completed: TaskCompletionNotice[] = []
  for (const item of snapshot.recent) {
    const key = taskDedupeKey(tracker.userId, item)
    if (tracker.notified.has(key)) continue
    const wasActive = tracker.seenActive.has(key)
    const finishedAfterBaseline = typeof item.finished_at === 'number' && item.finished_at > tracker.baselineFinishedAt
    if (item.status === 'completed' && (wasActive || finishedAfterBaseline)) {
      tracker.notified.add(key)
      tracker.seenActive.delete(key)
      completed.push(formatCompletionNotice(tracker.userId, item))
    } else if (['failed', 'cancelled', 'interrupted'].includes(item.status)) {
      tracker.notified.add(key)
      tracker.seenActive.delete(key)
    }
  }
  return completed
}
