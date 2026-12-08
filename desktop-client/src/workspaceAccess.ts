export type WorkspaceModule =
  | 'ai'
  | 'skills'
  | 'cli-manual'
  | 'ai-settings'
  | 'console-youzan'
  | 'console-feishu'
  | 'console-guanjia'
  | 'console-jushuitan'
  | 'console-meituan'
  | 'console-clawbot'
  | 'pool-feishu'
  | 'erp-personnel'
  | 'erp-ai-usage'
  | 'schedule'
  | 'collaboration-board'
  | 'collaboration-history'
  | 'collaboration-conversation'
  | 'about'
  | 'files-library'
  | 'files-published'
  | 'messages-notice'
  | 'messages-private'

export type AccessUser = Pick<CurrentUser, 'role' | 'permissions'>

export function hasChannelAccess(user: AccessUser, channel: string): boolean {
  return user.permissions.some(
    code => code.startsWith(channel + ':') && (channel === 'guanjia' || channel === 'clawbot' || channel === 'meituan' || code !== channel + ':configure'),
  )
}

export function canAccessCliManual(user: AccessUser): boolean {
  return user.role === 'admin'
    && user.permissions.includes('tools:galaxy_cli')
    && user.permissions.includes('galaxy:help')
}

export function canAccessModule(module: WorkspaceModule, user: AccessUser): boolean {
  const permissions = user.permissions
  switch (module) {
    case 'ai':
    case 'skills':
      return permissions.includes('ai:chat')
    case 'cli-manual':
      return canAccessCliManual(user)
    case 'collaboration-history':
    case 'collaboration-conversation':
    case 'collaboration-board':
      return permissions.includes('collaboration:read')
    case 'schedule':
      return permissions.includes('schedule:read')
    case 'ai-settings':
      return permissions.includes('ai:configure') || permissions.includes('ai:prompt:configure')
    case 'console-youzan':
      return hasChannelAccess(user, 'youzan')
    case 'console-feishu':
      return hasChannelAccess(user, 'feishu')
    case 'console-guanjia':
      return hasChannelAccess(user, 'guanjia')
    case 'console-jushuitan':
      return hasChannelAccess(user, 'jushuitan')
    case 'console-meituan':
      return hasChannelAccess(user, 'meituan')
    case 'console-clawbot':
      return hasChannelAccess(user, 'clawbot')
    case 'pool-feishu':
      return permissions.includes('feishu:app:configure')
    case 'erp-personnel':
      return permissions.includes('users:manage')
    case 'erp-ai-usage':
      return permissions.includes('ai:usage:read')
    case 'files-library':
    case 'files-published':
      return permissions.includes('file:read')
    case 'messages-notice':
      return permissions.some(code => ['notice:read', 'notice:create', 'notice:update', 'notice:delete'].includes(code))
    case 'messages-private':
      return permissions.some(code => ['message:read', 'message:create'].includes(code))
    case 'about':
      return true
  }
}

export function resolveFallbackModule(user: AccessUser): WorkspaceModule {
  const candidates: WorkspaceModule[] = [
    'ai',
    'schedule',
    'collaboration-board',
    'ai-settings',
    'console-youzan',
    'console-feishu',
    'console-guanjia',
    'console-jushuitan',
    'console-meituan',
    'console-clawbot',
    'pool-feishu',
    'erp-personnel',
    'erp-ai-usage',
    'files-library',
    'messages-notice',
    'messages-private',
    'about',
  ]
  for (const candidate of candidates) {
    if (canAccessModule(candidate, user)) return candidate
  }
  return 'about'
}

export function resolveAuthorizedModule(module: WorkspaceModule, user: AccessUser): WorkspaceModule {
  if (module === 'ai') return 'ai'
  return canAccessModule(module, user) ? module : resolveFallbackModule(user)
}
