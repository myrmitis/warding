import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import ReviewDesk from './ReviewDesk'

vi.mock('../hooks/useChatHarness', () => ({
  useRoutingHarnesses: () => ({
    data: {
      chat: {
        choices: [
          { id: 'codex', label: 'Codex' },
          { id: 'claude', label: 'Claude Code' },
        ],
      },
    },
  }),
}))
vi.mock('../api/client', () => ({
  ApiError: class extends Error {},
  api: { projectGitStatus: vi.fn(), chatReview: vi.fn(), sendReviewFix: vi.fn() },
}))

const patch = { files: { 'draft.ts': '@@ -1 +1 @@\n-return 0\n+return 1\n' }, revision: 'abc123', goal: '' }
const note = { file: 'draft.ts', line: 1, side: 'new', detail: 'Check the value' }

function mount(author: string, running = false) {
  vi.clearAllMocks()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  vi.mocked(api.projectGitStatus).mockResolvedValue({
    repo: true,
    files: [
      { path: 'draft.ts', status: 'M', staged: false },
      { path: 'draft.ts', status: 'M', staged: true },
      { path: 'ignore.ts', status: '?', staged: false },
    ],
  })
  let history: { id: string; decision: string; [key: string]: unknown }[] = []
  vi.mocked(api.chatReview).mockImplementation(async (_, data) => {
    const action = (data as { action: string }).action
    if (action === 'preview') return patch
    if (action === 'run')
      history = [
        {
          ...patch,
          summary: 'Look again',
          findings: [
            { ...note, title: 'First issue' },
            { ...note, title: 'Second issue' },
          ],
          id: 'r1',
          decision: '',
          picks: [],
        },
      ]
    if (action === 'accept') history = [{ ...history[0], decision: 'accepted' }]
    if (action === 'stop') running = false
    return { history, running }
  })
  render(
    <QueryClientProvider client={qc}>
      <ReviewDesk slot="first" project="/project" author={author} busy={false} compact={false} />
    </QueryClientProvider>,
  )
}

describe('ReviewDesk', () => {
  it.each([
    ['codex', 'Claude Code', 'Codex'],
    ['claude', 'Codex', 'Claude Code'],
  ])('reviews from %s and sends only chosen issues back', async (author, reviewer, original) => {
    mount(author)
    fireEvent.click(screen.getByRole('button', { name: 'Second opinion' }))
    await screen.findByText('return 1', { exact: false })
    expect(screen.queryByText('ignore.ts')).toBeNull()
    expect(screen.getAllByRole('checkbox')).toHaveLength(1)
    fireEvent.change(screen.getByPlaceholderText('Optional goal'), { target: { value: 'Preserve drafts' } })
    expect(api.chatReview).not.toHaveBeenCalledWith('first', expect.objectContaining({ action: 'run' }))
    fireEvent.click(screen.getByRole('button', { name: 'Ask ' + reviewer }))
    await screen.findByText('First issue')
    expect(api.chatReview).toHaveBeenCalledWith('first', {
      action: 'run',
      revision: 'abc123',
      paths: ['draft.ts'],
      author,
      project: '/project',
      goal: 'Preserve drafts',
    })
    expect(api.sendReviewFix).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('checkbox', { name: 'Second issue' }))
    fireEvent.click(screen.getByRole('button', { name: 'Send fixes to ' + original }))
    await waitFor(() => expect(api.sendReviewFix).toHaveBeenCalledWith('first', 'r1', [1]))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('updates the scope, locates a finding and clears selected fixes on refresh', async () => {
    mount('codex')
    fireEvent.click(screen.getByRole('button', { name: 'Second opinion' }))
    await screen.findByText('return 1', { exact: false })
    const file = screen.getByRole('checkbox')
    fireEvent.click(file)
    expect(screen.getByRole('button', { name: 'Ask Claude Code' })).toBeDisabled()
    expect(screen.queryByText('+return 1')).toBeNull()
    fireEvent.click(file)
    const ask = screen.getByRole('button', { name: 'Ask Claude Code' })
    await waitFor(() => expect(ask).toBeEnabled())
    fireEvent.click(ask)
    await screen.findByText('First issue')
    const line = screen.getByText('+return 1').parentElement!
    line.scrollIntoView = vi.fn()
    fireEvent.click(screen.getAllByRole('button', { name: 'draft.ts:1' })[0])
    await waitFor(() => expect(line.scrollIntoView).toHaveBeenCalled())
    expect(line).toHaveAttribute('data-review-hit', 'true')
    fireEvent.click(screen.getByRole('checkbox', { name: 'First issue' }))
    fireEvent.click(screen.getByRole('button', { name: 'Refresh diff' }))
    await screen.findByPlaceholderText('Optional goal')
    fireEvent.click(screen.getByRole('button', { name: 'Latest' }))
    expect(screen.getByRole('checkbox', { name: 'First issue' })).not.toBeChecked()
    fireEvent.click(screen.getByRole('button', { name: 'Accept revision' }))
    await screen.findByText('Accepted locally')
    expect(api.chatReview).toHaveBeenCalledWith('first', { action: 'accept', id: 'r1' })
    expect(api.sendReviewFix).not.toHaveBeenCalled()
  })

  it('stops a review already running when the desk opens without contacting the author', async () => {
    mount('claude', true)
    fireEvent.click(screen.getByRole('button', { name: 'Second opinion' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Stop review' }))
    await screen.findByRole('button', { name: 'Ask Codex' })
    expect(api.chatReview).toHaveBeenCalledWith('first', { action: 'stop' })
    expect(api.sendReviewFix).not.toHaveBeenCalled()
  })
})
