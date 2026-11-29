export class ServiceError extends Error {
  status?: number
  code?: string
  retryable?: boolean

  constructor(message: string, details?: { status?: number; code?: string; retryable?: boolean }) {
    super(message)
    this.name = 'ServiceError'
    this.status = details?.status
    this.code = details?.code
    this.retryable = details?.retryable
  }
}

export async function service<T>(action: string, value?: unknown): Promise<T> {
  if (!window.desktop) throw new ServiceError('请在 Windows 客户端中操作。')
  const result = await window.desktop.service.request<T>(action, value)
  if (!result.ok) {
    throw new ServiceError(result.message, {
      status: result.status,
      code: result.code,
      retryable: result.retryable,
    })
  }
  return result.data
}
