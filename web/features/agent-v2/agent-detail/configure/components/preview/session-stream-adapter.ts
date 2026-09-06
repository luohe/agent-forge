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
  | 'system'

// Tool activity carried by `agent_thought` (backend contract: kind discriminates
// call vs result; tool_use_id pairs them; tool_result has no name).
export type SessionToolEvent =
  | {
      kind: 'tool_use'
      toolUseId: string
      name: string
      input?: Record<string, unknown>
    }
  | {
      kind: 'tool_result'
      toolUseId: string
      resultContent?: unknown
      structuredResult?: unknown
      isError?: boolean
    }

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
  // Structured tool activity, promoted from an `agent_thought` payload.
  tool?: SessionToolEvent
  // Anthropic message.id: groups a turn's fragments so the front-end can merge
  // partial deltas with the complete block (present on message / agent_thought).
  messageId?: string | null
  // The parent Task/Agent tool_use id when this output came from a subagent
  // (null = main agent). Drives subagent nesting in the UI.
  parentToolUseId?: string | null
  // Promoted from a `system` event: the SDK subtype (init / task_* / rate_limit
  // / conversation_reset / hook.* / mirror_error) and its payload verbatim.
  systemType?: string
  systemData?: Record<string, unknown>
  // A neutral terminal (agent_stopped) is a clean stop, not a failure.
  neutral: boolean
  // The full flattened payload, for fields not promoted above (e.g. tool events).
  raw: Record<string, unknown>
}

const AGENT_STOPPED_CODE = 'agent_stopped'

function normalizeId(value: unknown): string | null {
  return typeof value === 'string' && value.trim() !== '' ? value : null
}

function stripDataPrefix(line: string): string | null {
  const trimmed = line.trim()
  if (!trimmed) return null
  if (trimmed.startsWith(':'))
    // SSE comment (e.g. `: ping`)
    return null
  if (trimmed.startsWith('data:')) return trimmed.slice('data:'.length).trim()
  return trimmed // tolerate a bare JSON line
}

// Promote the tool fields of an `agent_thought` payload into a typed union.
// `name` is only present on tool_use (backend leaves it empty on tool_result),
// and the tool data lives in `payload` (input for tool_use, {content,is_error}
// for tool_result). Returns undefined when the payload is not a tool event.
function extractTool(payload: Record<string, unknown>): SessionToolEvent | undefined {
  const kind = payload.kind
  const toolUseId = typeof payload.tool_use_id === 'string' ? payload.tool_use_id : undefined
  if (!toolUseId) return undefined
  const inner =
    typeof payload.payload === 'object' && payload.payload !== null
      ? (payload.payload as Record<string, unknown>)
      : {}

  if (kind === 'tool_use') {
    return {
      kind: 'tool_use',
      toolUseId,
      name: typeof payload.name === 'string' ? payload.name : '',
      input: inner,
    }
  }
  if (kind === 'tool_result') {
    return {
      kind: 'tool_result',
      toolUseId,
      resultContent: inner.content,
      structuredResult: inner.structured_result,
      isError: typeof inner.is_error === 'boolean' ? inner.is_error : undefined,
    }
  }
  return undefined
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
  const event = payload.event as SessionStreamEventName
  return {
    event,
    sessionId: typeof payload.session_id === 'string' ? payload.session_id : '',
    sdkSessionId: normalizeId(payload.sdk_session_id),
    runId: normalizeId(payload.run_id),
    sequence: typeof payload.sequence === 'number' ? payload.sequence : 0,
    sdkUuid: typeof payload.sdk_uuid === 'string' ? payload.sdk_uuid : null,
    code,
    answer: typeof payload.answer === 'string' ? payload.answer : undefined,
    clientMessageId:
      typeof payload.client_message_id === 'string' ? payload.client_message_id : undefined,
    tool: event === 'agent_thought' ? extractTool(payload) : undefined,
    messageId: normalizeId(payload.message_id),
    parentToolUseId: normalizeId(payload.parent_tool_use_id),
    systemType:
      event === 'system' && typeof payload.system_type === 'string'
        ? payload.system_type
        : undefined,
    systemData:
      event === 'system' && typeof payload.data === 'object' && payload.data !== null
        ? (payload.data as Record<string, unknown>)
        : undefined,
    neutral: code === AGENT_STOPPED_CODE,
    raw: payload,
  }
}
