const { contextBridge, ipcRenderer, webUtils } = require('electron')

const APPROVED_DROP_TTL_MS = 15000
const MAX_DROPPED_FILES = 50
const approvedDropPaths = new Map()

function pruneApprovedDrops() {
  const now = Date.now()
  for (const [filePath, expiresAt] of approvedDropPaths) {
    if (expiresAt <= now) approvedDropPaths.delete(filePath)
  }
}

function getFilePath(file) {
  if (!file || typeof file !== 'object') return ''
  try {
    const resolved = webUtils.getPathForFile(file)
    return typeof resolved === 'string' && resolved.length > 0 && !resolved.includes('\0') ? resolved : ''
  } catch {
    return ''
  }
}

function isFileDrag(dataTransfer) {
  if (!dataTransfer?.types) return false
  return Array.from(dataTransfer.types).includes('Files')
}

// Capture real OS file drops before renderer listeners run; only trusted drops approve local paths.
window.addEventListener('drop', event => {
  if (!event.isTrusted || !event.dataTransfer?.files?.length) return
  pruneApprovedDrops()
  const paths = []
  const seen = new Set()
  const expiresAt = Date.now() + APPROVED_DROP_TTL_MS
  for (const file of Array.from(event.dataTransfer.files)) {
    if (paths.length >= MAX_DROPPED_FILES) break
    const filePath = getFilePath(file)
    if (!filePath || seen.has(filePath)) continue
    seen.add(filePath)
    approvedDropPaths.set(filePath, expiresAt)
    paths.push(filePath)
  }
  if (paths.length > 0) ipcRenderer.send('storage:approve-drop', { paths })
}, true)

// Prevent accidental window navigation if a file is dropped outside a dropzone.
window.addEventListener('dragover', event => {
  if (isFileDrag(event.dataTransfer)) event.preventDefault()
}, false)
window.addEventListener('drop', event => {
  if (isFileDrag(event.dataTransfer)) event.preventDefault()
}, false)

contextBridge.exposeInMainWorld('desktop', {
  lifecycle: {
    onReopen: callback => {
      const listener = () => callback()
      ipcRenderer.on('lifecycle:reopen', listener)
      return () => ipcRenderer.removeListener('lifecycle:reopen', listener)
    },
  },
  speech: {
    start: id => ipcRenderer.invoke('speech:start', id),
    append: (id, samples) => ipcRenderer.send('speech:append', id, samples),
    stop: id => ipcRenderer.invoke('speech:stop', id),
    cancel: id => ipcRenderer.send('speech:cancel', id),
    onStatus: callback => {
      const listener = (_event, status) => callback(status)
      ipcRenderer.on('speech:status', listener)
      return () => ipcRenderer.removeListener('speech:status', listener)
    },
  },
  updates: {
    state: () => ipcRenderer.invoke('updates:state'),
    check: () => ipcRenderer.invoke('updates:check'),
    install: () => ipcRenderer.invoke('updates:install'),
    onStatus: callback => {
      const listener = (_event, value) => callback(value)
      ipcRenderer.on('updates:status', listener)
      return () => ipcRenderer.removeListener('updates:status', listener)
    },
  },
  clipboard: {
    writeText: value => ipcRenderer.invoke('clipboard:write-text', value),
  },
  service: {
    request: (action, value) => ipcRenderer.invoke('service:request', action, value),
    uploadDroppedFiles: async files => {
      pruneApprovedDrops()
      if (!Array.isArray(files) || files.length === 0) {
        return { ok: false, message: '未检测到可上传的本地文件。' }
      }
      const paths = []
      const seen = new Set()
      for (const file of files) {
        if (paths.length >= MAX_DROPPED_FILES) break
        const filePath = getFilePath(file)
        if (!filePath || !approvedDropPaths.has(filePath)) {
          return { ok: false, message: '拖放文件路径未通过安全校验，请重新拖入文件。' }
        }
        if (!seen.has(filePath)) {
          seen.add(filePath)
          paths.push(filePath)
        }
      }
      for (const filePath of paths) approvedDropPaths.delete(filePath)
      return ipcRenderer.invoke('storage:upload-dropped', { paths })
    },
    onUploadProgress: callback => {
      const listener = (_event, progress) => callback(progress)
      ipcRenderer.on('upload:progress', listener)
      return () => ipcRenderer.removeListener('upload:progress', listener)
    },
  },
  auth: {
    current: () => ipcRenderer.invoke('auth:current'),
    login: value => ipcRenderer.invoke('auth:login', value),
    logout: () => ipcRenderer.invoke('auth:logout'),
  },
  preferences: {
    read: () => ipcRenderer.invoke('preferences:read'),
    write: value => ipcRenderer.invoke('preferences:write', value),
  },
  notifications: {
    showTaskCompleted: value => ipcRenderer.invoke('notifications:task-completed', value),
    clear: () => ipcRenderer.send('notifications:clear'),
    onOpenConversation: callback => {
      const listener = (_event, payload) => callback(payload)
      ipcRenderer.on('notifications:open-conversation', listener)
      return () => ipcRenderer.removeListener('notifications:open-conversation', listener)
    },
  },
  minimize: () => ipcRenderer.send('window:minimize'),
  maximize: () => ipcRenderer.send('window:maximize'),
  close: () => ipcRenderer.send('window:close'),
  openExternal: url => ipcRenderer.invoke('link:open', url),
})
