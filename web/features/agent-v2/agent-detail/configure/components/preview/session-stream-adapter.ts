// Preview session SSE protocol layer (contract §3.4).
//
// The backend sends Dify's single-line `data: {json}\n\n` frames (no SSE
// `event:` line) plus `: ping` comments. `parseSessionEvent` flattens one line
// into a typed `SessionStreamEvent` with the common envelope
// (session_id/sdk_session_id/run_id/sequence/sdk_uuid) camelCased, or returns
// `null` for comments / blanks / malformed JSON. A Stop terminal
// (`code=agent_stopped`) is flagged `neutral` so the reducer treats it as a
// clean stop, not an error.

type SessionStreamEventName =
  | 'message_accepted'
  | 'message'
  | 'thinking'
  | 'agent_thought'
  | 'message_end'
  | 'message_committed'
  | 'error'
  | 'system'
  | 'interaction_required'
  | 'interaction_resolved'
  | 'runtime_state'

// HITL interaction kind (backend contract §3.1): drives which card the UI renders.
type InteractionKind = 'tool_permission' | 'ask_question' | 'exit_plan'

// Tool activity carried by `agent_thought` (backend contract: kind discriminates
// call vs result vs progress; tool_use_id pairs them; tool_result has no name).
type SessionToolEvent =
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
  | {
      kind: 'tool_progress'
      toolUseId: string
      bytesWritten?: number
      bytesTotal?: number | null
    }

export type SessionUserMessage = {
  id: string
  role: 'user'
  content: string
  created_at: number
  attachments?: Array<{
    block_index?: number
    kind: 'image' | 'document'
    name: string
    original_name?: string | null
    media_type: string
    size: number
    width?: number | null
    height?: number | null
    previewable: boolean
    downloadable: boolean
  }>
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
  // Incremental thinking text from a `thinking` event.
  thinking?: string
  clientMessageId?: string
  userMessage?: SessionUserMessage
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
  // Promoted from an `interaction_required` event (HITL, contract §3.1): the
  // pending request the current takeover holder must answer.
  interaction?: {
    requestId: string
    kind: InteractionKind
    takeoverPrincipal: string | null
    configFingerprint: string | null
    // Kind-specific, already-redacted body (tool_permission: tool/title/…;
    // ask_question: questions[]; exit_plan: plan). Passed through verbatim.
    payload: Record<string, unknown>
  }
  // Promoted from an `interaction_resolved` event: a pending request reached a
  // terminal state so onlookers can converge their UI.
  interactionResolved?: {
    requestId: string
    resolution: 'allowed' | 'denied' | 'cancelled' | 'expired' | 'runtime_lost'
    resolvedBy: string | null
  }
  // Promoted from a `runtime_state` event: current model + permission mode and
  // the role-resolved option menus, for the composer's control affordances.
  runtimeState?: {
    model: string | null
    permissionMode: string | null
    availablePermissionModes?: string[]
    availableModels?: string[]
  }
  // A neutral terminal (agent_stopped) is a clean stop, not a failure.
  neutral: boolean
  // The full flattened payload, for fields not promoted above (e.g. tool events).
  raw: Record<string, unknown>
}

const AGENT_STOPPED_CODE = 'agent_stopped'

function normalizeId(value: unknown): string | null {
  return typeof value === 'string' && value.trim() !== '' ? value : null
}

function extractUserMessage(value: unknown): SessionUserMessage | undefined {
  if (typeof value !== 'object' || value === null) return undefined
  const message = value as Record<string, unknown>
  if (
    typeof message.id !== 'string' ||
    message.role !== 'user' ||
    typeof message.content !== 'string' ||
    typeof message.created_at !== 'number'
  )
    return undefined
  return message as SessionUserMessage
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
  if (kind === 'tool_progress') {
    return {
      kind: 'tool_progress',
      toolUseId,
      bytesWritten: typeof inner.bytes_written === 'number' ? inner.bytes_written : undefined,
      bytesTotal: typeof inner.bytes_total === 'number' ? inner.bytes_total : null,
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
    thinking:
      event === 'thinking' && typeof payload.thinking === 'string' ? payload.thinking : undefined,
    clientMessageId:
      typeof payload.client_message_id === 'string' ? payload.client_message_id : undefined,
    userMessage:
      event === 'message_accepted' || event === 'message_committed'
        ? extractUserMessage(payload.message)
        : undefined,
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
    interaction: event === 'interaction_required' ? extractInteraction(payload) : undefined,
    interactionResolved:
      event === 'interaction_resolved' ? extractInteractionResolved(payload) : undefined,
    runtimeState: event === 'runtime_state' ? extractRuntimeState(payload) : undefined,
    neutral: code === AGENT_STOPPED_CODE,
    raw: payload,
  }
}

const _ENVELOPE_KEYS = new Set([
  'event',
  'session_id',
  'sdk_session_id',
  'run_id',
  'sequence',
  'sdk_uuid',
  'request_id',
  'interaction_kind',
  'takeover_principal',
  'config_fingerprint',
])

// Promote an `interaction_required` payload. The kind-specific body is whatever
// keys are not envelope/routing fields (tool_name/title/questions/plan/…), passed
// through verbatim — the backend already redacted it.
function extractInteraction(payload: Record<string, unknown>): SessionStreamEvent['interaction'] {
  const requestId = typeof payload.request_id === 'string' ? payload.request_id : undefined
  const kind = payload.interaction_kind
  if (!requestId || (kind !== 'tool_permission' && kind !== 'ask_question' && kind !== 'exit_plan'))
    return undefined
  const body: Record<string, unknown> = {}
  for (const [key, value] of Object.entries(payload)) {
    if (!_ENVELOPE_KEYS.has(key)) body[key] = value
  }
  return {
    requestId,
    kind,
    takeoverPrincipal: normalizeId(payload.takeover_principal),
    configFingerprint: normalizeId(payload.config_fingerprint),
    payload: body,
  }
}

function extractInteractionResolved(
  payload: Record<string, unknown>,
): SessionStreamEvent['interactionResolved'] {
  const requestId = typeof payload.request_id === 'string' ? payload.request_id : undefined
  const resolution = payload.resolution
  const valid = ['allowed', 'denied', 'cancelled', 'expired', 'runtime_lost']
  if (!requestId || typeof resolution !== 'string' || !valid.includes(resolution)) return undefined
  return {
    requestId,
    resolution: resolution as NonNullable<SessionStreamEvent['interactionResolved']>['resolution'],
    resolvedBy: normalizeId(payload.resolved_by),
  }
}

function extractRuntimeState(payload: Record<string, unknown>): SessionStreamEvent['runtimeState'] {
  const asStringArray = (value: unknown): string[] | undefined =>
    Array.isArray(value) && value.every((item) => typeof item === 'string')
      ? (value as string[])
      : undefined
  return {
    model: normalizeId(payload.model),
    permissionMode: normalizeId(payload.permission_mode),
    availablePermissionModes: asStringArray(payload.available_permission_modes),
    availableModels: asStringArray(payload.available_models),
  }
}
