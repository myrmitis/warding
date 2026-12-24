import { expect, test } from '@playwright/test'

test('new chat keeps useful suggestions and falls back after a stale setup-only refresh', async ({ page, request }) => {
  const slot = 'chat-welcome-' + Date.now()
  expect((await request.post('/api/chat/slots', { data: { name: slot } })).ok()).toBeTruthy()
  try {
    await page.route('**/api/suggestions*', route => {
      const refresh = new URL(route.request().url()).searchParams.has('force')
      const suggestions = refresh
        ? ['Check KIRO settings', 'Open ~/.kiro/settings']
        : ['Check Kiro settings', 'Verify the deployment', 'Review kiro-cli usage']
      return route.fulfill({ json: { suggestions, generated_at: Date.now() / 1000, stale: false } })
    })
    await page.goto('/chat?slot=' + slot, { waitUntil: 'domcontentloaded' })
    const prompts = page.locator('.studio-prompts')
    const useful = prompts.getByRole('button', { name: 'Verify the deployment' })
    await expect(useful).toBeVisible({ timeout: 15000 })
    await expect(prompts).not.toContainText(/kiro/i)
    await useful.click()
    await expect(page.getByPlaceholder(/message/i)).toHaveValue('Verify the deployment')
    await prompts.getByRole('button', { name: 'Refresh suggestions' }).click()
    await expect(prompts.getByRole('button', { name: 'Review my latest PR' })).toBeVisible()
    await expect(prompts).not.toContainText(/kiro/i)
    await expect(page.getByPlaceholder(/message/i)).toHaveValue('Verify the deployment')

    await page.getByTestId('composer-harness').click()
    const menu = page.getByTestId('composer-harness-menu')
    await expect(menu).toBeVisible()
    await expect(menu).not.toContainText(/kiro/i)
  } finally {
    await request.delete('/api/chat/slots/' + slot)
  }
})

