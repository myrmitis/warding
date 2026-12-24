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
