import { expect, test } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

// This changes the default agent on a disposable gateway with both transports stubbed.
if (process.env.WARDING_E2E_STUB_SPEC === '1' && process.env.WARDING_E2E_EPHEMERAL === '1') {
  for (const author of ['codex', 'claude']) {
    test(
      'Second opinion returns selected fixes to ' + author,
      { tag: '@needs-agent' },
      async ({ page, request }) => {
        test.setTimeout(150000)
        const root = realpathSync(mkdtempSync(join(tmpdir(), 'warding-review-')))
        const project = join(root, 'editor')
        const slot = 'chat-review-' + author + '-' + Date.now()
        const path = '/api/chat/slots/' + slot
        const setAgent = (value: string) =>
          request.patch('/api/config/warding', { data: { path: 'agent.acp_backend', value } })
        const trace = process.env.WARDING_E2E_REVIEW_EVENTS!
        const reviewer = author === 'claude' ? 'codex' : 'claude'
        const signedOut = trace + '.logout-' + reviewer
        const retryTimeout = trace + '.timeout-' + reviewer
        const offline = trace + '.offline'
        const timedOut = trace + '.timeout-' + author
        const prior = (await (await request.get('/api/routing/harnesses')).json()).chat.configured
        try {
          const git = (...args: string[]) =>
            execFileSync(
              'git',
              [
                '-c',
                'user.name=Test',
                '-c',
                'user.email=fixture@example.org',
                '-c',
                'commit.gpgsign=false',
                '-c',
                'core.hooksPath=/dev/null',
                ...args,
              ],
              { cwd: root },
            )
          mkdirSync(project)
          git('init', '-q', author === 'codex' ? project : root)
          const source = join(project, 'drafts.ts')
          const cleanDraft = 'editor.clear()\n'
          writeFileSync(source, cleanDraft)
          const second = join(project, 'state.ts')
          writeFileSync(second, 'export const dirty = false\n')
          git('-C', project, 'add', 'drafts.ts', 'state.ts')
          git('-C', project, 'commit', '-qm', 'fixture')
          writeFileSync(source, 'drafts.set(next.id, text)\n')
          expect((await setAgent(author)).ok()).toBeTruthy()
          expect((await request.post('/api/chat/slots', { data: { name: slot } })).ok()).toBeTruthy()
          expect((await request.post(path + '/project', { data: { project } })).ok()).toBeTruthy()
          const fastModel = 'fixture-writer[low]'
          await page.route('**/api/models*', route => route.fulfill({
            json: [{ model_name: 'fixture-writer[high]' }, { model_name: fastModel }],
          }))
          const projectReady = page.waitForResponse(response => {
            const url = new URL(response.url())
            return url.pathname === '/api/project/git' && url.searchParams.get('path') === project
          })
          await page.goto('/chat?slot=' + slot)
          expect((await (await projectReady).json()).repo).toBe(true)
          const composer = page.getByPlaceholder(/message/i)
          const events = () => existsSync(trace)
            ? readFileSync(trace, 'utf8').split(/\r?\n/).filter(Boolean)
            : []
          const soloOffset = events().length
          await composer.fill('![image](/fixture.png)\n\nFix the draft fixture, no edits [[SOLO_ORDER]]')
          await composer.press('Enter')
          await expect(page.getByText('pong from the fake ACP backend').first()).toBeVisible({
            timeout: 20000,
          })
          await expect.poll(() => events().slice(soloOffset)).toEqual(['solo-context'])
          await composer.fill([
            '[KNOWLEDGE CONTEXT — injected by user from knowledge library]',
            '## Notes\nRead-only analysis, no edits.',
            '[END KNOWLEDGE CONTEXT]',
            '![image](</draft fixture.png>)',
            'Fix the draft fixture [[EDIT_ORDER]]',
          ].join('\n\n'))
          await composer.press('Enter')
          await expect.poll(() => events().slice(soloOffset)).toEqual([
            'solo-context',
            'project-edit-context',
          ])
          const trigger = page.getByRole('button', { name: 'Second opinion' })
          await expect(trigger).toBeVisible({ timeout: 15000 })
          await trigger.locator('..').getByRole('button', { name: 'More options', exact: true }).click()
          await expect(page.getByRole('menuitem', { name: 'Pop out session to its own window' })).toBeVisible()
          await page.keyboard.press('Escape')
          await composer.fill('Unsent draft')
          const status = await request.get('/api/project/git/status', { params: { path: project } })
          expect(status.ok()).toBeTruthy()
          const gitState = await status.json()
          const file = author === 'codex' ? 'drafts.ts' : 'editor/drafts.ts'
          expect(gitState.files, 'sandboxed git status must see the tracked change')
            .toContainEqual(expect.objectContaining({ path: file, status: 'M' }))
          const stateFile = author === 'codex' ? 'state.ts' : 'editor/state.ts'
          const previewFiles = (paths: string[], revision?: string) =>
            request.post(path + '/review', { data: { action: 'preview', project, author, paths, revision } })
          writeFileSync(second, `export const dirty = true\ndiff --git a/${file} b/${file}\n`)
          const selected = [stateFile, file]
          const combined = await previewFiles(selected)
          expect(combined.ok()).toBeTruthy()
          const { files, revision } = await combined.json()
          expect(Object.keys(files)).toEqual(selected)
          for (const name of selected) {
            const one = await previewFiles([name])
            expect(one.ok()).toBeTruthy()
            expect(files[name]).toBe((await one.json()).files[name])
          }
          expect((await previewFiles([file, file])).status()).toBe(409)
          writeFileSync(second, 'export const dirty = !pending\n')
          expect((await previewFiles(selected, revision)).status()).toBe(409)
          writeFileSync(second, 'export const dirty = false\n')
          const preview = page.waitForResponse(r =>
            r.url().endsWith(path + '/review') && r.request().postDataJSON()?.action === 'preview',
          )
          await trigger.click()
          const response = await preview
          expect(response.ok(), 'review preview: ' + response.status()).toBeTruthy()
          const desk = page.getByRole('dialog')
          await expect(desk.getByText(/drafts.set/)).toBeVisible({ timeout: 15000 })
          await desk.getByPlaceholder('Optional goal').fill('Keep drafts [[REVIEW_DESK]]')
          await desk
            .getByRole('button', { name: author === 'codex' ? /Ask Claude Code/ : /Ask Codex/ })
            .click()
          await desk.getByText('Draft goes to the wrong chat').click({ timeout: 20000 })
          const sent = page.waitForResponse(
            (r) => r.url().includes('/api/chat?ws=1') && r.request().method() === 'POST',
          )
          await desk
            .getByRole('button', {
              name: author === 'codex' ? /Send fixes to Codex/ : /Send fixes to Claude Code/,
            })
            .click()
          expect((await sent).ok()).toBeTruthy()
          await expect(desk).toBeHidden()
          await expect(composer).toHaveValue('Unsent draft')
          await expect
            .poll(async () => (await request.get(path)).text())
            .toContain('Draft goes to the wrong chat')
          const slots = await (await request.get('/api/chat/slots')).json()
          expect(slots.find((s: { key: string }) => s.key === slot).harness.id).toBe(author)
          const pair = page.getByRole('button', { name: 'Pair this turn' })
          await expect(pair).toBeVisible({ timeout: 15000 })
          await composer.fill('Check the outgoing draft [[SLOW]]')
          const receipt = () => page.waitForResponse((r) =>
            r.url().includes('/api/chat?ws=1') && !!r.request().postDataJSON()?.pair,
          )
          await pair.click()
          await expect(page.getByText(/gets all tracked edits/)).toBeVisible()
          const faster = page.getByRole('button', { name: 'Use lower effort for this chat: ' + fastModel })
          if (author === 'codex') {
            const picked = page.waitForResponse(r => r.url().endsWith(path + '/model') && r.request().method() === 'POST')
            await faster.click()
            expect((await (await picked).json()).model).toBe(fastModel)
            await expect(faster).toHaveCount(0)
            await expect(pair).toHaveAttribute('aria-pressed', 'true')
            await expect(composer).toHaveValue('Check the outgoing draft [[SLOW]]')
          } else {
            await expect(faster).toHaveCount(0)
          }
          const refused = receipt()
          await composer.press('Enter')
          expect((await refused).status()).toBe(409)
          await expect(page.getByRole('alert').filter({ hasText: 'Your task was not sent' })).toBeVisible()
          await expect(composer).toHaveValue('Check the outgoing draft [[SLOW]]')
          writeFileSync(source, cleanDraft)
          await pair.click()
          writeFileSync(timedOut, '')
          const timeout = receipt()
          await composer.press('Enter')
          expect((await timeout).status()).toBe(409)
          await expect(page.getByRole('alert').filter({ hasText: 'Sign-in check timed out' })).toBeVisible()
          await expect(composer).toHaveValue('Check the outgoing draft [[SLOW]]')
          await expect(pair).toHaveAttribute('aria-pressed', 'true')
          rmSync(timedOut)
          writeFileSync(signedOut, '')
          const blocked = receipt()
          await composer.press('Enter')
          expect((await blocked).status()).toBe(409)
          const login = author === 'claude' ? 'codex login' : 'claude auth login'
          await expect(page.getByRole('alert').filter({ hasText: login })).toBeVisible()
          await expect(composer).toHaveValue('Check the outgoing draft [[SLOW]]')
          await expect(pair).toHaveAttribute('aria-pressed', 'true')
          rmSync(signedOut)
          writeFileSync(offline, '')
          const accepted = receipt()
          await composer.press('Enter')
          expect((await accepted).ok()).toBeTruthy()
          writeFileSync(source, 'drafts.set(next.id, text) // [[REVIEW_DESK]]  \n')
          await expect(page.getByText('Check the outgoing draft [[SLOW]]', { exact: true })).toHaveCount(1)
          const retry = page.getByRole('button', { name: 'Retry review only' })
          await expect(retry).toBeVisible({ timeout: 30000 })
          expect(events().at(-1)).toBe('review-offline')
          await page.reload()
          const clock = page.locator('.handoff-time')
          await clock.locator('summary').click()
          await expect(clock.locator('dl')).toContainText('Review')
          const beforeRetry = events().length
          writeFileSync(retryTimeout, '')
          await retry.click()
          await expect(page.getByText(/Your draft is still in the project/)).toBeVisible()
          expect(events()).toHaveLength(beforeRetry)
          rmSync(retryTimeout)
          rmSync(offline)
          await retry.click()
          await expect(page.getByRole('button', { name: 'See review' })).toBeVisible({ timeout: 30000 })
          expect(events().slice(beforeRetry)).toEqual(['session/new', 'session/prompt', 'grounded-review'])
          await expect(page.getByText('Check the outgoing draft [[SLOW]]', { exact: true })).toHaveCount(1)
          await expect(page.getByRole('button', { name: 'Draft goes to the wrong chat', exact: true })).toBeVisible()
          await page.reload()
          await page.getByRole('button', { name: 'See review' }).click()
          await expect(desk.getByText('Draft goes to the wrong chat')).toBeVisible()
          const warning = 'git diff --check HEAD: ' + file + ':1'
          await expect(desk.getByText(warning)).toHaveText(warning + '\nChecked the draft change.')
          await desk.getByRole('button', { name: 'Accept revision' }).click()
          await expect(desk.getByText('Accepted locally')).toBeVisible()
          await page.keyboard.press('Escape')
          await expect(pair).toHaveAttribute('aria-pressed', 'false')

          const auto = page.locator('.review-choice').getByRole('button', { name: 'Auto', exact: true })
          await expect(auto).toHaveAttribute('aria-pressed', 'false')
          await auto.click()
          await page.reload()
          await expect(auto).toHaveAttribute('aria-pressed', 'true')
          const autoTurn = async (task: string, edit: string) => {
            writeFileSync(source, cleanDraft)
            await composer.fill(task + ' [[SLOW]]')
            const submitted = receipt()
            await composer.press('Enter')
            const response = await submitted
            expect(response.ok()).toBeTruthy()
            expect(response.request().postDataJSON().pair).toEqual({ project, author, mode: 'auto' })
            writeFileSync(source, edit)
          }
          await autoTurn('Use the active draft', 'editor.clear(active.id)\n')
          await expect(page.locator('.pair-bar')).toContainText('Stayed solo', { timeout: 30000 })
          writeFileSync(offline, '')
          await autoTurn('Edit draft permissions', 'drafts.set(next.id, text) // permissions [[REVIEW_DESK]]\n')
          await expect(retry).toBeVisible({ timeout: 30000 })
          rmSync(offline)
          writeFileSync(source, 'editor.clear(changed.id)\n')
          const changed = page.waitForResponse(r =>
            r.url().endsWith(path + '/review') && r.request().postDataJSON()?.action === 'retry',
          )
          const priorEvents = events()
          await retry.click()
          expect((await (await changed).json()).reason).toBe('changed')
          await expect(retry).toBeHidden()
          expect(events()).toEqual(priorEvents)
          const offset = events().length
          const reviewEvents = () => events().slice(offset)
          await autoTurn(
            'Edit src/drafts.ts and src/editor.ts. Enforce permissions [[GATED_WRITE]] [[REVIEW_ORDER]]',
            'drafts.set(next.id, text) // permissions\n',
          )
          // The first tool call must start the empty transport before any write approval.
          await expect.poll(reviewEvents, { timeout: 15000 }).toEqual(['paired-context', 'session/new'])
          await expect(clock.locator('summary')).toContainText(/Approve within [0-9]+:[0-9]+/)
          await expect(page.locator('.pair-phase')).toHaveText('Awaiting approval')
          await page.getByRole('button', { name: 'Allow once', exact: true }).click()
          // The fake writer streams after approval. The final patch, not the draft
          // that qualified for warm-up, is the only one the fake reviewer can answer.
          await expect
            .poll(async () => {
              const { messages } = await (await request.get(path)).json()
              return messages.find((row: { role: string }) => row.role === 'streaming')?.content
            })
            .toContain('fake slow chunk 2 ')
          const during = await (await request.get('/api/chat/slots')).json()
          expect(during.find((s: { key: string }) => s.key === slot).review_status).toBe('writing')
          expect(reviewEvents()).toEqual(['paired-context', 'session/new'])
          writeFileSync(source, 'drafts.set(next.id, text) // permissions [[REVIEW_DESK]]\n')
          await expect(page.getByText(/touches a sensitive operation/)).toBeVisible({ timeout: 30000 })
          await expect(page.getByRole('button', { name: 'See review' })).toBeVisible()
          expect(reviewEvents()).toEqual([
            'paired-context', 'session/new', 'writer-complete', 'session/prompt', 'grounded-review',
          ])
          await composer.fill('Summarize the change')
          const followUp = page.waitForResponse(
            r => r.url().includes('/api/chat?ws=1') && r.request().method() === 'POST',
          )
          await composer.press('Enter')
          const delivered = await followUp
          expect(delivered.ok()).toBeTruthy()
          expect(delivered.request().postDataJSON().pair).toBeUndefined()
          await expect(page.getByText('Summarize the change', { exact: true })).toHaveCount(1)
          await expect(page.getByRole('button', { name: 'See review' })).toBeVisible()
        } finally {
          rmSync(offline, { force: true })
          rmSync(signedOut, { force: true })
          rmSync(timedOut, { force: true })
          rmSync(retryTimeout, { force: true })
          await request.delete(path)
          await setAgent(prior ?? 'auto')
          rmSync(root, { recursive: true, force: true })
        }
      },
    )
  }
}
