// Preview session transport (contract §3): the browser-facing edge of the App
// container runtime's 3-hop SSE (browser ↔ Console API ↔ Node Agent ↔ Runner).
//
// Why this is hand-written and NOT the generated `consoleClient`:
//   1. The events endpoint is a long-lived SSE stream. The OpenAPI contract now
//      carries `/agent/{agent_id}/preview/sessions/{session_id}/events`, but the
//      generated client cannot drive a streamed body — it decodes a single JSON
//      response — so the stream reader stays hand-written regardless.
//   2. `service/base.ts`'s get/post carry a documented exception for
//      "endpoints whose generated contract is missing or too loose, and for
//      non-console flows such as streaming, upload".
//   3. SSE is an established generated-client exception already (ssePost /
//      sseGeneratorPost are both hand-written).
//
// EXIT CONDITION (deletion-safety): once the OpenAPI contract is generated,
// list/get/stop/create/upload move to `consoleClient`; only `streamMessage`
// (SSE) stays hand-written. The SSE reader mirrors `sseGeneratorPost`.

import type { UploadedAttachment } from './attachments/types'
import type { ProjectedToolEvent } from './session-command-state'
import type { AppEventStreamHandle, SubscribeAppEventsArgs } from './session-management/app-events'
import type { SessionSummary } from './session-management/types'
import type { SessionStreamEvent } from './session-stream-adapter'
import { PASSPORT_HEADER_NAME, WEB_APP_SHARE_CODE_HEADER_NAME } from '@/config'
import {
  agentSessionBlobRequest,
  agentSessionJsonRequest,
  agentSessionRawRequest,
  AgentSessionRequestError,
} from '@/service/agent-session'
import { getWebAppPassport } from '@/service/webapp-auth'
import { subscribeAppEvents as subscribeAppEventStream } from './session-management/app-events'
import { parseSessionEvent } from './session-stream-adapter'

type PreviewFileRef = {
  path: string
  name: string
}

type AttachmentContentRef = {
  sessionId: string
  messageId: string
  blockIndex: number
}

// The §11-compat bare-array list projection (`GET /sessions`). Distinct from the
// Catalog `SessionSummary` (contract §3, re-exported above): this is only the
// slim list shape used by the session hook's "pick most recent" probe.
export type LegacySessionListSummary = {
  session_id: string
  // Populated by the node's list projection: a human title (may be empty) and
  // the last-activity epoch millis used for time grouping. Kept optional so a
  // partial/legacy payload still satisfies the type.
  title?: string
  updated_at?: number
  // The node's session projection shape is finalized in Task 14; keep this
  // loose so the list survives partial/added fields.
  [key: string]: unknown
}

// Breaking detail shape (契约 §6): `{ session_id, session, messages }`. `session`
// is the Catalog summary (null for a draft / deleted session); `messages` is the
// sole message source (Claude transcript). No `instance_status` — readiness is
// reactive via send/events fault codes.
export type SessionDetail = {
  session_id: string
  session: SessionSummary | null
  messages: ProjectedMessage[]
}

