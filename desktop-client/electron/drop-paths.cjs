const path = require('node:path')

function normalizeApprovedPath(value) {
  if (typeof value !== 'string' || !value || value.length > 4096 || value.includes('\0')) return null
  if (!path.isAbsolute(value)) return null
  return path.normalize(value)
}

function createApprovedDropStore({ ttlMs = 15000, maxPaths = 50, now = () => Date.now() } = {}) {
  const entries = new Map()

  function prune() {
    const current = now()
    for (const [key, expiresAt] of entries) {
      if (expiresAt <= current) entries.delete(key)
    }
  }

  function approve(rawPaths) {
    prune()
    if (!Array.isArray(rawPaths) || rawPaths.length === 0) return []
    const expiresAt = now() + ttlMs
    const approved = []
    const seen = new Set()
    for (const raw of rawPaths) {
      if (approved.length >= maxPaths) break
      const normalized = normalizeApprovedPath(raw)
      if (!normalized || seen.has(normalized)) continue
      seen.add(normalized)
      entries.set(normalized, expiresAt)
      approved.push(normalized)
    }
    return approved
  }

  function consume(rawPaths) {
    prune()
    if (!Array.isArray(rawPaths) || rawPaths.length === 0) {
      throw new Error('未检测到可上传的本地文件。')
    }
    if (rawPaths.length > maxPaths) {
      throw new Error(`单次最多拖入 ${maxPaths} 个文件。`)
    }
    const verified = []
    const seen = new Set()
    for (const raw of rawPaths) {
      const normalized = normalizeApprovedPath(raw)
      if (!normalized || !entries.has(normalized)) {
        throw new Error('拖放文件路径未通过安全校验，请重新拖入文件。')
      }
      if (!seen.has(normalized)) {
        seen.add(normalized)
        verified.push(normalized)
      }
    }
    for (const item of verified) entries.delete(item)
    return verified
  }

  function clear() {
    entries.clear()
  }

  return { approve, consume, clear }
}

module.exports = { createApprovedDropStore, normalizeApprovedPath }
