export const SPEECH_SAMPLE_RATE = 16000
export const SPEECH_BUFFER_SIZE = 2048
export const SPEECH_MAX_CHUNK_SAMPLES = 4096
export const SPEECH_MAX_DURATION_MS = 120000
export const CHAT_DRAFT_MAX_LENGTH = 4000

const ASCII_WORD_END = /[A-Za-z0-9]$/
const ASCII_WORD_START = /^[A-Za-z0-9]/

export function getDesktopSpeechApi(): DesktopSpeechApi | null {
  if (typeof window === 'undefined') return null
  const api = window.desktop?.speech
  if (
    !api ||
    typeof api.start !== 'function' ||
    typeof api.append !== 'function' ||
    typeof api.stop !== 'function' ||
    typeof api.cancel !== 'function' ||
    typeof api.onStatus !== 'function'
  ) {
    return null
  }
  return api
}

export function normalizeSpeechProgress(value: unknown): number | null {
  if (typeof value !== 'number' || !Number.isFinite(value)) return null
  return Math.max(0, Math.min(100, Math.round(value)))
}

export function appendSpeechDraft(
  currentDraft: string,
  recognizedText: string,
  maxLength = CHAT_DRAFT_MAX_LENGTH,
): { value: string; appended: boolean; truncated: boolean } {
  const trimmed = recognizedText.trim()
  if (!trimmed) {
    return { value: currentDraft, appended: false, truncated: false }
  }
  if (!currentDraft) {
    if (trimmed.length > maxLength) {
      return { value: trimmed.slice(0, maxLength), appended: true, truncated: true }
    }
    return { value: trimmed, appended: true, truncated: false }
  }
  const needsSpace = ASCII_WORD_END.test(currentDraft) && ASCII_WORD_START.test(trimmed)
  const combined = needsSpace ? `${currentDraft} ${trimmed}` : `${currentDraft}${trimmed}`
  if (combined.length > maxLength) {
    return {
      value: combined.slice(0, maxLength),
      appended: combined.slice(0, maxLength) !== currentDraft,
      truncated: true,
    }
  }
  return { value: combined, appended: true, truncated: false }
}

export function resampleLinear(
  input: Float32Array,
  sourceRate: number,
  targetRate = SPEECH_SAMPLE_RATE,
): Float32Array {
  if (input.length === 0) return new Float32Array(0)
  if (sourceRate === targetRate || sourceRate <= 0 || targetRate <= 0) {
    const copy = new Float32Array(input.length)
    copy.set(input)
    return copy
  }
  const ratio = sourceRate / targetRate
  const outputLength = Math.max(1, Math.round(input.length / ratio))
  const output = new Float32Array(outputLength)
  const lastIndex = input.length - 1
  for (let i = 0; i < outputLength; i += 1) {
    const position = i * ratio
    const low = Math.floor(position)
    const high = Math.min(low + 1, lastIndex)
    const weight = position - low
    output[i] = input[low] + (input[high] - input[low]) * weight
  }
  return output
}

export function prepareMono16kChunks(
  input: Float32Array,
  sourceRate: number,
  maxChunkSamples = SPEECH_MAX_CHUNK_SAMPLES,
): Float32Array[] {
  if (input.length === 0) return []
  const mono16k = resampleLinear(input, sourceRate, SPEECH_SAMPLE_RATE)
  if (mono16k.length === 0) return []
  if (mono16k.length <= maxChunkSamples) {
    return [mono16k]
  }
  const chunks: Float32Array[] = []
  for (let offset = 0; offset < mono16k.length; offset += maxChunkSamples) {
    chunks.push(mono16k.slice(offset, Math.min(offset + maxChunkSamples, mono16k.length)))
  }
  return chunks
}

export function formatSpeechError(reason: unknown, fallback = '语音输入不可用，请检查麦克风后重试。'): string {
  if (!reason) return fallback
  const err = reason as { name?: string; message?: string }
  const name = typeof err.name === 'string' ? err.name : ''
  const message = typeof err.message === 'string' ? err.message.trim() : ''

  switch (name) {
    case 'NotAllowedError':
    case 'PermissionDeniedError':
      return '麦克风权限已被拒绝，请在系统隐私设置中允许挚 AI 访问麦克风后重试。'
    case 'NotFoundError':
    case 'DevicesNotFoundError':
      return '未检测到可用的麦克风设备，请确认麦克风已连接并在系统中启用。'
    case 'NotReadableError':
    case 'TrackStartError':
      return '麦克风当前被其他程序占用或无法读取，请关闭占用程序后重试。'
    case 'OverconstrainedError':
    case 'ConstraintNotSatisfiedError':
      return '当前麦克风不支持所需的音频采样配置，请尝试切换系统默认输入设备。'
    case 'SecurityError':
      return '当前环境未获得麦克风访问授权，无法启动语音输入。'
    case 'AbortError':
      return '麦克风初始化被中断，请重试。'
    default:
      break
  }

  if (message) {
    if (/permission|denied|not allowed/i.test(message)) {
      return '麦克风权限已被拒绝，请在系统隐私设置中允许挚 AI 访问麦克风后重试。'
    }
    if (/not found|no device|requested device not found/i.test(message)) {
      return '未检测到可用的麦克风设备，请确认麦克风已连接并在系统中启用。'
    }
    if (/in use|could not start audio source|not readable/i.test(message)) {
      return '麦克风当前被其他程序占用或无法读取，请关闭占用程序后重试。'
    }
    // Preserve readable Chinese messages returned directly from Electron main process
    if (/[\u4e00-\u9fff]/.test(message)) {
      return message
    }
  }
  return fallback
}
