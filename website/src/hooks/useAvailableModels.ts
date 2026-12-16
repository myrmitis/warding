import { useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'

import { api, type RoutingHarnessesView } from '../api/client'
import { useProvider } from '../providers'
import { withAutoFirst } from '../providers/modelList'
import type { ModelList } from '../providers/types'
import { ROUTING_HARNESSES_QUERY_KEY, useRoutingHarnesses } from './useChatHarness'

const pending: ModelList = { models: withAutoFirst([]), degraded: true, signIn: null }

function modelKey(provider: string, running?: string, routing?: RoutingHarnessesView | null) {
  return ['available-models', provider, running || routing?.chat?.selected || undefined] as const
}

/** Keyboard shortcuts must step through the same rows as the active picker. */
export function cachedChatModels(client: QueryClient, provider: string, running?: string) {
  const key = modelKey(provider, running, client.getQueryData(ROUTING_HARNESSES_QUERY_KEY))
  return client.getQueryData<ModelList>(key)?.models
}

// Keep cached rows visible while the active agent checks for new models.
// The gateway sets the due time and rechecks it under its per-agent lock.
function useModelRefresh(key: ReturnType<typeof modelKey>, due: number | null | undefined) {
  const harness = key[2]
  const client = useQueryClient()
  const hour = 60 * 60 * 1_000
  useQuery({
    queryKey: ['refresh-models', harness],
    enabled: !!harness && !!due,
    staleTime: hour,
    gcTime: hour,
    refetchInterval: hour,
    refetchOnWindowFocus: true,
    retry: false,
    queryFn: async () => {
      if (!harness || !due || Date.now() < due * 1_000) return null
      const { probe } = await api.checkRoutingHarness(harness, 'models')
      await Promise.all([
        client.invalidateQueries({ queryKey: ROUTING_HARNESSES_QUERY_KEY }),
        client.invalidateQueries({ queryKey: key }),
      ])
      return probe.checked_at
    },
  })
}

/** A chat keeps its running agent. Only unbound pickers follow the new-chat default. */
export function useModelList(running?: string, enabled = true) {
  const provider = useProvider()
  const routing = useRoutingHarnesses({ enabled })
  const queryKey = modelKey(provider.id, running, routing.data)
  const row = routing.data?.harnesses?.find(r => r.harness === queryKey[2])
  useModelRefresh(queryKey, enabled ? row?.model_refresh_at : null)
  const { data } = useQuery({
    queryKey,
    enabled: enabled && (!!running || !routing.isPending),
    queryFn: async () => {
      const list = await provider.fetchAvailableModels(queryKey[2])
      return { ...list, models: withAutoFirst(list.models) }
    },
    refetchInterval: query => query.state.data?.degraded ? 8_000 : false,
  })
  return { ...(data ?? pending), harness: queryKey[2] }
}

export function useAvailableModels({ enabled }: { enabled?: boolean } = {}) {
  return useModelList(undefined, enabled).models
}
