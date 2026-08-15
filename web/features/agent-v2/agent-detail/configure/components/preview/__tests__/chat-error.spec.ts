import { mapAgentSseErrorEvent } from '../chat-error'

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

  it('ignores non-error events', () => {
    expect(mapAgentSseErrorEvent({ event: 'message', message: 'partial answer' })).toBeUndefined()
  })

  it('ignores error events without a message string', () => {
    expect(mapAgentSseErrorEvent({ event: 'error', code: 'agent_run_failed' })).toBeUndefined()
  })
})
