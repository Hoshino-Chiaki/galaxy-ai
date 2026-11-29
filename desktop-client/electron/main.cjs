const { app, BrowserWindow, ipcMain, Notification, screen, shell, clipboard } = require('electron')
const path = require('node:path')
const fs = require('node:fs/promises')
const { pathToFileURL } = require('node:url')
const authentication = require('./auth.cjs')
const { createUpdater } = require('./updater.cjs')

// Retain the existing DPAPI/session store across the product rename.
app.setPath('userData', path.join(app.getPath('appData'), '星序 AI'))
if (process.platform === 'win32') app.setAppUserModelId('com.galaxy.ai')

let mainWindow
const activeNotifications = new Set()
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

function trusted(event) {
  if (!mainWindow || event.sender !== mainWindow.webContents || event.senderFrame?.url !== entryUrl)
    throw new Error('Untrusted IPC sender')
}

function settingsFile() { return path.join(app.getPath('userData'), 'login-preferences.json') }

app.whenReady().then(async () => {
  const bounds = screen.getPrimaryDisplay().workAreaSize
  mainWindow = new BrowserWindow({
    width: Math.min(1280, bounds.width), height: Math.min(820, bounds.height),
    minWidth: 760, minHeight: 660, frame: false, show: false,
    title: '挚 AI', icon: path.join(__dirname, '../dist/brand/app-icon.png'),
    backgroundColor: '#F6F5FC', autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true, nodeIntegration: false, sandbox: true,
      autoplayPolicy: 'no-user-gesture-required',
    },
  })
  ipcMain.handle('preferences:read', async event => {
    trusted(event)
    try {
      const value = JSON.parse(await fs.readFile(settingsFile(), 'utf8'))
      return { remember: value.remember === true,
        account: value.remember === true && typeof value.account === 'string' ? value.account.slice(0, 160) : '' }
    } catch { return { remember: false, account: '' } }
  })
  let writes = Promise.resolve()
  ipcMain.handle('preferences:write', async (event, value) => {
    trusted(event)
    if (!value || typeof value.remember !== 'boolean' || typeof value.account !== 'string' || value.account.length > 160)
      throw new Error('Invalid preferences')
    const preferences = { remember: value.remember, account: value.remember ? value.account.trim() : '' }
    const operation = writes.catch(() => {}).then(async () => {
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
      if (conversationId) mainWindow.webContents.send('notifications:open-conversation', { conversationId })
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
  ipcMain.handle('clipboard:write-text', (event, value) => {
    trusted(event)
    if (typeof value !== 'string') throw new Error('Clipboard content must be text')
    clipboard.writeText(value)
  })
  for (const action of ['current', 'login', 'logout']) {
    ipcMain.handle(`auth:${action}`, (event, value) => {
      trusted(event)
      if (action === 'logout') clearActiveNotifications()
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
  mainWindow.webContents.on('will-navigate', (event, url) => { if (url !== entryUrl) event.preventDefault() })
  mainWindow.webContents.session.setPermissionRequestHandler((_webContents, _permission, callback) => callback(false))
  mainWindow.once('ready-to-show', () => mainWindow.show())
  await mainWindow.loadFile(entryPath)
  setTimeout(() => { void updater.check() }, 4000).unref()
  setInterval(() => { void updater.check() }, 6 * 60 * 60 * 1000).unref()
})

app.on('window-all-closed', () => app.quit())
if (!app.requestSingleInstanceLock()) app.quit()
app.on('second-instance', () => { if (mainWindow) { mainWindow.restore(); mainWindow.focus() } })
