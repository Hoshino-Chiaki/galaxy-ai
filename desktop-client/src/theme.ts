export type ThemeMode = 'light' | 'dark'

export const THEME_STORAGE_KEY = 'xingxu.theme.v1'

export function normalizeTheme(value: unknown): ThemeMode {
  return value === 'dark' ? 'dark' : 'light'
}

export function readStoredTheme(): ThemeMode {
  try {
    return normalizeTheme(localStorage.getItem(THEME_STORAGE_KEY))
  } catch {
    return 'light'
  }
}

export function applyTheme(theme: ThemeMode): void {
  const normalized = normalizeTheme(theme)
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.theme = normalized
    document.documentElement.style.colorScheme = normalized
    const meta = document.querySelector('meta[name="theme-color"]')
    if (meta) meta.setAttribute('content', normalized === 'dark' ? '#0F0D1A' : '#F6F5FC')
  }
  try {
    localStorage.setItem(THEME_STORAGE_KEY, normalized)
  } catch {
    /* Ignore storage unavailability in restricted contexts. */
  }
}
