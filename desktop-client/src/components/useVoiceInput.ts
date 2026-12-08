import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  SPEECH_BUFFER_SIZE,
  SPEECH_MAX_DURATION_MS,
  SPEECH_SAMPLE_RATE,
  formatSpeechError,
  getDesktopSpeechApi,
  normalizeSpeechProgress,
  prepareMono16kChunks,
} from './speechCapture'

export type VoiceInputPhase = 'idle' | 'preparing' | 'listening' | 'stopping' | 'error'

type SessionStage = 'starting' | 'acquiring_mic' | 'listening' | 'stopping' | 'closed'

type ActiveSpeechSession = {
  id: string
  stage: SessionStage
  cancelled: boolean
  originContextVersion: number
  originConversationKey: string
  stream: MediaStream | null
  audioContext: AudioContext | null
  sourceNode: MediaStreamAudioSourceNode | null
  processorNode: ScriptProcessorNode | null
  silentGainNode: GainNode | null
  trackCleanup: (() => void) | null
  maxTimer: ReturnType<typeof setTimeout> | null
}

export type VoiceCommitMeta = {
  reachedMaxDuration: boolean
  disconnected: boolean
}

export type VoiceStopOutcome =
  | { status: 'committed'; text: string }
  | { status: 'empty' }
  | { status: 'aborted' }
  | { status: 'error' }

type UseVoiceInputOptions = {
  active: boolean
  disabled: boolean
  signingOut: boolean
  conversationKey: string
  onCommit: (text: string, meta: VoiceCommitMeta) => void
  onNotice?: (message: string) => void
}

export type VoiceInputController = {
  supported: boolean
  phase: VoiceInputPhase
  progress: number | null
  statusMessage: string
  liveText: string
  errorMessage: string
  start: () => void
  stop: () => void
  stopForSend: () => Promise<VoiceStopOutcome>
  cancel: () => void
  dismissError: () => void
  invalidateContext: () => void
}

