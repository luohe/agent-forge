import type { SessionState } from '../session-command-state'
import type { SessionStreamEvent } from '../session-stream-adapter'
import { createInitialSessionState, reduceSessionState } from '../session-command-state'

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
    neutral: overrides.neutral ?? false,
    raw: overrides.raw ?? {},
  }
}

describe('reduceSessionState', () => {
  it('drops a duplicate or stale sequence and advances on a newer one', () => {
    const s: SessionState = { ...createInitialSessionState(), lastSequence: 8 }
    expect(reduceSessionState(s, evt({ event: 'message', sequence: 8, answer: 'x' }))).toBe(s)
    expect(reduceSessionState(s, evt({ event: 'message', sequence: 7, answer: 'y' }))).toBe(s)
    const next = reduceSessionState(s, evt({ event: 'message', sequence: 9, answer: 'z' }))
    expect(next).not.toBe(s)
    expect(next.lastSequence).toBe(9)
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
})
