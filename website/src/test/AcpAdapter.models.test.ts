import { describe, it, expect, vi, beforeEach } from 'vitest'

// Mock the API client so fetchAvailableModels reads our canned /api/models.
vi.mock('../api/client', () => ({
  api: {
    models: vi.fn(),
  },
}))

import { api } from '../api/client'
import { AcpAdapter } from '../providers/adapters/acp'
import { authRequiredOf } from '../lib/authRequired'

describe('AcpAdapter.fetchAvailableModels', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
  })

  it('returns backend-advertised models on success', async () => {
    vi.mocked(api.models).mockResolvedValue([
      { model_name: 'auto', description: 'Let the provider pick' },
      { model_name: 'claude-opus-4.8', description: 'Most capable' },
      { model_name: 'claude-sonnet-4.6', description: 'Everyday tasks' },
    ])
    const { models } = await new AcpAdapter().fetchAvailableModels()
    expect(models.length).toBe(3)
    expect(models[0].name).toBe('auto')
    expect(models[1].name).toBe('claude-opus-4.8')
    expect(models[2].description).toBe('Everyday tasks')
  })

  it('falls back to AUTO-ONLY when API returns non-array (e.g. error object)', async () => {
    vi.mocked(api.models).mockResolvedValue({ error: 'Token required' })
    const { models } = await new AcpAdapter().fetchAvailableModels()
    // Never surface canonical registry keys (opus-4.8-1m, fable-5-1m, …): the
    // ACP CLI rejects them as model ids (-32603). Only 'auto' is safe.
    expect(models).toHaveLength(1)
    expect(models[0].name).toBe('auto')
    expect(models.some(m => m.name.includes('-1m') || m.name === 'opus-4.8')).toBe(false)
  })

  it('falls back to AUTO-ONLY when API returns empty array', async () => {
    vi.mocked(api.models).mockResolvedValue([])
    const { models } = await new AcpAdapter().fetchAvailableModels()
    expect(models).toHaveLength(1)
    expect(models[0].name).toBe('auto')
  })

  it('falls back to AUTO-ONLY when API throws (timeout, network error)', async () => {
    vi.mocked(api.models).mockRejectedValue(new Error('fetch timeout'))
    const { models } = await new AcpAdapter().fetchAvailableModels()
    expect(models).toHaveLength(1)
    expect(models[0].name).toBe('auto')
  })

  it('auto-only fallback carries a sensible context window', async () => {
    vi.mocked(api.models).mockRejectedValue(new Error('boom'))
    const { models } = await new AcpAdapter().fetchAvailableModels()
    expect(models[0].name).toBe('auto')
    expect(models[0].contextWindow).toBeGreaterThan(0)
  })

  it('persists a good live list to localStorage', async () => {
    vi.mocked(api.models).mockResolvedValue([
      { model_name: 'auto', description: 'a' },
      { model_name: 'claude-opus-4.8', description: 'b' },
    ])
    await new AcpAdapter().fetchAvailableModels()
    const raw = localStorage.getItem('kc.acp.models.v1')
    expect(raw).toBeTruthy()
    const cached = JSON.parse(raw as string)
    expect(cached.models.map((m: { name: string }) => m.name)).toEqual(['auto', 'claude-opus-4.8'])
    expect(typeof cached.ts).toBe('number')
  })

  it('serves the last-good cached list (not auto-only) when the API throws', async () => {
    // Prime the cache with a good live fetch.
    vi.mocked(api.models).mockResolvedValueOnce([
      { model_name: 'auto', description: 'a' },
      { model_name: 'claude-opus-4.8', description: 'b' },
      { model_name: 'claude-fable-5', description: 'c' },
    ])
    const adapter = new AcpAdapter()
    await adapter.fetchAvailableModels()
    // Next fetch fails transiently — should degrade to the cached 3, not auto-only.
    vi.mocked(api.models).mockRejectedValue(new Error('503'))
    const { models } = await adapter.fetchAvailableModels()
    expect(models).toHaveLength(3)
    expect(models.map(m => m.name)).toContain('claude-fable-5')
  })

  it('keeps model capacity with its agent before the first fetch, offline and after reconnect', async () => {
    for (const [suffix, contextWindow] of [['', 200_000], [':codex', 512_000], [':claude', 800_000]]) {
      localStorage.setItem('kc.acp.models.v1' + suffix, JSON.stringify({
        ts: Date.now(), models: [{ name: 'auto', contextWindow }],
      }))
    }
    const adapter = new AcpAdapter()
    expect(adapter.getContextWindow('auto')).toBe(200_000)
    expect(adapter.getContextWindow('auto', 'codex')).toBe(512_000)
    vi.mocked(api.models).mockRejectedValueOnce(new Error('offline'))
    const offline = await adapter.fetchAvailableModels('codex')
    expect(offline.models[0].contextWindow).toBe(512_000)
    expect(adapter.getContextWindow('auto', 'codex')).toBe(512_000)
    vi.mocked(api.models).mockResolvedValueOnce([{ model_name: 'auto', context_window: 384_000 }])
    await adapter.fetchAvailableModels('codex')
    expect(adapter.getContextWindow('auto', 'codex')).toBe(384_000)
    expect(adapter.getContextWindow('auto', 'claude')).toBe(800_000)
  })

  it('falls back to auto-only when the API throws and there is no cache', async () => {
    vi.mocked(api.models).mockRejectedValue(new Error('503'))
    const { models } = await new AcpAdapter().fetchAvailableModels()
    expect(models).toHaveLength(1)
    expect(models[0].name).toBe('auto')
  })

  it('does not overwrite the cache with an empty/failed result', async () => {
    vi.mocked(api.models).mockResolvedValueOnce([
      { model_name: 'auto', description: 'a' },
      { model_name: 'claude-opus-4.8', description: 'b' },
    ])
    const adapter = new AcpAdapter()
    await adapter.fetchAvailableModels()
    vi.mocked(api.models).mockResolvedValue([]) // empty success must not clobber cache
    await adapter.fetchAvailableModels()
    const cached = JSON.parse(localStorage.getItem('kc.acp.models.v1') as string)
    expect(cached.models).toHaveLength(2)
  })

  it('ignores a cache older than the TTL (bounds -32603 exposure)', async () => {
    // Write a stale cache (25h old) directly.
    localStorage.setItem(
      'kc.acp.models.v1',
      JSON.stringify({
        ts: Date.now() - 25 * 60 * 60 * 1000,
        models: [{ name: 'auto' }, { name: 'stale-model' }],
      }),
    )
    vi.mocked(api.models).mockRejectedValue(new Error('503'))
    const { models } = await new AcpAdapter().fetchAvailableModels()
    // Too stale to trust → auto-only, not the stale cached list.
    expect(models).toHaveLength(1)
    expect(models[0].name).toBe('auto')
  })

  it('ignores a cache with a future timestamp (clock skew)', async () => {
    localStorage.setItem(
      'kc.acp.models.v1',
      JSON.stringify({
        ts: Date.now() + 60 * 60 * 1000, // 1h in the future
        models: [{ name: 'auto' }, { name: 'skewed-model' }],
      }),
    )
    vi.mocked(api.models).mockRejectedValue(new Error('503'))
    const { models } = await new AcpAdapter().fetchAvailableModels()
    expect(models).toHaveLength(1)
    expect(models[0].name).toBe('auto')
  })
})

