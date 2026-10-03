import type { SessionStreamEvent } from '../session-stream-adapter'
import type {
  ProjectedMessage,
  SendMessageArgs,
  SessionSummary,
  SessionTransport,
  SubscribeEventsArgs,
} from '../session-transport'
import { act, renderHook, waitFor } from '@testing-library/react'
import { useAgentSession } from '../hooks/use-agent-session'
import { SendMessageError } from '../session-transport'

function evt(
  overrides: Partial<SessionStreamEvent> & { event: SessionStreamEvent['event'] },
): SessionStreamEvent {
  return {
    event: overrides.event,
    sessionId: overrides.sessionId ?? 's',
    sdkSessionId: overrides.sdkSessionId ?? null,
    runId: 'runId' in overrides ? (overrides.runId ?? null) : 'r1',
    sequence: overrides.sequence ?? 0,
    sdkUuid: overrides.sdkUuid ?? null,
    code: overrides.code,
    answer: overrides.answer,
    thinking: overrides.thinking,
    clientMessageId: overrides.clientMessageId,
    userMessageUuid: overrides.userMessageUuid,
    tool: overrides.tool,
    messageId: overrides.messageId ?? null,
    parentToolUseId: overrides.parentToolUseId ?? null,
    systemType: overrides.systemType,
    systemData: overrides.systemData,
    runtimeState: overrides.runtimeState,
    interaction: overrides.interaction,
    interactionResolved: overrides.interactionResolved,
    neutral: overrides.neutral ?? false,
    raw: overrides.raw ?? {},
  }
}

type Captured = {
  // Callbacks the hook registered via subscribeEvents — the single events
  // channel. Tests drive the session by invoking captured.onEvent.
  onEvent: (e: SessionStreamEvent) => void
  onError: (code: string, httpStatus?: number) => void
  onDone: () => void
  // The last injected message body (sendMessage), for send assertions.
  sent: SendMessageArgs | null
}

function createFakeTransport(overrides: Partial<SessionTransport> = {}): {
  transport: SessionTransport
  captured: Captured
  abort: ReturnType<typeof vi.fn>
} {
  const captured: Captured = {
    onEvent: () => {},
    onError: () => {},
    onDone: () => {},
    sent: null,
  }
  const abort = vi.fn()
  const transport: SessionTransport = {
    sendMessage: vi.fn(async (args: SendMessageArgs) => {
      captured.sent = args
    }),
    subscribeEvents: vi.fn((args: SubscribeEventsArgs) => {
      captured.onEvent = args.onEvent
      captured.onError = args.onError
      captured.onDone = args.onDone
      return { abort }
    }),
    createSession: vi.fn(async () => ({ sessionId: 'server-session-1' })),
    listSessions: vi.fn(async () => [] as SessionSummary[]),
    getSession: vi.fn(async () => ({
      instanceStatus: 'ready',
      messages: [] as ProjectedMessage[],
    })),
    stop: vi.fn(async () => {}),
    respondInteraction: vi.fn(async () => {}),
    setPermissionMode: vi.fn(async () => {}),
    setModel: vi.fn(async () => {}),
    uploadFile: vi.fn(async () => ({ path: 'workspace/uploads/f', name: 'f' })),
    ...overrides,
  }
  return { transport, captured, abort }
}