test('capabilities keeps personal aliases and describes skill scope without exposing storage keys', async ({ page }) => {
  const agent = { workspace: '', memory_store: '', description: '', model: '', kiro_agent: 'kiro-legacy' }
  await page.route('**/api/agents', route => route.fulfill({ json: {
    default_agent: 'default',
    agents: [
      { ...agent, name: 'default', source: 'warding', kiro_agent: 'warding' },
      { ...agent, name: 'kiro-legacy', source: 'builtin' },
      { ...agent, name: 'personal-writer', source: 'user', kiro_agent: 'writer' },
    ],
  } }))
  await page.route('**/api/skills', route => route.fulfill({ json: [
    { key: 'kiro-user/docs', name: 'docs', source: 'kiro-user', description: 'Browse documentation' },
    { key: 'kiro-workspace/query', name: 'query', source: 'kiro-workspace', description: 'Run a project query' },
  ] }))
  await page.goto('/capabilities', { waitUntil: 'domcontentloaded' })
  const main = page.locator('#main-content')
  await expect(main.getByText('personal-writer', { exact: true }).first()).toBeVisible({ timeout: 15000 })
  await expect(main).not.toContainText(/kiro-legacy/i)
  await main.locator('nav').getByRole('button', { name: 'Skills', exact: true }).click()
  await expect(main.getByText('Global · docs', { exact: true })).toBeVisible()
  await expect(main.getByText('Workspace · query', { exact: true })).toBeVisible()
  await expect(main).not.toContainText(/kiro-(user|workspace)\//i)
})

test('a server fallback uses the local catalog and skill badges keep their scopes', async ({ page, request }) => {
  const slot = 'chat-labels-' + Date.now()
  expect((await request.post('/api/chat/slots', { data: { name: slot } })).ok()).toBeTruthy()
  try {
    await page.route('**/api/suggestions*', route => {
      const fallback = new URL(route.request().url()).searchParams.has('force')
      return route.fulfill({ json: {
        suggestions: [fallback ? 'Server default' : 'Previous prompt'], fallback, stale: false, generated_at: 1,
      } })
    })
    await page.route('**/api/skills*', route => route.fulfill({ json: [
      { key: 'kiro-user/report-a', name: 'report-a', source: 'kiro-user' },
      { key: 'kiro-workspace/report-b', name: 'report-b', source: 'kiro-workspace', trusted: true },
    ] }))
    await page.goto('/chat?slot=' + slot, { waitUntil: 'domcontentloaded' })
    const pills = page.locator('.studio-prompts')
    await expect(pills).toContainText('Previous prompt')
    await pills.getByRole('button', { name: 'Refresh suggestions' }).click()
    await expect(pills).toContainText('Review my latest PR')
    await expect(pills).not.toContainText('Server default')
    const composer = page.getByPlaceholder(/message/i)
    for (const [scope, name] of [['Global', 'report-a'], ['Workspace', 'report-b']]) {
      await composer.fill('$report')
      const option = page.getByTitle(scope + ' · ' + name, { exact: true })
      await expect(option.getByText(scope, { exact: true })).toBeVisible()
      await expect(option).not.toContainText(/kiro/i)
      await option.click()
      await expect(composer).toHaveValue(new RegExp(name))
    }
  } finally {
    await request.delete('/api/chat/slots/' + slot)
  }
})

test('hidden templates still count as bindings on the workspace and memory rows', async ({ page }) => {
  await page.route('**/api/config/warding', async route => {
    const response = await route.fetch()
    const cfg = await response.json()
    cfg.agents['kiro-research'] = {
      source: 'builtin', kiro_agent: 'kiro-research', workspace: 'review-files', memory_store: 'review-notes',
    }
    cfg.workspaces['review-files'] = { dir: 'review-files' }
    cfg.memory_stores['review-notes'] = { description: 'Project notes' }
    await route.fulfill({ response, json: cfg })
  })
  await page.goto('/developer?tab=config', { waitUntil: 'domcontentloaded' })
  await expect(page.getByRole('heading', { name: /Warding Agents/ })).toBeVisible()
  for (const name of ['review-files', 'review-notes']) {
    await expect(page.getByRole('row').filter({ hasText: name })).toContainText('Built-in · research')
  }
  await expect(page.locator('#main-content')).not.toContainText('kiro-research')
})

test('first run recovers from a missing, partial or temporarily unavailable agent list', async ({ page }) => {
  await page.route('**/api/kiro-prerequisite*', route => route.fulfill({ json: {
    platform: 'Linux', installed: true, authenticated: false, ready: false, setup_allowed: true,
    initial_setup_complete: false, missing_agent_specs: [], login_command: 'kiro-cli login',
    sso_login_command: 'kiro-cli login --use-device-flow --license pro',
  } }))
  let status = 503
  let rows: object[] = []
  await page.route('**/api/routing/harnesses', route => route.fulfill({
    status, json: status === 200 ? { harnesses: rows, chat: {} } : { error: 'Unavailable' },
  }))
  await page.goto('/chat', { waitUntil: 'domcontentloaded' })
  const retry = page.getByRole('button', { name: 'Try again' })
  await expect(retry).toBeVisible({ timeout: 15000 })
  const check = page.getByRole('button', { name: 'Check again' })
  await expect(check).not.toBeVisible()
  status = 200
  await retry.click()
  await expect(check).toBeEnabled()
  rows = [{
    harness: 'kiro', label: 'Kiro CLI', installed: true, hint: 'kiro-cli login',
    probe: { status: 'needs_login', detail: 'Run kiro-cli login', models: 0 },
  }]
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(page.getByRole('button', { name: /Personal account.*Copy command/ })).toBeVisible()
  await expect(page.getByRole('button', { name: /Organization SSO.*Copy command/ })).toBeVisible()
  await expect(page.locator('body')).not.toContainText(/kiro/i)
  status = 404
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(check).toBeEnabled()
})
