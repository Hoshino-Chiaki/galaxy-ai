export type SkillMentionTrigger = {
  start: number
  end: number
  query: string
}

export type GroupedSkillCandidates = {
  shared: SkillRecord[]
  personal: SkillRecord[]
  flat: SkillRecord[]
  duplicateNames: Set<string>
}

// Characters that indicate '@' is part of an email address or ASCII identifier rather than a skill mention.
const NON_MENTION_PREFIX = /[A-Za-z0-9._+-]/

export function normalizeSkillScope(scope?: SkillScope): SkillScope {
  return scope === 'shared' ? 'shared' : 'personal'
}

export function normalizeActivationSource(source?: SkillActivationSource): SkillActivationSource {
  return source === 'user' ? 'user' : 'auto'
}

export function detectSkillMention(text: string, caret: number): SkillMentionTrigger | null {
  if (caret < 1 || caret > text.length) return null
  const before = text.slice(0, caret)
  const atIndex = before.lastIndexOf('@')
  if (atIndex === -1) return null
  if (atIndex > 0 && NON_MENTION_PREFIX.test(before[atIndex - 1])) return null
  const query = before.slice(atIndex + 1)
  if (/\s/.test(query)) return null
  return { start: atIndex, end: caret, query }
}

export function groupEnabledSkills(enabledSkills: SkillRecord[], query = ''): GroupedSkillCandidates {
  const keyword = query.trim().toLowerCase()
  const nameCounts = new Map<string, number>()
  for (const item of enabledSkills) {
    const key = (item.display_name || item.name).trim().toLowerCase()
    nameCounts.set(key, (nameCounts.get(key) || 0) + 1)
  }
  const duplicateNames = new Set<string>()
  for (const [key, count] of nameCounts) {
    if (count > 1) duplicateNames.add(key)
  }

  const filtered = keyword
    ? enabledSkills.filter(item => {
        const haystack = [
          item.display_name,
          item.name,
          item.description,
          item.uploaded_by?.name || '',
          item.uploaded_by?.account || '',
        ]
          .join(' ')
          .toLowerCase()
        return haystack.includes(keyword)
      })
    : enabledSkills

  const shared: SkillRecord[] = []
  const personal: SkillRecord[] = []
  for (const item of filtered) {
    if (normalizeSkillScope(item.scope) === 'shared') shared.push(item)
    else personal.push(item)
  }
  return {
    shared,
    personal,
    flat: [...shared, ...personal],
    duplicateNames,
  }
}

export function removeMentionRange(text: string, trigger: SkillMentionTrigger): { text: string; caret: number } {
  const before = text.slice(0, trigger.start)
  const after = text.slice(trigger.end)
  if (before.endsWith(' ') && after.startsWith(' ')) {
    return { text: before + after.slice(1), caret: before.length }
  }
  return { text: before + after, caret: trigger.start }
}
