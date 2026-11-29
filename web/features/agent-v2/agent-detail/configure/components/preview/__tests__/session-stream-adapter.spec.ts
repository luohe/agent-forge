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

  it('parses a thinking delta', () => {
    const delta = parseSessionEvent(
      'data: {"event":"thinking","session_id":"s","run_id":"r","sequence":1,"message_id":"m1","thinking":"plan"}',
    )
    expect(delta).toMatchObject({ event: 'thinking', thinking: 'plan', messageId: 'm1' })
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

  it('parses message_accepted with its safe user snapshot', () => {
    const e = parseSessionEvent(
      'data: {"event":"message_accepted","session_id":"s","run_id":"r","sequence":0,"client_message_id":"cmid","message":{"id":"cmid","role":"user","content":"hello","created_at":0,"attachments":[{"kind":"image","name":"photo.png","media_type":"image/png","size":5,"previewable":true,"downloadable":false}]}}',
    )
    expect(e).toMatchObject({
      event: 'message_accepted',
      clientMessageId: 'cmid',
      sequence: 0,
      userMessage: { id: 'cmid', role: 'user', content: 'hello' },
    })
    expect(e?.raw).not.toHaveProperty('relative_path')
    expect(e?.raw).not.toHaveProperty('sha256')
    expect(e?.raw).not.toHaveProperty('claim_id')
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

  it('parses agent_thought tool_progress into bytes', () => {
    const e = parseSessionEvent(
      'data: {"event":"agent_thought","session_id":"s","run_id":"r","sequence":4,"kind":"tool_progress","tool_use_id":"tu-1","payload":{"bytes_written":11,"bytes_total":100}}',
    )
    expect(e?.tool).toEqual({
      kind: 'tool_progress',
      toolUseId: 'tu-1',
      bytesWritten: 11,
      bytesTotal: 100,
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

  it('promotes a tool_permission interaction_required with redacted body', () => {
    const e = parseSessionEvent(
      'data: {"event":"interaction_required","session_id":"s","run_id":"r","sequence":5,' +
        '"request_id":"ir-1","interaction_kind":"tool_permission","takeover_principal":"account:u1",' +
        '"config_fingerprint":"cf-1","tool_name":"Bash","title":"Run ls?","tool_input":{"command":"ls"}}',
    )
    expect(e?.event).toBe('interaction_required')
    expect(e?.interaction).toMatchObject({
      requestId: 'ir-1',
      kind: 'tool_permission',
      takeoverPrincipal: 'account:u1',
      configFingerprint: 'cf-1',
    })
    // The kind-specific body is passed through; envelope/routing keys are stripped.
    expect(e?.interaction?.payload).toMatchObject({ tool_name: 'Bash', title: 'Run ls?' })
    expect(e?.interaction?.payload.request_id).toBeUndefined()
    expect(e?.interaction?.payload.interaction_kind).toBeUndefined()
  })

  it('promotes an ask_question interaction with its questions', () => {
    const e = parseSessionEvent(
      'data: {"event":"interaction_required","session_id":"s","run_id":"r","sequence":6,' +
        '"request_id":"q-1","interaction_kind":"ask_question","questions":[{"question":"Which?"}]}',
    )
    expect(e?.interaction?.kind).toBe('ask_question')
    expect(e?.interaction?.payload.questions).toEqual([{ question: 'Which?' }])
  })

  it('rejects an interaction_required with an unknown kind', () => {
    const e = parseSessionEvent(
      'data: {"event":"interaction_required","session_id":"s","sequence":7,"request_id":"x","interaction_kind":"bogus"}',
    )
    expect(e?.interaction).toBeUndefined()
  })

  it('promotes interaction_resolved with resolution', () => {
    const e = parseSessionEvent(
      'data: {"event":"interaction_resolved","session_id":"s","sequence":8,"request_id":"ir-1","resolution":"allowed","resolved_by":"account:u1"}',
    )
    expect(e?.interactionResolved).toMatchObject({
      requestId: 'ir-1',
      resolution: 'allowed',
      resolvedBy: 'account:u1',
    })
  })

  it('promotes runtime_state with model, mode and menus', () => {
    const e = parseSessionEvent(
      'data: {"event":"runtime_state","session_id":"s","sequence":9,"model":"claude-sonnet-5",' +
        '"permission_mode":"default","available_permission_modes":["default","plan"],"available_models":["claude-sonnet-5"]}',
    )
    expect(e?.runtimeState).toEqual({
      model: 'claude-sonnet-5',
      permissionMode: 'default',
      availablePermissionModes: ['default', 'plan'],
      availableModels: ['claude-sonnet-5'],
    })
  })
})
