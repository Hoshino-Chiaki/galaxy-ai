const { app, BrowserWindow, ipcMain, net, Notification, screen, shell, clipboard } = require('electron')
const path = require('node:path')
const fs = require('node:fs/promises')
const { pathToFileURL } = require('node:url')
const authentication = require('./auth.cjs')
const { createApprovedDropStore } = require('./drop-paths.cjs')
const { createUpdater } = require('./updater.cjs')
const { createSpeech } = require('./speech.cjs')

// Retain the existing DPAPI/session store across the product rename.
app.setPath('userData', path.join(app.getPath('appData'), '星序 AI'))
if (process.platform === 'win32') app.setAppUserModelId('com.galaxy.ai')

let mainWindow
const activeNotifications = new Set()
const droppedPaths = createApprovedDropStore()
const UUID_PATTERN = /^[0-9a-f-]{36}$/i

function sanitizeNotificationText(value, maxLength) {
  if (typeof value !== 'string') return ''
  return value.replace(/[\x00-\x1f\x7f]/g, ' ').replace(/\s+/g, ' ').trim().slice(0, maxLength)
}

function clearActiveNotifications() {
  for (const item of activeNotifications) {
    try { item.close() } catch { /* Ignore already-closed system notifications. */ }
  }
  activeNotifications.clear()
}
const updater = createUpdater({ app, notify: state => {
  if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send('updates:status', state)
} })
const entryPath = path.join(__dirname, '../dist/index.html')
const entryUrl = pathToFileURL(entryPath).href
const speech = createSpeech({
  root: path.join(app.getPath('userData'), 'speech-models'),
  fetch: async (url, options) => {
    try { return await net.fetch(url, options) }
    catch (error) {
      if (options.signal.aborted) throw error
      return fetch(url, options)
    }
  },
  notify: status => {
    if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send('speech:status', status)
  },
})

function trusted(event) {
  if (!mainWindow || event.sender !== mainWindow.webContents || event.senderFrame?.url !== entryUrl)
    throw new Error('Untrusted IPC sender')
}

function settingsFile() { return path.join(app.getPath('userData'), 'login-preferences.json') }
function normalizeTheme(value) { return value === 'dark' ? 'dark' : 'light' }
function themeBackground(theme) { return theme === 'dark' ? '#0F0D1A' : '#F6F5FC' }
async function readStoredPreferences() {
  try {
    const value = JSON.parse(await fs.readFile(settingsFile(), 'utf8'))
    return {
      remember: value.remember === true,
      account: value.remember === true && typeof value.account === 'string' ? value.account.slice(0, 160) : '',
      theme: normalizeTheme(value.theme),
    }
  } catch {
    return { remember: false, account: '', theme: 'light' }
  }
}

