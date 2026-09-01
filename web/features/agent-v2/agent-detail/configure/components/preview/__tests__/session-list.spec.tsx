import type { SessionSummary, SessionTransport } from '../session-transport'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import { render } from '@/test/console/render'
import { AgentPreviewSessionList } from '../session-list'

const DAY_MS = 86_400_000

function startOfTodayMs(): number {
  const n = new Date()
  return new Date(n.getFullYear(), n.getMonth(), n.getDate()).getTime()
}

function createFakeTransport(overrides: Partial<SessionTransport> = {}): SessionTransport {
  return {
    streamMessage: vi.fn(() => ({ abort: vi.fn() })),
    createSession: vi.fn(async () => ({ sessionId: 'server-session-1' })),
    listSessions: vi.fn(async () => [] as SessionSummary[]),
    getSession: vi.fn(async () => ({ instanceStatus: 'ready', messages: [] })),
    stop: vi.fn(async () => {}),
    uploadFile: vi.fn(async () => ({ path: 'workspace/uploads/f', name: 'f' })),
    ...overrides,
  }
}

describe('AgentPreviewSessionList', () => {
  it('shows the session title, falling back to the id when the title is empty', async () => {
    const now = startOfTodayMs() + 1000
    const listSessions = vi.fn(
      async () =>
        [
          { session_id: 's1', title: '在项目中创建 txt 文件', updated_at: now },
          { session_id: 's2-uuid-xxxx', title: '', updated_at: now },
        ] as SessionSummary[],
    )
    const transport = createFakeTransport({ listSessions })
    render(
      <AgentPreviewSessionList
        agentId="a"
        activeSessionId={null}
        transport={transport}
        onSelect={vi.fn()}
      />,
    )
    expect(await screen.findByText('在项目中创建 txt 文件')).toBeInTheDocument()
    expect(screen.getByText('s2-uuid-xxxx')).toBeInTheDocument()
  })

  it('groups sessions by last-activity into today / yesterday / earlier', async () => {
    const start = startOfTodayMs()
    const listSessions = vi.fn(
      async () =>
        [
          { session_id: 't', title: 'today one', updated_at: start + 1000 },
          { session_id: 'y', title: 'yesterday one', updated_at: start - 1000 },
          { session_id: 'e', title: 'earlier one', updated_at: start - 3 * DAY_MS },
        ] as SessionSummary[],
    )
    const transport = createFakeTransport({ listSessions })
    render(
      <AgentPreviewSessionList
        agentId="a"
        activeSessionId={null}
        transport={transport}
        onSelect={vi.fn()}
      />,
    )
    expect(
      await screen.findByText('agentV2.agentDetail.configure.preview.sessionList.group.today'),
    ).toBeInTheDocument()
    expect(
      screen.getByText('agentV2.agentDetail.configure.preview.sessionList.group.yesterday'),
    ).toBeInTheDocument()
    expect(
      screen.getByText('agentV2.agentDetail.configure.preview.sessionList.group.earlier'),
    ).toBeInTheDocument()
  })

  it('creates a new session and forwards its id via onSelect', async () => {
    const createSession = vi.fn(async () => ({ sessionId: 'new-1' }))
    const onSelect = vi.fn()
    const transport = createFakeTransport({ createSession })
    render(
      <AgentPreviewSessionList
        agentId="a"
        activeSessionId={null}
        transport={transport}
        onSelect={onSelect}
      />,
    )
    fireEvent.click(
      await screen.findByRole('button', {
        name: 'agentV2.agentDetail.configure.preview.sessionList.new',
      }),
    )
    await waitFor(() => expect(createSession).toHaveBeenCalledWith('a'))
    await waitFor(() => expect(onSelect).toHaveBeenCalledWith('new-1'))
  })

  it('re-fetches the list when refreshSignal bumps (turn completed)', async () => {
    const listSessions = vi.fn(async () => [] as SessionSummary[])
    const transport = createFakeTransport({ listSessions })
    const { rerender } = render(
      <AgentPreviewSessionList
        agentId="a"
        activeSessionId={null}
        transport={transport}
        onSelect={vi.fn()}
        refreshSignal={0}
      />,
    )
    await waitFor(() => expect(listSessions).toHaveBeenCalledTimes(1))

    // A completed turn bumps refreshSignal — by then the backend lists the new
    // session, so the list must re-fetch.
    rerender(
      <AgentPreviewSessionList
        agentId="a"
        activeSessionId={null}
        transport={transport}
        onSelect={vi.fn()}
        refreshSignal={1}
      />,
    )
    await waitFor(() => expect(listSessions).toHaveBeenCalledTimes(2))
  })

  it('does NOT re-fetch on activeSessionId change alone (avoids racing backend consistency)', async () => {
    const listSessions = vi.fn(async () => [] as SessionSummary[])
    const transport = createFakeTransport({ listSessions })
    const { rerender } = render(
      <AgentPreviewSessionList
        agentId="a"
        activeSessionId={null}
        transport={transport}
        onSelect={vi.fn()}
        refreshSignal={0}
      />,
    )
    await waitFor(() => expect(listSessions).toHaveBeenCalledTimes(1))

    // activeSessionId flips (new/switched session) but refreshSignal is unchanged:
    // fetching here would race the backend (session not yet listed), so we must NOT.
    rerender(
      <AgentPreviewSessionList
        agentId="a"
        activeSessionId="new-1"
        transport={transport}
        onSelect={vi.fn()}
        refreshSignal={0}
      />,
    )
    // Give any errant effect a chance to fire, then assert it did not re-fetch.
    await new Promise((r) => setTimeout(r, 0))
    expect(listSessions).toHaveBeenCalledTimes(1)
  })

  it('marks the active session with aria-current', async () => {
    const now = startOfTodayMs() + 1000
    const listSessions = vi.fn(
      async () =>
        [
          { session_id: 's1', title: 'first', updated_at: now },
          { session_id: 's2', title: 'second', updated_at: now },
        ] as SessionSummary[],
    )
    const transport = createFakeTransport({ listSessions })
    render(
      <AgentPreviewSessionList
        agentId="a"
        activeSessionId="s1"
        transport={transport}
        onSelect={vi.fn()}
      />,
    )
    const active = await screen.findByText('first')
    expect(active.closest('button')).toHaveAttribute('aria-current', 'true')
  })

  it('selects a session by id on click', async () => {
    const now = startOfTodayMs() + 1000
    const onSelect = vi.fn()
    const listSessions = vi.fn(
      async () => [{ session_id: 's1', title: 'first', updated_at: now }] as SessionSummary[],
    )
    const transport = createFakeTransport({ listSessions })
    render(
      <AgentPreviewSessionList
        agentId="a"
        activeSessionId={null}
        transport={transport}
        onSelect={onSelect}
      />,
    )
    fireEvent.click(await screen.findByText('first'))
    expect(onSelect).toHaveBeenCalledWith('s1')
  })
})
