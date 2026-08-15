import { AGENT_STOPPED_ERROR_CODE, mapAgentSseErrorEvent } from '../chat-error'

describe('mapAgentSseErrorEvent', () => {
  it('maps a failed agent run to an UnhandledEventError so the runtime shows the cause', () => {
    expect(
      mapAgentSseErrorEvent({
        event: 'error',
        conversation_id: 'conversation-1',
        message_id: 'message-1',
        code: 'agent_run_failed',
        message: 'Agent execution failed',
      }),
    ).toEqual({
      conversationId: 'conversation-1',
      messageId: 'message-1',
      errorCode: 'agent_run_failed',
      errorMessage: 'Agent execution failed',
    })
  })

  it('treats a user-initiated stop as neutral by opting out of the failure path', () => {
    expect(
      mapAgentSseErrorEvent({
        event: 'error',
        conversation_id: 'conversation-1',
        message_id: 'message-1',
        status: 499,
        code: AGENT_STOPPED_ERROR_CODE,
        message: 'Task stopped by user',
      }),
    ).toBeUndefined()
  })

  it('ignores non-error events', () => {
    expect(mapAgentSseErrorEvent({ event: 'message', message: 'partial answer' })).toBeUndefined()
  })

  it('ignores error events without a message string', () => {
    expect(mapAgentSseErrorEvent({ event: 'error', code: 'agent_run_failed' })).toBeUndefined()
  })
})