describe('model-list isolation', () => {
  it('falls back only to this harness’s own last good rows', async () => {
    localStorage.clear()
    const adapter = new AcpAdapter()
    vi.mocked(api.models)
      .mockResolvedValueOnce([{ model_name: 'gpt-x' }])
      .mockResolvedValueOnce([{ model_name: 'opus' }])
      .mockRejectedValue(new Error('offline'))
    expect((await adapter.fetchAvailableModels('codex')).degraded).toBe(false)
    await adapter.fetchAvailableModels('claude')
    const stale = await adapter.fetchAvailableModels('codex')
    expect(stale.degraded).toBe(true)
    expect(stale.models.map(m => m.name)).toEqual(['gpt-x'])
    const unseen = await adapter.fetchAvailableModels('opencode')
    expect(unseen.models.map(m => m.name)).toEqual(['auto'])
  })

  it('rejects malformed model rows before caching them', async () => {
    localStorage.clear()
    vi.mocked(api.models).mockResolvedValueOnce([{ model_name: 'valid' }, null])
    const result = await new AcpAdapter().fetchAvailableModels('codex')
    expect(result.degraded).toBe(true)
    expect(result.models.map(m => m.name)).toEqual(['auto'])
    expect(localStorage.length).toBe(0)
  })
})

describe('sign-in refusal from /api/models', () => {
  const body = {
    error: 'Codex (ChatGPT) is not signed in',
    code: 'auth_required',
    harness: 'codex',
    agent: 'Codex (ChatGPT)',
    login: 'codex login',
  }
  /** What the client's `apiFailure` throws: the raw response body rides on it. */
  const apiError = (status: number, payload: unknown) =>
    Object.assign(new Error(`HTTP ${status}`), { status, body: JSON.stringify(payload) })
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
  })

  it('records the sign-in facts, stays degraded, and still serves auto', async () => {
    vi.mocked(api.models).mockRejectedValue(apiError(503, body))
    const result = await new AcpAdapter().fetchAvailableModels('codex')
    expect(result.models.map(m => m.name)).toEqual(['auto'])
    expect(result.degraded).toBe(true)
    expect(result.signIn).toEqual({ harness: 'codex', agent: 'Codex (ChatGPT)', login: 'codex login' })
  })

  it.each([
    ['another coded 503', apiError(503, { error: 'model list not available yet', code: 'harness_models_pending' })],
    ['a body that is not JSON', Object.assign(new Error('HTTP 503'), { status: 503, body: 'not json' })],
    ['a transport failure', new Error('network down')],
  ])('records nothing for %s', async (_label, err) => {
    vi.mocked(api.models).mockRejectedValue(err)
    expect((await new AcpAdapter().fetchAvailableModels()).signIn).toBeNull()
  })

  it('clears the sign-in state on a live success', async () => {
    const adapter = new AcpAdapter()
    vi.mocked(api.models).mockRejectedValue(apiError(503, body))
    expect((await adapter.fetchAvailableModels()).signIn).not.toBeNull()
    vi.mocked(api.models).mockResolvedValue([{ model_name: 'auto' }, { model_name: 'gpt-x' }])
    expect((await adapter.fetchAvailableModels()).signIn).toBeNull()
  })

  it('parses only an auth_required payload', () => {
    expect(authRequiredOf(body)).toEqual({ harness: 'codex', agent: 'Codex (ChatGPT)', login: 'codex login' })
    expect(authRequiredOf({ code: 'harness_models_pending' })).toBeNull()
    expect(authRequiredOf(null)).toBeNull()
    expect(authRequiredOf('auth_required')).toBeNull()
    expect(authRequiredOf({ code: 'auth_required', harness: 'kimi' })).toEqual({ harness: 'kimi', agent: 'kimi', login: '' })
  })
})