describe('useAgentSession', () => {
  it('optimistically inserts the user message on send and stays sendable while running', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await act(async () => {
      await result.current.sendMessage({ text: 'hi', attachments: [], uploadIds: [] })
    })
    expect(result.current.messages.at(-1)).toMatchObject({ role: 'user', content: 'hi' })

    act(() => captured.onEvent(evt({ event: 'message_accepted', sequence: 0 })))
    // message_accepted must not append an assistant placeholder: the last item
    // stays the user message until the first `message` delta arrives.
    expect(result.current.messages.at(-1)).toMatchObject({ role: 'user', content: 'hi' })
    expect(result.current.isRunning).toBe(true)
    expect(result.current.canSend).toBe(true)
  })

  it('shows a thinking-only fragment before any answer text arrives', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await act(async () => {
      await result.current.sendMessage({ text: 'hi', attachments: [], uploadIds: [] })
    })
    act(() => {
      captured.onEvent(evt({ event: 'message_accepted', sequence: 0 }))
      captured.onEvent(evt({ event: 'thinking', sequence: 1, messageId: 'm1', thinking: 'plan' }))
    })
    expect(result.current.messages.at(-1)).toMatchObject({
      id: 'm1',
      role: 'assistant',
      content: '',
      thinking: 'plan',
    })
  })

  it('replaces the optimistic client id with the committed SDK user UUID', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await act(async () => {
      await result.current.sendMessage({ text: 'hi', attachments: [], uploadIds: [] })
    })
    const clientMessageId = result.current.messages[0]!.clientMessageId!

    act(() =>
      captured.onEvent(
        evt({ event: 'message_committed', clientMessageId, userMessageUuid: 'sdk-user-uuid' }),
      ),
    )
    expect(result.current.messages[0]).toMatchObject({
      id: 'sdk-user-uuid',
      clientMessageId,
      status: 'done',
    })
  })

  it('reconnects the events channel after an onError (cold-start 409 must not kill it)', () => {
    vi.useFakeTimers()
    try {
      const { transport, captured } = createFakeTransport()
      renderHook(() => useAgentSession({ sessionId: 's', transport }))
      // Initial subscription.
      expect((transport.subscribeEvents as ReturnType<typeof vi.fn>).mock.calls.length).toBe(1)
      // Events channel errors (e.g. 409 while the container is still starting).
      act(() => captured.onError('app_instance_unavailable', 409))
      // After the backoff it must resubscribe — otherwise a message injected once
      // the container is ready would produce no visible reply.
      act(() => {
        vi.advanceTimersByTime(2000)
      })
      expect(
        (transport.subscribeEvents as ReturnType<typeof vi.fn>).mock.calls.length,
      ).toBeGreaterThanOrEqual(2)
    } finally {
      vi.useRealTimers()
    }
  })

  it('shows initializing immediately and drives readiness without polling', () => {
    vi.useFakeTimers()
    try {
      const setInterval = vi.spyOn(globalThis, 'setInterval')
      const { transport } = createFakeTransport()
      const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
      expect(result.current.instanceStatus).toBe('initializing')
      expect(setInterval).not.toHaveBeenCalled()
    } finally {
      vi.useRealTimers()
    }
  })

  it('preserves an initial runtime state that arrives before history hydration', async () => {
    let resolveSession:
      | ((value: { instanceStatus: string; messages: ProjectedMessage[] }) => void)
      | undefined
    const getSession = vi.fn(
      () =>
        new Promise<{ instanceStatus: string; messages: ProjectedMessage[] }>((resolve) => {
          resolveSession = resolve
        }),
    )
    const { transport, captured } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    act(() =>
      captured.onEvent(
        evt({
          event: 'runtime_state',
          runId: null,
          runtimeState: {
            model: 'claude-sonnet-5',
            permissionMode: 'default',
            availablePermissionModes: ['default', 'acceptEdits'],
            availableModels: [],
          },
        }),
      ),
    )
    expect(result.current.runtimeState?.permissionMode).toBe('default')

    await act(async () => {
      resolveSession?.({ instanceStatus: 'ready', messages: [] })
    })
    expect(result.current.runtimeState?.permissionMode).toBe('default')
  })

  it('maps a ready instance status value from the probe (not through the fault codes)', async () => {
    // Regression: getSession returns the raw status *value* ("ready"), which must
    // map to ready — not fall through a fault-code table and mis-resolve.
    const { transport } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(result.current.instanceStatus).toBe('ready'))
    expect(result.current.canSend).toBe(true)
  })

  it('stays initializing and cannot send while the probe reports initializing', async () => {
    const getSession = vi.fn(async () => ({
      instanceStatus: 'initializing',
      messages: [] as ProjectedMessage[],
    }))
    const { transport } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(getSession).toHaveBeenCalled())
    expect(result.current.instanceStatus).toBe('initializing')
    // Composer is closed until the instance is ready.
    expect(result.current.canSend).toBe(false)
  })

  it('polls while initializing and flips to ready once the instance is provisioned', async () => {
    let call = 0
    const getSession = vi.fn(async () => {
      call += 1
      return {
        instanceStatus: call >= 2 ? 'ready' : 'initializing',
        messages: [] as ProjectedMessage[],
      }
    })
    const { transport } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    // First probe: initializing (starts polling). A later poll sees ready.
    await waitFor(() => expect(result.current.instanceStatus).toBe('ready'), { timeout: 5000 })
    expect(getSession.mock.calls.length).toBeGreaterThanOrEqual(2)
  })

  it('accumulates multi-turn history without letting a new run overwrite prior turns', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await act(async () => {
      await result.current.sendMessage({ text: 'first', attachments: [], uploadIds: [] })
    })
    act(() => {
      captured.onEvent(evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }))
      captured.onEvent(evt({ event: 'message', sequence: 1, runId: 'r1', answer: 'A' }))
      captured.onEvent(evt({ event: 'message', sequence: 2, runId: 'r1', answer: '2' }))
      captured.onEvent(evt({ event: 'message_end', sequence: 3, runId: 'r1', code: 'completed' }))
    })
    expect(result.current.messages).toMatchObject([
      { role: 'user', content: 'first' },
      { role: 'assistant', content: 'A2' },
    ])

    await act(async () => {
      await result.current.sendMessage({ text: 'second', attachments: [], uploadIds: [] })
    })
    act(() => {
      // A fresh run resets the reducer's `answer`, but the固化 first turn must stand.
      captured.onEvent(evt({ event: 'message_accepted', sequence: 4, runId: 'r2' }))
      captured.onEvent(evt({ event: 'message', sequence: 5, runId: 'r2', answer: 'B' }))
      captured.onEvent(evt({ event: 'message_end', sequence: 6, runId: 'r2', code: 'completed' }))
    })
    expect(result.current.messages).toMatchObject([
      { role: 'user', content: 'first' },
      { role: 'assistant', content: 'A2' },
      { role: 'user', content: 'second' },
      { role: 'assistant', content: 'B' },
    ])
  })

  it('inserts the first Assistant fragment before a user message queued after run acceptance', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await act(async () => {
      await result.current.sendMessage({ text: 'first', attachments: [], uploadIds: [] })
    })
    const firstClientMessageId = result.current.messages[0]!.clientMessageId
    act(() => {
      captured.onEvent(
        evt({
          event: 'message_accepted',
          sequence: 0,
          runId: 'r1',
          clientMessageId: firstClientMessageId,
        }),
      )
    })
    await act(async () => {
      await result.current.sendMessage({ text: 'second', attachments: [], uploadIds: [] })
    })
    act(() => {
      captured.onEvent(
        evt({
          event: 'message',
          sequence: 1,
          runId: 'r1',
          messageId: 'm1',
          answer: 'still running',
        }),
      )
    })

    expect(result.current.messages).toMatchObject([
      { role: 'user', content: 'first' },
      { role: 'assistant', content: 'still running', status: 'streaming' },
      { role: 'user', content: 'second' },
    ])
  })

  it('drops an absorbed mid-turn user message so the live list matches the transcript', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await act(async () => {
      await result.current.sendMessage({ text: 'first', attachments: [], uploadIds: [] })
    })
    const firstClientMessageId = result.current.messages[0]!.clientMessageId
    act(() => {
      captured.onEvent(
        evt({
          event: 'message_accepted',
          sequence: 0,
          runId: 'r1',
          clientMessageId: firstClientMessageId,
        }),
      )
      captured.onEvent(
        evt({
          event: 'message',
          sequence: 1,
          runId: 'r1',
          messageId: 'm1',
          answer: 'listing files…',
        }),
      )
    })
    await act(async () => {
      await result.current.sendMessage({ text: 'read hello.js', attachments: [], uploadIds: [] })
    })
    const secondClientMessageId = result.current.messages.at(-1)!.clientMessageId
    act(() => {
      captured.onEvent(
        evt({
          event: 'message_accepted',
          sequence: 0,
          runId: 'r2',
          clientMessageId: secondClientMessageId,
        }),
      )
      captured.onEvent(
        evt({
          event: 'message',
          sequence: 2,
          runId: 'r1',
          messageId: 'm1',
          answer: ' hello.js contents',
        }),
      )
    })
    expect(result.current.messages).toMatchObject([
      { role: 'user', content: 'first' },
      { role: 'assistant', content: 'listing files… hello.js contents' },
      { role: 'user', content: 'read hello.js' },
    ])

    act(() => {
      captured.onEvent(
        evt({
          event: 'message_end',
          sequence: 1,
          runId: 'r2',
          code: 'completed',
          raw: { absorbed_mid_turn: true },
        }),
      )
    })

    expect(result.current.messages).toMatchObject([
      { role: 'user', content: 'first' },
      { role: 'assistant', content: 'listing files… hello.js contents' },
    ])
    expect(result.current.messages.some((item) => item.content === 'read hello.js')).toBe(false)
    expect(result.current.isRunning).toBe(true)
  })

  it('preserves message_id order for multiple Assistant messages in one run', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await act(async () => {
      await result.current.sendMessage({ text: 'start task', attachments: [], uploadIds: [] })
    })
    const clientMessageId = result.current.messages[0]!.clientMessageId
    act(() => {
      captured.onEvent(
        evt({
          event: 'message_accepted',
          sequence: 0,
          runId: 'r1',
          clientMessageId,
        }),
      )
      captured.onEvent(
        evt({
          event: 'message',
          sequence: 1,
          runId: 'r1',
          messageId: 'm1',
          answer: 'Preparing command',
        }),
      )
      captured.onEvent(
        evt({
          event: 'agent_thought',
          sequence: 2,
          runId: 'r1',
          messageId: 'm1',
          tool: { kind: 'tool_use', toolUseId: 'bash-1', name: 'Bash', input: {} },
        }),
      )
      captured.onEvent(
        evt({
          event: 'message',
          sequence: 3,
          runId: 'r1',
          messageId: 'm2',
          answer: 'Task started',
        }),
      )
    })

    expect(result.current.messages).toMatchObject([
      { role: 'user', content: 'start task' },
      { id: 'm1', role: 'assistant', content: 'Preparing command' },
      { id: 'm2', role: 'assistant', content: 'Task started' },
    ])
  })

  it('keeps the first run streaming when a second run is accepted and commits terminals FIFO', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await act(async () => {
      await result.current.sendMessage({ text: 'first', attachments: [], uploadIds: [] })
      await result.current.sendMessage({ text: 'second', attachments: [], uploadIds: [] })
    })
    act(() => {
      captured.onEvent(evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }))
      captured.onEvent(evt({ event: 'message', sequence: 1, runId: 'r1', answer: 'first' }))
      captured.onEvent(evt({ event: 'message_accepted', sequence: 0, runId: 'r2' }))
      captured.onEvent(evt({ event: 'message', sequence: 2, runId: 'r1', answer: ' answer' }))
    })

    expect(result.current.messages.at(-1)).toMatchObject({
      role: 'assistant',
      content: 'first answer',
      status: 'streaming',
    })

    act(() => {
      captured.onEvent(evt({ event: 'message_end', sequence: 3, runId: 'r1', code: 'completed' }))
      captured.onEvent(evt({ event: 'message', sequence: 1, runId: 'r2', answer: 'second answer' }))
      captured.onEvent(evt({ event: 'message_end', sequence: 2, runId: 'r2', code: 'completed' }))
    })

    expect(result.current.messages.filter((message) => message.role === 'assistant')).toMatchObject(
      [
        { content: 'first answer', status: 'done' },
        { content: 'second answer', status: 'done' },
      ],
    )
    expect(result.current.isRunning).toBe(false)
  })

  it('commits a stopped run and continues with the next accepted run', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    act(() => {
      captured.onEvent(evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }))
      captured.onEvent(evt({ event: 'message', sequence: 1, runId: 'r1', answer: 'partial' }))
      captured.onEvent(evt({ event: 'message_accepted', sequence: 0, runId: 'r2' }))
      captured.onEvent(
        evt({ event: 'error', sequence: 2, runId: 'r1', code: 'agent_stopped', neutral: true }),
      )
      captured.onEvent(evt({ event: 'message', sequence: 1, runId: 'r2', answer: 'next' }))
    })

    expect(result.current.messages.filter((message) => message.role === 'assistant')).toMatchObject(
      [
        { content: 'partial', status: 'done' },
        { content: 'next', status: 'streaming' },
      ],
    )
    expect(result.current.isRunning).toBe(true)
  })

  it('surfaces tool invocations on the streaming turn even before any answer text', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await act(async () => {
      await result.current.sendMessage({ text: 'read a file', attachments: [], uploadIds: [] })
    })
    act(() => {
      captured.onEvent(evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }))
      // The tool call arrives before any answer delta: the streaming assistant
      // turn must still appear so a running tool is visible while it works.
      captured.onEvent(
        evt({
          event: 'agent_thought',
          sequence: 1,
          runId: 'r1',
          tool: { kind: 'tool_use', toolUseId: 'tu-1', name: 'Read', input: { file_path: '/x' } },
        }),
      )
    })
    const streaming = result.current.messages.at(-1)
    expect(streaming).toMatchObject({ role: 'assistant', status: 'streaming' })
    expect(streaming?.toolInvocations).toEqual([
      { toolUseId: 'tu-1', name: 'Read', args: { file_path: '/x' }, status: 'running' },
    ])
  })

  it('appends a refreshed continuation onto the same assistant message and keeps its tool', async () => {
    const getSession = vi.fn(async () => ({
      instanceStatus: 'ready' as const,
      messages: [
        {
          id: 'msg-1',
          role: 'assistant',
          content: 'Hello',
          tool_events: [{ tool_use_id: 'edit-1', name: 'Edit', args: { file_path: 'hello.js' } }],
          attachments: [
            {
              block_index: 0,
              kind: 'image' as const,
              name: 'a.png',
              media_type: 'image/png',
              size: 1,
              previewable: true,
              downloadable: true,
            },
          ],
        },
      ] as ProjectedMessage[],
    }))
    const { transport, captured } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(result.current.messages[0]?.content).toBe('Hello'))

    act(() => {
      captured.onEvent(
        evt({ event: 'message', sequence: 1, runId: 'r1', messageId: 'msg-1', answer: ' world' }),
      )
    })
    expect(result.current.messages[0]).toMatchObject({
      id: 'msg-1',
      content: 'Hello world',
      status: 'streaming',
    })
    expect(result.current.messages[0]?.toolInvocations?.[0]).toMatchObject({
      toolUseId: 'edit-1',
      status: 'running',
    })
    expect(result.current.messages[0]?.attachments).toHaveLength(1)

    act(() => {
      captured.onEvent(
        evt({ event: 'message', sequence: 2, runId: 'r1', messageId: 'msg-1', answer: '!' }),
      )
    })
    expect(result.current.messages).toHaveLength(1)
    expect(result.current.messages[0]?.content).toBe('Hello world!')
  })

  it('nests subagent output under the hydrated parent tool', async () => {
    const getSession = vi.fn(async () => ({
      instanceStatus: 'ready' as const,
      messages: [
        {
          id: 'msg-task',
          role: 'assistant',
          content: '',
          tool_events: [{ tool_use_id: 'task-1', name: 'Task', args: {} }],
        },
      ] as ProjectedMessage[],
    }))
    const { transport, captured } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() =>
      expect(result.current.messages[0]?.toolInvocations?.[0]?.toolUseId).toBe('task-1'),
    )

    act(() => {
      captured.onEvent(
        evt({
          event: 'message',
          sequence: 1,
          runId: 'r1',
          messageId: 'msg-child',
          parentToolUseId: 'task-1',
          answer: 'sub says hi',
        }),
      )
      captured.onEvent(
        evt({
          event: 'agent_thought',
          sequence: 2,
          runId: 'r1',
          messageId: 'msg-child-tool',
          parentToolUseId: 'task-1',
          tool: {
            kind: 'tool_use',
            toolUseId: 'sub-read',
            name: 'Read',
            input: { file_path: '/x' },
          },
        }),
      )
    })

    expect(result.current.messages).toHaveLength(1)
    expect(result.current.messages[0]?.toolInvocations?.[0]).toMatchObject({
      toolUseId: 'task-1',
      childText: 'sub says hi',
      children: [{ toolUseId: 'sub-read', name: 'Read', status: 'running' }],
    })
    expect(
      result.current.messages[0]?.toolInvocations?.some((tool) => tool.toolUseId === 'sub-read'),
    ).toBe(false)
  })

  it('keeps a child tool visible when its parent is not in history', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(result.current.instanceStatus).toBe('ready'))

    act(() => {
      captured.onEvent(
        evt({
          event: 'agent_thought',
          sequence: 1,
          runId: 'r1',
          messageId: 'msg-child-tool',
          parentToolUseId: 'task-missing',
          tool: {
            kind: 'tool_use',
            toolUseId: 'sub-read',
            name: 'Read',
            input: { file_path: '/x' },
          },
        }),
      )
    })

    expect(result.current.messages.at(-1)?.toolInvocations).toEqual([
      { toolUseId: 'sub-read', name: 'Read', args: { file_path: '/x' }, status: 'running' },
    ])
  })

  it('closes a hydrated running tool when its result arrives after refresh', async () => {
    const getSession = vi.fn(async () => ({
      instanceStatus: 'ready' as const,
      messages: [
        {
          id: 'msg-edit',
          role: 'assistant',
          content: 'editing',
          tool_events: [{ tool_use_id: 'edit-1', name: 'Edit', args: { file_path: 'hello.js' } }],
        },
      ] as ProjectedMessage[],
    }))
    const { transport, captured } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() =>
      expect(result.current.messages[0]?.toolInvocations?.[0]?.status).toBe('running'),
    )

    act(() => {
      captured.onEvent(
        evt({
          event: 'interaction_required',
          runId: 'r1',
          sequence: 40,
          interaction: {
            requestId: 'ir-1',
            kind: 'tool_permission',
            takeoverPrincipal: null,
            configFingerprint: 'cf',
            payload: { tool_name: 'Edit' },
          },
        }),
      )
      captured.onEvent(
        evt({
          event: 'agent_thought',
          sequence: 41,
          runId: 'r1',
          messageId: null,
          tool: { kind: 'tool_result', toolUseId: 'edit-1', resultContent: 'ok', isError: false },
        }),
      )
      captured.onEvent(
        evt({
          event: 'message',
          sequence: 42,
          runId: 'r1',
          messageId: 'msg-after',
          answer: 'done editing',
        }),
      )
    })

    expect(
      result.current.messages.find((message) => message.id === 'msg-edit')?.toolInvocations?.[0],
    ).toMatchObject({
      toolUseId: 'edit-1',
      name: 'Edit',
      status: 'done',
      result: 'ok',
    })
    expect(result.current.messages.some((message) => message.content === 'done editing')).toBe(true)
  })

  it('freezes tool invocations into the finished turn so they persist after the run ends', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await act(async () => {
      await result.current.sendMessage({ text: 'go', attachments: [], uploadIds: [] })
    })
    act(() => {
      captured.onEvent(evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }))
      captured.onEvent(
        evt({
          event: 'agent_thought',
          sequence: 1,
          runId: 'r1',
          tool: { kind: 'tool_use', toolUseId: 'tu-1', name: 'Read', input: {} },
        }),
      )
      captured.onEvent(
        evt({
          event: 'agent_thought',
          sequence: 2,
          runId: 'r1',
          tool: { kind: 'tool_result', toolUseId: 'tu-1', resultContent: 'ok', isError: false },
        }),
      )
      captured.onEvent(evt({ event: 'message', sequence: 3, runId: 'r1', answer: 'done' }))
      captured.onEvent(evt({ event: 'message_end', sequence: 4, runId: 'r1', code: 'completed' }))
    })
    const finished = result.current.messages.at(-1)
    expect(finished).toMatchObject({ role: 'assistant', content: 'done', status: 'done' })
    expect(finished?.toolInvocations).toEqual([
      { toolUseId: 'tu-1', name: 'Read', args: {}, result: 'ok', isError: false, status: 'done' },
    ])
  })

  it('stops the run neutrally on agent_stopped, keeping the partial answer', async () => {
    const { transport, captured, abort } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await act(async () => {
      await result.current.sendMessage({ text: 'hi', attachments: [], uploadIds: [] })
    })
    act(() => {
      captured.onEvent(evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }))
      captured.onEvent(evt({ event: 'message', sequence: 1, runId: 'r1', answer: 'partial' }))
    })
    act(() => result.current.stop())

    // Stop must NOT abort the SSE stream: the backend's interrupt sends an
    // `agent_stopped` terminal frame back over that same live stream, and the
    // run state resets when it arrives. Aborting the stream here would drop that
    // frame, stranding isRunning=true forever (the composer never re-enables).
    expect(abort).not.toHaveBeenCalled()
    expect(transport.stop).toHaveBeenCalled()

    act(() =>
      captured.onEvent(
        evt({ event: 'error', sequence: 2, runId: 'r1', code: 'agent_stopped', neutral: true }),
      ),
    )
    expect(result.current.isRunning).toBe(false)
    expect(result.current.error).toBeNull()
    expect(result.current.messages.at(-1)).toMatchObject({ role: 'assistant', content: 'partial' })
  })

  it('surfaces a non-neutral error and marks the turn errored', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await act(async () => {
      await result.current.sendMessage({ text: 'hi', attachments: [], uploadIds: [] })
    })
    act(() => {
      captured.onEvent(evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }))
      captured.onEvent(evt({ event: 'message', sequence: 1, runId: 'r1', answer: 'oops' }))
      captured.onEvent(
        evt({ event: 'error', sequence: 2, runId: 'r1', code: 'internal_error', neutral: false }),
      )
    })
    expect(result.current.error).toBe('internal_error')
    expect(result.current.isRunning).toBe(false)
    expect(result.current.messages.at(-1)).toMatchObject({ role: 'assistant', status: 'error' })
  })

  it('degrades to unavailable when the instance probe returns a 409', async () => {
    const getSession = vi.fn(async () => {
      const err = new Error('conflict') as Error & { status?: number; code?: string }
      err.status = 409
      err.code = 'app_instance_unavailable'
      throw err
    })
    const { transport } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await waitFor(() => expect(result.current.instanceStatus).toBe('unavailable'))
    expect(result.current.canSend).toBe(false)
  })

  it('degrades to maintenance when the instance probe reports maintenance', async () => {
    const getSession = vi.fn(async () => {
      const err = new Error('maintenance') as Error & { status?: number; code?: string }
      err.status = 409
      err.code = 'app_instance_maintenance'
      throw err
    })
    const { transport } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await waitFor(() => expect(result.current.instanceStatus).toBe('maintenance'))
    expect(result.current.canSend).toBe(false)
  })

  it('does not crash and keeps history when the stream errors as unavailable (backend not wired)', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await act(async () => {
      await result.current.sendMessage({ text: 'hi', attachments: [], uploadIds: [] })
    })
    act(() => captured.onError('unavailable', 500))

    expect(result.current.instanceStatus).toBe('unavailable')
    // The optimistic user message is retained; no throw / no white-screen.
    expect(result.current.messages.at(0)).toMatchObject({ role: 'user', content: 'hi' })
  })

  it('marks the current turn errored on a stream read error but keeps history sendable', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await act(async () => {
      await result.current.sendMessage({ text: 'hi', attachments: [], uploadIds: [] })
    })
    act(() => {
      captured.onEvent(evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }))
      captured.onEvent(evt({ event: 'message', sequence: 1, runId: 'r1', answer: 'half' }))
      captured.onError('stream_read_error')
    })

    expect(result.current.messages.at(-1)).toMatchObject({ role: 'assistant', status: 'error' })
    expect(result.current.messages.at(0)).toMatchObject({ role: 'user', content: 'hi' })
    // A read error is not a global failure; the session stays usable.
    expect(result.current.instanceStatus).not.toBe('unavailable')
  })

  it('does not duplicate the last finished turn when the stream errors with no run in flight', async () => {
    // Regression: saving config rebuilds the container, which drops the events
    // SSE. If the previous run already reached message_end, its text still lives
    // in runState.answer (message_end only clears isRunning/currentRunId). A
    // stream error must NOT re-commit that already-frozen answer as a new turn —
    // that made every config save re-render the last reply once more.
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await act(async () => {
      await result.current.sendMessage({ text: 'hi', attachments: [], uploadIds: [] })
    })
    act(() => {
      captured.onEvent(evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }))
      captured.onEvent(evt({ event: 'message', sequence: 1, runId: 'r1', answer: 'done reply' }))
      captured.onEvent(evt({ event: 'message_end', sequence: 2, runId: 'r1', code: 'completed' }))
    })
    // One user + one assistant turn, both finished.
    expect(result.current.messages).toMatchObject([
      { role: 'user', content: 'hi' },
      { role: 'assistant', content: 'done reply' },
    ])

    // Container rebuild on config save drops the stream (no run in flight).
    act(() => captured.onError('stream_read_error'))

    // The finished assistant turn must appear exactly once — not re-committed.
    expect(result.current.messages).toMatchObject([
      { role: 'user', content: 'hi' },
      { role: 'assistant', content: 'done reply' },
    ])
    expect(result.current.messages.filter((m) => m.role === 'assistant')).toHaveLength(1)
  })

  it('ignores duplicate or stale sequence events', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await act(async () => {
      await result.current.sendMessage({ text: 'hi', attachments: [], uploadIds: [] })
    })
    act(() => {
      captured.onEvent(evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }))
      captured.onEvent(evt({ event: 'message', sequence: 1, runId: 'r1', answer: 'X' }))
      captured.onEvent(evt({ event: 'message', sequence: 1, runId: 'r1', answer: 'DUP' }))
      captured.onEvent(evt({ event: 'message', sequence: 0, runId: 'r1', answer: 'STALE' }))
    })
    expect(result.current.messages.at(-1)).toMatchObject({ role: 'assistant', content: 'X' })
  })

  it.each([
    'task_started',
    'task_progress',
    'task_updated',
    'task_notification',
    'background_tasks_changed',
    'status',
  ])('does not surface %s as a user-visible system notice', async (systemType) => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(result.current.instanceStatus).toBe('ready'))

    act(() => {
      captured.onEvent(
        evt({ event: 'system', runId: null, systemType, systemData: { task_id: 't1' } }),
      )
    })

    expect(result.current.systemNotices).toEqual([])
  })

  it('still surfaces non-background system notices', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(result.current.instanceStatus).toBe('ready'))

    act(() => {
      captured.onEvent(
        evt({
          event: 'system',
          runId: null,
          systemType: 'rate_limit',
          systemData: { retry_after: 1 },
        }),
      )
    })

    expect(result.current.systemNotices).toMatchObject([
      { type: 'rate_limit', data: { retry_after: 1 } },
    ])
  })

  it('keeps a runless background continuation separate from the prior Bash message', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    act(() => {
      captured.onEvent(evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }))
      captured.onEvent(
        evt({
          event: 'agent_thought',
          sequence: 1,
          runId: 'r1',
          messageId: 'm1',
          tool: { kind: 'tool_use', toolUseId: 'bash-1', name: 'Bash', input: {} },
        }),
      )
      captured.onEvent(evt({ event: 'message_end', sequence: 2, runId: 'r1', messageId: 'm1' }))
      captured.onEvent(
        evt({
          event: 'message',
          sequence: 0,
          runId: null,
          messageId: 'm2',
          answer: 'background finished',
        }),
      )
      captured.onEvent(evt({ event: 'message_end', sequence: 0, runId: null, messageId: 'm2' }))
    })

    expect(result.current.messages.filter((message) => message.role === 'assistant')).toMatchObject(
      [
        { id: 'm1', toolInvocations: [{ toolUseId: 'bash-1' }], status: 'done' },
        { id: 'm2', content: 'background finished', status: 'done' },
      ],
    )
    expect(result.current.messages.at(-1)?.toolInvocations).toBeUndefined()
  })

  it('restarts by creating a fresh session and clearing history', async () => {
    const createSession = vi.fn(async () => ({ sessionId: 'server-session-2' }))
    const onSessionIdChange = vi.fn()
    const { transport, captured } = createFakeTransport({ createSession })
    const { result } = renderHook(() =>
      useAgentSession({ sessionId: 's', transport, onSessionIdChange }),
    )

    await act(async () => {
      await result.current.sendMessage({ text: 'hi', attachments: [], uploadIds: [] })
    })
    act(() => {
      captured.onEvent(evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }))
      captured.onEvent(evt({ event: 'message', sequence: 1, runId: 'r1', answer: 'A' }))
      captured.onEvent(evt({ event: 'message_end', sequence: 2, runId: 'r1', code: 'completed' }))
    })
    expect(result.current.messages.length).toBeGreaterThan(0)

    await act(async () => {
      await result.current.refresh()
    })
    expect(createSession).toHaveBeenCalled()
    expect(result.current.messages).toEqual([])
    expect(onSessionIdChange).toHaveBeenCalledWith('server-session-2')
  })

  it('lists sessions on mount', async () => {
    const listSessions = vi.fn(async () => [{ session_id: 's1' }] as SessionSummary[])
    const { transport } = createFakeTransport({ listSessions })
    renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(listSessions).toHaveBeenCalledWith())
  })

  it('hydrates history from the selected session projection', async () => {
    const getSession = vi.fn(async () => ({
      instanceStatus: 'ready',
      messages: [
        { id: 'm1', role: 'user', content: 'earlier question' },
        {
          id: 'm2',
          role: 'assistant',
          content: 'earlier answer',
          info: [{ type: 'assistant', message: { model: 'claude-opus-4-8' } }],
        },
      ],
    }))
    const { transport } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 'prior-session', transport }))

    await waitFor(() => expect(result.current.messages.length).toBe(2))
    expect(result.current.messages).toMatchObject([
      { role: 'user', content: 'earlier question' },
      { role: 'assistant', content: 'earlier answer' },
    ])
    expect(result.current.messages[1]?.info).toEqual([
      { type: 'assistant', message: { model: 'claude-opus-4-8' } },
    ])
    expect(getSession).toHaveBeenCalledWith('prior-session')
  })

  it('maps tool_events on a hydrated assistant turn into toolInvocations so tool cards survive refresh', async () => {
    const getSession = vi.fn(async () => ({
      instanceStatus: 'ready',
      messages: [
        { id: 'u1', role: 'user', content: 'write hello.txt' },
        {
          id: 'a1',
          role: 'assistant',
          content: 'created hello.txt',
          tool_events: [
            {
              tool_use_id: 'tu-1',
              name: 'Write',
              args: { file_path: '/app-data/workspace/hello.txt', content: 'hello' },
              result: 'File created',
              is_error: false,
            },
          ],
        },
      ],
    }))
    const { transport } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 'prior-session', transport }))

    await waitFor(() => expect(result.current.messages.length).toBe(2))
    const assistant = result.current.messages[1]!
    expect(assistant.toolInvocations).toEqual([
      {
        toolUseId: 'tu-1',
        name: 'Write',
        args: { file_path: '/app-data/workspace/hello.txt', content: 'hello' },
        result: 'File created',
        isError: false,
        status: 'done',
      },
    ])
  })

  it('loads the newly selected session history when sessionId changes', async () => {
    const getSession = vi.fn(async (sessionId: string) => ({
      instanceStatus: 'ready',
      messages:
        sessionId === 's2'
          ? [{ id: 'b1', role: 'assistant', content: 'from session two' }]
          : [{ id: 'a1', role: 'assistant', content: 'from session one' }],
    }))
    const { transport } = createFakeTransport({ getSession })
    const { result, rerender } = renderHook(
      ({ sessionId }: { sessionId: string }) => useAgentSession({ sessionId, transport }),
      { initialProps: { sessionId: 's1' } },
    )

    await waitFor(() =>
      expect(result.current.messages).toMatchObject([{ content: 'from session one' }]),
    )

    rerender({ sessionId: 's2' })
    await waitFor(() =>
      expect(result.current.messages).toMatchObject([{ content: 'from session two' }]),
    )
  })

  it('reuses the most recent session when entering with no session selected', async () => {
    // First entry into Preview (sessionId=null): without picking a session the
    // instance-status probe never runs and the panel is stuck "initializing".
    // The most recent stored session must be adopted (history preserved).
    const listSessions = vi.fn(
      async () => [{ session_id: 'recent' }, { session_id: 'older' }] as SessionSummary[],
    )
    const createSession = vi.fn(async () => ({ sessionId: 'should-not-be-called' }))
    const onSessionIdChange = vi.fn()
    const { transport } = createFakeTransport({ listSessions, createSession })
    renderHook(() => useAgentSession({ sessionId: null, transport, onSessionIdChange }))

    await waitFor(() => expect(onSessionIdChange).toHaveBeenCalledWith('recent'))
    expect(createSession).not.toHaveBeenCalled()
  })

  it('creates a fresh session when entering with no session and no history', async () => {
    const listSessions = vi.fn(async () => [] as SessionSummary[])
    const createSession = vi.fn(async () => ({ sessionId: 'brand-new' }))
    const onSessionIdChange = vi.fn()
    const { transport } = createFakeTransport({ listSessions, createSession })
    renderHook(() => useAgentSession({ sessionId: null, transport, onSessionIdChange }))

    await waitFor(() => expect(createSession).toHaveBeenCalledWith())
    expect(onSessionIdChange).toHaveBeenCalledWith('brand-new')
  })

  it('recovers mid-session when the container is lost then rebuilt', async () => {
    // A ready session whose container is lost mid-session: the send fails with a
    // 409 app_instance_initializing (backend flipped UNAVAILABLE + triggered a
    // credentialed rebuild). The hook must NOT degrade to `unavailable` — it goes
    // `initializing` and re-arms the detail probe, which polls back to `ready`
    // once the rebuild lands. No manual Retry.
    let sessionCall = 0
    const getSession = vi.fn(async () => {
      sessionCall += 1
      // Ready on entry; after the container-loss send, the probe re-arms and the
      // first re-probe still sees initializing, then ready.
      return {
        instanceStatus: sessionCall >= 3 ? 'ready' : sessionCall === 1 ? 'ready' : 'initializing',
        messages: [] as ProjectedMessage[],
      }
    })
    const sendMessage = vi.fn(async () => {
      throw new SendMessageError('app_instance_initializing', 409)
    })
    const { transport } = createFakeTransport({ getSession, sendMessage })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(result.current.instanceStatus).toBe('ready'))

    await act(async () => {
      await result.current.sendMessage({ text: 'hi', attachments: [], uploadIds: [] })
    })
    // Container-loss send → initializing, NOT unavailable.
    expect(result.current.instanceStatus).toBe('initializing')

    // The re-armed probe polls back to ready once the rebuild finishes.
    await waitFor(() => expect(result.current.instanceStatus).toBe('ready'), { timeout: 5000 })
  })

  it('does not degrade to unavailable on a 409 initializing from the events channel', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(result.current.instanceStatus).toBe('ready'))

    act(() => {
      captured.onError('app_instance_initializing', 409)
    })
    expect(result.current.instanceStatus).toBe('initializing')
  })
})