export type ProjectedMessage = {
  role?: string
  content?: string
  tool_events?: ProjectedToolEvent[]
  attachments?: Array<{
    block_index: number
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
  run_id?: string | null
  // Backend provenance flag: true when the row was written by the CLI itself
  // (the Stop interrupt marker), not submitted by the client. The UI renders
  // such rows as a system note rather than a user bubble.
  synthetic?: boolean
  [key: string]: unknown
}

export type SendMessageArgs = {
  sessionId: string
  // Caller-owned Dify tool conversation identity. Optional for compatibility
  // with transport tests and non-chat callers; the hook supplies it per session.
  sessionKey?: string
  body: {
    client_message_id: string
    text: string
    upload_ids: string[]
    // First-message group ownership for a group draft (契约 §5): only sent when
    // the draft carries a group; ignored by the backend for an existing session.
    group_id?: string | null
  }
}

export type SubscribeEventsArgs = {
  sessionId: string
  onEvent: (event: SessionStreamEvent) => void
  onError: (code: string, httpStatus?: number) => void
  onDone: () => void
}

type StreamHandle = {
  abort: () => void
}

// The session transport interface is intentionally free of any runtime identity
// (agentId / app / share code). Those are construction-time dependencies bound
// once by a transport factory (createPreviewSessionTransport /
// createPublishedSessionTransport) into the base path + auth, so every method
// signature stays the same across surfaces and the session hook is transport-
// agnostic. A caller MUST memoize the factory result — the hook re-subscribes
// its events channel whenever the transport reference changes.
export type SessionTransport = {
  // Inject a message into the session (POST → 200 ack). Events do NOT come back
  // on this call — they arrive on the session-level events channel below.
  sendMessage: (args: SendMessageArgs) => Promise<void>
  // Subscribe to the session's long-lived SSE events channel (all runs +
  // system notices). Returns a handle to abort (leave the session).
  subscribeEvents: (args: SubscribeEventsArgs) => StreamHandle
  // Subscribe to the app-scoped invalidation SSE (AppEventBus). App-scoped, NOT
  // session-scoped: switching the active session does not close/reopen this
  // channel (mounted at the agent-panel level, above the session hook).
  subscribeAppEvents: (args: SubscribeAppEventsArgs) => AppEventStreamHandle
  createSession: () => Promise<{ session_id: string }>
  listSessions: () => Promise<LegacySessionListSummary[]>
  getSession: (sessionId: string) => Promise<SessionDetail>
  stop: (sessionId: string, clientMessageId: string) => Promise<void>
  // Answer a pending HITL interaction (allow/deny/answers). Routed by requestId
  // to the runtime's InteractionBroker; only the current takeover holder is
  // accepted (a 409 approval_authority_transferred surfaces as ControlError).
  respondInteraction: (
    sessionId: string,
    requestId: string,
    body: ResolveInteractionBody,
  ) => Promise<void>
  // Switch the session's permission mode / model (control commands, §4.2/§4.3).
  setPermissionMode: (sessionId: string, mode: string, clientRequestId: string) => Promise<void>
  setModel: (sessionId: string, model: string | null, clientRequestId: string) => Promise<void>
  uploadFile: (file: File) => Promise<PreviewFileRef>
  uploadAttachment?: (file: File, signal?: AbortSignal) => Promise<UploadedAttachment>
  getAttachmentContent?: (ref: AttachmentContentRef, download?: boolean) => Promise<Blob>
}

export type ResolveInteractionBody = {
  kind: 'tool_permission' | 'ask_question' | 'exit_plan'
  behavior: 'allow' | 'deny'
  updated_input?: Record<string, unknown> | null
  permission_mode?: 'default' | 'acceptEdits'
  message?: string
  interrupt?: boolean
}

const UNAVAILABLE = 'unavailable'
const STREAM_READ_ERROR = 'stream_read_error'

function isAbortError(error: unknown): boolean {
  return error instanceof Error && error.name === 'AbortError'
}

// A send that failed with a domain fault carries the code so the hook can map
// it to an instance status (unavailable / maintenance / initializing).
export class SendMessageError extends Error {
  readonly code: string
  readonly status?: number
  readonly httpStatus?: number
  constructor(code: string, status?: number, message = code) {
    super(message)
    this.name = 'SendMessageError'
    this.code = code
    this.status = status
    this.httpStatus = status
  }
}

export class SessionCommandError extends Error {
  readonly code: string
  readonly status: number
  readonly httpStatus: number
  constructor(code: string, status: number, message = code) {
    super(message)
    this.name = 'SessionCommandError'
    this.code = code
    this.status = status
    this.httpStatus = status
  }
}

function asSendMessageError(error: unknown): SendMessageError {
  if (error instanceof AgentSessionRequestError)
    return new SendMessageError(error.code, error.status, error.message)
  return error instanceof SendMessageError ? error : new SendMessageError(UNAVAILABLE)
}

function asSessionCommandError(error: unknown): SessionCommandError {
  if (error instanceof AgentSessionRequestError)
    return new SessionCommandError(
      error.code === 'request_failed' ? UNAVAILABLE : error.code,
      error.status,
      error.message,
    )
  return error instanceof SessionCommandError ? error : new SessionCommandError(UNAVAILABLE, 0)
}

/**
 * Build the Preview session transport for one agent. The Console CSRF-cookie
 * auth and the agent-scoped base path (`agent/<id>/preview/sessions`, on the
 * Console API prefix) are bound here once, so the returned transport carries no
 * agentId in any method signature.
 */
export function createPreviewSessionTransport(agentId: string): SessionTransport {
  const basePath = `agent/${agentId}/preview/sessions`

  async function sendMessage({ sessionId, sessionKey, body }: SendMessageArgs): Promise<void> {
    try {
      await agentSessionRawRequest('console', `${basePath}/${sessionId}/messages`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(sessionKey ? { 'X-Session-Key': sessionKey } : {}),
        },
        body: JSON.stringify(body),
      })
    } catch (error) {
      throw asSendMessageError(error)
    }
  }

  function subscribeEvents({
    sessionId,
    onEvent,
    onError,
    onDone,
  }: SubscribeEventsArgs): StreamHandle {
    const abortController = new AbortController()

    readSessionEventStream('console', `${basePath}/${sessionId}/events`, abortController.signal, {
      onEvent,
      onError,
      onDone,
    })

    return { abort: () => abortController.abort() }
  }

  function subscribeAppEvents(args: SubscribeAppEventsArgs): AppEventStreamHandle {
    // The app-events endpoint hangs at the agent's preview level (sibling of
    // `/sessions`), NOT under a specific session — hence the separate path.
    return subscribeAppEventStream('console', `agent/${agentId}/preview/app-events`, args)
  }

  async function createSession(): Promise<{ session_id: string }> {
    const data = await agentSessionJsonRequest<{ session_id: string }>('console', basePath, {
      method: 'POST',
    })
    return { session_id: data.session_id }
  }

  async function listSessions(): Promise<LegacySessionListSummary[]> {
    const data = await agentSessionJsonRequest<LegacySessionListSummary[]>('console', basePath)
    return Array.isArray(data) ? data : []
  }

  async function getSession(sessionId: string): Promise<SessionDetail> {
    const data = await agentSessionJsonRequest<{
      session_id?: string
      session?: SessionSummary | null
      messages?: ProjectedMessage[]
    }>('console', `${basePath}/${sessionId}`)
    return {
      session_id: typeof data?.session_id === 'string' ? data.session_id : sessionId,
      session: data?.session ?? null,
      messages: Array.isArray(data?.messages) ? data.messages : [],
    }
  }

  async function stop(sessionId: string, clientMessageId: string): Promise<void> {
    await agentSessionRawRequest('console', `${basePath}/${sessionId}/stop`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ client_message_id: clientMessageId }),
    })
  }

  async function respondInteraction(
    sessionId: string,
    requestId: string,
    body: ResolveInteractionBody,
  ): Promise<void> {
    try {
      await agentSessionRawRequest(
        'console',
        `${basePath}/${sessionId}/interactions/${requestId}/resolve`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        },
      )
    } catch (error) {
      throw asSessionCommandError(error)
    }
  }

  async function setPermissionMode(
    sessionId: string,
    mode: string,
    clientRequestId: string,
  ): Promise<void> {
    try {
      await agentSessionRawRequest('console', `${basePath}/${sessionId}/runtime/permission-mode`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ client_request_id: clientRequestId, mode }),
      })
    } catch (error) {
      throw asSessionCommandError(error)
    }
  }

  async function setModel(
    sessionId: string,
    model: string | null,
    clientRequestId: string,
  ): Promise<void> {
    try {
      await agentSessionRawRequest('console', `${basePath}/${sessionId}/runtime/model`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ client_request_id: clientRequestId, model }),
      })
    } catch (error) {
      throw asSessionCommandError(error)
    }
  }

  async function uploadAttachment(file: File, signal?: AbortSignal): Promise<UploadedAttachment> {
    const form = new FormData()
    form.append('file', file)
    const data = await agentSessionJsonRequest<{
      upload_id: string
      name: string
      media_type: string
      size: number
      width?: number | null
      height?: number | null
      expires_at: number
    }>('console', `agent/${agentId}/preview/attachments/uploads`, {
      method: 'POST',
      body: form,
      signal,
    })
    return {
      uploadId: data.upload_id,
      name: data.name,
      mediaType: data.media_type,
      size: data.size,
      width: data.width ?? null,
      height: data.height ?? null,
      expiresAt: data.expires_at,
    }
  }

  async function getAttachmentContent(ref: AttachmentContentRef, download = false): Promise<Blob> {
    const query = download ? '?download=true' : ''
    return agentSessionBlobRequest(
      'console',
      `${basePath}/${ref.sessionId}/messages/${ref.messageId}/attachments/${ref.blockIndex}/content${query}`,
    )
  }

  async function uploadFile(file: File): Promise<PreviewFileRef> {
    const form = new FormData()
    form.append('file', file)
    return agentSessionJsonRequest<PreviewFileRef>('console', `${basePath}/files`, {
      method: 'POST',
      body: form,
    })
  }

  return {
    sendMessage,
    subscribeEvents,
    subscribeAppEvents,
    createSession,
    listSessions,
    getSession,
    stop,
    respondInteraction,
    setPermissionMode,
    setModel,
    uploadFile,
    uploadAttachment,
    getAttachmentContent,
  }
}

