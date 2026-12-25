import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, type RoutingHarnessesView } from '../api/client'
import { parseErrorCode } from '../utils/errorReport'
import { i18nT } from '../i18n/t'

export function harnessDisplayLabel(label: string) {
  return /^kiro(?:[ -]cli)?$/i.test(label) ? i18nT('pages.performanceTab.kiro_cli_procs') : label
}

// Retain the original IDs in the cache and in writes. In particular, existing
// routes must remain visible and editable without promoting legacy setup commands.
function displayHarnesses(view: RoutingHarnessesView | null): RoutingHarnessesView | null {
  if (!view) return null
  const label = i18nT('pages.performanceTab.kiro_cli_procs')
  return {
    ...view,
    harnesses: (view.harnesses ?? []).map(row => row.harness === 'kiro'
      ? { ...row, label, hint: '', setup: null, probe: /kiro/i.test(row.probe?.detail ?? '') ? { ...row.probe, detail: '' } : row.probe }
      : row),
    chat: view.chat && {
      ...view.chat,
      choices: (view.chat.choices ?? []).map(choice => choice.id === 'kiro'
        ? { ...choice, label, hint: '', setup: null }
        : choice),
    },
  }
}

export const ROUTING_HARNESSES_QUERY_KEY = ['routing', 'harnesses'] as const

/**
 * The gateway's harness view (`/api/routing/harnesses`): every docked agent and
 * the chat harness choice. One key and one fetcher, so Settings, the first-run
 * gate and the composer read the same cache entry.
 */
export function useRoutingHarnesses({ enabled }: { enabled?: boolean } = {}) {
  return useQuery<RoutingHarnessesView | null>({
    queryKey: ROUTING_HARNESSES_QUERY_KEY,
    select: displayHarnesses,
    // Partial `api/client` mocks are common in the unit suite; a missing method
    // must not throw on mount.
    queryFn: () => Promise.resolve(api.routingHarnesses?.()).then(v => v ?? null),
    ...(enabled === undefined ? {} : { enabled }),
  })
}

/**
 * Writes `agent.acp_backend`, the agent new chats start on. Settings ▸ Agents &
 * plans and the composer's harness menu both save through here.
 *
 * Refresh the resolved default after a save. Bound chats keep their own lists.
 */
export function useSetChatHarness() {
  const qc = useQueryClient()
  const [error, setError] = useState('')
  const mutation = useMutation({
    mutationFn: (harness: string) => api.setChatHarness(harness),
    onError: err => {
      // ApiError keeps the raw response body, where the backend's `code` lives.
      const code = parseErrorCode((err as { body?: string }).body)
      setError(code === 'unknown_harness'
        ? i18nT('pages.settings.agentsPanel.chat_harness_unknown')
        : i18nT('pages.settings.agentsPanel.chat_harness_save_failed'))
    },
    onSuccess: () => setError(''),
    onSettled: async (_data, err, harness) => {
      await qc.invalidateQueries({ queryKey: ROUTING_HARNESSES_QUERY_KEY })
      if (err) return
      void qc.invalidateQueries({ queryKey: ['available-models'] })
      // A local overlay (config.local.json) outranks the file this write lands in.
      // The view reads the merged value back, so a difference is said, not hidden.
      const now = qc.getQueryData<RoutingHarnessesView | null>(ROUTING_HARNESSES_QUERY_KEY)?.chat?.configured
      if (now && now !== harness) setError(i18nT('pages.settings.agentsPanel.chat_harness_overridden'))
    },
  })
  return {
    pick: (harness: string) => mutation.mutate(harness),
    /** The agent being saved right now, else `null`. */
    pending: mutation.isPending ? mutation.variables ?? null : null,
    error,
  }
}
