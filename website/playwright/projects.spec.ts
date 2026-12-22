import { test, expect } from '@playwright/test'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const HARNESS_GATEWAY = !!process.env.WARDING_E2E_EPHEMERAL

/** Seed a planned run via from-chat API (does NOT execute). Returns task_id. */
async function seedPlannedRun(
  request: import('@playwright/test').APIRequestContext,
  name: string,
  steps: { title: string; description?: string }[] = [{ title: 'Step one' }, { title: 'Step two' }]
) {
  const res = await request.post('/api/taskrunner/from-chat', {
    data: { steps, original_input: `Test: ${name}` },
  })
  expect(res.ok()).toBeTruthy()
  const body = await res.json()
  expect(body.ok).toBe(true)
  expect(body.task_id).toBeTruthy()
  // Rename so it has a human-readable name in the sidebar
  const renameRes = await request.patch(
    `/api/taskrunner/${encodeURIComponent(body.task_id)}/name`,
    { data: { name } }
  )
  expect(renameRes.ok()).toBeTruthy()
  return body.task_id as string
}

/** Delete a run by task_id (best-effort). */
async function deleteRun(request: import('@playwright/test').APIRequestContext, taskId: string) {
  try {
    await request.delete(`/api/taskrunner/${encodeURIComponent(taskId)}`)
  } catch { /* best-effort */ }
}

