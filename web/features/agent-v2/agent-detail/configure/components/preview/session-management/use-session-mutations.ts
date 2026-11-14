// Mutation helpers. Thin memoized wrappers over the transport so components get
// stable callbacks and the caller owns UI feedback. Each returns the fresh
// entity (or void for deletes/clear) and throws SessionManagementError with a
// contract `code` on failure; `onVersionConflict` fires for CAS misses so the
// sidebar can refresh stale rows instead of showing a raw 409.

import { useCallback } from 'react'
import { SessionManagementError } from './transport'
import type { SessionManagementTransport } from './transport'
import type {
  ClearArchivedResult,
  CreateSessionResult,
  NewGroupFromSessionResult,
  SessionGroup,
  SessionSummary,
} from './types'

const VERSION_CONFLICT_CODES = new Set([
  'session_version_conflict',
  'session_group_version_conflict',
])

export type UseSessionMutationsOptions = {
  onVersionConflict?: () => void
}

export type UseSessionMutationsResult = {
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
  createGroupSession: (groupId: string) => Promise<{ session_id: string }>
  renameGroup: (groupId: string, name: string, revision: string) => Promise<SessionGroup>
  deleteGroup: (groupId: string, revision: string) => Promise<void>
  clearArchived: () => Promise<ClearArchivedResult>
}

export function useSessionMutations(
  transport: SessionManagementTransport,
  options?: UseSessionMutationsOptions,
): UseSessionMutationsResult {
  const { onVersionConflict } = options ?? {}

  const guard = useCallback(
    <T,>(operation: () => Promise<T>): Promise<T> =>
      operation().catch((error: unknown) => {
        if (
          error instanceof SessionManagementError &&
          VERSION_CONFLICT_CODES.has(error.code)
        ) {
          onVersionConflict?.()
        }
        throw error
      }),
    [onVersionConflict],
  )

  return {
    createSession: useCallback(() => guard(() => transport.createSession()), [guard, transport]),
    renameSession: useCallback((id, title, revision) => guard(() => transport.renameSession(id, title, revision)), [guard, transport]),
    archiveSession: useCallback((id, revision) => guard(() => transport.archiveSession(id, revision)), [guard, transport]),
    unarchiveSession: useCallback((id, revision) => guard(() => transport.unarchiveSession(id, revision)), [guard, transport]),
    deleteSession: useCallback((id, revision) => guard(() => transport.deleteSession(id, revision)), [guard, transport]),
    markRead: useCallback((id, revision) => guard(() => transport.markRead(id, revision)), [guard, transport]),
    markUnread: useCallback((id, revision) => guard(() => transport.markUnread(id, revision)), [guard, transport]),
    moveSession: useCallback((id, groupId, revision) => guard(() => transport.moveSession(id, groupId, revision)), [guard, transport]),
    newGroupFromSession: useCallback((id, name, revision) => guard(() => transport.newGroupFromSession(id, name, revision)), [guard, transport]),
    createGroup: useCallback((name) => guard(() => transport.createGroup(name)), [guard, transport]),
    createGroupSession: useCallback((groupId) => guard(() => transport.createGroupSession(groupId)), [guard, transport]),
    renameGroup: useCallback((id, name, revision) => guard(() => transport.renameGroup(id, name, revision)), [guard, transport]),
    deleteGroup: useCallback((id, revision) => guard(() => transport.deleteGroup(id, revision)), [guard, transport]),
    clearArchived: useCallback(() => guard(() => transport.clearArchived()), [guard, transport]),
  }
}
