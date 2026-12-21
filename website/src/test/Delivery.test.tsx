import { afterEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, screen } from '@testing-library/react'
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
})
