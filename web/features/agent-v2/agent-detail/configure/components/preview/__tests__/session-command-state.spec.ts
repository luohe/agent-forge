import type { SessionState } from '../session-command-state'
import type { SessionStreamEvent } from '../session-stream-adapter'
import {
  createInitialSessionState,
  reduceSessionState,
  toolEventsToInvocations,
} from '../session-command-state'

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
    tool: overrides.tool,
    messageId: overrides.messageId ?? null,
    parentToolUseId: overrides.parentToolUseId ?? null,
    systemType: overrides.systemType,
    systemData: overrides.systemData,
    interaction: overrides.interaction,
    interactionResolved: overrides.interactionResolved,
    runtimeState: overrides.runtimeState,
    neutral: overrides.neutral ?? false,
    raw: overrides.raw ?? {},
  }
}

describe('reduceSessionState', () => {
  it('drops a duplicate or stale sequence within the same run and advances on a newer one', () => {
    const s: SessionState = { ...createInitialSessionState(), runSequences: { r1: 8 } }
    expect(
      reduceSessionState(s, evt({ event: 'message', runId: 'r1', sequence: 8, answer: 'x' })),
    ).toBe(s)
    expect(
      reduceSessionState(s, evt({ event: 'message', runId: 'r1', sequence: 7, answer: 'y' })),
    ).toBe(s)
    const next = reduceSessionState(
      s,
      evt({ event: 'message', runId: 'r1', sequence: 9, answer: 'z' }),
    )
    expect(next).not.toBe(s)
    expect(next.runSequences.r1).toBe(9)
  })

  it('does NOT drop a new run whose sequence restarts at 0 (B-1: container rebuild resets seq)', () => {
    // A prior run advanced the water mark high; after a container rebuild the
    // next run's sequence restarts at 0. Per-run de-dup keys by run_id, so the
    // new run is never measured against the old run's water mark.
    let s = createInitialSessionState()
    s = reduceSessionState(s, evt({ event: 'message_accepted', runId: 'r1', sequence: 0 }))
    s = reduceSessionState(s, evt({ event: 'message', runId: 'r1', sequence: 40, answer: 'old' }))
    s = reduceSessionState(
      s,
      evt({ event: 'message_end', runId: 'r1', sequence: 41, code: 'completed' }),
    )
    // new run r2 starts at sequence 0 — must be accepted, not dropped.
    s = reduceSessionState(s, evt({ event: 'message_accepted', runId: 'r2', sequence: 0 }))
    expect(s.currentRunId).toBe('r2')
    s = reduceSessionState(s, evt({ event: 'message', runId: 'r2', sequence: 1, answer: 'new' }))
    expect(s.answer).toBe('new')
  })

  it('appends incremental answer text for the active run', () => {
    let s = createInitialSessionState()
    s = reduceSessionState(s, evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }))
    s = reduceSessionState(s, evt({ event: 'message', sequence: 1, runId: 'r1', answer: 'Hel' }))
    s = reduceSessionState(s, evt({ event: 'message', sequence: 2, runId: 'r1', answer: 'lo' }))
    expect(s.answer).toBe('Hello')
    expect(s.isRunning).toBe(true)
  })

  it('message_accepted starts a run (running, current run set)', () => {
    let s = createInitialSessionState()
    s = reduceSessionState(s, evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }))
    expect(s.isRunning).toBe(true)
    expect(s.currentRunId).toBe('r1')
    expect(s.answer).toBe('')
  })

  it('message_end for a queued run drops it without clearing the active run', () => {
    let s = createInitialSessionState()
    s = reduceSessionState(s, evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }))
    s = reduceSessionState(s, evt({ event: 'message_accepted', sequence: 0, runId: 'r2' }))
    expect(s.queuedRunIds).toEqual(['r2'])
    s = reduceSessionState(
      s,
      evt({ event: 'message_end', sequence: 1, runId: 'r2', code: 'completed' }),
    )
    expect(s.currentRunId).toBe('r1')
    expect(s.queuedRunIds).toEqual([])
    expect(s.isRunning).toBe(true)
  })

  it('queues a second accepted run without replacing the active run output', () => {
    let s = createInitialSessionState()
    s = reduceSessionState(s, evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }))
    s = reduceSessionState(s, evt({ event: 'message', sequence: 1, runId: 'r1', answer: 'first' }))
    s = reduceSessionState(s, evt({ event: 'message_accepted', sequence: 0, runId: 'r2' }))
    s = reduceSessionState(
      s,
      evt({ event: 'message', sequence: 2, runId: 'r1', answer: ' answer' }),
    )

    expect(s.currentRunId).toBe('r1')
    expect(s.queuedRunIds).toEqual(['r2'])
    expect(s.answer).toBe('first answer')
  })

  it('advances accepted runs in FIFO order when the active run terminates', () => {
    let s = createInitialSessionState()
    s = reduceSessionState(s, evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }))
    s = reduceSessionState(s, evt({ event: 'message_accepted', sequence: 0, runId: 'r2' }))
    s = reduceSessionState(s, evt({ event: 'message_accepted', sequence: 0, runId: 'r3' }))

    s = reduceSessionState(s, evt({ event: 'message_end', sequence: 1, runId: 'r1' }))
    expect(s.currentRunId).toBe('r2')
    expect(s.queuedRunIds).toEqual(['r3'])
    expect(s.isRunning).toBe(true)

    s = reduceSessionState(s, evt({ event: 'message_end', sequence: 1, runId: 'r2' }))
    expect(s.currentRunId).toBe('r3')
    expect(s.queuedRunIds).toEqual([])
  })

  it('advances to the next accepted run after a neutral error terminal', () => {
    let s = createInitialSessionState()
    s = reduceSessionState(s, evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }))
    s = reduceSessionState(s, evt({ event: 'message_accepted', sequence: 0, runId: 'r2' }))
    s = reduceSessionState(
      s,
      evt({ event: 'error', sequence: 1, runId: 'r1', code: 'agent_stopped', neutral: true }),
    )

    expect(s.currentRunId).toBe('r2')
    expect(s.queuedRunIds).toEqual([])
    expect(s.isRunning).toBe(true)
    expect(s.error).toBeNull()
  })

  it('message_end ends the current run without clearing the session', () => {
    let s = createInitialSessionState()
    s = reduceSessionState(s, evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }))
    s = reduceSessionState(s, evt({ event: 'message', sequence: 1, runId: 'r1', answer: 'done' }))
    s = reduceSessionState(
      s,
      evt({ event: 'message_end', sequence: 2, runId: 'r1', code: 'completed' }),
    )
    expect(s.isRunning).toBe(false)
    expect(s.currentRunId).toBeNull()
    expect(s.answer).toBe('done') // session content retained
    expect(s.sessionId).toBe('s')
  })

  it('adopts an in-flight run when a reloaded page receives its next token', () => {
    let s = createInitialSessionState()
    s = reduceSessionState(
      s,
      evt({ event: 'message', sequence: 8, runId: 'r1', messageId: 'm1', answer: 'more' }),
    )
    expect(s.currentRunId).toBe('r1')
    expect(s.isRunning).toBe(true)
    expect(s.answer).toBe('more')
    expect(s.assistantMessages[0]).toMatchObject({ id: 'm1', content: 'more' })
    s = reduceSessionState(s, evt({ event: 'message_end', sequence: 9, runId: 'r1' }))
    expect(s.isRunning).toBe(false)
    expect(s.currentRunId).toBeNull()
  })

  it('drops late output from a run other than the active one', () => {
    let s = createInitialSessionState()
    s = reduceSessionState(s, evt({ event: 'message_accepted', sequence: 0, runId: 'r2' }))
    const before = s.answer
    // a stale message from the previous run r1 arrives with a newer sequence
    s = reduceSessionState(s, evt({ event: 'message', sequence: 1, runId: 'r1', answer: 'late' }))
    expect(s.answer).toBe(before) // not appended
  })

  it('agent_stopped ends the run neutrally (no error surfaced)', () => {
    let s = createInitialSessionState()
    s = reduceSessionState(s, evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }))
    s = reduceSessionState(
      s,
      evt({ event: 'error', sequence: 1, runId: 'r1', code: 'agent_stopped', neutral: true }),
    )
    expect(s.isRunning).toBe(false)
    expect(s.error).toBeNull() // neutral stop is not an error
    expect(s.currentRunId).toBeNull()
  })

  it('a non-neutral error surfaces and ends the run', () => {
    let s = createInitialSessionState()
    s = reduceSessionState(s, evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }))
    s = reduceSessionState(
      s,
      evt({ event: 'error', sequence: 1, runId: 'r1', code: 'internal_error', neutral: false }),
    )
    expect(s.isRunning).toBe(false)
    expect(s.error).toBe('internal_error')
  })

  it('back-fills sdk_session_id when an event first carries it', () => {
    let s = createInitialSessionState()
    expect(s.sdkSessionId).toBeNull()
    s = reduceSessionState(
      s,
      evt({ event: 'message_accepted', sequence: 0, sdkSessionId: 'sdk-xyz' }),
    )
    expect(s.sdkSessionId).toBe('sdk-xyz')
  })

  it('records a tool_use as a running tool invocation', () => {
    let s = reduceSessionState(
      createInitialSessionState(),
      evt({ event: 'message_accepted', sequence: 0 }),
    )
    s = reduceSessionState(
      s,
      evt({
        event: 'agent_thought',
        sequence: 1,
        tool: { kind: 'tool_use', toolUseId: 'tu-1', name: 'Read', input: { file_path: '/x' } },
      }),
    )
    expect(s.toolInvocations).toEqual([
      { toolUseId: 'tu-1', name: 'Read', args: { file_path: '/x' }, status: 'running' },
    ])
  })

  it('tool_progress updates bytes without closing the card', () => {
    let s = reduceSessionState(
      createInitialSessionState(),
      evt({ event: 'message_accepted', sequence: 0 }),
    )
    s = reduceSessionState(
      s,
      evt({
        event: 'agent_thought',
        sequence: 1,
        tool: { kind: 'tool_use', toolUseId: 'tu-1', name: 'clone', input: {} },
      }),
    )
    s = reduceSessionState(
      s,
      evt({
        event: 'agent_thought',
        sequence: 2,
        tool: { kind: 'tool_progress', toolUseId: 'tu-1', bytesWritten: 11, bytesTotal: 100 },
      }),
    )
    expect(s.toolInvocations).toEqual([
      {
        toolUseId: 'tu-1',
        name: 'clone',
        args: {},
        status: 'running',
        bytesWritten: 11,
        bytesTotal: 100,
      },
    ])
  })

  it('neutral stop marks a still-running tool as failed', () => {
    let s = reduceSessionState(
      createInitialSessionState(),
      evt({ event: 'message_accepted', sequence: 0 }),
    )
    s = reduceSessionState(
      s,
      evt({
        event: 'agent_thought',
        sequence: 1,
        tool: { kind: 'tool_use', toolUseId: 'tu-1', name: 'Bash', input: {} },
      }),
    )
    s = reduceSessionState(
      s,
      evt({ event: 'error', sequence: 2, runId: 'r1', code: 'agent_stopped', neutral: true }),
    )
    expect(s.toolInvocations).toEqual([
      { toolUseId: 'tu-1', name: 'Bash', args: {}, status: 'error', isError: true },
    ])
  })

  it('pairs a tool_result back onto its tool_use by tool_use_id', () => {
    let s = reduceSessionState(
      createInitialSessionState(),
      evt({ event: 'message_accepted', sequence: 0 }),
    )
    s = reduceSessionState(
      s,
      evt({
        event: 'agent_thought',
        sequence: 1,
        tool: { kind: 'tool_use', toolUseId: 'tu-1', name: 'Read', input: {} },
      }),
    )
    s = reduceSessionState(
      s,
      evt({
        event: 'agent_thought',
        sequence: 2,
        tool: {
          kind: 'tool_result',
          toolUseId: 'tu-1',
          resultContent: 'ok',
          structuredResult: { task: { id: '1' } },
          isError: false,
        },
      }),
    )
    expect(s.toolInvocations).toEqual([
      {
        toolUseId: 'tu-1',
        name: 'Read',
        args: {},
        result: 'ok',
        structuredResult: { task: { id: '1' } },
        isError: false,
        status: 'done',
      },
    ])
  })

  it('pairs a tool_result without message_id onto the matching message tool_use', () => {
    let s = reduceSessionState(
      createInitialSessionState(),
      evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }),
    )
    s = reduceSessionState(
      s,
      evt({
        event: 'agent_thought',
        sequence: 1,
        runId: 'r1',
        messageId: 'm1',
        tool: { kind: 'tool_use', toolUseId: 'tu-1', name: 'Read', input: {} },
      }),
    )
    s = reduceSessionState(
      s,
      evt({
        event: 'agent_thought',
        sequence: 2,
        runId: 'r1',
        messageId: null,
        tool: { kind: 'tool_result', toolUseId: 'tu-1', resultContent: 'ok', isError: false },
      }),
    )

    expect(s.assistantMessages).toHaveLength(1)
    expect(s.assistantMessages[0]).toMatchObject({ id: 'm1' })
    expect(s.assistantMessages[0]!.toolInvocations).toEqual([
      {
        toolUseId: 'tu-1',
        name: 'Read',
        args: {},
        result: 'ok',
        isError: false,
        status: 'done',
      },
    ])
  })

  it('does not backfill a runless background tool result onto a prior Bash card', () => {
    let s = reduceSessionState(
      createInitialSessionState(),
      evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }),
    )
    s = reduceSessionState(
      s,
      evt({
        event: 'agent_thought',
        sequence: 1,
        runId: 'r1',
        messageId: 'm1',
        tool: { kind: 'tool_use', toolUseId: 'bash-1', name: 'Bash', input: {} },
      }),
    )
    s = reduceSessionState(s, evt({ event: 'message_end', sequence: 2, runId: 'r1' }))
    s = reduceSessionState(
      s,
      evt({
        event: 'agent_thought',
        sequence: 0,
        runId: null,
        messageId: null,
        tool: {
          kind: 'tool_result',
          toolUseId: 'bash-1',
          resultContent: 'background complete',
          isError: false,
        },
      }),
    )

    expect(s.assistantMessages).toHaveLength(1)
    expect(s.assistantMessages[0]!.toolInvocations[0]).toMatchObject({
      toolUseId: 'bash-1',
      status: 'running',
    })
    expect(s.assistantMessages[0]!.toolInvocations[0]).not.toHaveProperty('result')
  })

  it('marks a tool invocation errored when the result is an error', () => {
    let s = reduceSessionState(
      createInitialSessionState(),
      evt({ event: 'message_accepted', sequence: 0 }),
    )
    s = reduceSessionState(
      s,
      evt({
        event: 'agent_thought',
        sequence: 1,
        tool: { kind: 'tool_use', toolUseId: 'tu-9', name: 'Bash', input: {} },
      }),
    )
    s = reduceSessionState(
      s,
      evt({
        event: 'agent_thought',
        sequence: 2,
        tool: { kind: 'tool_result', toolUseId: 'tu-9', resultContent: 'boom', isError: true },
      }),
    )
    expect(s.toolInvocations[0]).toMatchObject({ status: 'error', isError: true, result: 'boom' })
  })

  it('resets tool invocations when a new run starts', () => {
    let s = reduceSessionState(
      createInitialSessionState(),
      evt({ event: 'message_accepted', sequence: 0 }),
    )
    s = reduceSessionState(
      s,
      evt({
        event: 'agent_thought',
        sequence: 1,
        tool: { kind: 'tool_use', toolUseId: 'tu-1', name: 'Read', input: {} },
      }),
    )
    expect(s.toolInvocations).toHaveLength(1)
    s = reduceSessionState(s, evt({ event: 'message_accepted', sequence: 0, runId: 'r2' }))
    expect(s.toolInvocations).toHaveLength(1)
    s = reduceSessionState(
      s,
      evt({ event: 'message_end', sequence: 2, runId: 'r1', code: 'completed' }),
    )
    expect(s.toolInvocations).toEqual([])
  })

  it('upserts repeated tool_use events by tool_use_id without duplicating the card', () => {
    let s = reduceSessionState(
      createInitialSessionState(),
      evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }),
    )
    s = reduceSessionState(
      s,
      evt({
        event: 'agent_thought',
        sequence: 1,
        runId: 'r1',
        messageId: 'm1',
        tool: { kind: 'tool_use', toolUseId: 'bash-1', name: 'Bash', input: { command: 'old' } },
      }),
    )
    s = reduceSessionState(
      s,
      evt({
        event: 'agent_thought',
        sequence: 2,
        runId: 'r1',
        messageId: 'm1',
        tool: { kind: 'tool_use', toolUseId: 'bash-1', name: 'Bash', input: { command: 'new' } },
      }),
    )

    expect(s.assistantMessages[0]!.toolInvocations).toEqual([
      { toolUseId: 'bash-1', name: 'Bash', args: { command: 'new' }, status: 'running' },
    ])
  })

  it('does not reopen a completed tool when a duplicate tool_use is replayed', () => {
    let s = reduceSessionState(
      createInitialSessionState(),
      evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }),
    )
    s = reduceSessionState(
      s,
      evt({
        event: 'agent_thought',
        sequence: 1,
        runId: 'r1',
        messageId: 'm1',
        tool: { kind: 'tool_use', toolUseId: 'bash-1', name: 'Bash', input: { command: 'run' } },
      }),
    )
    s = reduceSessionState(
      s,
      evt({
        event: 'agent_thought',
        sequence: 2,
        runId: 'r1',
        messageId: null,
        tool: { kind: 'tool_result', toolUseId: 'bash-1', resultContent: 'ok', isError: false },
      }),
    )
    s = reduceSessionState(
      s,
      evt({
        event: 'agent_thought',
        sequence: 3,
        runId: 'r1',
        messageId: 'm1',
        tool: { kind: 'tool_use', toolUseId: 'bash-1', name: 'Bash', input: { command: 'run' } },
      }),
    )

    expect(s.assistantMessages[0]!.toolInvocations).toEqual([
      {
        toolUseId: 'bash-1',
        name: 'Bash',
        args: { command: 'run' },
        result: 'ok',
        isError: false,
        status: 'done',
      },
    ])
  })

  it('keeps a runless continuation message independent from the previous Bash card', () => {
    let s = reduceSessionState(
      createInitialSessionState(),
      evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }),
    )
    s = reduceSessionState(
      s,
      evt({
        event: 'agent_thought',
        sequence: 1,
        runId: 'r1',
        messageId: 'm1',
        tool: { kind: 'tool_use', toolUseId: 'bash-1', name: 'Bash', input: {} },
      }),
    )
    s = reduceSessionState(
      s,
      evt({ event: 'message_end', sequence: 2, runId: 'r1', messageId: 'm1' }),
    )
    s = reduceSessionState(
      s,
      evt({
        event: 'message',
        sequence: 0,
        runId: null,
        messageId: 'm2',
        answer: 'background done',
      }),
    )

    expect(s.assistantMessages).toHaveLength(2)
    expect(s.assistantMessages[0]).toMatchObject({ id: 'm1', status: 'done' })
    expect(s.assistantMessages[0]!.toolInvocations).toHaveLength(1)
    expect(s.assistantMessages[1]).toEqual({
      id: 'm2',
      runId: null,
      content: 'background done',
      toolInvocations: [],
      status: 'streaming',
      thinking: '',
    })
  })

  it('finishes every Assistant message in a run when message_end has no message_id', () => {
    let s = reduceSessionState(
      createInitialSessionState(),
      evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }),
    )
    s = reduceSessionState(
      s,
      evt({ event: 'message', sequence: 1, runId: 'r1', messageId: 'm1', answer: 'first' }),
    )
    s = reduceSessionState(
      s,
      evt({ event: 'message', sequence: 2, runId: 'r1', messageId: 'm2', answer: 'second' }),
    )
    s = reduceSessionState(
      s,
      evt({ event: 'message_end', sequence: 3, runId: 'r1', messageId: null }),
    )

    expect(s.assistantMessages).toMatchObject([
      { id: 'm1', status: 'done' },
      { id: 'm2', status: 'done' },
    ])
    expect(s.isRunning).toBe(false)
  })

  it('finishes only the message identified by message_id on a runless message_end', () => {
    let s = reduceSessionState(
      createInitialSessionState(),
      evt({ event: 'message', sequence: 0, runId: null, messageId: 'm1', answer: 'first' }),
    )
    s = reduceSessionState(
      s,
      evt({ event: 'message', sequence: 0, runId: null, messageId: 'm2', answer: 'second' }),
    )
    s = reduceSessionState(
      s,
      evt({ event: 'message_end', sequence: 0, runId: null, messageId: 'm1' }),
    )

    expect(s.assistantMessages).toMatchObject([
      { id: 'm1', status: 'done' },
      { id: 'm2', status: 'streaming' },
    ])
  })

  it('commits the addressed assistant message even when message_end belongs to an old run', () => {
    let s = reduceSessionState(
      createInitialSessionState(),
      evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }),
    )
    s = reduceSessionState(
      s,
      evt({ event: 'message', sequence: 1, runId: 'r1', messageId: 'm1', answer: 'old' }),
    )
    s = reduceSessionState(s, evt({ event: 'message_accepted', sequence: 0, runId: 'r2' }))
    s = reduceSessionState(
      s,
      evt({ event: 'message_end', sequence: 2, runId: 'r1', messageId: 'm1' }),
    )

    expect(s.assistantMessages[0]).toMatchObject({ id: 'm1', content: 'old', status: 'done' })
  })

  it('nests a subagent tool call under its parent Task tool via parent_tool_use_id', () => {
    let s = reduceSessionState(
      createInitialSessionState(),
      evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }),
    )
    // main agent spawns a subagent (Task tool)
    s = reduceSessionState(
      s,
      evt({
        event: 'agent_thought',
        sequence: 1,
        runId: 'r1',
        tool: { kind: 'tool_use', toolUseId: 'task-1', name: 'Agent', input: {} },
      }),
    )
    // the subagent runs its OWN tool, attributed by parent_tool_use_id
    s = reduceSessionState(
      s,
      evt({
        event: 'agent_thought',
        sequence: 2,
        runId: 'r1',
        parentToolUseId: 'task-1',
        tool: { kind: 'tool_use', toolUseId: 'sub-read', name: 'Read', input: { file_path: '/x' } },
      }),
    )
    // top level has only the Task tool; the subagent's Read nests under it.
    expect(s.toolInvocations).toHaveLength(1)
    expect(s.toolInvocations[0]!.toolUseId).toBe('task-1')
    expect(s.toolInvocations[0]!.children).toHaveLength(1)
    expect(s.toolInvocations[0]!.children![0]!.toolUseId).toBe('sub-read')
  })

  it("accumulates a subagent's answer text into the parent tool's childText", () => {
    let s = reduceSessionState(
      createInitialSessionState(),
      evt({ event: 'message_accepted', sequence: 0, runId: 'r1' }),
    )
    s = reduceSessionState(
      s,
      evt({
        event: 'agent_thought',
        sequence: 1,
        runId: 'r1',
        tool: { kind: 'tool_use', toolUseId: 'task-1', name: 'Agent', input: {} },
      }),
    )
    // subagent text (parent set) must NOT touch the main answer.
    s = reduceSessionState(
      s,
      evt({
        event: 'message',
        sequence: 2,
        runId: 'r1',
        parentToolUseId: 'task-1',
        answer: 'sub says hi',
      }),
    )
    expect(s.answer).toBe('')
    expect(s.toolInvocations[0]!.childText).toBe('sub says hi')
  })
})

