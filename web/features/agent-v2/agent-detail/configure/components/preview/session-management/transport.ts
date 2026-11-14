// Session management transport (契约 §2/§5/§7/§8/§10). Surface-aware: the two
// factories bind the base path + auth once, so every method signature is shared
// by Preview (Console CSRF cookie) and Published (web-app bearer + passport).
//
// Management mutations carry `If-Match` with the opaque Catalog/Group revision;
// runtime entries (send/stop) never do — those live on the sibling runtime
// transport, not here.

import { PASSPORT_HEADER_NAME, WEB_APP_SHARE_CODE_HEADER_NAME } from '@/config'
import { getWebAppPassport } from '@/service/webapp-auth'
import {
  agentSessionJsonRequest,
  agentSessionRawRequest,
  AgentSessionRequestError,
} from '@/service/agent-session'
import type {
  CatalogQuery,
  ClearArchivedResult,
  CreateSessionResult,
  NewGroupFromSessionResult,
  SessionDetail,
  SessionGroup,
  SessionGroupList,
  SessionPage,
  SessionSummary,
} from './types'

const UNAVAILABLE = 'unavailable'

export class SessionManagementError extends Error {
  readonly code: string
  readonly status: number
  constructor(code: string, status: number, message = code) {
    super(message)
    this.name = 'SessionManagementError'
    this.code = code
    this.status = status
  }
}

function asManagementError(error: unknown): SessionManagementError {
  if (error instanceof AgentSessionRequestError)
    return new SessionManagementError(error.code, error.status, error.message)
  return error instanceof SessionManagementError
    ? error
    : new SessionManagementError(UNAVAILABLE, 0)
}

async function run<T>(operation: () => Promise<T>): Promise<T> {
  try {
    return await operation()
  } catch (error) {
    throw asManagementError(error)
  }
}

function ifMatchHeader(revision: string): Record<string, string> {
  return { 'If-Match': revision }
}

function jsonHeaders(revision?: string): Record<string, string> {
  return {
    'Content-Type': 'application/json',
    ...(revision !== undefined ? ifMatchHeader(revision) : {}),
  }
}

// Explicit query-string build so undefined/empty values are simply omitted and
// the wire stays predictable (contract §4).
export function catalogQueryString(params: CatalogQuery): string {
  const query = new URLSearchParams()
  const q = (params.q ?? '').trim()
  if (q) query.set('q', q)
  if (params.status) query.set('status', params.status)
  if (params.group_id !== undefined && params.group_id !== null) query.set('group_id', params.group_id)
  if (params.unread !== undefined) query.set('unread', String(params.unread))
  if (params.limit !== undefined && params.limit > 0) query.set('limit', String(params.limit))
  if (params.cursor) query.set('cursor', params.cursor)
  const qs = query.toString()
  return qs ? `?${qs}` : ''
}

export type SessionManagementTransport = {
  listCatalog: (params: CatalogQuery) => Promise<SessionPage>
  getSessionDetail: (sessionId: string) => Promise<SessionDetail>
  createSession: () => Promise<CreateSessionResult>
  renameSession: (sessionId: string, title: string, revision: string) => Promise<SessionSummary>
  archiveSession: (sessionId: string, revision: string) => Promise<SessionSummary>
  unarchiveSession: (sessionId: string, revision: string) => Promise<SessionSummary>
  deleteSession: (sessionId: string, revision: string) => Promise<void>
  markRead: (sessionId: string, revision: string) => Promise<SessionSummary>
  markUnread: (sessionId: string, revision: string) => Promise<SessionSummary>
  moveSession: (sessionId: string, groupId: string | null, revision: string) => Promise<SessionSummary>
  newGroupFromSession: (
    sessionId: string,
    name: string,
    revision: string,
  ) => Promise<NewGroupFromSessionResult>
  createGroup: (name: string) => Promise<SessionGroup>
  listGroups: () => Promise<SessionGroupList>
  createGroupSession: (groupId: string) => Promise<CreateSessionResult>
  renameGroup: (groupId: string, name: string, revision: string) => Promise<SessionGroup>
  deleteGroup: (groupId: string, revision: string) => Promise<void>
  clearArchived: () => Promise<ClearArchivedResult>
}

type SurfaceFactoryOptions = {
  surface: 'console' | 'published'
  basePath: string
  headers?: () => Record<string, string>
}

