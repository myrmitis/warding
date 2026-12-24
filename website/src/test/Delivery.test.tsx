import { api } from '../api/client'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, screen } from '@testing-library/react'
import { DeliveryComposer, DeliveryReport } from '../pages/Delivery'
import type { ProjectRun, TaskDetail } from '../types'
import { renderWithProviders } from './helpers'

const brief = { goal: 'Fix totals', acceptance: 'Empty cart costs zero', checks: 'npm test' }

function fillBrief() {
  fireEvent.change(screen.getByLabelText('What should change?'), { target: { value: '  Fix totals ' } })
  fireEvent.change(screen.getByLabelText('How will you know it works?'), { target: { value: brief.acceptance } })
  fireEvent.change(screen.getByLabelText('Checks to run (optional)'), { target: { value: brief.checks } })
}

describe('Delivery brief', () => {
  it('previews a feature without dispatch and sends the explicit observation choice only on request', () => {
    const submit = vi.fn()
    renderWithProviders(<DeliveryComposer workspace="/shop" busy={false} error="" submit={submit} />)
    expect(screen.getByRole('button', { name: 'Preview plan' })).toBeDisabled()
    expect(screen.getByText('Scope')).toBeVisible()
    expect(screen.queryByText('Observe')).not.toBeInTheDocument()
    fillBrief()
    fireEvent.click(screen.getByText('Preview plan'))
    expect(submit).toHaveBeenCalledTimes(1)
    expect(submit.mock.calls[0][1]).toBe(false)
    expect(JSON.parse(submit.mock.calls[0][0])).toEqual({ ...brief, fix: false, observe: false })
    fireEvent.click(screen.getByText('Bug fix'))
    fireEvent.click(screen.getByRole('checkbox'))
    expect(screen.getByText('Reproduce')).toBeVisible()
    expect(screen.getByText('Observe')).toBeVisible()
    fireEvent.click(screen.getByText('Run locally'))
    expect(submit.mock.calls[1][1]).toBe(true)
    expect(JSON.parse(submit.mock.calls[1][0])).toEqual({ ...brief, fix: true, observe: true })
    fireEvent.click(screen.getByText('Feature'))
    expect(screen.getByText('Scope')).toBeVisible()
  })

  it('will not run a complete brief outside a selected workspace or while submitting', () => {
    const submit = vi.fn()
    const view = renderWithProviders(<DeliveryComposer workspace=" " busy={false} error="Select a folder" submit={submit} />)
    fillBrief()
    expect(screen.getByRole('alert')).toHaveTextContent('Select a folder')
    expect(screen.getByText('Choose a workspace for this delivery.')).toBeVisible()
    expect(screen.getByText('Run locally').closest('button')).toBeDisabled()
    view.rerender(<DeliveryComposer workspace="/shop" busy error="" submit={submit} />)
    expect(screen.getByLabelText('What should change?')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Preview plan' })).toBeDisabled()
    fireEvent.click(screen.getByText('Run locally'))
    expect(submit).not.toHaveBeenCalled()
  })
})

function step(index: number, title: string, status: string, result: string, error = ''): TaskDetail {
  return { index, title, status, result, error, description: '', depends_on: [], attempts: 1, requires_approval: false }
}

const run: ProjectRun = {
  task_id: 'cart', running: false, status: 'failed', steps: 3, completed: 1, failed: 1, skipped: 1,
  current_step: 2, spec: '', spec_name: '', error: 'Gate blocked', tokens_used: 0, replan_count: 0,
  started_at: 1, finished_at: 2, work_dir: '/shop', branch_name: 'warding/task/cart',
  spec_content: '', lessons_learned: [], commits: 1, original_input: brief.acceptance, source: 'delivery',
  groups: [[1], [2], [3]], task_details: [
    step(1, 'Cart', 'passed', 'Written'),
    step(2, 'Verify', 'failed', 'Attempted', 'Tests failed'),
    step(3, 'Review', 'skipped', ''),
  ],
}

describe('Delivery evidence', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    vi.useRealTimers()
  })

  it('refreshes worktree drift only while a comparison is open', async () => {
    vi.useFakeTimers()
    const base = '1'.repeat(40)
    const head = '2'.repeat(40)
    const saved = { base, head, dirty: false, files: [] }
    const changes = vi.spyOn(api, 'deliveryChanges')
      .mockResolvedValueOnce(saved)
      .mockResolvedValue({ ...saved, dirty: true })
    renderWithProviders(<DeliveryReport run={{ ...run, task_details: [
      { ...step(1, 'Build', 'passed', 'Saved'), checkpoint_base: base, checkpoint_head: head },
    ] }} />)
    const toggle = screen.getByRole('button', { name: /Compare changes/ })
    fireEvent.click(toggle)
    await act(async () => { await vi.advanceTimersByTimeAsync(100) })
    expect(screen.queryByText(/worktree has newer edits/)).toBeNull()
    await act(async () => { await vi.advanceTimersByTimeAsync(15_000) })
    expect(screen.getByText(/worktree has newer edits/)).toBeVisible()
    expect(changes).toHaveBeenCalledTimes(2)
    fireEvent.click(toggle)
    await act(async () => { await vi.advanceTimersByTimeAsync(30_000) })
    expect(changes).toHaveBeenCalledTimes(2)
  })

  it('shows errors ahead of optimistic reports and exports the complete record including skipped work', async () => {
    renderWithProviders(<DeliveryReport run={run} />)
    expect(screen.getByText('1 / 3')).toBeInTheDocument()
    fireEvent.click(screen.getByText('Release preparation'))
    expect(screen.getByText('Tests failed')).toBeInTheDocument()
    expect(screen.queryByText('Attempted')).not.toBeInTheDocument()
    expect(screen.getByText('Waiting for evidence')).toBeInTheDocument()
    vi.useFakeTimers()
    const createObjectURL = vi.fn((_file: Blob) => 'blob:cart')
    const revokeObjectURL = vi.fn()
    vi.stubGlobal('URL', Object.assign(class extends URL {}, { createObjectURL, revokeObjectURL }))
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    fireEvent.click(screen.getByText('Download report'))
    expect(click.mock.instances[0]).toHaveProperty('download', 'warding-cart.txt')
    vi.advanceTimersByTime(1000)
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:cart')
    vi.useRealTimers()
    const file = createObjectURL.mock.calls[0][0]
    const text = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader()
      reader.onload = () => resolve(String(reader.result))
      reader.onerror = () => reject(reader.error)
      reader.readAsText(file)
    })
    for (const expected of [brief.acceptance, run.branch_name, 'Written', '[failed] Verify', 'Tests failed', '[skipped] Review', run.error]) {
      expect(text).toContain(expected)
    }
    expect(text).not.toContain('[passed] Review')
  })
