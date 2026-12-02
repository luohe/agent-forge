import type { SessionSummary } from '../session-management/types'
import type { SessionStreamEvent } from '../session-stream-adapter'
import type {
  LegacySessionListSummary,
  ProjectedMessage,
  SendMessageArgs,
  SessionDetail,
  SessionTransport,
  SubscribeEventsArgs,
} from '../session-transport'
import { act, renderHook, waitFor } from '@testing-library/react'
import { useAgentSession } from '../hooks/use-agent-session'
import {
  createPreviewSessionTransport,
  createPublishedSessionTransport,
  SendMessageError,
} from '../session-transport'

const agentSessionRawRequestMock = vi.hoisted(() => vi.fn())

vi.mock('@/service/agent-session', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/service/agent-session')>()),
  agentSessionRawRequest: agentSessionRawRequestMock,
}))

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
    clientMessageId: overrides.clientMessageId,
    userMessage: overrides.userMessage,
    tool: overrides.tool,
    messageId: overrides.messageId ?? null,
    parentToolUseId: overrides.parentToolUseId ?? null,
    thinking: overrides.thinking,
    systemType: overrides.systemType,
    systemData: overrides.systemData,
    runtimeState: overrides.runtimeState,
    neutral: overrides.neutral ?? false,
    raw: overrides.raw ?? {},
  }
}

const UUID_V4_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i

type Captured = {
  // Callbacks the hook registered via subscribeEvents — the single events
  // channel. Tests drive the session by invoking captured.onEvent.
  onEvent: (e: SessionStreamEvent) => void
  onError: (code: string, httpStatus?: number) => void
  onDone: () => void
  // The last injected message body (sendMessage), for send assertions.
  sent: SendMessageArgs | null
}