export function useVoiceInput({
  active,
  disabled,
  signingOut,
  conversationKey,
  onCommit,
  onNotice,
}: UseVoiceInputOptions): VoiceInputController {
  const speechApi = useMemo(() => getDesktopSpeechApi(), [])
  const supported = speechApi !== null

  const [phase, setPhase] = useState<VoiceInputPhase>('idle')
  const [progress, setProgress] = useState<number | null>(null)
  const [statusMessage, setStatusMessage] = useState('')
  const [liveText, setLiveText] = useState('')
  const [errorMessage, setErrorMessage] = useState('')

  const mountedRef = useRef(true)
  const activeSessionRef = useRef<ActiveSpeechSession | null>(null)
  const contextVersionRef = useRef(0)
  const prevConversationKeyRef = useRef(conversationKey)

  const activeRef = useRef(active)
  activeRef.current = active
  const disabledRef = useRef(disabled)
  disabledRef.current = disabled
  const signingOutRef = useRef(signingOut)
  signingOutRef.current = signingOut
  const conversationKeyRef = useRef(conversationKey)
  conversationKeyRef.current = conversationKey
  const onCommitRef = useRef(onCommit)
  onCommitRef.current = onCommit
  const onNoticeRef = useRef(onNotice)
  onNoticeRef.current = onNotice

  const releaseAudioResources = useCallback((session: ActiveSpeechSession) => {
    if (session.maxTimer !== null) {
      clearTimeout(session.maxTimer)
      session.maxTimer = null
    }
    if (session.processorNode) {
      session.processorNode.onaudioprocess = null
      try { session.processorNode.disconnect() } catch { /* Already disconnected. */ }
      session.processorNode = null
    }
    if (session.sourceNode) {
      try { session.sourceNode.disconnect() } catch { /* Already disconnected. */ }
      session.sourceNode = null
    }
    if (session.silentGainNode) {
      try { session.silentGainNode.disconnect() } catch { /* Already disconnected. */ }
      session.silentGainNode = null
    }
    if (session.trackCleanup) {
      session.trackCleanup()
      session.trackCleanup = null
    }
    if (session.stream) {
      for (const track of session.stream.getTracks()) {
        try { track.stop() } catch { /* Track already stopped. */ }
      }
      session.stream = null
    }
    if (session.audioContext) {
      const ctx = session.audioContext
      session.audioContext = null
      if (ctx.state !== 'closed') {
        void ctx.close().catch(() => {})
      }
    }
  }, [])

  const resetUiToIdle = useCallback((clearError = true) => {
    if (!mountedRef.current) return
    setPhase(current => (!clearError && current === 'error' ? current : 'idle'))
    setProgress(null)
    setStatusMessage('')
    setLiveText('')
    if (clearError) setErrorMessage('')
  }, [])

  const enterError = useCallback((message: string) => {
    if (!mountedRef.current) return
    setPhase('error')
    setProgress(null)
    setStatusMessage('')
    setLiveText('')
    setErrorMessage(message)
  }, [])

  const cancelSession = useCallback((options?: { clearError?: boolean; updateUi?: boolean }) => {
    const clearError = options?.clearError !== false
    const updateUi = options?.updateUi !== false
    const session = activeSessionRef.current
    if (session) {
      session.cancelled = true
      session.stage = 'closed'
      activeSessionRef.current = null
      releaseAudioResources(session)
      try {
        speechApi?.cancel(session.id)
      } catch { /* Ignore IPC cancel failures during teardown. */ }
    }
    if (updateUi) {
      resetUiToIdle(clearError)
    }
  }, [releaseAudioResources, resetUiToIdle, speechApi])

  const invalidateContext = useCallback(() => {
    contextVersionRef.current += 1
    cancelSession({ clearError: true, updateUi: true })
  }, [cancelSession])

  const isContextValid = useCallback((session: ActiveSpeechSession) => (
    !session.cancelled &&
    activeSessionRef.current === session &&
    mountedRef.current &&
    activeRef.current &&
    !signingOutRef.current &&
    !disabledRef.current &&
    contextVersionRef.current === session.originContextVersion &&
    conversationKeyRef.current === session.originConversationKey
  ), [])

  const finalizeSession = useCallback(async (
    expectedId?: string,
    meta: VoiceCommitMeta = { reachedMaxDuration: false, disconnected: false },
    options?: { skipCommit?: boolean; statusMessage?: string },
  ): Promise<VoiceStopOutcome> => {
    const api = speechApi
    const session = activeSessionRef.current
    if (!api || !session || session.cancelled) return { status: 'aborted' }
    if (expectedId && session.id !== expectedId) return { status: 'aborted' }

    if (session.stage === 'starting' || session.stage === 'acquiring_mic') {
      cancelSession({ clearError: true, updateUi: true })
      return { status: 'aborted' }
    }
    if (session.stage !== 'listening') {
      return { status: 'aborted' }
    }

    // Always stop PCM capture and release microphone BEFORE invoking speech.stop(id)
    session.stage = 'stopping'
    releaseAudioResources(session)
    if (mountedRef.current) {
      setPhase('stopping')
      setStatusMessage(
        options?.statusMessage ??
          (meta.reachedMaxDuration ? '已达 120 秒上限，正在完成转写…' : '正在完成转写…'),
      )
    }

    let result: SpeechStopResult
    try {
      result = await api.stop(session.id)
    } catch (reason) {
      if (session.cancelled || activeSessionRef.current !== session || !mountedRef.current) {
        return { status: 'aborted' }
      }
      session.stage = 'closed'
      activeSessionRef.current = null
      enterError(formatSpeechError(reason, '语音转写失败，请重试。'))
      return { status: 'error' }
    }

    if (!isContextValid(session)) {
      if (activeSessionRef.current === session) {
        activeSessionRef.current = null
      }
      return { status: 'aborted' }
    }

    session.stage = 'closed'
    activeSessionRef.current = null

    if (!result || !result.ok) {
      const fallback = meta.disconnected
        ? '麦克风连接已断开，请检查设备后重试。'
        : '语音转写失败，请重试。'
      enterError(result?.message?.trim() || fallback)
      return { status: 'error' }
    }

    resetUiToIdle(true)
    const recognized = typeof result.text === 'string' ? result.text.trim() : ''
    if (recognized) {
      if (!options?.skipCommit) {
        onCommitRef.current(recognized, meta)
      }
      return { status: 'committed', text: recognized }
    }
    if (meta.disconnected) {
      enterError('麦克风连接已断开，未识别到语音内容，请检查设备后重试。')
      return { status: 'error' }
    }
    if (!options?.skipCommit) {
      onNoticeRef.current?.(
        meta.reachedMaxDuration
          ? '已达到 120 秒单次语音上限，未识别到语音内容。'
          : '未识别到语音内容，请靠近麦克风后重试。',
      )
    }
    return { status: 'empty' }
  }, [cancelSession, enterError, isContextValid, releaseAudioResources, resetUiToIdle, speechApi])

  const start = useCallback(() => {
    const api = speechApi
    if (!api) return
    if (activeSessionRef.current) return
    if (!activeRef.current || disabledRef.current || signingOutRef.current) return

    const id = crypto.randomUUID()
    const session: ActiveSpeechSession = {
      id,
      stage: 'starting',
      cancelled: false,
      originContextVersion: contextVersionRef.current,
      originConversationKey: conversationKeyRef.current,
      stream: null,
      audioContext: null,
      sourceNode: null,
      processorNode: null,
      silentGainNode: null,
      trackCleanup: null,
      maxTimer: null,
    }
    activeSessionRef.current = session
    setPhase('preparing')
    setProgress(null)
    setStatusMessage('正在准备语音识别…')
    setLiveText('')
    setErrorMessage('')

    void (async () => {
      let startResult: SpeechStartResult
      try {
        startResult = await api.start(id)
      } catch (reason) {
        if (session.cancelled || activeSessionRef.current !== session || !mountedRef.current) return
        session.stage = 'closed'
        activeSessionRef.current = null
        enterError(formatSpeechError(reason, '语音识别启动失败，请稍后重试。'))
        return
      }

      if (!isContextValid(session)) {
        if (startResult?.ok) {
          try { api.cancel(id) } catch { /* Ignore cleanup cancel failure. */ }
        }
        if (activeSessionRef.current === session) {
          activeSessionRef.current = null
        }
        return
      }

      if (!startResult || !startResult.ok) {
        session.stage = 'closed'
        activeSessionRef.current = null
        enterError(startResult?.message?.trim() || '语音识别启动失败，请稍后重试。')
        return
      }

      session.stage = 'acquiring_mic'
      if (mountedRef.current) {
        setProgress(null)
        setStatusMessage('正在开启麦克风…')
      }

      if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== 'function') {
        session.stage = 'closed'
        activeSessionRef.current = null
        try { api.cancel(id) } catch { /* Ignore cleanup cancel failure. */ }
        enterError('当前环境不支持麦克风采集，请检查系统音频设备设置。')
        return
      }

      let stream: MediaStream
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          audio: { channelCount: 1 },
          video: false,
        })
      } catch (reason) {
        if (session.cancelled || activeSessionRef.current !== session || !mountedRef.current) return
        session.stage = 'closed'
        activeSessionRef.current = null
        try { api.cancel(id) } catch { /* Ignore cleanup cancel failure. */ }
        enterError(formatSpeechError(reason, '无法访问麦克风，请检查设备与权限设置后重试。'))
        return
      }

      // Guard against cancellation/switch/unmount while getUserMedia was pending
      if (!isContextValid(session) || session.stage !== 'acquiring_mic') {
        for (const track of stream.getTracks()) {
          try { track.stop() } catch { /* Track already stopped. */ }
        }
        return
      }

      session.stream = stream

      const AudioCtx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext
      if (!AudioCtx) {
        session.stage = 'closed'
        activeSessionRef.current = null
        releaseAudioResources(session)
        try { api.cancel(id) } catch { /* Ignore cleanup cancel failure. */ }
        enterError('当前运行环境不支持本地音频采集。')
        return
      }

      let audioContext: AudioContext
      try {
        audioContext = new AudioCtx({ sampleRate: SPEECH_SAMPLE_RATE })
      } catch (reason) {
        session.stage = 'closed'
        activeSessionRef.current = null
        releaseAudioResources(session)
        try { api.cancel(id) } catch { /* Ignore cleanup cancel failure. */ }
        enterError(formatSpeechError(reason, '音频采集初始化失败，请检查系统音频设备。'))
        return
      }

      session.audioContext = audioContext

      if (audioContext.state === 'suspended') {
        try {
          await audioContext.resume()
        } catch (reason) {
          if (session.cancelled || activeSessionRef.current !== session || !mountedRef.current) {
            releaseAudioResources(session)
            return
          }
          session.stage = 'closed'
          activeSessionRef.current = null
          releaseAudioResources(session)
          try { api.cancel(id) } catch { /* Ignore cleanup cancel failure. */ }
          enterError(formatSpeechError(reason, '无法启动音频采集，请重试。'))
          return
        }
      }

      if (!isContextValid(session) || session.stage !== 'acquiring_mic') {
        releaseAudioResources(session)
        return
      }

      try {
        const sourceNode = audioContext.createMediaStreamSource(stream)
        const processorNode = audioContext.createScriptProcessor(SPEECH_BUFFER_SIZE, 1, 1)
        const silentGainNode = audioContext.createGain()
        silentGainNode.gain.value = 0

        session.sourceNode = sourceNode
        session.processorNode = processorNode
        session.silentGainNode = silentGainNode

        const audioTracks = stream.getAudioTracks()
        const handleTrackEnded = () => {
          if (session.cancelled || session.stage !== 'listening' || activeSessionRef.current !== session) {
            return
          }
          void finalizeSession(session.id, { reachedMaxDuration: false, disconnected: true })
        }
        for (const track of audioTracks) {
          track.addEventListener('ended', handleTrackEnded)
        }
        session.trackCleanup = () => {
          for (const track of audioTracks) {
            track.removeEventListener('ended', handleTrackEnded)
          }
        }

        processorNode.onaudioprocess = event => {
          if (session.cancelled || session.stage !== 'listening' || activeSessionRef.current !== session) {
            return
          }
          const inputBuffer = event.inputBuffer
          if (!inputBuffer || inputBuffer.numberOfChannels < 1) return
          const rawChannel = inputBuffer.getChannelData(0)
          if (!rawChannel || rawChannel.length === 0) return

          // Ensure output buffer stays completely silent
          if (event.outputBuffer && event.outputBuffer.numberOfChannels > 0) {
            event.outputBuffer.getChannelData(0).fill(0)
          }

          const chunks = prepareMono16kChunks(rawChannel, audioContext.sampleRate)
          for (const chunk of chunks) {
            if (session.cancelled || session.stage !== 'listening' || activeSessionRef.current !== session) {
              return
            }
            try {
              api.append(session.id, chunk)
            } catch (reason) {
              session.cancelled = true
              session.stage = 'closed'
              activeSessionRef.current = null
              releaseAudioResources(session)
              try { api.cancel(session.id) } catch { /* Ignore cleanup cancel failure. */ }
              enterError(formatSpeechError(reason, '音频数据传输失败，请重试。'))
              return
            }
          }
        }

        sourceNode.connect(processorNode)
        processorNode.connect(silentGainNode)
        silentGainNode.connect(audioContext.destination)

        session.stage = 'listening'
        session.maxTimer = setTimeout(() => {
          void finalizeSession(session.id, { reachedMaxDuration: true, disconnected: false })
        }, SPEECH_MAX_DURATION_MS)

        if (mountedRef.current) {
          setPhase('listening')
          setProgress(null)
          setStatusMessage('')
        }
      } catch (reason) {
        if (session.cancelled || activeSessionRef.current !== session) {
          releaseAudioResources(session)
          return
        }
        session.stage = 'closed'
        activeSessionRef.current = null
        releaseAudioResources(session)
        try { api.cancel(id) } catch { /* Ignore cleanup cancel failure. */ }
        enterError(formatSpeechError(reason, '音频采集启动失败，请重试。'))
      }
    })()
  }, [enterError, finalizeSession, isContextValid, releaseAudioResources, speechApi])

  const stop = useCallback(() => {
    void finalizeSession()
  }, [finalizeSession])

  const stopForSend = useCallback(() => (
    finalizeSession(
      undefined,
      { reachedMaxDuration: false, disconnected: false },
      { skipCommit: true, statusMessage: '正在完成转写并发送…' },
    )
  ), [finalizeSession])

  const cancel = useCallback(() => {
    cancelSession({ clearError: true, updateUi: true })
  }, [cancelSession])

  const dismissError = useCallback(() => {
    setErrorMessage('')
    setPhase(current => (current === 'error' ? 'idle' : current))
  }, [])

  // Subscribe to Electron speech status events (filter strictly by current active id)
  useEffect(() => {
    if (!speechApi) return
    const unsubscribe = speechApi.onStatus(status => {
      const session = activeSessionRef.current
      if (!session || session.cancelled || !status || status.id !== session.id) return
      if (!mountedRef.current) return

      if (status.phase === 'preparing') {
        if (session.stage !== 'starting' && session.stage !== 'acquiring_mic') return
        const nextProgress = normalizeSpeechProgress(status.progress)
        setPhase('preparing')
        setProgress(nextProgress)
        setStatusMessage(
          status.message?.trim() ||
            (nextProgress !== null ? '首次使用，正在准备本地语音模型…' : '正在准备本地语音模型…'),
        )
        return
      }

      if (status.phase === 'listening') {
        if (session.stage !== 'listening' && session.stage !== 'stopping') return
        if (typeof status.text === 'string') {
          setLiveText(status.text)
        }
        return
      }

      if (status.phase === 'error') {
        session.cancelled = true
        session.stage = 'closed'
        activeSessionRef.current = null
        releaseAudioResources(session)
        enterError(status.message?.trim() || '语音识别发生错误，请稍后重试。')
      }
    })
    return () => {
      unsubscribe()
    }
  }, [enterError, releaseAudioResources, speechApi])

  // Cancel active voice session on conversation switch
  useEffect(() => {
    if (prevConversationKeyRef.current === conversationKey) return
    prevConversationKeyRef.current = conversationKey
    invalidateContext()
  }, [conversationKey, invalidateContext])

  // Cancel active voice session on tab hide, logout, or disabled state
  useEffect(() => {
    if (!active || signingOut || disabled) {
      if (activeSessionRef.current) {
        invalidateContext()
      } else if (!active || signingOut) {
        contextVersionRef.current += 1
        setErrorMessage('')
        setPhase(current => (current === 'error' ? 'idle' : current))
      }
    }
  }, [active, signingOut, disabled, invalidateContext])

  // Cleanup on unmount or window unload
  useEffect(() => {
    mountedRef.current = true
    const onUnload = () => {
      cancelSession({ clearError: false, updateUi: false })
    }
    window.addEventListener('pagehide', onUnload)
    window.addEventListener('beforeunload', onUnload)
    return () => {
      mountedRef.current = false
      window.removeEventListener('pagehide', onUnload)
      window.removeEventListener('beforeunload', onUnload)
      cancelSession({ clearError: false, updateUi: false })
    }
  }, [cancelSession])

  return {
    supported,
    phase,
    progress,
    statusMessage,
    liveText,
    errorMessage,
    start,
    stop,
    stopForSend,
    cancel,
    dismissError,
    invalidateContext,
  }
}