// Shared SSE reader for a session events channel: mirrors `sseGeneratorPost`'s
// abort + line-buffer reader, decoding with `parseSessionEvent`. Auth and URL
// are supplied by the caller (surface-specific), so Preview (CSRF cookie) and
// Published (web-app bearer + passport) reuse the exact same stream decoding.
function readSessionEventStream(
  surface: 'console' | 'published',
  path: string,
  signal: AbortSignal,
  { onEvent, onError, onDone }: Pick<SubscribeEventsArgs, 'onEvent' | 'onError' | 'onDone'>,
  headers?: HeadersInit,
): void {
  const fail = (error: unknown) => {
    if (signal.aborted || isAbortError(error)) return
    if (error instanceof AgentSessionRequestError) {
      onError(error.code, error.status)
      return
    }
    onError(STREAM_READ_ERROR)
  }

  agentSessionRawRequest(surface, path, { method: 'GET', signal, headers })
    .then((res) => {
      if (signal.aborted) return
      const reader = res.body?.getReader()
      if (!reader) {
        onDone()
        return
      }
      const decoder = new TextDecoder('utf-8')
      let buffer = ''
      const read = () => {
        reader
          .read()
          .then(({ done, value }) => {
            if (signal.aborted) return
            if (done) {
              onDone()
              return
            }
            buffer += decoder.decode(value, { stream: true })
            const lines = buffer.split('\n')
            lines.slice(0, -1).forEach((line) => {
              const event = parseSessionEvent(line)
              if (event) onEvent(event)
            })
            buffer = lines[lines.length - 1] || ''
            read()
          })
          .catch(fail)
      }
      read()
    })
    .catch(fail)
}

