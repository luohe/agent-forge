import type { UseAgentSessionResult } from '../hooks/use-agent-session'
import { act, fireEvent, screen, waitFor } from '@testing-library/react'
import { render } from '@/test/console/render'
import { AgentPreviewSessionChat } from '../agent-preview-session-chat'

// PreviewThread's TextPart now renders assistant text through base/markdown,
// which loads via dynamic(ssr:false) — async in tests. Mock it to a synchronous
// div so the message-rendering assertions below stay deterministic.
vi.mock('@/app/components/base/markdown', () => ({
  Markdown: ({ content }: { content: string }) => <div>{String(content)}</div>,
}))

vi.mock('@/context/account-state', async () => {
  const { createAccountStateModuleMock } = await import('@/test/console/state-fixture')
  return createAccountStateModuleMock(() => ({
    userProfile: { avatar_url: '', name: 'User' },
  }))
})

vi.mock('@/app/components/header/account-setting/model-provider-page/hooks', () => ({
  useModelListAndDefaultModel: () => ({ modelList: [], defaultModel: undefined }),
}))

const sessionState = vi.hoisted(() => ({
  current: null as UseAgentSessionResult | null,
}))

const previewThreadMock = vi.hoisted(() => vi.fn())

vi.mock('../preview-thread', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../preview-thread')>()
  return {
    ...actual,
    PreviewThread: (props: React.ComponentProps<typeof actual.PreviewThread>) => {
      previewThreadMock(props)
      return <actual.PreviewThread {...props} />
    },
  }
})

vi.mock('../hooks/use-agent-session', () => ({
  useAgentSession: () => sessionState.current,
}))

// availability 探测走真实 fetch + react-query; 本文件关注面板装配, 一律返回可用。
vi.mock('../use-runtime-availability', () => ({
  useRuntimeAvailability: () => ({ data: { available: true, reason: null } }),
}))

// The session sidebar is exercised in its own concerns; here we only assert the
// panel mounts it and forwards selection to onSessionIdChange (plus the catalog
// revision it is given).
vi.mock('../session-management/session-sidebar', () => ({
  SessionSidebar: (props: {
    activeSessionId: string | null
    catalogRevision?: number
    onSelect: (id: string, draftGroupId?: string | null) => void
  }) => (
    <button type="button" onClick={() => props.onSelect('picked-session')}>
      {`sessions active:${props.activeSessionId ?? 'none'} rev:${props.catalogRevision ?? 0}`}
    </button>
  ),
}))

// The AppEventBus channel is transport-level and unit-tested in
// session-management/__tests__; here we mock the hook so the consumer wiring
// (`session_run_state_changed` / lifecycle → catalogRevision) can be driven by
// hand without opening a real stream (no fetch).
const appEventSink = vi.hoisted(() => {
  const sink: {
    eventHandler: ((event: unknown) => void) | null
    lifecycleHandler: ((signal: unknown) => void) | null
  } = { eventHandler: null, lifecycleHandler: null }
  return {
    sink,
    onEvent: vi.fn((handler: (event: unknown) => void) => {
      sink.eventHandler = handler
      return () => {
        sink.eventHandler = null
      }
    }),
    onLifecycle: vi.fn((handler: (signal: unknown) => void) => {
      sink.lifecycleHandler = handler
      return () => {
        sink.lifecycleHandler = null
      }
    }),
  }
})

vi.mock('../session-management/use-app-runtime-events', () => ({
  useAppRuntimeEvents: () => ({
    onEvent: appEventSink.onEvent,
    onLifecycle: appEventSink.onLifecycle,
    status: 'open',
  }),
}))

function makeSession(overrides: Partial<UseAgentSessionResult> = {}): UseAgentSessionResult {
  return {
    messages: [],
    instanceStatus: 'ready',
    isRunning: false,
    canSend: true,
    error: null,
    systemNotices: [],
    pendingInteractions: [],
    runtimeState: null,
    sendMessage: vi.fn(async () => true),
    stop: vi.fn(),
    respondInteraction: vi.fn(async () => {}),
    setPermissionMode: vi.fn(async () => {}),
    setModel: vi.fn(async () => {}),
    refresh: vi.fn(async () => {}),
    reloadDetail: vi.fn(async () => {}),
    onEvent: vi.fn(),
    ...overrides,
  }
}