app.whenReady().then(async () => {
  const initialPreferences = await readStoredPreferences()
  const bounds = screen.getPrimaryDisplay().workAreaSize
  mainWindow = new BrowserWindow({
    width: Math.min(1280, bounds.width), height: Math.min(820, bounds.height),
    minWidth: 760, minHeight: 660, frame: false, show: false,
    title: '挚 AI', icon: path.join(__dirname, '../dist/brand/app-icon.png'),
    backgroundColor: themeBackground(initialPreferences.theme), autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true, nodeIntegration: false, sandbox: true,
      autoplayPolicy: 'no-user-gesture-required',
      backgroundThrottling: false,
    },
  })
  ipcMain.handle('speech:start', (event, id) => {
    trusted(event)
    if (!mainWindow.isFocused()) return { ok: false, message: '请先切回 Galaxy 窗口。' }
    return speech.start(id)
  })
  ipcMain.on('speech:append', (event, id, samples) => { trusted(event); speech.append(id, samples) })
  ipcMain.handle('speech:stop', (event, id) => { trusted(event); return speech.stop(id) })
  ipcMain.on('speech:cancel', (event, id) => { trusted(event); if (typeof id === 'string') speech.cancel(id) })
  ipcMain.handle('preferences:read', async event => {
    trusted(event)
    return readStoredPreferences()
  })
  let writes = Promise.resolve()
  ipcMain.handle('preferences:write', async (event, value) => {
    trusted(event)
    if (!value || typeof value.remember !== 'boolean' || typeof value.account !== 'string' || value.account.length > 160)
      throw new Error('Invalid preferences')
    if (value.theme !== undefined && value.theme !== 'light' && value.theme !== 'dark')
      throw new Error('Invalid theme preference')
    const operation = writes.catch(() => {}).then(async () => {
      const existing = value.theme === undefined ? await readStoredPreferences() : null
      const theme = value.theme !== undefined ? value.theme : existing.theme
      const preferences = { remember: value.remember, account: value.remember ? value.account.trim() : '', theme }
      if (mainWindow && !mainWindow.isDestroyed()) mainWindow.setBackgroundColor(themeBackground(theme))
      await fs.mkdir(app.getPath('userData'), { recursive: true })
      const temporary = settingsFile() + '.tmp'
      await fs.writeFile(temporary, JSON.stringify(preferences), { mode: 0o600 })
      await fs.rename(temporary, settingsFile())
    })
    writes = operation
    return operation
  })
  for (const action of ['state', 'check', 'install']) {
    ipcMain.handle(`updates:${action}`, async event => {
      trusted(event)
      return updater[action]()
    })
  }
  ipcMain.handle('notifications:task-completed', (event, value) => {
    trusted(event)
    if (!Notification.isSupported()) return { shown: false }
    const title = sanitizeNotificationText(value?.title, 80)
    const body = sanitizeNotificationText(value?.body, 200)
    const conversationId = typeof value?.conversationId === 'string' && UUID_PATTERN.test(value.conversationId) ? value.conversationId : null
    const destination = ['ai', 'notice', 'private', 'request'].includes(value?.destination) ? value.destination : undefined
    if (!title || !body) throw new Error('Invalid notification payload')
    const notification = new Notification({
      title,
      body,
      icon: path.join(__dirname, '../dist/brand/app-icon.png'),
    })
    activeNotifications.add(notification)
    notification.on('click', () => {
      activeNotifications.delete(notification)
      if (!mainWindow || mainWindow.isDestroyed()) return
      if (mainWindow.isMinimized()) mainWindow.restore()
      mainWindow.show()
      mainWindow.focus()
      if (conversationId || destination) mainWindow.webContents.send('notifications:open-conversation', { conversationId, destination })
    })
    notification.on('close', () => { activeNotifications.delete(notification) })
    notification.show()
    return { shown: true }
  })
  ipcMain.on('notifications:clear', event => { trusted(event); clearActiveNotifications() })
  ipcMain.on('window:minimize', event => { trusted(event); mainWindow.minimize() })
  ipcMain.handle('service:request', (event, action, value) => {
    trusted(event)
    return authentication.api(action, value, progress => {
      if (!event.sender.isDestroyed()) event.sender.send('upload:progress', progress)
    })
  })
  ipcMain.on('storage:approve-drop', (event, value) => {
    trusted(event)
    droppedPaths.approve(value?.paths)
  })
  ipcMain.handle('storage:upload-dropped', (event, value) => {
    trusted(event)
    let verifiedPaths
    try {
      verifiedPaths = droppedPaths.consume(value?.paths)
    } catch (error) {
      return { ok: false, message: error.message }
    }
    return authentication.uploadDroppedFiles(verifiedPaths, progress => {
      if (!event.sender.isDestroyed()) event.sender.send('upload:progress', progress)
    })
  })
  ipcMain.handle('clipboard:write-text', (event, value) => {
    trusted(event)
    if (typeof value !== 'string') throw new Error('Clipboard content must be text')
    clipboard.writeText(value)
  })
  for (const action of ['current', 'login', 'logout']) {
    ipcMain.handle(`auth:${action}`, (event, value) => {
      trusted(event)
      if (action === 'logout') {
        clearActiveNotifications()
        droppedPaths.clear()
        speech.cancel()
      }
      return authentication.invoke(action, value)
    })
  }
  ipcMain.on('window:maximize', event => { trusted(event); mainWindow.isMaximized() ? mainWindow.unmaximize() : mainWindow.maximize() })
  ipcMain.on('window:close', event => { trusted(event); mainWindow.close() })
  ipcMain.handle('link:open', (event, value) => {
    trusted(event)
    if (typeof value !== 'string' || value.length > 8192) throw new Error('Invalid link')
    const url = new URL(value)
    if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password) throw new Error('Invalid link')
    return shell.openExternal(url.href)
  })
  mainWindow.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  mainWindow.webContents.on('will-navigate', (event, url) => {
    if (url !== entryUrl) {
      droppedPaths.clear()
      event.preventDefault()
    }
  })
  mainWindow.on('closed', () => { droppedPaths.clear(); speech.cancel() })
  mainWindow.webContents.on('render-process-gone', () => speech.cancel())
  mainWindow.webContents.on('will-frame-navigate', details => {
    if (details.isMainFrame) speech.cancel()
  })
  const contents = mainWindow.webContents
  const canUseMicrophone = (requester, permission, details) => (
    requester === contents && permission === 'media' && details.isMainFrame
    && details.requestingUrl === entryUrl && speech.allowsMicrophone()
  )
  contents.session.setPermissionCheckHandler((requester, permission, _origin, details) => (
    canUseMicrophone(requester, permission, details) && details.mediaType === 'audio'
  ))
  contents.session.setPermissionRequestHandler((requester, permission, callback, details) => {
    callback(canUseMicrophone(requester, permission, details)
      && details.mediaTypes?.length === 1 && details.mediaTypes[0] === 'audio')
  })
  mainWindow.once('ready-to-show', () => mainWindow.show())
  await mainWindow.loadFile(entryPath)
  setTimeout(() => { void updater.check() }, 4000).unref()
  setInterval(() => { void updater.check() }, 6 * 60 * 60 * 1000).unref()
})

app.on('window-all-closed', () => app.quit())
if (!app.requestSingleInstanceLock()) app.quit()
app.on('second-instance', () => {
  if (!mainWindow || mainWindow.isDestroyed()) return
  if (mainWindow.isMinimized()) mainWindow.restore()
  mainWindow.show()
  mainWindow.focus()
  mainWindow.webContents.send('lifecycle:reopen')
})