/**
 * Build the Published session transport for one shared web-app. The web-app auth
 * triple (bearer + passport + share-code header) and the token-scoped base path
 * (`agent/sessions`, on the PUBLIC API prefix) are bound here once; the backend
 * derives the app + tenant from the auth, so no agentId appears in any method.
 * The interface is identical to Preview's, so the session hook is unchanged.
 */
export function createPublishedSessionTransport(shareCode: string): SessionTransport {
  const basePath = 'agent/sessions'
  const publishedHeaders = () => ({
    [WEB_APP_SHARE_CODE_HEADER_NAME]: shareCode,
    [PASSPORT_HEADER_NAME]: getWebAppPassport(shareCode),
  })

  async function sendMessage({ sessionId, sessionKey, body }: SendMessageArgs): Promise<void> {
    try {
      await agentSessionRawRequest('published', `${basePath}/${sessionId}/messages`, {
        method: 'POST',
        headers: {
          ...publishedHeaders(),
          'Content-Type': 'application/json',
          ...(sessionKey ? { 'X-Session-Key': sessionKey } : {}),
        },
        body: JSON.stringify({
          client_message_id: body.client_message_id,
          text: body.text,
          upload_ids: body.upload_ids,
          ...(body.group_id !== undefined && body.group_id !== null
            ? { group_id: body.group_id }
            : {}),
        }),
      })
    } catch (error) {
      throw asSendMessageError(error)
    }
  }

  function subscribeEvents({
    sessionId,
    onEvent,
    onError,
    onDone,
  }: SubscribeEventsArgs): StreamHandle {
    const abortController = new AbortController()
    readSessionEventStream(
      'published',
      `${basePath}/${sessionId}/events`,
      abortController.signal,
      { onEvent, onError, onDone },
      publishedHeaders(),
    )
    return { abort: () => abortController.abort() }
  }

  function subscribeAppEvents(args: SubscribeAppEventsArgs): AppEventStreamHandle {
    return subscribeAppEventStream('published', 'agent/app-events', args, publishedHeaders())
  }

  async function createSession(): Promise<{ session_id: string }> {
    const data = await agentSessionJsonRequest<{ session_id: string }>('published', basePath, {
      method: 'POST',
      headers: publishedHeaders(),
    })
    return { session_id: data.session_id }
  }

  async function listSessions(): Promise<LegacySessionListSummary[]> {
    const data = await agentSessionJsonRequest<LegacySessionListSummary[]>('published', basePath, {
      headers: publishedHeaders(),
    })
    return Array.isArray(data) ? data : []
  }

  async function getSession(sessionId: string): Promise<SessionDetail> {
    const data = await agentSessionJsonRequest<{
      session_id?: string
      session?: SessionSummary | null
      messages?: ProjectedMessage[]
    }>('published', `${basePath}/${sessionId}`, { headers: publishedHeaders() })
    return {
      session_id: typeof data?.session_id === 'string' ? data.session_id : sessionId,
      session: data?.session ?? null,
      messages: Array.isArray(data?.messages) ? data.messages : [],
    }
  }

  async function command(path: string, body: unknown): Promise<void> {
    try {
      await agentSessionRawRequest('published', path, {
        method: 'POST',
        headers: { ...publishedHeaders(), 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      })
    } catch (error) {
      throw asSessionCommandError(error)
    }
  }

  async function stop(sessionId: string, clientMessageId: string): Promise<void> {
    await command(`${basePath}/${sessionId}/stop`, { client_message_id: clientMessageId })
  }

  async function respondInteraction(
    sessionId: string,
    requestId: string,
    body: ResolveInteractionBody,
  ): Promise<void> {
    await command(`${basePath}/${sessionId}/interactions/${requestId}/resolve`, body)
  }

  async function setPermissionMode(
    sessionId: string,
    mode: string,
    clientRequestId: string,
  ): Promise<void> {
    await command(`${basePath}/${sessionId}/runtime/permission-mode`, {
      client_request_id: clientRequestId,
      mode,
    })
  }

  async function setModel(
    sessionId: string,
    model: string | null,
    clientRequestId: string,
  ): Promise<void> {
    await command(`${basePath}/${sessionId}/runtime/model`, {
      client_request_id: clientRequestId,
      model,
    })
  }

  async function uploadFile(): Promise<PreviewFileRef> {
    throw new Error('workspace file upload is not supported for published sessions')
  }

  async function uploadAttachment(file: File, signal?: AbortSignal): Promise<UploadedAttachment> {
    const form = new FormData()
    form.append('file', file)
    const data = await agentSessionJsonRequest<{
      upload_id: string
      name: string
      media_type: string
      size: number
      width?: number | null
      height?: number | null
      expires_at: number
    }>('published', 'agent/attachments/uploads', {
      method: 'POST',
      headers: publishedHeaders(),
      body: form,
      signal,
    })
    return {
      uploadId: data.upload_id,
      name: data.name,
      mediaType: data.media_type,
      size: data.size,
      width: data.width ?? null,
      height: data.height ?? null,
      expiresAt: data.expires_at,
    }
  }

  async function getAttachmentContent(ref: AttachmentContentRef, download = false): Promise<Blob> {
    const query = download ? '?download=true' : ''
    return agentSessionBlobRequest(
      'published',
      `${basePath}/${ref.sessionId}/messages/${ref.messageId}/attachments/${ref.blockIndex}/content${query}`,
      { headers: publishedHeaders() },
    )
  }

  return {
    sendMessage,
    subscribeEvents,
    subscribeAppEvents,
    createSession,
    listSessions,
    getSession,
    stop,
    respondInteraction,
    setPermissionMode,
    setModel,
    uploadFile,
    uploadAttachment,
    getAttachmentContent,
  }
}