describe('AgentPreviewSessionChat', () => {
  beforeEach(() => {
    previewThreadMock.mockClear()
    appEventSink.sink.eventHandler = null
    appEventSink.sink.lifecycleHandler = null
    appEventSink.onEvent.mockClear()
    appEventSink.onLifecycle.mockClear()
  })

  it('mounts the session list and forwards selection to onSessionIdChange', () => {
    sessionState.current = makeSession()
    const onSessionIdChange = vi.fn()
    render(
      <AgentPreviewSessionChat
        agentId="a"
        sessionId="current-session"
        onSessionIdChange={onSessionIdChange}
      />,
    )

    fireEvent.click(screen.getByRole('button', { name: /sessions active:current-session/ }))
    expect(onSessionIdChange).toHaveBeenCalledWith('picked-session')
  })

  it('reloads the session catalog when a run finishes so the running indicator resets', () => {
    sessionState.current = makeSession({ isRunning: false })
    const { rerender } = render(<AgentPreviewSessionChat agentId="a" sessionId="s" />)
    expect(screen.getByRole('button', { name: /rev:0/ })).toBeInTheDocument()

    // A run STARTING does not bump the revision on its own: the send path already
    // reloads the catalog (and the running indicator is the default in flight).
    sessionState.current = makeSession({ isRunning: true })
    rerender(<AgentPreviewSessionChat agentId="a" sessionId="s" />)
    expect(screen.getByRole('button', { name: /rev:0/ })).toBeInTheDocument()

    // A run ENDING must bump the revision so the sidebar reloads the now-idle
    // `run_status` projection instead of leaving the spinner stuck.
    sessionState.current = makeSession({ isRunning: false })
    rerender(<AgentPreviewSessionChat agentId="a" sessionId="s" />)
    expect(screen.getByRole('button', { name: /rev:1/ })).toBeInTheDocument()
  })

  it('bumps the catalog revision when a background run state-change event arrives', () => {
    const reloadDetail = vi.fn(async () => {})
    sessionState.current = makeSession({ reloadDetail })
    render(<AgentPreviewSessionChat agentId="a" sessionId="s" />)
    expect(screen.getByRole('button', { name: /rev:0/ })).toBeInTheDocument()

    // A run finishing in a BACKGROUNDED session emits an app-scoped
    // `session_run_state_changed`; the consumer bumps once so the sidebar
    // re-fetches and clears the stale "running" dot without a user action.
    // The open session also reloads, so a webhook turn missed by the events
    // channel still flips the composer into the executing state.
    act(() => {
      appEventSink.sink.eventHandler?.({ type: 'session_run_state_changed' })
    })
    expect(screen.getByRole('button', { name: /rev:1/ })).toBeInTheDocument()
    expect(reloadDetail).toHaveBeenCalledTimes(1)

    act(() => {
      appEventSink.sink.eventHandler?.({
        type: 'session_run_state_changed',
        session_id: 'other-session',
      })
    })
    expect(screen.getByRole('button', { name: /rev:2/ })).toBeInTheDocument()
    expect(reloadDetail).toHaveBeenCalledTimes(1)
  })

  it('ignores app events that are not session_run_state_changed', () => {
    sessionState.current = makeSession()
    render(<AgentPreviewSessionChat agentId="a" sessionId="s" />)

    act(() => {
      appEventSink.sink.eventHandler?.({ type: 'other' })
    })
    expect(screen.getByRole('button', { name: /rev:0/ })).toBeInTheDocument()
  })

  it('reconciles (bumps) the catalog when the app channel connects', () => {
    sessionState.current = makeSession()
    render(<AgentPreviewSessionChat agentId="a" sessionId="s" />)

    // Subscribe-before-reconcile: the consumer re-derives the view on a channel
    // lifecycle signal so an event that fired before the stream opened is not
    // missed (an idempotent re-fetch, never a missed invalidation).
    act(() => {
      appEventSink.sink.lifecycleHandler?.('connected')
    })
    expect(screen.getByRole('button', { name: /rev:1/ })).toBeInTheDocument()
  })

  it('unmounts and restores the assistant-ui viewport without restarting session state or losing its draft', async () => {
    sessionState.current = makeSession()
    const view = render(<AgentPreviewSessionChat agentId="a" sessionId="current-session" active />)
    const input = screen.getByRole('textbox', { name: 'Message' })
    fireEvent.change(input, { target: { value: 'unsent draft' } })

    view.rerender(
      <AgentPreviewSessionChat agentId="a" sessionId="current-session" active={false} />,
    )

    expect(screen.queryByRole('textbox', { name: 'Message' })).not.toBeInTheDocument()

    view.rerender(<AgentPreviewSessionChat agentId="a" sessionId="current-session" active />)

    expect(screen.getByRole('textbox', { name: 'Message' })).toHaveValue('unsent draft')
    expect(previewThreadMock).toHaveBeenCalledTimes(2)
  })

  it('hides the controlled session sidebar without unmounting it or hiding chat content', () => {
    sessionState.current = makeSession()
    const view = render(
      <AgentPreviewSessionChat agentId="a" sessionId="current-session" agentName="Scout" />,
    )
    const sessionButton = screen.getByRole('button', { name: /sessions active:/ })

    view.rerender(
      <AgentPreviewSessionChat
        agentId="a"
        sessionId="current-session"
        sidebarCollapsed
        agentName="Scout"
      />,
    )

    expect(screen.queryByRole('button', { name: /sessions active:/ })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /sessions active:/, hidden: true })).toBe(
      sessionButton,
    )
    expect(screen.getAllByText('Scout')).not.toHaveLength(0)
  })

  it('renders the unavailable notice with a retry action when degraded', () => {
    const refresh = vi.fn(async () => {})
    sessionState.current = makeSession({ instanceStatus: 'unavailable', canSend: false, refresh })
    render(<AgentPreviewSessionChat agentId="a" sessionId="s" />)

    expect(
      screen.getByText('agentV2.agentDetail.configure.preview.unavailable.title'),
    ).toBeInTheDocument()
    fireEvent.click(
      screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.preview.unavailable.retry',
      }),
    )
    expect(refresh).toHaveBeenCalled()
  })

  it('shows the maintenance notice without a retry action', () => {
    sessionState.current = makeSession({ instanceStatus: 'maintenance', canSend: false })
    render(<AgentPreviewSessionChat agentId="a" sessionId="s" />)

    expect(
      screen.queryByRole('button', {
        name: 'agentV2.agentDetail.configure.preview.unavailable.retry',
      }),
    ).not.toBeInTheDocument()
  })

  it('shows the creating notice while the instance is initializing', () => {
    sessionState.current = makeSession({ instanceStatus: 'initializing', canSend: false })
    render(<AgentPreviewSessionChat agentId="a" sessionId="s" />)

    expect(
      screen.getByText('agentV2.agentDetail.configure.preview.initializing.title'),
    ).toBeInTheDocument()
    // Not degraded: no unavailable retry, and no composer yet (Thread not mounted).
    expect(
      screen.queryByRole('button', {
        name: 'agentV2.agentDetail.configure.preview.unavailable.retry',
      }),
    ).not.toBeInTheDocument()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  })

  it('aggregates task tools and removes their raw tool cards from the thread', async () => {
    sessionState.current = makeSession({
      messages: [
        { id: 'u1', role: 'user', content: 'make a plan' },
        {
          id: 'a1',
          role: 'assistant',
          content: '',
          toolInvocations: [
            {
              toolUseId: 'create-1',
              name: 'TaskCreate',
              args: { subject: 'Implement task card', activeForm: 'Implementing task card' },
              result: 'Task #1 created',
              structuredResult: { task: { id: '1', subject: 'Implement task card' } },
              status: 'done',
            },
          ],
        },
        { id: 'u2', role: 'user', content: 'later message' },
        { id: 'a2', role: 'assistant', content: 'later answer' },
      ],
    })
    render(<AgentPreviewSessionChat agentId="a" sessionId="s" />)

    expect(
      screen.getByRole('region', { name: 'agentV2.agentDetail.configure.preview.taskList.title' }),
    ).toHaveTextContent('Implement task card')
    expect(screen.queryByText('TaskCreate')).not.toBeInTheDocument()
    const taskList = screen.getByRole('region', {
      name: 'agentV2.agentDetail.configure.preview.taskList.title',
    })
    expect(
      taskList.compareDocumentPosition(screen.getByText('later message')) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()
    await waitFor(() =>
      expect(previewThreadMock).toHaveBeenLastCalledWith(
        expect.not.objectContaining({ taskList: expect.anything() }),
      ),
    )
  })

  it('keeps malformed task tool calls as diagnostic fallbacks', () => {
    sessionState.current = makeSession({
      messages: [
        {
          id: 'a1',
          role: 'assistant',
          content: '',
          toolInvocations: [
            {
              toolUseId: 'list-1',
              name: 'TaskList',
              args: {},
              result: 'unrecognized',
              status: 'done',
            },
          ],
        },
      ],
    })
    render(<AgentPreviewSessionChat agentId="a" sessionId="s" />)

    expect(screen.getByText('TaskList')).toBeInTheDocument()
    expect(
      screen.queryByRole('region', {
        name: 'agentV2.agentDetail.configure.preview.taskList.title',
      }),
    ).not.toBeInTheDocument()
  })

  it('renders session messages through the assistant-ui thread', () => {
    sessionState.current = makeSession({
      messages: [
        { id: 'u1', role: 'user', content: 'hi there' },
        { id: 'a1', role: 'assistant', content: 'hello back' },
      ],
    })
    render(<AgentPreviewSessionChat agentId="a" sessionId="s" />)

    expect(screen.getByText('hi there')).toBeInTheDocument()
    expect(screen.getByText('hello back')).toBeInTheDocument()
  })

  it('keeps the mounted assistant-ui thread alive while a rebuilt container initializes', async () => {
    const messages = [
      { id: 'u1', role: 'user' as const, content: 'hi there' },
      { id: 'a1', role: 'assistant' as const, content: 'hello back' },
    ]
    sessionState.current = makeSession({ messages })
    const { rerender } = render(<AgentPreviewSessionChat agentId="a" sessionId="s" />)
    const assistantMessage = screen.getByText('hello back').closest('[data-message-id]')
    expect(assistantMessage).toBeInTheDocument()

    await waitFor(() => expect(previewThreadMock).toHaveBeenCalled())
    sessionState.current = makeSession({
      messages,
      instanceStatus: 'initializing',
      canSend: false,
    })
    rerender(<AgentPreviewSessionChat agentId="a" sessionId="s" />)

    expect(
      screen.getByText('agentV2.agentDetail.configure.preview.initializing.title'),
    ).toBeInTheDocument()
    expect(screen.getByText('hello back')).toBeInTheDocument()
    expect(screen.getByRole('textbox')).toBeDisabled()
    expect(() => fireEvent.mouseEnter(assistantMessage!)).not.toThrow()
  })

  it('keeps the composer present on a ready empty session, alongside the empty state', () => {
    // Regression: the empty state must not hide the whole chat surface, or the
    // user can never send the first message (composer gated behind non-empty
    // history is a dead end). Ready + no messages must still show the input.
    sessionState.current = makeSession({ messages: [] })
    render(<AgentPreviewSessionChat agentId="a" sessionId="s" agentName="Scout" />)

    // The composer input is mounted even on an empty session.
    expect(screen.getByRole('textbox')).toBeInTheDocument()
    // The welcome/empty state rides along (the sparkle prompt is unique to it;
    // the agent name now also appears in the right-pane top bar).
    expect(
      screen.getByText('agentV2.agentDetail.configure.preview.empty.prompt'),
    ).toBeInTheDocument()
  })

  it('shows a Claude-style sparkle prompt on the empty state', () => {
    sessionState.current = makeSession({ messages: [] })
    render(<AgentPreviewSessionChat agentId="a" sessionId="s" agentName="Scout" />)

    expect(
      screen.getByText('agentV2.agentDetail.configure.preview.empty.prompt'),
    ).toBeInTheDocument()
    expect(document.querySelector('.i-ri-sparkling-fill')).toBeInTheDocument()
  })

  it('uses fixed English placeholders for idle and running states', () => {
    sessionState.current = makeSession({ isRunning: false })
    const { rerender } = render(<AgentPreviewSessionChat agentId="a" sessionId="s" />)

    expect(previewThreadMock).toHaveBeenLastCalledWith(
      expect.objectContaining({ inputPlaceholder: 'Message…' }),
    )

    sessionState.current = makeSession({ isRunning: true })
    rerender(<AgentPreviewSessionChat agentId="a" sessionId="s" />)
    expect(previewThreadMock).toHaveBeenLastCalledWith(
      expect.objectContaining({ inputPlaceholder: 'Queue another message…' }),
    )
  })

  it('shows configured model, effort, and session permission as read-only metadata', () => {
    sessionState.current = makeSession({
      systemNotices: [{ id: 'init-1', type: 'init', data: { permissionMode: 'plan' } }],
    })
    render(
      <AgentPreviewSessionChat
        agentId="a"
        sessionId="s"
        agentSoulConfig={{
          model: {
            model: 'claude-sonnet-4-5',
            model_provider: 'anthropic',
            plugin_id: 'anthropic',
          },
          sdk: { effort: 'high', permission_mode: 'acceptEdits' },
        }}
      />,
    )

    expect(previewThreadMock).toHaveBeenLastCalledWith(
      expect.objectContaining({
        modelLabel: 'claude-sonnet-4-5',
        effortLabel: 'High',
        permissionLabel: 'Plan',
      }),
    )
  })

  it('hides runtime metadata when no reliable value exists', () => {
    sessionState.current = makeSession()
    render(<AgentPreviewSessionChat agentId="a" sessionId="s" />)

    expect(previewThreadMock).toHaveBeenLastCalledWith(
      expect.objectContaining({
        modelLabel: undefined,
        effortLabel: undefined,
        permissionLabel: undefined,
      }),
    )
  })

  it('shows a knowledge notice in the header banner', () => {
    sessionState.current = makeSession({
      systemNotices: [{ id: 'knowledge-1', type: 'knowledge_ready', data: { status: 'ready' } }],
    })
    render(<AgentPreviewSessionChat agentId="a" sessionId="s" />)

    expect(
      screen.getByText('agentV2.agentDetail.configure.preview.knowledge.ready'),
    ).toBeInTheDocument()
  })

  it('auto-dismisses a system notice from the header banner after a short delay', async () => {
    vi.useFakeTimers()
    try {
      sessionState.current = makeSession({
        systemNotices: [{ id: 'notice-1', type: 'rate_limit', data: { summary: 'Slow down' } }],
      })
      render(<AgentPreviewSessionChat agentId="a" sessionId="s" />)

      // Visible on first render...
      expect(screen.getByText('Rate Limit: Slow down')).toBeInTheDocument()

      // ...and gone once its dismiss timer fires.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(6000)
      })
      expect(screen.queryByText('Rate Limit: Slow down')).not.toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  })

  it('submits a running-turn message directly through the session transport', async () => {
    const sendMessage = vi.fn(async () => true)
    sessionState.current = makeSession({ isRunning: true, sendMessage })
    render(<AgentPreviewSessionChat agentId="a" sessionId="s" />)

    const props = previewThreadMock.mock.lastCall?.[0] as {
      onSubmit?: (message: string) => Promise<void>
    }
    await props.onSubmit?.('next turn')

    expect(sendMessage).toHaveBeenCalledWith({ text: 'next turn', attachments: [], uploadIds: [] })
  })

  it('prevents duplicate stops and clears the pending state after stop settles', async () => {
    let resolveStop: (() => void) | undefined
    const stop = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          resolveStop = resolve
        }),
    )
    sessionState.current = makeSession({ isRunning: true, stop })
    render(<AgentPreviewSessionChat agentId="a" sessionId="s" />)

    const firstProps = previewThreadMock.mock.lastCall?.[0] as {
      onStop?: () => Promise<void>
    }
    const firstStop = firstProps.onStop?.()
    await waitFor(() => {
      expect(previewThreadMock.mock.lastCall?.[0]).toEqual(
        expect.objectContaining({ stopPending: true }),
      )
    })

    const pendingProps = previewThreadMock.mock.lastCall?.[0] as {
      onStop?: () => Promise<void>
    }
    await pendingProps.onStop?.()
    expect(stop).toHaveBeenCalledTimes(1)

    resolveStop?.()
    await firstStop
    await waitFor(() => {
      expect(previewThreadMock.mock.lastCall?.[0]).toEqual(
        expect.objectContaining({ stopPending: false }),
      )
    })
  })

  it('does not carry stop pending state into another session', async () => {
    let resolveFirstStop: (() => void) | undefined
    const firstStop = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          resolveFirstStop = resolve
        }),
    )
    sessionState.current = makeSession({ isRunning: true, stop: firstStop })
    const { rerender } = render(<AgentPreviewSessionChat agentId="a" sessionId="session-a" />)
    const firstProps = previewThreadMock.mock.lastCall?.[0] as {
      onStop?: () => Promise<void>
    }
    const firstRequest = firstProps.onStop?.()
    await waitFor(() => {
      expect(previewThreadMock.mock.lastCall?.[0]).toEqual(
        expect.objectContaining({ stopPending: true }),
      )
    })

    const secondStop = vi.fn(async () => {})
    sessionState.current = makeSession({ isRunning: true, stop: secondStop })
    rerender(<AgentPreviewSessionChat agentId="a" sessionId="session-b" />)
    const secondProps = previewThreadMock.mock.lastCall?.[0] as {
      onStop?: () => Promise<void>
    }
    expect(secondProps).toEqual(expect.objectContaining({ stopPending: false }))
    await secondProps.onStop?.()
    expect(secondStop).toHaveBeenCalledTimes(1)

    resolveFirstStop?.()
    await firstRequest
  })
})
