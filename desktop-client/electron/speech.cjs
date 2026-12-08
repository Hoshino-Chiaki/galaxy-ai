const path = require('node:path')
const { Worker } = require('node:worker_threads')
const { ensureModel } = require('./speech-model.cjs')

const sampleLimit = 120 * 16000
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const failure = message => ({ ok: false, message })
const cancelled = () => failure('语音输入已取消。')
const workerFile = path.join(__dirname, 'speech-worker.cjs')
  .replace(/([/\\])app\.asar([/\\])/, '$1app.asar.unpacked$2')

function createSpeech({ root, fetch, notify }) {
  let active
  let modelWork = Promise.resolve()

  function finish(session, result) {
    if (active !== session) return
    active = undefined
    clearTimeout(session.timer)
    session.abort.abort()
    if (session.worker) void session.worker.terminate().catch(() => {})
    session.ready.resolve(result)
    session.done.resolve(result)
  }

  function fail(session, message) {
    if (active !== session) return
    finish(session, failure(message))
    notify({ id: session.id, phase: 'error', message })
  }

  function launchWorker(session, modelDirectory) {
    const { id } = session
    const worker = new Worker(workerFile, { workerData: { modelDirectory } })
    session.worker = worker
    session.timer = setTimeout(() => fail(session, '语音引擎启动超时，请重试。'), 30000)
    worker.on('message', message => {
      if (active !== session) return
      switch (message.type) {
        case 'ready':
          clearTimeout(session.timer)
          session.phase = 'listening'
          session.permissionUntil = Date.now() + 15000
          session.timer = setTimeout(() => fail(session, '本次语音输入已超时。'), 135000)
          session.ready.resolve({ ok: true })
          return
        case 'partial':
          session.pending -= 1
          if (session.phase === 'listening' && message.text !== session.text) {
            session.text = message.text
            notify({ id, phase: 'listening', text: message.text })
          }
          return
        case 'final':
          finish(session, { ok: true, text: message.text })
      }
    })
    const onWorkerFailure = () => fail(session, '本地语音引擎运行失败，请重试。')
    worker.on('error', onWorkerFailure)
    worker.on('exit', onWorkerFailure)
  }

  async function start(id) {
    if (typeof id !== 'string' || !uuid.test(id)) return failure('语音会话无效。')
    if (active) return failure('已有一个语音输入正在进行。')
    const session = {
      id, abort: new AbortController(), ready: Promise.withResolvers(), done: Promise.withResolvers(),
      phase: 'preparing', permissionUntil: 0, pending: 0, samples: 0, text: '',
    }
    active = session
    notify({ id, phase: 'preparing' })
    const preparation = modelWork.catch(() => {}).then(() => ensureModel(root, fetch, session.abort.signal, progress => {
      if (active === session) notify({ id, phase: 'preparing', progress })
    }))
    modelWork = preparation
    void preparation.then(modelDirectory => {
      if (active === session) launchWorker(session, modelDirectory)
    }).catch(() => fail(session, session.worker
      ? '本地语音引擎初始化失败，请重试。'
      : '语音模型准备失败，请检查下载网络及磁盘剩余空间后重试。'))
    return session.ready.promise
  }

  function append(id, samples) {
    const session = active
    if (!session || session.id !== id || session.phase !== 'listening') return
    if (!(samples instanceof Float32Array) || !samples.length || samples.length > 4096) return
    const remaining = sampleLimit - session.samples
    if (remaining <= 0) return
    if (session.pending >= 48) return fail(session, '电脑处理语音的速度不足，请缩短录音后重试。')
    const input = samples.slice(0, remaining)
    session.samples += input.length
    session.pending += 1
    session.permissionUntil = 0
    session.worker.postMessage({ type: 'append', samples: input }, [input.buffer])
  }

  function stop(id) {
    const session = active
    if (!session || session.id !== id) return cancelled()
    if (session.phase === 'stopping') return session.done.promise
    if (session.phase !== 'listening') return cancelled()
    session.phase = 'stopping'
    clearTimeout(session.timer)
    if (!session.samples) {
      finish(session, { ok: true, text: '' })
    } else {
      session.timer = setTimeout(() => fail(session, '语音转写超时，请重试。'), 15000)
      session.worker.postMessage({ type: 'stop' })
    }
    return session.done.promise
  }

  function cancel(id) {
    if (active && (id === undefined || active.id === id)) finish(active, cancelled())
  }

  return { start, append, stop, cancel, allowsMicrophone: () => (
    active?.phase === 'listening' && Date.now() < active.permissionUntil
  ) }
}

module.exports = { createSpeech }