describe('toolEventsToInvocations', () => {
  it('maps a paired tool event to a done invocation', () => {
    expect(
      toolEventsToInvocations([
        {
          tool_use_id: 'tu-1',
          name: 'Read',
          args: { file_path: '/x' },
          result: 'hello',
          is_error: false,
        },
      ]),
    ).toEqual([
      {
        toolUseId: 'tu-1',
        name: 'Read',
        args: { file_path: '/x' },
        result: 'hello',
        status: 'done',
        isError: false,
      },
    ])
  })

  it('maps a failed tool event to an error invocation', () => {
    const invs = toolEventsToInvocations([
      { tool_use_id: 'tu-2', name: 'Bash', args: {}, result: 'boom', is_error: true },
    ])
    const inv = invs[0]!
    expect(inv.status).toBe('error')
    expect(inv.isError).toBe(true)
    expect(inv.result).toBe('boom')
  })

  it('maps an unfinished tool event (no result) to a running invocation', () => {
    const invs = toolEventsToInvocations([{ tool_use_id: 'tu-3', name: 'Read', args: {} }])
    const inv = invs[0]!
    expect(inv.status).toBe('running')
    expect('result' in inv).toBe(false)
  })

  it('maps multiple events preserving order', () => {
    const invs = toolEventsToInvocations([
      { tool_use_id: 'tu-a', name: 'Read', args: {}, result: 'a', is_error: false },
      { tool_use_id: 'tu-b', name: 'Bash', args: {}, result: 'b', is_error: false },
    ])
    expect(invs.map((i) => i.toolUseId)).toEqual(['tu-a', 'tu-b'])
  })

  it('returns an empty array for no events', () => {
    expect(
      toolEventsToInvocations([
        {
          tool_use_id: 'tu-edit',
          name: 'Edit',
          args: { file_path: '/workspace/a.ts' },
          result: 'ok',
          structured_result: { kind: 'edit_patch', version: 1 },
        },
      ])[0],
    ).toMatchObject({
      structuredResult: { kind: 'edit_patch', version: 1 },
      status: 'done',
    })
    expect(toolEventsToInvocations([])).toEqual([])
    expect(toolEventsToInvocations(undefined)).toEqual([])
  })
})