function createSessionManagementTransport({
  surface,
  basePath,
  headers,
}: SurfaceFactoryOptions): SessionManagementTransport {
  const baseHeaders = () => (headers ? headers() : {})

  const sessionPath = (sessionId: string) => `${basePath}/sessions/${sessionId}`
  const groupPath = (groupId: string) => `${basePath}/session-groups/${groupId}`

  return {
    listCatalog(params) {
      return run(() =>
        agentSessionJsonRequest<SessionPage>(
          surface,
          `${basePath}/sessions/catalog${catalogQueryString(params)}`,
          { headers: baseHeaders() },
        ),
      )
    },

    getSessionDetail(sessionId) {
      return run(() =>
        agentSessionJsonRequest<SessionDetail>(surface, sessionPath(sessionId), {
          headers: baseHeaders(),
        }),
      )
    },

    createSession() {
      return run(() =>
        agentSessionJsonRequest<CreateSessionResult>(surface, `${basePath}/sessions`, {
          method: 'POST',
          headers: baseHeaders(),
        }),
      )
    },

    renameSession(sessionId, title, revision) {
      return run(() =>
        agentSessionJsonRequest<SessionSummary>(surface, sessionPath(sessionId), {
          method: 'PATCH',
          headers: { ...baseHeaders(), ...jsonHeaders(revision) },
          body: JSON.stringify({ title }),
        }),
      )
    },

    archiveSession(sessionId, revision) {
      return run(() =>
        agentSessionJsonRequest<SessionSummary>(
          surface,
          `${sessionPath(sessionId)}/archive`,
          { method: 'POST', headers: { ...baseHeaders(), ...ifMatchHeader(revision) } },
        ),
      )
    },

    unarchiveSession(sessionId, revision) {
      return run(() =>
        agentSessionJsonRequest<SessionSummary>(
          surface,
          `${sessionPath(sessionId)}/unarchive`,
          { method: 'POST', headers: { ...baseHeaders(), ...ifMatchHeader(revision) } },
        ),
      )
    },

    deleteSession(sessionId, revision) {
      return run(() =>
        agentSessionRawRequest(surface, sessionPath(sessionId), {
          method: 'DELETE',
          headers: { ...baseHeaders(), ...ifMatchHeader(revision) },
        }).then(() => undefined),
      )
    },

    markRead(sessionId, revision) {
      return run(() =>
        agentSessionJsonRequest<SessionSummary>(
          surface,
          `${sessionPath(sessionId)}/mark-read`,
          { method: 'POST', headers: { ...baseHeaders(), ...ifMatchHeader(revision) } },
        ),
      )
    },

    markUnread(sessionId, revision) {
      return run(() =>
        agentSessionJsonRequest<SessionSummary>(
          surface,
          `${sessionPath(sessionId)}/mark-unread`,
          { method: 'POST', headers: { ...baseHeaders(), ...ifMatchHeader(revision) } },
        ),
      )
    },

    moveSession(sessionId, groupId, revision) {
      return run(() =>
        agentSessionJsonRequest<SessionSummary>(
          surface,
          `${sessionPath(sessionId)}/group`,
          {
            method: 'POST',
            headers: { ...baseHeaders(), ...jsonHeaders(revision) },
            body: JSON.stringify({ group_id: groupId }),
          },
        ),
      )
    },

    newGroupFromSession(sessionId, name, revision) {
      return run(() =>
        agentSessionJsonRequest<NewGroupFromSessionResult>(
          surface,
          `${sessionPath(sessionId)}/new-group`,
          {
            method: 'POST',
            headers: { ...baseHeaders(), ...jsonHeaders(revision) },
            body: JSON.stringify({ name }),
          },
        ),
      )
    },

    createGroup(name) {
      return run(() =>
        agentSessionJsonRequest<SessionGroup>(surface, `${basePath}/session-groups`, {
          method: 'POST',
          headers: { ...baseHeaders(), ...jsonHeaders() },
          body: JSON.stringify({ name }),
        }),
      )
    },

    listGroups() {
      return run(() =>
        agentSessionJsonRequest<SessionGroupList>(surface, `${basePath}/session-groups`, {
          headers: baseHeaders(),
        }),
      )
    },

    createGroupSession(groupId) {
      return run(() =>
        agentSessionJsonRequest<CreateSessionResult>(
          surface,
          `${groupPath(groupId)}/sessions`,
          {
            method: 'POST',
            headers: { ...baseHeaders(), ...jsonHeaders() },
            body: JSON.stringify({}),
          },
        ),
      )
    },

    renameGroup(groupId, name, revision) {
      return run(() =>
        agentSessionJsonRequest<SessionGroup>(surface, groupPath(groupId), {
          method: 'PATCH',
          headers: { ...baseHeaders(), ...jsonHeaders(revision) },
          body: JSON.stringify({ name }),
        }),
      )
    },

    deleteGroup(groupId, revision) {
      return run(() =>
        agentSessionRawRequest(surface, groupPath(groupId), {
          method: 'DELETE',
          headers: { ...baseHeaders(), ...ifMatchHeader(revision) },
        }).then(() => undefined),
      )
    },

    clearArchived() {
      return run(() =>
        agentSessionJsonRequest<ClearArchivedResult>(
          surface,
          `${basePath}/archived-sessions:clear`,
          { method: 'POST', headers: baseHeaders() },
        ),
      )
    },
  }
}

export function createPreviewSessionManagementTransport(agentId: string): SessionManagementTransport {
  return createSessionManagementTransport({
    surface: 'console',
    basePath: `agent/${agentId}/preview`,
  })
}

export function createPublishedSessionManagementTransport(
  shareCode: string,
): SessionManagementTransport {
  return createSessionManagementTransport({
    surface: 'published',
    basePath: 'agent',
    headers: () => ({
      [WEB_APP_SHARE_CODE_HEADER_NAME]: shareCode,
      [PASSPORT_HEADER_NAME]: getWebAppPassport(shareCode),
    }),
  })
}
