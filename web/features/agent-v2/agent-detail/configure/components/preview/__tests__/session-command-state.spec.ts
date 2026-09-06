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
    runId: overrides.runId ?? 'r1',
    sequence: overrides.sequence ?? 0,
    sdkUuid: overrides.sdkUuid ?? null,
    code: overrides.code,
    answer: overrides.answer,
    clientMessageId: overrides.clientMessageId,
    tool: overrides.tool,
    messageId: overrides.messageId ?? null,
    parentToolUseId: overrides.parentToolUseId ?? null,
    systemType: overrides.systemType,
    systemData: overrides.systemData,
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
        tool: { kind: 'tool_result', toolUseId: 'tu-1', resultContent: 'ok', isError: false },
      }),
    )
    expect(s.toolInvocations).toEqual([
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
    s = reduceSessionState(s, evt({ event: 'message_accepted', sequence: 2, runId: 'r2' }))
    expect(s.toolInvocations).toEqual([])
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
    expect(toolEventsToInvocations([])).toEqual([])
    expect(toolEventsToInvocations(undefined)).toEqual([])
  })
})
