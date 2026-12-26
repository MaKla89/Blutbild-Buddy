import type { Me } from './api'

type Theme = 'dark' | 'light'

export const currentTheme = () => document.documentElement.dataset.theme as Theme

/** `null` follows the device. Remembered, so that the next start has no flash. */
export function applyTheme(theme: Me['theme']) {
  const light = matchMedia('(prefers-color-scheme: light)').matches
  document.documentElement.dataset.theme = theme ?? (light ? 'light' : 'dark')
  try {
    if (theme) localStorage.setItem('bb-theme', theme)
    else localStorage.removeItem('bb-theme')
  } catch {
    // Not remembered then.
  }
}
