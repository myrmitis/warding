import { i18nT } from '../i18n/t'

// Source prefixes are API identifiers, not folder names or commands.
export function skillKeyLabel(key: string): string {
  if (key.startsWith('kiro-user/')) {
    return i18nT('pages.overview.steeringTab.global') + ' · ' + key.slice('kiro-user/'.length)
  }
  if (key.startsWith('kiro-workspace/')) {
    return i18nT('pages.overview.steeringTab.workspace') + ' · ' + key.slice('kiro-workspace/'.length)
  }
  return key
}
