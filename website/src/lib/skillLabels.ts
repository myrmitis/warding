import { i18nT } from '../i18n/t'

// Source prefixes are API identifiers, not folder names or commands.
export function skillSourceLabel(source: string): string {
  if (source === 'kiro-user') return i18nT('pages.overview.steeringTab.global')
  if (source === 'kiro-workspace') return i18nT('pages.overview.steeringTab.workspace')
  return source
}

export function skillKeyLabel(key: string): string {
  const slash = key.indexOf('/')
  if (slash < 0) return key
  const source = key.slice(0, slash)
  const label = skillSourceLabel(source)
  return label === source ? key : label + ' · ' + key.slice(slash + 1)
}
