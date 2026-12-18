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

function mount(author: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  vi.mocked(api.projectGitStatus).mockResolvedValue({
    repo: true,
    files: [
      { path: 'draft.ts', status: 'M', staged: false },
      { path: 'draft.ts', status: 'M', staged: true },
      { path: 'ignore.ts', status: '?', staged: false },
    ],
  })
  let history: object[] = []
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
    return { history, running: false }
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
    vi.clearAllMocks()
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
})
