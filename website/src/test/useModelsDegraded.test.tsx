import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { useModelList } from '../hooks/useAvailableModels'
import { ROUTING_HARNESSES_QUERY_KEY } from '../hooks/useChatHarness'

vi.mock('../api/client', () => ({ api: { models: vi.fn(), routingHarnesses: vi.fn() } }))

it('updates health even when rows are unchanged, independently of the new-chat default', async () => {
  localStorage.clear()
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } })
  const wrapper = ({ children }: { children: ReactNode }) =>
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  client.setQueryData(ROUTING_HARNESSES_QUERY_KEY, { chat: { selected: 'claude' } })
  const login = { code: 'auth_required', harness: 'codex', agent: 'Codex', login: 'codex login' }
  let offline = false
  vi.mocked(api.models).mockImplementation(async harness => {
    if (harness === 'codex' && offline) throw { body: JSON.stringify(login) }
    return [{ model_name: harness === 'codex' ? 'gpt-x' : 'opus' }]
  })
  const { result, unmount } = renderHook(() => ({
    open: useModelList('codex'), fresh: useModelList(),
  }), { wrapper })
  await waitFor(() => expect(result.current.open.degraded).toBe(false))
  const live = result.current.open.models
  expect(live.map(m => m.name)).toEqual(['auto', 'gpt-x'])
  expect(result.current.fresh.models.map(m => m.name)).toEqual(['auto', 'opus'])
  for (const degraded of [true, false]) {
    offline = degraded
    await act(() => client.invalidateQueries({ queryKey: ['available-models'] }))
    await waitFor(() => expect(result.current.open.degraded).toBe(degraded))
    expect(result.current.open.models).toEqual(live)
    expect(result.current.open.signIn?.harness).toBe(degraded ? 'codex' : undefined)
    expect(result.current.fresh.degraded).toBe(false)
    expect(result.current.fresh.signIn).toBeNull()
  }
  unmount()
  client.clear()
})