it('highlights changes since verification and fetches only the selected stage of this delivery', async () => {
    const a = 'a'.repeat(40), b = 'b'.repeat(40), c = 'c'.repeat(40)
    const changes = vi.spyOn(api, 'deliveryChanges')
      .mockResolvedValueOnce({ base: b, head: c, dirty: true, files: [{ path: 'cart.py', added: 2, removed: 1 }] })
      .mockResolvedValueOnce({ base: b, head: b, dirty: false, files: [] })
      .mockRejectedValueOnce(new Error('wrong branch'))
    const copy = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { clipboard: { writeText: copy } })
    renderWithProviders(<DeliveryReport run={{ ...run, task_details: [
      { ...step(1, 'Implement', 'passed', 'Saved'), kind: 'implement', checkpoint_base: a, checkpoint_head: b },
      { ...step(2, 'Verify', 'passed', 'Checked'), kind: 'test', checkpoint_base: b, checkpoint_head: b },
      { ...step(3, 'Review', 'passed', 'Revised'), kind: 'review', checkpoint_base: b, checkpoint_head: c },
    ] }} />)
    expect(screen.getByText(/Code changed since verification/)).toBeVisible()
    expect(changes).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: /Compare changes/ }))
    expect(await screen.findByText('cart.py')).toBeVisible()
    expect(changes).toHaveBeenCalledWith('cart', 'since')
    expect(screen.getByText('+2')).toBeVisible()
    expect(screen.getByText('−1')).toBeVisible()
    expect(screen.getByText(/worktree has newer edits/)).toBeVisible()
    fireEvent.click(screen.getByText('Copy diff command'))
    expect(await screen.findByText('Copied')).toBeVisible()
    expect(copy).toHaveBeenCalledWith('git diff --no-ext-diff --no-textconv ' + b + ' ' + c + ' --')
    fireEvent.click(screen.getByRole('button', { name: '2. Verify' }))
    expect(await screen.findByText('No file changes')).toBeVisible()
    expect(changes).toHaveBeenLastCalledWith('cart', '2')
    fireEvent.click(screen.getByRole('button', { name: 'Entire delivery' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Cannot compare')
    expect(screen.queryByText('cart.py')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Compare changes/ }))
    expect(screen.queryByLabelText('Checkpoints')).not.toBeInTheDocument()
  })
})