function sessionDetail(
  messages: ProjectedMessage[],
  runStatus: SessionSummary['run_status'] | null = null,
): SessionDetail {
  return {
    session_id: 's',
    session:
      runStatus === null
        ? null
        : {
            id: 's',
            title: 'webhook',
            status: 'active',
            run_status: runStatus,
            group_id: null,
            unread: false,
            revision: '1',
            last_activity_at: '2026-11-27T00:00:00Z',
            created_at: '2026-11-27T00:00:00Z',
            updated_at: '2026-11-27T00:00:00Z',
            archived_at: null,
            auto_archived: null,
            transcript_status: 'available',
          },
    messages,
  }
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
    subscribeAppEvents: vi.fn(() => ({ abort: vi.fn() })),
    createSession: vi.fn(async () => ({ session_id: 'server-session-1' })),
    listSessions: vi.fn(async () => [] as LegacySessionListSummary[]),
    getSession: vi.fn(async () => ({
      session_id: 's',
      session: null,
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

  it('keeps one local Dify session key per platform session', async () => {
    const sent: SendMessageArgs[] = []
    const { transport } = createFakeTransport({
      sendMessage: vi.fn(async (args: SendMessageArgs) => {
        sent.push(args)
      }),
    })
    const { result, rerender } = renderHook(
      ({ sessionId }) => useAgentSession({ sessionId, transport }),
      { initialProps: { sessionId: 's' } },
    )

    await act(async () => {
      await result.current.sendMessage({ text: 'first', attachments: [], uploadIds: [] })
      await result.current.sendMessage({ text: 'second', attachments: [], uploadIds: [] })
    })
    expect(sent[0]?.sessionKey).toMatch(UUID_V4_PATTERN)
    expect(sent[1]?.sessionKey).toBe(sent[0]?.sessionKey)

    rerender({ sessionId: 'other-session' })
    await act(async () => {
      await result.current.sendMessage({ text: 'third', attachments: [], uploadIds: [] })
    })
    expect(sent[2]?.sessionKey).toMatch(UUID_V4_PATTERN)
    expect(sent[2]?.sessionKey).not.toBe(sent[0]?.sessionKey)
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

  it.each([
    ['Preview', () => createPreviewSessionTransport('agent-1')],
    ['Published', () => createPublishedSessionTransport('share-code-1')],
  ])(
    'sends a valid UUID4 client message id on %s when crypto.randomUUID is unavailable',
    async (_surface, createTransport) => {
      const descriptor = Object.getOwnPropertyDescriptor(globalThis.crypto, 'randomUUID')
      Object.defineProperty(globalThis.crypto, 'randomUUID', {
        configurable: true,
        value: undefined,
      })
      agentSessionRawRequestMock.mockClear()
      agentSessionRawRequestMock.mockResolvedValue(new Response(null, { status: 200 }))

      try {
        const concreteTransport = createTransport()
        const { transport: fakeTransport } = createFakeTransport()
        const transport = { ...fakeTransport, sendMessage: concreteTransport.sendMessage }
        const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

        await act(async () => {
          await result.current.sendMessage({ text: 'hi', attachments: [], uploadIds: [] })
        })

        const messageRequest = agentSessionRawRequestMock.mock.calls.find(
          ([, path]) => typeof path === 'string' && path.endsWith('/messages'),
        )
        const body = JSON.parse(String(messageRequest?.[2]?.body)) as { client_message_id: string }
        expect(body.client_message_id).toMatch(UUID_V4_PATTERN)
        const headers = messageRequest?.[2]?.headers as Record<string, string>
        expect(headers['X-Session-Key']).toMatch(UUID_V4_PATTERN)
      } finally {
        if (descriptor) Object.defineProperty(globalThis.crypto, 'randomUUID', descriptor)
        else Reflect.deleteProperty(globalThis.crypto, 'randomUUID')
      }
    },
  )

  it('commits optimistic attachments in wire order and revokes their local URLs once', async () => {
    const revokeObjectURL = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
    const { transport, captured } = createFakeTransport()
    const { result, unmount } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    const attachments = [
      {
        kind: 'image' as const,
        name: 'photo.png',
        mediaType: 'image/png',
        size: 2,
        width: 1,
        height: 1,
        previewable: true,
        downloadable: false,
        localUrl: 'blob:photo',
      },
      {
        kind: 'document' as const,
        name: 'notes.txt',
        mediaType: 'text/plain',
        size: 3,
        width: null,
        height: null,
        previewable: false,
        downloadable: false,
      },
    ]
    await act(async () => {
      await result.current.sendMessage({
        text: 'inspect both',
        attachments,
        uploadIds: ['upload-photo', 'upload-notes'],
      })
    })
    const clientMessageId = result.current.messages[0]!.clientMessageId!

    act(() =>
      captured.onEvent(
        evt({
          event: 'message_committed',
          clientMessageId,
          userMessage: {
            id: 'sdk-user-uuid',
            role: 'user',
            content: 'inspect both',
            created_at: 0,
            attachments: [
              {
                block_index: 2,
                kind: 'image',
                name: 'sdk-user-uuid-2.png',
                original_name: null,
                media_type: 'image/png',
                size: 2,
                width: null,
                height: null,
                previewable: true,
                downloadable: true,
              },
              {
                block_index: 5,
                kind: 'document',
                name: 'notes.txt',
                original_name: 'notes.txt',
                media_type: 'text/plain',
                size: 3,
                width: null,
                height: null,
                previewable: false,
                downloadable: true,
              },
            ],
          },
        }),
      ),
    )

    expect(result.current.messages[0]).toMatchObject({
      id: 'sdk-user-uuid',
      content: 'inspect both',
      attachments: [
        { name: 'sdk-user-uuid-2.png', blockIndex: 2, downloadable: true },
        { name: 'notes.txt', blockIndex: 5, downloadable: true },
      ],
    })
    expect(revokeObjectURL).toHaveBeenCalledOnce()
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:photo')

    unmount()
    expect(revokeObjectURL).toHaveBeenCalledOnce()
    revokeObjectURL.mockRestore()
  })

  it('marks an optimistic user message done when commit enrichment remains unavailable', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await act(async () => {
      await result.current.sendMessage({ text: 'hi', attachments: [], uploadIds: [] })
    })
    const clientMessageId = result.current.messages[0]!.clientMessageId!

    act(() => {
      captured.onEvent(
        evt({ event: 'message_accepted', sequence: 1, runId: 'run-1', clientMessageId }),
      )
      captured.onEvent(
        evt({ event: 'message_end', sequence: 2, runId: 'run-1', code: 'completed' }),
      )
    })

    expect(result.current.messages[0]).toMatchObject({ clientMessageId, status: 'done' })
  })

  it('renders accepted user snapshots in an onlooker and keeps duplicate events idempotent', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(result.current.instanceStatus).toBe('ready'))
    const accepted = evt({
      event: 'message_accepted',
      sequence: 1,
      clientMessageId: 'remote-client',
      userMessage: {
        id: 'remote-client',
        role: 'user',
        content: 'from another window',
        created_at: 0,
        attachments: [
          {
            kind: 'image',
            name: 'photo.png',
            media_type: 'image/png',
            size: 10,
            previewable: true,
            downloadable: false,
          },
        ],
      },
    })

    act(() => {
      captured.onEvent(accepted)
      captured.onEvent(accepted)
    })

    expect(result.current.messages).toHaveLength(1)
    expect(result.current.messages[0]).toMatchObject({
      id: 'remote-client',
      clientMessageId: 'remote-client',
      content: 'from another window',
      attachments: [{ name: 'photo.png', downloadable: false }],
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
        evt({
          event: 'message_committed',
          clientMessageId,
          userMessage: {
            id: 'sdk-user-uuid',
            role: 'user',
            content: 'hi',
            created_at: 0,
          },
        }),
      ),
    )
    expect(result.current.messages[0]).toMatchObject({
      id: 'sdk-user-uuid',
      clientMessageId,
      status: 'done',
    })
  })

  it('reconciles an accepted user message with its SDK UUID after a model failure', async () => {
    let detail = sessionDetail([
      { id: 'old-user', role: 'user', content: 'same text' },
      { id: 'old-assistant', role: 'assistant', content: 'old answer' },
    ])
    const getSession = vi.fn(async () => detail)
    const { transport, captured } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(result.current.messages).toHaveLength(2))

    await act(async () => {
      await result.current.sendMessage({ text: 'same text', attachments: [], uploadIds: [] })
    })
    const clientMessageId = result.current.messages.at(-1)!.clientMessageId!
    act(() => {
      captured.onEvent(
        evt({ event: 'message_accepted', sequence: 1, runId: 'failed-run', clientMessageId }),
      )
      captured.onEvent(
        evt({ event: 'error', sequence: 2, runId: 'failed-run', code: 'model_provider_failure' }),
      )
    })
    detail = sessionDetail([
      { id: 'old-user', role: 'user', content: 'same text' },
      { id: 'old-assistant', role: 'assistant', content: 'old answer' },
      { id: 'sdk-user-after-error', role: 'user', content: 'same text' },
    ])

    await act(async () => {
      await result.current.reloadDetail()
    })

    expect(
      result.current.messages.filter((message) => message.content === 'same text'),
    ).toHaveLength(2)
    expect(result.current.messages.at(-1)).toMatchObject({
      id: 'sdk-user-after-error',
      role: 'user',
      status: 'done',
    })
  })

  it('keeps a local model error at its original position after later turns reload', async () => {
    const errorText = 'Failed to authenticate. API Error: 401 model_runtime_identity_unavailable'
    let detail = sessionDetail([])
    const getSession = vi.fn(async () => detail)
    const { transport, captured } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(getSession).toHaveBeenCalled())

    await act(async () => {
      await result.current.sendMessage({ text: 'first', attachments: [], uploadIds: [] })
    })
    const firstClientMessageId = result.current.messages.at(-1)!.clientMessageId!
    act(() => {
      captured.onEvent(
        evt({
          event: 'message_accepted',
          sequence: 0,
          runId: 'failed-run',
          clientMessageId: firstClientMessageId,
        }),
      )
      captured.onEvent(
        evt({
          event: 'message',
          sequence: 1,
          runId: 'failed-run',
          messageId: 'local-error',
          answer: errorText,
        }),
      )
      captured.onEvent(
        evt({
          event: 'error',
          sequence: 2,
          runId: 'failed-run',
          code: 'model_runtime_identity_unavailable',
        }),
      )
    })

    await act(async () => {
      await result.current.sendMessage({ text: 'second', attachments: [], uploadIds: [] })
    })
    const secondClientMessageId = result.current.messages.at(-1)!.clientMessageId!
    act(() => {
      captured.onEvent(
        evt({
          event: 'message_accepted',
          sequence: 0,
          runId: 'recovered-run',
          clientMessageId: secondClientMessageId,
        }),
      )
      captured.onEvent(
        evt({
          event: 'message',
          sequence: 1,
          runId: 'recovered-run',
          messageId: 'recovered-answer',
          answer: 'recovered',
        }),
      )
      captured.onEvent(
        evt({ event: 'message_end', sequence: 2, runId: 'recovered-run', code: 'completed' }),
      )
    })
    expect(result.current.messages.map((message) => message.id)).toEqual([
      firstClientMessageId,
      'local-error',
      secondClientMessageId,
      'recovered-answer',
    ])

    // The transient SDK error is not persisted, while both user turns and the
    // recovered answer are authoritative history.
    detail = sessionDetail([
      { id: 'first-server-user', role: 'user', content: 'first' },
      { id: 'second-server-user', role: 'user', content: 'second' },
      { id: 'recovered-answer', role: 'assistant', content: 'recovered' },
    ])
    await act(async () => {
      await result.current.reloadDetail()
    })

    expect(result.current.messages.map((message) => message.id)).toEqual([
      'first-server-user',
      'local-error',
      'second-server-user',
      'recovered-answer',
    ])
  })

  it('keeps a POST-rejected local message distinct from identical server history', async () => {
    const detail = sessionDetail([{ id: 'old-user', role: 'user', content: 'same text' }])
    const { transport } = createFakeTransport({
      getSession: vi.fn(async () => detail),
      sendMessage: vi.fn(async () => {
        throw new SendMessageError('request_failed', 500)
      }),
    })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(result.current.messages).toHaveLength(1))

    await act(async () => {
      expect(
        await result.current.sendMessage({ text: 'same text', attachments: [], uploadIds: [] }),
      ).toBe(false)
    })
    await act(async () => {
      await result.current.reloadDetail()
    })

    expect(result.current.messages).toMatchObject([
      { id: 'old-user', role: 'user', content: 'same text', status: 'done' },
      { role: 'user', content: 'same text', status: 'error' },
    ])
  })

  it('reconnects the events channel after an onError (cold-start 409 must not kill it)', async () => {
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
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2000)
      })
      expect(
        (transport.subscribeEvents as ReturnType<typeof vi.fn>).mock.calls.length,
      ).toBeGreaterThanOrEqual(2)
    } finally {
      vi.useRealTimers()
    }
  })

  it('defaults to ready and never polls for instance status', () => {
    vi.useFakeTimers()
    try {
      const setInterval = vi.spyOn(globalThis, 'setInterval')
      const { transport } = createFakeTransport()
      const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
      expect(result.current.instanceStatus).toBe('ready')
      expect(setInterval).not.toHaveBeenCalled()
    } finally {
      vi.useRealTimers()
    }
  })

  it('preserves an initial runtime state that arrives before history hydration', async () => {
    let resolveSession:
      | ((value: { session_id: string; session: null; messages: ProjectedMessage[] }) => void)
      | undefined
    const getSession = vi.fn(
      () =>
        new Promise<{ session_id: string; session: null; messages: ProjectedMessage[] }>(
          (resolve) => {
            resolveSession = resolve
          },
        ),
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
      resolveSession?.({ session_id: 's', session: null, messages: [] })
    })
    expect(result.current.runtimeState?.permissionMode).toBe('default')
  })

  it('stays ready after the detail probe hydrates history (no instance status value)', async () => {
    // Regression: the detail no longer carries `instance_status` (契约 §6), so a
    // successful probe keeps the session ready rather than mapping a status value.
    const { transport } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(result.current.instanceStatus).toBe('ready'))
    expect(result.current.canSend).toBe(true)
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

  it('keeps a mid-turn queued user bubble when its run completes without being absorbed', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await act(async () => {
      await result.current.sendMessage({ text: 'first', attachments: [], uploadIds: [] })
      await result.current.sendMessage({ text: 'second', attachments: [], uploadIds: [] })
    })
    const [firstClientMessageId, secondClientMessageId] = result.current.messages.map(
      (message) => message.clientMessageId!,
    )

    act(() => {
      captured.onEvent(
        evt({
          event: 'message_accepted',
          sequence: 0,
          runId: 'r1',
          clientMessageId: firstClientMessageId,
        }),
      )
      // Second send lands as a queued run while r1 is still streaming.
      captured.onEvent(
        evt({
          event: 'message_accepted',
          sequence: 0,
          runId: 'r2',
          clientMessageId: secondClientMessageId,
        }),
      )
      captured.onEvent(evt({ event: 'message', sequence: 1, runId: 'r1', answer: 'first answer' }))
    })

    // r1 ends first (promoting r2 from queued to current), then r2 runs to
    // completion WITHOUT an absorbed marker: it is a normal queued turn, so its
    // user bubble must survive message_end.
    act(() => {
      captured.onEvent(evt({ event: 'message_end', sequence: 2, runId: 'r1', code: 'completed' }))
      captured.onEvent(evt({ event: 'message', sequence: 1, runId: 'r2', answer: 'second answer' }))
      captured.onEvent(evt({ event: 'message_end', sequence: 2, runId: 'r2', code: 'completed' }))
    })

    expect(
      result.current.messages.map((message) => ({ role: message.role, content: message.content })),
    ).toMatchObject([
      { role: 'user', content: 'first' },
      { role: 'assistant', content: 'first answer' },
      { role: 'user', content: 'second' },
      { role: 'assistant', content: 'second answer' },
    ])
  })

  it('keeps both user bubbles when a mid-turn send repeats identical text', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await act(async () => {
      await result.current.sendMessage({ text: 'same text', attachments: [], uploadIds: [] })
      await result.current.sendMessage({ text: 'same text', attachments: [], uploadIds: [] })
    })
    const [firstClientMessageId, secondClientMessageId] = result.current.messages.map(
      (message) => message.clientMessageId!,
    )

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
          event: 'message_accepted',
          sequence: 0,
          runId: 'r2',
          clientMessageId: secondClientMessageId,
        }),
      )
      captured.onEvent(evt({ event: 'message', sequence: 1, runId: 'r1', answer: 'first answer' }))
    })

    act(() => {
      captured.onEvent(evt({ event: 'message_end', sequence: 2, runId: 'r1', code: 'completed' }))
      captured.onEvent(evt({ event: 'message', sequence: 1, runId: 'r2', answer: 'second answer' }))
      captured.onEvent(evt({ event: 'message_end', sequence: 2, runId: 'r2', code: 'completed' }))
    })

    // Identical content across turns must never collapse user bubbles: the two
    // runs are distinct turns keyed by clientMessageId, not by text.
    expect(
      result.current.messages.map((message) => ({ role: message.role, content: message.content })),
    ).toMatchObject([
      { role: 'user', content: 'same text' },
      { role: 'assistant', content: 'first answer' },
      { role: 'user', content: 'same text' },
      { role: 'assistant', content: 'second answer' },
    ])
  })

  it('keeps a mid-turn absorbed user bubble and marks it done instead of dropping', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await act(async () => {
      await result.current.sendMessage({ text: 'first', attachments: [], uploadIds: [] })
      await result.current.sendMessage({ text: 'second', attachments: [], uploadIds: [] })
    })
    const [firstClientMessageId, secondClientMessageId] = result.current.messages.map(
      (message) => message.clientMessageId!,
    )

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
          event: 'message_accepted',
          sequence: 0,
          runId: 'r2',
          clientMessageId: secondClientMessageId,
        }),
      )
    })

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

    // The absorbed prompt is a real user message: it must stay visible (as
    // "done"), never dropped, so the user can still see what they typed.
    expect(result.current.messages).toContainEqual(
      expect.objectContaining({ role: 'user', content: 'second', status: 'done' }),
    )
  })

  it('repositions an absorbed mid-turn bubble above turn fragments that leapfrogged it', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await act(async () => {
      await result.current.sendMessage({ text: 'first', attachments: [], uploadIds: [] })
    })
    const firstClientMessageId = result.current.messages[0]!.clientMessageId!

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
          messageId: 'msg1',
          answer: 'first answer',
        }),
      )
    })

    // Sent while r1's first assistant message is already on screen: the
    // projection will hang this prompt off that exact spot.
    await act(async () => {
      await result.current.sendMessage({ text: 'second', attachments: [], uploadIds: [] })
    })
    const secondClientMessageId = result.current.messages[2]!.clientMessageId!

    act(() => {
      captured.onEvent(
        evt({
          event: 'message_accepted',
          sequence: 2,
          runId: 'r2',
          clientMessageId: secondClientMessageId,
        }),
      )
      // The owning turn keeps streaming under a NEW message id before the
      // backend reports the absorb: the optimistic tail append gets leapfrogged.
      captured.onEvent(
        evt({
          event: 'message',
          sequence: 3,
          runId: 'r1',
          messageId: 'msg2',
          answer: 'second answer',
        }),
      )
      captured.onEvent(
        evt({
          event: 'message_end',
          sequence: 4,
          runId: 'r2',
          code: 'completed',
          raw: { absorbed_mid_turn: true },
        }),
      )
    })

    // Same order as the refreshed projection: the absorbed prompt renders where
    // it was sent, with the rest of the owning turn below it.
    expect(
      result.current.messages.map((message) => ({
        role: message.role,
        content: message.content,
        status: message.status,
      })),
    ).toMatchObject([
      { role: 'user', content: 'first' },
      { role: 'assistant', content: 'first answer' },
      { role: 'user', content: 'second', status: 'done' },
      { role: 'assistant', content: 'second answer' },
    ])
  })

  it('keeps later turn fragments below an already-relocated absorbed bubble', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await act(async () => {
      await result.current.sendMessage({ text: 'first', attachments: [], uploadIds: [] })
    })
    const firstClientMessageId = result.current.messages[0]!.clientMessageId!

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
          messageId: 'msg1',
          answer: 'first answer',
        }),
      )
    })

    await act(async () => {
      await result.current.sendMessage({ text: 'second', attachments: [], uploadIds: [] })
    })
    const secondClientMessageId = result.current.messages[2]!.clientMessageId!

    // Reverse race vs. the sister test: the absorbed message_end lands FIRST,
    // then the owning turn streams a new assistant message.
    act(() => {
      captured.onEvent(
        evt({
          event: 'message_accepted',
          sequence: 2,
          runId: 'r2',
          clientMessageId: secondClientMessageId,
        }),
      )
      captured.onEvent(
        evt({
          event: 'message_end',
          sequence: 3,
          runId: 'r2',
          code: 'completed',
          raw: { absorbed_mid_turn: true },
        }),
      )
      captured.onEvent(
        evt({
          event: 'message',
          sequence: 4,
          runId: 'r1',
          messageId: 'msg2',
          answer: 'second answer',
        }),
      )
    })

    expect(
      result.current.messages.map((message) => ({
        role: message.role,
        content: message.content,
        status: message.status,
      })),
    ).toMatchObject([
      { role: 'user', content: 'first' },
      { role: 'assistant', content: 'first answer' },
      { role: 'user', content: 'second', status: 'done' },
      { role: 'assistant', content: 'second answer' },
    ])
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
    await act(async () => result.current.stop())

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

  it('propagates stop transport failures instead of swallowing them', async () => {
    const { transport } = createFakeTransport()
    vi.mocked(transport.stop).mockRejectedValueOnce(new Error('stop failed'))
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await expect(result.current.stop()).rejects.toThrow('stop failed')
  })

  it('marks an accepted queued user message errored on message_rejected', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await act(async () => {
      await result.current.sendMessage({ text: 'queued', attachments: [], uploadIds: [] })
    })
    const userMessage = result.current.messages.find((message) => message.role === 'user')
    expect(userMessage?.status).toBe('sending')

    act(() => {
      captured.onEvent(
        evt({
          event: 'error',
          sequence: 1,
          code: 'message_rejected',
          clientMessageId: userMessage?.clientMessageId,
        }),
      )
    })
    expect(result.current.messages.find((message) => message.role === 'user')).toMatchObject({
      content: 'queued',
      status: 'error',
    })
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
    'knowledge_none',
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

  it('records knowledge ready and failed as header notices and skips none', async () => {
    const { transport, captured } = createFakeTransport()
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(result.current.instanceStatus).toBe('ready'))

    act(() => {
      captured.onEvent(
        evt({
          event: 'system',
          runId: null,
          systemType: 'knowledge_ready',
          systemData: { status: 'ready' },
        }),
      )
    })
    expect(result.current.systemNotices).toMatchObject([{ type: 'knowledge_ready' }])

    act(() => {
      captured.onEvent(
        evt({
          event: 'system',
          runId: null,
          systemType: 'knowledge_failed',
          systemData: { status: 'failed', reason: 'budget_timeout' },
        }),
      )
    })
    expect(result.current.systemNotices).toMatchObject([
      { type: 'knowledge_ready' },
      { type: 'knowledge_failed', data: { reason: 'budget_timeout' } },
    ])

    act(() => {
      captured.onEvent(
        evt({
          event: 'system',
          runId: null,
          systemType: 'knowledge_none',
          systemData: { status: 'none' },
        }),
      )
    })
    expect(result.current.systemNotices).toHaveLength(2)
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
    const createSession = vi.fn(async () => ({ session_id: 'server-session-2' }))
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
    const listSessions = vi.fn(async () => [{ session_id: 's1' }] as LegacySessionListSummary[])
    const { transport } = createFakeTransport({ listSessions })
    renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(listSessions).toHaveBeenCalledWith())
  })

  it('hydrates history from the selected session projection', async () => {
    const getSession = vi.fn(async () => ({
      session_id: 'prior-session',
      session: null,
      messages: [
        { id: 'm1', role: 'user', content: 'earlier question' },
        { id: 'm2', role: 'assistant', content: 'earlier answer' },
      ],
    }))
    const { transport } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 'prior-session', transport }))

    await waitFor(() => expect(result.current.messages.length).toBe(2))
    expect(result.current.messages).toMatchObject([
      { role: 'user', content: 'earlier question' },
      { role: 'assistant', content: 'earlier answer' },
    ])
    expect(getSession).toHaveBeenCalledWith('prior-session')
  })

  it('adopts a webhook run that is already executing so the composer shows the running state', async () => {
    const getSession = vi.fn(async () =>
      sessionDetail([{ id: 'u-5005', role: 'user', content: '{"msg":"proxy-retest"}' }], 'running'),
    )
    const { transport } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await waitFor(() => expect(result.current.isRunning).toBe(true))
    expect(result.current.messages).toMatchObject([
      { role: 'user', content: '{"msg":"proxy-retest"}' },
      { role: 'assistant', content: '', status: 'streaming' },
    ])
  })

  it('clears a server-adopted run once the session detail is idle again', async () => {
    let detail = sessionDetail(
      [{ id: 'u-5005', role: 'user', content: '{"msg":"proxy-retest"}' }],
      'running',
    )
    const getSession = vi.fn(async () => detail)
    const { transport } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await waitFor(() => expect(result.current.isRunning).toBe(true))
    detail = sessionDetail(
      [
        { id: 'u-5005', role: 'user', content: '{"msg":"proxy-retest"}' },
        { id: 'a-5005', role: 'assistant', content: 'done' },
      ],
      'idle',
    )
    await act(async () => {
      await result.current.reloadDetail()
    })
    expect(result.current.isRunning).toBe(false)
    expect(result.current.messages.map((message) => message.role)).toEqual(['user', 'assistant'])
    expect(result.current.messages[1]).toMatchObject({ content: 'done', status: 'done' })
  })

  it('clears an accepted local run when a later detail snapshot is idle', async () => {
    let detail = sessionDetail([], null)
    const getSession = vi.fn(async () => detail)
    const { transport, captured } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))

    await waitFor(() => expect(getSession).toHaveBeenCalled())
    act(() => captured.onEvent(evt({ event: 'message_accepted', sequence: 0 })))
    expect(result.current.isRunning).toBe(true)

    detail = sessionDetail([], 'idle')
    await act(async () => {
      await result.current.reloadDetail()
    })
    expect(result.current.isRunning).toBe(false)
  })

  it('does not clear a newer accepted run with a stale idle detail response', async () => {
    let resolveReload: ((value: SessionDetail) => void) | undefined
    const getSession = vi
      .fn<() => Promise<SessionDetail>>()
      .mockResolvedValueOnce(sessionDetail([], null))
      .mockImplementationOnce(
        () =>
          new Promise<SessionDetail>((resolve) => {
            resolveReload = resolve
          }),
      )
    const { transport, captured } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(getSession).toHaveBeenCalledTimes(1))

    const reload = result.current.reloadDetail()
    await waitFor(() => expect(getSession).toHaveBeenCalledTimes(2))
    act(() => captured.onEvent(evt({ event: 'message_accepted', sequence: 0, runId: 'r-new' })))
    await act(async () => {
      resolveReload?.(sessionDetail([], 'idle'))
      await reload
    })

    expect(result.current.isRunning).toBe(true)
  })

  it('does not clear an accepted run when runtime status is unknown', async () => {
    let detail = sessionDetail([], null)
    const getSession = vi.fn(async () => detail)
    const { transport, captured } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(getSession).toHaveBeenCalledTimes(1))
    act(() => captured.onEvent(evt({ event: 'message_accepted', sequence: 0, runId: 'r1' })))

    detail = sessionDetail([], 'unknown')
    await act(async () => {
      await result.current.reloadDetail()
    })

    expect(result.current.isRunning).toBe(true)
  })

  it('keeps a server-adopted run and placeholder when status becomes unknown', async () => {
    let detail = sessionDetail([], 'running')
    const getSession = vi.fn(async () => detail)
    const { transport } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(result.current.isRunning).toBe(true))
    expect(
      result.current.messages.some((message) => message.id === 'server-inflight-assistant'),
    ).toBe(true)

    detail = sessionDetail([], 'unknown')
    await act(async () => {
      await result.current.reloadDetail()
    })

    expect(result.current.isRunning).toBe(true)
    expect(
      result.current.messages.some(
        (message) => message.id === 'server-inflight-assistant' && message.status === 'streaming',
      ),
    ).toBe(true)
  })

  it('does not erase a newly queued run with a stale idle detail response', async () => {
    let resolveReload: ((value: SessionDetail) => void) | undefined
    const getSession = vi
      .fn<() => Promise<SessionDetail>>()
      .mockResolvedValueOnce(sessionDetail([], null))
      .mockImplementationOnce(
        () =>
          new Promise<SessionDetail>((resolve) => {
            resolveReload = resolve
          }),
      )
    const { transport, captured } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(getSession).toHaveBeenCalledTimes(1))
    act(() => captured.onEvent(evt({ event: 'message_accepted', sequence: 0, runId: 'r1' })))

    const reload = result.current.reloadDetail()
    await waitFor(() => expect(getSession).toHaveBeenCalledTimes(2))
    act(() => captured.onEvent(evt({ event: 'message_accepted', sequence: 1, runId: 'r2' })))
    await act(async () => {
      resolveReload?.(sessionDetail([], 'idle'))
      await reload
    })
    act(() =>
      captured.onEvent(
        evt({ event: 'error', sequence: 2, runId: 'r1', code: 'agent_stopped', neutral: true }),
      ),
    )

    expect(result.current.isRunning).toBe(true)
  })

  it('clears known queued runs that advance before a confirmed idle response', async () => {
    let resolveReload: ((value: SessionDetail) => void) | undefined
    const getSession = vi
      .fn<() => Promise<SessionDetail>>()
      .mockResolvedValueOnce(sessionDetail([], null))
      .mockImplementationOnce(
        () =>
          new Promise<SessionDetail>((resolve) => {
            resolveReload = resolve
          }),
      )
    const { transport, captured } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(getSession).toHaveBeenCalledTimes(1))
    act(() => {
      captured.onEvent(evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }))
      captured.onEvent(evt({ event: 'message_accepted', sequence: 1, runId: 'r2' }))
    })

    const reload = result.current.reloadDetail()
    await waitFor(() => expect(getSession).toHaveBeenCalledTimes(2))
    act(() =>
      captured.onEvent(
        evt({ event: 'error', sequence: 2, runId: 'r1', code: 'agent_stopped', neutral: true }),
      ),
    )
    await act(async () => {
      resolveReload?.(sessionDetail([], 'idle'))
      await reload
    })

    expect(result.current.isRunning).toBe(false)
  })

  it('does not revive a finished run with a stale running detail response', async () => {
    let resolveReload: ((value: SessionDetail) => void) | undefined
    const getSession = vi
      .fn<() => Promise<SessionDetail>>()
      .mockResolvedValueOnce(sessionDetail([], null))
      .mockImplementationOnce(
        () =>
          new Promise<SessionDetail>((resolve) => {
            resolveReload = resolve
          }),
      )
    const { transport, captured } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(getSession).toHaveBeenCalledTimes(1))
    act(() => captured.onEvent(evt({ event: 'message_accepted', sequence: 0, runId: 'r1' })))

    const reload = result.current.reloadDetail()
    await waitFor(() => expect(getSession).toHaveBeenCalledTimes(2))
    act(() =>
      captured.onEvent(
        evt({ event: 'error', sequence: 1, runId: 'r1', code: 'agent_stopped', neutral: true }),
      ),
    )
    await act(async () => {
      resolveReload?.(sessionDetail([], 'running'))
      await reload
    })

    expect(result.current.isRunning).toBe(false)
    expect(
      result.current.messages.some(
        (message) => message.id === 'server-inflight-assistant' && message.status === 'streaming',
      ),
    ).toBe(false)
  })

  it('renders a CLI-written (synthetic) user row as a system note, not a user bubble', async () => {
    const getSession = vi.fn(async () => ({
      session_id: 'prior-session',
      session: null,
      messages: [
        { id: 'm1', role: 'user', content: 'first' },
        { id: 'm2', role: 'assistant', content: 'answer one' },
        {
          id: 'm3',
          role: 'user',
          content: '[Request interrupted by user for tool use]',
          synthetic: true,
        },
        { id: 'm4', role: 'user', content: 'second' },
        { id: 'm5', role: 'assistant', content: 'answer two' },
      ],
    }))
    const { transport } = createFakeTransport({ getSession })
    const { result } = renderHook(() => useAgentSession({ sessionId: 'prior-session', transport }))

    await waitFor(() => expect(result.current.messages.length).toBe(5))
    expect(result.current.messages.map((message) => message.role)).toEqual([
      'user',
      'assistant',
      'system',
      'user',
      'assistant',
    ])
    expect(result.current.messages[2]).toMatchObject({
      role: 'system',
      content: '[Request interrupted by user for tool use]',
    })
  })

  it('maps tool_events on a hydrated assistant turn into toolInvocations so tool cards survive refresh', async () => {
    const getSession = vi.fn(async () => ({
      session_id: 'prior-session',
      session: null,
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
      session_id: sessionId,
      session: null,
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
    // history probe never runs. The most recent stored session must be adopted
    // (history preserved).
    const listSessions = vi.fn(
      async () => [{ session_id: 'recent' }, { session_id: 'older' }] as LegacySessionListSummary[],
    )
    const createSession = vi.fn(async () => ({ session_id: 'should-not-be-called' }))
    const onSessionIdChange = vi.fn()
    const { transport } = createFakeTransport({ listSessions, createSession })
    renderHook(() => useAgentSession({ sessionId: null, transport, onSessionIdChange }))

    await waitFor(() => expect(onSessionIdChange).toHaveBeenCalledWith('recent'))
    expect(createSession).not.toHaveBeenCalled()
  })

  it('creates a fresh session when entering with no session and no history', async () => {
    const listSessions = vi.fn(async () => [] as LegacySessionListSummary[])
    const createSession = vi.fn(async () => ({ session_id: 'brand-new' }))
    const onSessionIdChange = vi.fn()
    const { transport } = createFakeTransport({ listSessions, createSession })
    renderHook(() => useAgentSession({ sessionId: null, transport, onSessionIdChange }))

    await waitFor(() => expect(createSession).toHaveBeenCalledWith())
    expect(onSessionIdChange).toHaveBeenCalledWith('brand-new')
  })

  it('keeps the instance healthy when an attachment business error rejects send', async () => {
    const sendMessage = vi.fn(async () => {
      throw new SendMessageError('upload_not_ready', 409, 'Attachment is still processing')
    })
    const { transport } = createFakeTransport({ sendMessage })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(result.current.instanceStatus).toBe('ready'))

    await act(async () => {
      await result.current.sendMessage({
        text: 'inspect this',
        attachments: [],
        uploadIds: ['upload-1'],
      })
    })

    expect(result.current.instanceStatus).toBe('ready')
    expect(result.current.messages.at(-1)).toMatchObject({ status: 'error' })
  })

  it('recovers to ready reactively when the container is lost then a message is accepted', async () => {
    // A ready session whose container is lost mid-session: the send fails with a
    // 409 app_instance_initializing (backend flipped UNAVAILABLE + triggered a
    // credentialed rebuild). The hook must NOT degrade to `unavailable` — it goes
    // `initializing`, and readiness restores once the rebuilt container accepts a
    // message (`message_accepted` flips initializing → ready). No manual Retry.
    const sendMessage = vi.fn(async () => {
      throw new SendMessageError('app_instance_initializing', 409)
    })
    const { transport, captured } = createFakeTransport({ sendMessage })
    const { result } = renderHook(() => useAgentSession({ sessionId: 's', transport }))
    await waitFor(() => expect(result.current.instanceStatus).toBe('ready'))

    await act(async () => {
      await result.current.sendMessage({ text: 'hi', attachments: [], uploadIds: [] })
    })
    // Container-loss send → initializing, NOT unavailable.
    expect(result.current.instanceStatus).toBe('initializing')

    // The rebuilt container accepts the next message → ready again.
    act(() => captured.onEvent(evt({ event: 'message_accepted', sequence: 0 })))
    expect(result.current.instanceStatus).toBe('ready')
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
