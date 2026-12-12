import { useQuery, type QueryClient } from '@tanstack/react-query'

import type { RoutingHarnessesView } from '../api/client'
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

/** A chat keeps its running agent. Only unbound pickers follow the new-chat default. */
export function useModelList(running?: string, enabled = true) {
  const provider = useProvider()
  const routing = useRoutingHarnesses({ enabled: enabled && !running })
  const queryKey = modelKey(provider.id, running, routing.data)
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