describe('reduceSessionState — HITL interactions and runtime state', () => {
  const interaction = (requestId: string, overrides = {}) => ({
    requestId,
    kind: 'tool_permission' as const,
    takeoverPrincipal: 'account:u1',
    configFingerprint: 'cf-1',
    payload: { tool_name: 'Bash' },
    ...overrides,
  })

  it('resumes the in-flight run on a reloaded interaction_required so later tokens render', () => {
    // Refresh: no message_accepted, so the reducer has no current run.
    let s = createInitialSessionState()
    s = reduceSessionState(
      s,
      evt({
        event: 'interaction_required',
        runId: 'r1',
        sequence: 40,
        interaction: interaction('ir-1'),
      }),
    )
    expect(s.currentRunId).toBe('r1')
    expect(s.isRunning).toBe(true)
    s = reduceSessionState(
      s,
      evt({
        event: 'interaction_resolved',
        runId: 'r1',
        sequence: 41,
        interactionResolved: { requestId: 'ir-1', resolution: 'allowed', resolvedBy: 'account:u1' },
      }),
    )
    s = reduceSessionState(
      s,
      evt({ event: 'message', runId: 'r1', sequence: 42, messageId: 'm1', answer: 'edited' }),
    )
    expect(s.assistantMessages).toMatchObject([
      { id: 'm1', content: 'edited', status: 'streaming' },
    ])
    expect(s.answer).toBe('edited')
  })

  it('adds a pending interaction on interaction_required', () => {
    const s = createInitialSessionState()
    const next = reduceSessionState(
      s,
      evt({
        event: 'interaction_required',
        runId: 'r1',
        sequence: 1,
        interaction: interaction('ir-1'),
      }),
    )
    expect(next.pendingInteractions).toHaveLength(1)
    expect(next.pendingInteractions[0]).toMatchObject({
      requestId: 'ir-1',
      runId: 'r1',
      kind: 'tool_permission',
      takeoverPrincipal: 'account:u1',
    })
  })

  it('de-dups a re-broadcast interaction_required by requestId', () => {
    let s = createInitialSessionState()
    s = reduceSessionState(
      s,
      evt({ event: 'interaction_required', sequence: 1, interaction: interaction('ir-1') }),
    )
    const again = reduceSessionState(
      s,
      evt({ event: 'interaction_required', sequence: 2, interaction: interaction('ir-1') }),
    )
    expect(again.pendingInteractions).toHaveLength(1)
  })

  it('removes a pending interaction on interaction_resolved', () => {
    let s = createInitialSessionState()
    s = reduceSessionState(
      s,
      evt({ event: 'interaction_required', sequence: 1, interaction: interaction('ir-1') }),
    )
    s = reduceSessionState(
      s,
      evt({ event: 'interaction_required', sequence: 2, interaction: interaction('ir-2') }),
    )
    const resolved = reduceSessionState(
      s,
      evt({
        event: 'interaction_resolved',
        runId: null,
        sequence: 3,
        interactionResolved: { requestId: 'ir-1', resolution: 'allowed', resolvedBy: 'account:u1' },
      }),
    )
    expect(resolved.pendingInteractions.map((it) => it.requestId)).toEqual(['ir-2'])
  })

  it('ignores interaction_resolved for an unknown request (pending list unchanged)', () => {
    let s = createInitialSessionState()
    s = reduceSessionState(
      s,
      evt({ event: 'interaction_required', sequence: 1, interaction: interaction('ir-1') }),
    )
    const next = reduceSessionState(
      s,
      evt({
        event: 'interaction_resolved',
        runId: null,
        sequence: 2,
        interactionResolved: { requestId: 'ghost', resolution: 'expired', resolvedBy: null },
      }),
    )
    expect(next.pendingInteractions).toBe(s.pendingInteractions)
    expect(next.pendingInteractions.map((it) => it.requestId)).toEqual(['ir-1'])
  })

  it('mirrors runtime_state into the session state', () => {
    const s = createInitialSessionState()
    const next = reduceSessionState(
      s,
      evt({
        event: 'runtime_state',
        runId: null,
        sequence: 1,
        runtimeState: {
          model: 'claude-sonnet-5',
          permissionMode: 'default',
          availablePermissionModes: ['default', 'plan'],
          availableModels: ['claude-sonnet-5'],
        },
      }),
    )
    expect(next.runtimeState).toEqual({
      model: 'claude-sonnet-5',
      permissionMode: 'default',
      availablePermissionModes: ['default', 'plan'],
      availableModels: ['claude-sonnet-5'],
    })
  })

  it('appends thinking deltas onto the assistant message', () => {
    let s = createInitialSessionState()
    s = reduceSessionState(s, evt({ event: 'message_accepted', sequence: 0 }))
    s = reduceSessionState(
      s,
      evt({ event: 'thinking', sequence: 1, messageId: 'm1', thinking: 'plan' }),
    )
    s = reduceSessionState(
      s,
      evt({ event: 'thinking', sequence: 2, messageId: 'm1', thinking: ' the edit' }),
    )
    expect(s.assistantMessages[0]).toMatchObject({ id: 'm1', thinking: 'plan the edit' })
  })
})