test.describe('Projects (Task Runner) Page', () => {
  test('renders the full-bleed workspace shell, not a page header', async ({ page }) => {
    // The page was brought in line with the other builtin app pages (Issue Radar
    // as the reference): full-bleed, with the app identity in the run rail rather
    // than in the dashboard's generic PageHeader. Asserting the absence keeps the
    // gutters/title from creeping back in.
    await page.goto('/projects', { waitUntil: 'domcontentloaded' })
    await expect(page.getByText('Task Runner').first()).toBeVisible({ timeout: 10000 })
    await expect(page.getByTestId('page-header')).toHaveCount(0)
    await expect(page.getByTestId('page-subtitle')).toHaveCount(0)
    // The rail is present before any run exists, so the main column does not
    // shift sideways the moment the first run lands.
    await expect(page.getByRole('button', { name: /New Task/i })).toBeVisible()
    await expect(page.getByRole('separator', { name: 'Resize sidebar' })).toBeAttached()
  })

  test('compose panel shows four mode tabs', async ({ page }) => {
    await page.goto('/projects', { waitUntil: 'domcontentloaded' })
    await expect(page.getByText('Task Runner').first()).toBeVisible({ timeout: 10000 })

    await expect(page.getByRole('button', { name: 'Delivery', exact: true })).toBeVisible()
    await expect(page.getByRole('button', { name: /Compose/i })).toBeVisible()
    await expect(page.getByRole('button', { name: /From Spec/i })).toBeVisible()
    await expect(page.getByRole('button', { name: /From YAML/i })).toBeVisible()
  })

  if (HARNESS_GATEWAY) {
    test('preview a delivery, protect the observation gate and download the handoff', async ({ page, request }) => {
      const workspace = mkdtempSync(join(tmpdir(), 'warding-delivery-'))
      let taskId = ''
      try {
        await page.goto('/projects', { waitUntil: 'domcontentloaded' })
        await page.getByRole('button', { name: 'Delivery', exact: true }).click()
        const run = page.getByRole('button', { name: 'Run locally' })
        await expect(run).toBeDisabled()
        await page.getByLabel('Workspace folder', { exact: true }).fill(workspace)
        await page.getByLabel('What should change?').fill('Handle an empty cart')
        await expect(run).toBeDisabled()
        await page.getByLabel('How will you know it works?').fill('Total is zero for an empty cart')
        await page.getByLabel('Checks to run').fill('npm test')
        await page.getByRole('button', { name: 'Bug fix' }).click()
        await page.getByText('Pause for approval after release preparation', { exact: false }).click()
        await expect(page.getByText('Observe', { exact: true })).toBeVisible()
        await expect(run).toBeEnabled()
        const plan = page.waitForResponse(r => r.url().endsWith('/api/taskrunner/plan') && r.request().method() === 'POST')
        await page.getByRole('button', { name: 'Preview plan' }).click()
        const data = await (await plan).json()
        taskId = data.task_id
        expect(data.steps).toHaveLength(6)
        expect(data.steps[0].title).toContain('Reproduce')
        expect(data.steps.map((s: { depends_on: number[] }) => s.depends_on)).toEqual([[], [1], [2], [3], [4], [5]])
        expect(data.steps[5].force_approval).toBe(true)
        const endpoint = '/api/taskrunner/' + encodeURIComponent(taskId)
        expect((await request.patch(endpoint + '/tasks/6', { data: { force_approval: false } })).status()).toBe(409)
        expect((await request.put(endpoint + '/plan', { data: { steps: data.steps.slice(0, 2) } })).status()).toBe(400)
        await expect(page.getByText('planned', { exact: true })).toBeVisible()
        const download = page.waitForEvent('download')
        await page.getByRole('button', { name: 'Download report' }).click()
        const file = await download
        expect(file.suggestedFilename()).toBe('warding-' + taskId + '.txt')
        const report = readFileSync(await file.path(), 'utf8')
        expect(report).toContain('Total is zero for an empty cart')
        expect(report).toContain('npm test')
        expect(report).toContain('Observe the release')
        expect(report).toContain('rollback')
        expect(report).not.toContain('[passed]')
      } finally {
        if (taskId) await deleteRun(request, taskId)
        rmSync(workspace, { recursive: true, force: true })
      }
    })
  }

  if (HARNESS_GATEWAY && process.env.WARDING_E2E_STUB_SPEC === '1') {
    test('local delivery passes reports between stages and cannot observe without approval', { tag: '@needs-agent' }, async ({ page, request }) => {
      test.setTimeout(120000)
      const workspace = mkdtempSync(join(tmpdir(), 'warding-delivery-'))
      let taskId = ''
      try {
        await page.goto('/projects', { waitUntil: 'domcontentloaded' })
        await page.getByRole('button', { name: 'Delivery', exact: true }).click()
        await page.getByLabel('Workspace folder', { exact: true }).fill(workspace)
        await page.getByLabel('What should change?').fill('[[DELIVERY_RUN]] Handle an empty cart')
        await page.getByLabel('How will you know it works?').fill('Total is zero')
        await page.getByText('Pause for approval after release preparation', { exact: false }).click()
        const execution = page.waitForResponse(r => r.url().endsWith('/execute') && r.request().method() === 'POST')
        await page.getByRole('button', { name: 'Run locally' }).click()
        const started = await execution
        expect(started.request().postDataJSON().auto_approve).toBe(false)
        taskId = (await started.json()).task_id
        expect(taskId).toBeTruthy()
        const run = async () => (await (await request.get('/api/taskrunner')).json()).runs.find((r: {task_id: string}) => r.task_id === taskId)
        const gate = async () => (await (await request.get('/api/approvals')).json()).find((a: {id: string}) =>
          a.id.startsWith('task-gate-6-') && a.id.endsWith('-' + taskId))
        await expect.poll(async () => (await gate())?.id, { timeout: 70000 }).toBeTruthy()
        const data = await run()
        expect(data.task_details.slice(0, 5).map((s: {result: string}) => s.result)).toEqual(
          [1, 2, 3, 4, 5].map(n => 'Checked stage ' + n),
        )
        const pending = (await gate()).id
        await request.post('/api/approvals/' + encodeURIComponent(pending) + '/reject', { data: {} })
        await expect.poll(async () => (await run()).status).toBe('paused')
        await page.getByRole('button', { name: 'Resume', exact: true }).click({ timeout: 12000 })
        await expect.poll(async () => (await gate())?.id, { timeout: 12000 }).toBeTruthy()
        const next = (await gate()).id
        expect(next).not.toBe(pending)
        await request.post('/api/approvals/' + encodeURIComponent(next) + '/approve', { data: {} })
        await expect.poll(async () => (await run()).status, { timeout: 18000 }).toBe('failed')
        expect((await run()).task_details[5].error).toContain('Delivery stopped')
      } finally {
        if (taskId) await deleteRun(request, taskId)
        rmSync(workspace, { recursive: true, force: true })
      }
    })
  }

  test('compose tab (default) has textarea and action buttons', async ({ page }) => {
    await page.goto('/projects', { waitUntil: 'domcontentloaded' })
    await expect(page.getByText('Task Runner').first()).toBeVisible({ timeout: 10000 })

    // The Compose tab textarea
    await expect(page.getByLabel('Describe your task')).toBeVisible()

    // Action buttons: Refine into Spec, Plan, Run
    await expect(page.getByRole('button', { name: /Refine into Spec/i })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Plan', exact: true })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Run', exact: true })).toBeVisible()
  })

  test('From Spec tab shows spec textarea and file upload', async ({ page }) => {
    await page.goto('/projects', { waitUntil: 'domcontentloaded' })
    await expect(page.getByText('Task Runner').first()).toBeVisible({ timeout: 10000 })

    // Switch to From Spec tab
    await page.getByRole('button', { name: /From Spec/i }).click()

    // The spec textarea appears with its placeholder as aria-label
    const textarea = page.getByRole('textbox', { name: /Paste spec content/i })
    await expect(textarea).toBeVisible({ timeout: 5000 })

    // File upload input (use exact match to avoid the textarea's label collision)
    const fileInput = page.locator('input[type="file"][aria-label="Upload a file"]')
    await expect(fileInput).toBeAttached()

    // Run and Plan buttons are present (use exact to avoid matching "Task Runner" nav)
    await expect(page.getByRole('button', { name: 'Run', exact: true })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Plan', exact: true })).toBeVisible()
  })

  test('From YAML tab shows yaml textarea and DAG banner', async ({ page }) => {
    await page.goto('/projects', { waitUntil: 'domcontentloaded' })
    await expect(page.getByText('Task Runner').first()).toBeVisible({ timeout: 10000 })

    // Switch to From YAML tab
    await page.getByRole('button', { name: /From YAML/i }).click()

    // YAML textarea with its placeholder
    const textarea = page.getByRole('textbox', { name: /Paste YAML workflow/i })
    await expect(textarea).toBeVisible({ timeout: 5000 })

    // YAML-specific banner mentioning DAG constraint
    await expect(page.getByText('YAML workflows bypass the LLM decomposer')).toBeVisible()
  })

  test('agent selector and workspace field are present', async ({ page }) => {
    await page.goto('/projects', { waitUntil: 'domcontentloaded' })
    await expect(page.getByText('Task Runner').first()).toBeVisible({ timeout: 10000 })

    // Agent label is visible
    await expect(page.getByText('Agent:')).toBeVisible()

    // Workspace field
    await expect(page.getByLabel('Workspace folder')).toBeVisible()
  })

  test('taskrunner status API returns available', async ({ request }) => {
    const res = await request.get('/api/taskrunner')
    expect(res.ok()).toBeTruthy()
    const body = await res.json()
    expect(body.available).toBe(true)
    // runs is an array (may not be empty due to other tests seeding data)
    expect(Array.isArray(body.runs)).toBe(true)
  })

  test('seeding a planned run makes it visible in the sidebar', async ({ page, request }) => {
    const taskName = `PW_Sidebar_${Date.now()}`
    const taskId = await seedPlannedRun(request, taskName)

    try {
      await page.goto('/projects', { waitUntil: 'domcontentloaded' })

      // The run appears in the sidebar with the expected aria-label
      const runBtn = page.getByRole('button', { name: `Open project ${taskName}` })
      await expect(runBtn).toBeVisible({ timeout: 10000 })

      // "New Task" is in the rail in every state, runs or not
      await expect(page.getByRole('button', { name: /New Task/i })).toBeVisible()
    } finally {
      await deleteRun(request, taskId)
    }
  })

  test('clicking a run shows its detail view', async ({ page, request }) => {
    const taskName = `PW_Detail_${Date.now()}`
    const taskId = await seedPlannedRun(request, taskName, [
      { title: 'First step', description: 'Do the first thing' },
      { title: 'Second step', description: 'Do the second thing' },
    ])

    try {
      await page.goto('/projects', { waitUntil: 'domcontentloaded' })

      // Click the run in the sidebar
      const runBtn = page.getByRole('button', { name: `Open project ${taskName}` })
      await expect(runBtn).toBeVisible({ timeout: 10000 })
      await runBtn.click()

      // The detail view header shows the run name as a rename-able span
      const headerName = page.locator('[aria-label="Rename project"]').first()
      await expect(headerName).toBeVisible({ timeout: 5000 })
      await expect(headerName).toHaveText(taskName)

      // Status badge shows "planned" (use exact: true to avoid sidebar substring match)
      await expect(page.getByText('planned', { exact: true })).toBeVisible()

      // Execute button is present for planned runs
      await expect(page.getByRole('button', { name: /Execute/i })).toBeVisible()
    } finally {
      await deleteRun(request, taskId)
    }
  })

  test('renaming a run updates the sidebar and header', async ({ page, request }) => {
    const taskName = `PW_Rename_${Date.now()}`
    const taskId = await seedPlannedRun(request, taskName)
    const newName = `PW_Renamed_${Date.now()}`

    try {
      await page.goto('/projects', { waitUntil: 'domcontentloaded' })

      // Click the run
      const runBtn = page.getByRole('button', { name: `Open project ${taskName}` })
      await expect(runBtn).toBeVisible({ timeout: 10000 })
      await runBtn.click()

      // Click the rename pencil icon to enter edit mode
      const renameIcon = page.locator('[aria-label="Rename project"][title="Rename project"]')
      await expect(renameIcon).toBeVisible({ timeout: 5000 })
      await renameIcon.click()

      // Rename input appears
      const renameInput = page.getByLabel('Project name')
      await expect(renameInput).toBeVisible()
      await renameInput.fill(newName)
      await renameInput.blur()

      // After blur, the API persists the rename and the sidebar updates
      const updatedBtn = page.getByRole('button', { name: `Open project ${newName}` })
      await expect(updatedBtn).toBeVisible({ timeout: 10000 })
    } finally {
      await deleteRun(request, taskId)
    }
  })
})
