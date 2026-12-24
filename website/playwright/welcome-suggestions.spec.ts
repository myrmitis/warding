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
