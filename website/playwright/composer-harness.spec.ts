import { test, expect } from '@playwright/test'
import type { APIRequestContext } from '@playwright/test'

/**
 * Composer harness picker.
 *
 * The harness chip beside the composer opens a menu that sets the agent new
 * chats start on (`agent.acp_backend`). That is the same setting as Settings ▸
 * Agents & plans ▸ Chat harness, so the spec checks the pick in three places
 * an operator can see: the menu's own check mark, the gateway's read-back
 * (`/api/routing/harnesses`), and the Settings radio group.
 *
 * The target is the first choice that is not the configured one and is not
 * marked not-installed. `auto` is always offered and always selectable, so the
 * credential-less CI gateway has a target. The original value is written back
 * afterwards through the same public endpoint the dashboard uses.
 */

interface ChatChoice { id: string; installed: boolean | null }
interface ChatView { configured: string; choices: ChatChoice[] }

async function chatView(request: APIRequestContext): Promise<ChatView> {
  const res = await request.get('/api/routing/harnesses')
  expect(res.ok()).toBeTruthy()
  return (await res.json()).chat as ChatView
}

test.describe('Composer harness picker', () => {
  let original = ''

  test.beforeEach(async ({ request }) => {
    original = (await chatView(request)).configured
  })

  test.afterEach(async ({ request }) => {
    await request.patch('/api/config/warding', { data: { path: 'agent.acp_backend', value: original } })
  })

  test('sets the agent new chats start on', async ({ page, request }) => {
    const before = await chatView(request)
    const target = before.choices.find(c => c.id !== before.configured && c.installed !== false)
    expect(target, 'auto is always a selectable choice').toBeTruthy()
    const targetId = target!.id

    await page.goto('/chat', { waitUntil: 'domcontentloaded' })
    await expect(page.getByPlaceholder(/message/i)).toBeVisible({ timeout: 10000 })

    const chip = page.getByTestId('composer-harness')
    await expect(chip).toBeVisible()
    await chip.click()

    const menu = page.getByTestId('composer-harness-menu')
    await expect(menu).toBeVisible()
    await expect(menu.getByTestId(`composer-harness-${before.configured}`)).toHaveAttribute('aria-checked', 'true')

    const pick = menu.getByTestId(`composer-harness-${targetId}`)
    await pick.click()
    // The menu stays open, so the moved check mark is visible after the pick.
    await expect(pick).toHaveAttribute('aria-checked', 'true')
    await expect(menu.getByTestId(`composer-harness-${before.configured}`)).toHaveAttribute('aria-checked', 'false')

    await expect.poll(async () => (await chatView(request)).configured).toBe(targetId)

    await page.keyboard.press('Escape')
    await expect(menu).toBeHidden()

    await page.goto('/settings/agents', { waitUntil: 'domcontentloaded' })
    await expect(page.getByTestId(`chat-harness-${targetId}`).getByRole('radio')).toHaveAttribute('aria-checked', 'true', { timeout: 10000 })
  })
})

test('changing the default keeps an open chat’s model menu on its own agent', async ({ page, request }) => {
  // The offline gateway has no signed-in Codex or Claude. Supply their advertised
  // rows and the existing chat identity, leaving the picker and its caches live.
  let selected = 'codex'
  const choices = [
    { id: 'codex', label: 'Codex (ChatGPT)', installed: true, status: 'connected' },
    { id: 'claude', label: 'Claude Code', installed: true, status: 'connected' },
  ]
  const view = await (await request.get('/api/routing/harnesses')).json()
  let refreshedModels = false
  let finishRefresh!: () => void
  const pending = new Promise<void>(resolve => { finishRefresh = resolve })
  const checks: string[] = []
  await page.route('**/api/routing/harnesses/*/check*', async route => {
    const { pathname, search } = new URL(route.request().url())
    checks.push(route.request().method() + ' ' + pathname + search)
    await pending
    refreshedModels = true
    await route.fulfill({ json: { probe: { status: 'connected', checked_at: Date.now() / 1000 } } })
  })
  await page.route('**/api/routing/harnesses', route => {
    const harnesses = view.harnesses.map((row: { harness: string }) => ({
      ...row,
      model_refresh_at: row.harness === 'codex' && !refreshedModels ? 1 : null,
    }))
    return route.fulfill({ json: { ...view, harnesses, chat: { configured: selected, selected, choices } } })
  })
  await page.route('**/api/config/warding', async route => {
    const req = route.request()
    if (req.method() !== 'PATCH' || req.postDataJSON().path !== 'agent.acp_backend') return route.continue()
    selected = req.postDataJSON().value
    await route.fulfill({ json: { ok: true } })
  })
  const slots = await (await request.get('/api/chat/slots')).json()
  const openChats = slots.map((slot: object) => ({ ...slot, harness: choices[0] }))
  await page.route('**/api/chat/slots', route => route.fulfill({ json: openChats }))
  // The gateway also sends an initial slot snapshot over the live connection.
  await page.routeWebSocket('**/*', socket => {
    const server = socket.connectToServer()
    server.onMessage(message => {
      const frame = typeof message === 'string' ? JSON.parse(message) : null
      socket.send(frame?.type === 'slots' ? JSON.stringify({ ...frame, data: openChats }) : message)
    })
  })
  await page.route('**/api/models*', async route => {
    const harness = new URL(route.request().url()).searchParams.get('harness') || selected
    const codexModel = refreshedModels ? 'gpt-new' : 'gpt-test'
    await route.fulfill({ json: [{ model_name: harness === 'codex' ? codexModel : 'opus-test' }] })
  })
  await page.goto('/chat', { waitUntil: 'domcontentloaded' })
  const chip = page.getByTestId('composer-harness')
  await expect(chip).toHaveAccessibleName(/Running on Codex/)
  const models = page.getByTitle(/^Model: /)
  await models.click()
  // Opening the menu never waits on a stale catalog's background check.
  await expect(page.getByText('gpt-test', { exact: true })).toBeVisible()
  await expect.poll(() => checks.length).toBe(1)
  finishRefresh()
  await expect(page.getByText('gpt-new', { exact: true })).toBeVisible()
  await expect(page.getByText('gpt-test', { exact: true })).toHaveCount(0)
  await page.keyboard.press('Escape')
  await chip.click()
  const pick = page.getByTestId('composer-harness-claude')
  const refreshed = page.waitForResponse(response => selected === 'claude' && new URL(response.url()).pathname === '/api/models')
  await pick.click()
  await refreshed
  await expect(pick).toHaveAttribute('aria-checked', 'true')
  await page.keyboard.press('Escape')
  await expect(chip).toHaveAccessibleName(/Running on Codex/)
  await models.click()
  expect(checks).toEqual(['POST /api/routing/harnesses/codex/check?refresh=models'])
  await expect(page.getByText('gpt-new', { exact: true })).toBeVisible()
  await expect(page.getByText('opus-test', { exact: true })).toHaveCount(0)
})
