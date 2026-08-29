// Preview session SSE protocol layer (contract §3.4).
//
// The backend sends Dify's single-line `data: {json}\n\n` frames (no SSE
// `event:` line) plus `: ping` comments. `parseSessionEvent` flattens one line
// into a typed `SessionStreamEvent` with the common envelope
// (session_id/sdk_session_id/run_id/sequence/sdk_uuid) camelCased, or returns
// `null` for comments / blanks / malformed JSON. A Stop terminal
// (`code=agent_stopped`) is flagged `neutral` so the reducer treats it as a
// clean stop, not an error.

export type SessionStreamEventName =
  | 'message_accepted'
  | 'message'
  | 'agent_thought'
  | 'message_end'
  | 'error'

export type SessionStreamEvent = {
  event: SessionStreamEventName
  sessionId: string
  sdkSessionId: string | null
  runId: string | null
  sequence: number
  sdkUuid: string | null
  code?: string
  answer?: string
  clientMessageId?: string
  // A neutral terminal (agent_stopped) is a clean stop, not a failure.
  neutral: boolean
  // The full flattened payload, for fields not promoted above (e.g. tool events).
  raw: Record<string, unknown>
}

const AGENT_STOPPED_CODE = 'agent_stopped'

function stripDataPrefix(line: string): string | null {
  const trimmed = line.trim()
  if (!trimmed) return null
  if (trimmed.startsWith(':'))
    // SSE comment (e.g. `: ping`)
    return null
  if (trimmed.startsWith('data:')) return trimmed.slice('data:'.length).trim()
  return trimmed // tolerate a bare JSON line
}

export function parseSessionEvent(line: string): SessionStreamEvent | null {
  const jsonText = stripDataPrefix(line)
  if (jsonText === null) return null

  let payload: Record<string, unknown>
  try {
    payload = JSON.parse(jsonText)
  } catch {
    return null
  }
  if (typeof payload !== 'object' || payload === null || typeof payload.event !== 'string')
    return null

  const code = typeof payload.code === 'string' ? payload.code : undefined
  return {
    event: payload.event as SessionStreamEventName,
    sessionId: typeof payload.session_id === 'string' ? payload.session_id : '',
    sdkSessionId: typeof payload.sdk_session_id === 'string' ? payload.sdk_session_id : null,
    runId: typeof payload.run_id === 'string' ? payload.run_id : null,
    sequence: typeof payload.sequence === 'number' ? payload.sequence : 0,
    sdkUuid: typeof payload.sdk_uuid === 'string' ? payload.sdk_uuid : null,
    code,
    answer: typeof payload.answer === 'string' ? payload.answer : undefined,
    clientMessageId:
      typeof payload.client_message_id === 'string' ? payload.client_message_id : undefined,
    neutral: code === AGENT_STOPPED_CODE,
    raw: payload,
  }
}
