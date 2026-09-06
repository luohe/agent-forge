import { parseSessionEvent } from '../session-stream-adapter'

describe('parseSessionEvent', () => {
  it('keeps the envelope and treats agent_stopped as neutral', () => {
    const e = parseSessionEvent(
      'data: {"event":"error","session_id":"s","sdk_session_id":"sdk-1","run_id":"r","sequence":9,"sdk_uuid":"u","status":499,"code":"agent_stopped"}',
    )
    expect(e).toMatchObject({
      event: 'error',
      sessionId: 's',
      sdkSessionId: 'sdk-1',
      runId: 'r',
      sequence: 9,
      sdkUuid: 'u',
      code: 'agent_stopped',
      neutral: true,
    })
  })

  it('parses a message delta and exposes answer', () => {
    const e = parseSessionEvent(
      'data: {"event":"message","session_id":"s","run_id":"r","sequence":1,"answer":"hi"}',
    )
    expect(e).toMatchObject({
      event: 'message',
      sessionId: 's',
      runId: 'r',
      sequence: 1,
      answer: 'hi',
    })
    expect(e?.neutral).toBe(false)
  })

  it('parses message_accepted with client_message_id', () => {
    const e = parseSessionEvent(
      'data: {"event":"message_accepted","session_id":"s","run_id":"r","sequence":0,"client_message_id":"cmid"}',
    )
    expect(e).toMatchObject({ event: 'message_accepted', clientMessageId: 'cmid', sequence: 0 })
  })

  it('normalizes blank protocol identifiers to null', () => {
    const e = parseSessionEvent(
      'data: {"event":"message_end","session_id":"s","run_id":"   ","message_id":"","parent_tool_use_id":" ","sequence":5}',
    )
    expect(e).toMatchObject({ runId: null, messageId: null, parentToolUseId: null })
  })

  it('parses message_end and marks it non-neutral completed', () => {
    const e = parseSessionEvent(
      'data: {"event":"message_end","session_id":"s","run_id":"r","sequence":5,"code":"completed"}',
    )
    expect(e).toMatchObject({ event: 'message_end', code: 'completed', sequence: 5 })
    expect(e?.neutral).toBe(false)
  })

  it('parses agent_thought tool_use into a typed tool field', () => {
    const e = parseSessionEvent(
      'data: {"event":"agent_thought","session_id":"s","run_id":"r","sequence":2,"kind":"tool_use","tool_use_id":"tu-1","name":"Read","payload":{"file_path":"/x"}}',
    )
    expect(e).toMatchObject({ event: 'agent_thought', sequence: 2 })
    expect(e?.tool).toEqual({
      kind: 'tool_use',
      toolUseId: 'tu-1',
      name: 'Read',
      input: { file_path: '/x' },
    })
    // raw still carries the full payload for anything not promoted.
    expect(e?.raw.tool_use_id).toBe('tu-1')
  })

  it('parses agent_thought tool_result with content and error flag', () => {
    const e = parseSessionEvent(
      'data: {"event":"agent_thought","session_id":"s","run_id":"r","sequence":3,"kind":"tool_result","tool_use_id":"tu-1","payload":{"content":"file contents","structured_result":{"task":{"id":"1"}},"is_error":false}}',
    )
    expect(e?.tool).toEqual({
      kind: 'tool_result',
      toolUseId: 'tu-1',
      resultContent: 'file contents',
      structuredResult: { task: { id: '1' } },
      isError: false,
    })
  })

  it('leaves tool undefined for non-tool events', () => {
    const e = parseSessionEvent(
      'data: {"event":"message","session_id":"s","run_id":"r","sequence":1,"answer":"hi"}',
    )
    expect(e?.tool).toBeUndefined()
  })

  it('returns null for a ping comment', () => {
    expect(parseSessionEvent(': ping')).toBeNull()
  })

  it('returns null for a blank line', () => {
    expect(parseSessionEvent('')).toBeNull()
    expect(parseSessionEvent('   ')).toBeNull()
  })

  it('returns null for malformed json', () => {
    expect(parseSessionEvent('data: not-json')).toBeNull()
  })

  it('tolerates a missing data prefix by parsing raw json', () => {
    const e = parseSessionEvent('{"event":"message","session_id":"s","sequence":3,"answer":"x"}')
    expect(e).toMatchObject({ event: 'message', sequence: 3, answer: 'x' })
  })
})
