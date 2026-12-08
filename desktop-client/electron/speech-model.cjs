const path = require('node:path')
const { createHash } = require('node:crypto')
const { createReadStream, createWriteStream } = require('node:fs')
const fs = require('node:fs/promises')
const { Transform } = require('node:stream')
const { pipeline } = require('node:stream/promises')
const bunzip = require('unbzip2-stream')
const tar = require('tar-stream')

const modelName = 'sherpa-onnx-x-asr-480ms-streaming-zipformer-transducer-zh-en-punct-int8-2026-06-05'
const archiveUrl = `https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/${modelName}.tar.bz2`
const archiveBytes = 133895136
const archiveSha256 = 'fa5f63d618e5a01526e275a358bb7772e403f84808a4769fba52cffd8160bf74'
const files = {
  'encoder.int8.onnx': 155278641,
  'decoder.onnx': 11309084,
  'joiner.int8.onnx': 2581422,
  'tokens.txt': 58806,
}

async function modelReady(directory) {
  const checks = await Promise.all(Object.entries(files).map(async ([file, bytes]) => {
    const info = await fs.lstat(path.join(directory, file)).catch(() => null)
    return info?.isFile() && info.size === bytes
  }))
  return checks.every(Boolean)
}

async function clearDownloads(root) {
  const entries = await fs.readdir(root, { withFileTypes: true }).catch(error => {
    if (error.code === 'ENOENT') return []
    throw error
  })
  await Promise.all(entries.filter(entry => entry.isDirectory() && /^download-[a-z0-9]{6}$/i.test(entry.name))
    .map(entry => fs.rm(path.join(root, entry.name), { force: true, recursive: true })))
}

async function extractModel(archive, target, signal) {
  const extractor = tar.extract()
  extractor.on('entry', (header, input, next) => {
    const name = header.name.slice(modelName.length + 1)
    if (header.type !== 'file' || header.name !== `${modelName}/${name}` || !Object.hasOwn(files, name)) {
      input.once('end', next)
      input.resume()
      return
    }
    if (header.size !== files[name]) {
      extractor.destroy(new Error('Unexpected model file size'))
      return
    }
    pipeline(input, createWriteStream(path.join(target, name), { flags: 'wx' }), { signal })
      .then(() => next(), error => extractor.destroy(error))
  })
  await pipeline(createReadStream(archive), bunzip(), extractor, { signal })
}

async function ensureModel(root, fetch, signal, notify) {
  signal.throwIfAborted()
  await clearDownloads(root)
  const directory = path.join(root, modelName)
  if (await modelReady(directory)) return directory
  signal.throwIfAborted()
  await fs.mkdir(root, { recursive: true })
  const staging = await fs.mkdtemp(path.join(root, 'download-'))
  const archive = path.join(staging, 'x-asr.tar.bz2')
  const downloadSignal = AbortSignal.any([signal, AbortSignal.timeout(10 * 60 * 1000)])
  try {
    const hash = createHash('sha256')
    let received = 0
    let previousPercent = -1
    const response = await fetch(archiveUrl, { signal: downloadSignal })
    if (response.status !== 200 || !response.body) {
      await response.body?.cancel().catch(() => {})
      throw new Error('Model download HTTP failure')
    }
    const verify = new Transform({ transform(chunk, _encoding, done) {
      received += chunk.length
      if (received > archiveBytes) return done(new Error('Model archive exceeds expected size'))
      hash.update(chunk)
      const percent = Math.min(99, Math.floor(100 * received / archiveBytes))
      if (percent !== previousPercent) notify(percent)
      previousPercent = percent
      done(null, chunk)
    } })
    await pipeline(response.body, verify, createWriteStream(archive, { flags: 'wx' }), { signal: downloadSignal })
    if (received !== archiveBytes || hash.digest('hex') !== archiveSha256) throw new Error('Model archive integrity failure')

    const unpacked = path.join(staging, 'model')
    await fs.mkdir(unpacked)
    await extractModel(archive, unpacked, signal)
    if (!await modelReady(unpacked)) throw new Error('Incomplete extracted model')
    signal.throwIfAborted()
    if (!await modelReady(directory)) {
      await fs.rm(directory, { force: true, recursive: true })
      await fs.rename(unpacked, directory)
    }
    return directory
  } finally {
    await fs.rm(staging, { force: true, recursive: true }).catch(() => {})
  }
}

module.exports = { ensureModel, modelName }
