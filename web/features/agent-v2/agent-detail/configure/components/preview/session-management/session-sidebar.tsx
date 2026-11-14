'use client'

// Session-management sidebar: header (new session / new group / search), custom
// groups, Ungrouped partition, and a lazily-fetched Archived partition. It is a
// pure view over the Catalog: the Runner and Catalog remain the sources of
// truth, and every mutation goes through the management transport with If-Match.
//
// Groups are rendered from the group list; group sessions are partitioned
// client-side from the single active catalog (keyset-ordered by last activity).

import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { pickFallbackSessionId } from './active-session-fallback'
import { ConfirmDialog } from './confirm-dialog'
import { PromptDialog } from './prompt-dialog'
import { SessionArchiveDialog } from './session-archive-dialog'
import { SessionClearArchivedDialog } from './session-clear-archived-dialog'
import { SessionDeleteDialog } from './session-delete-dialog'
import { SessionGroup } from './session-group'
import { SessionListItem, SessionRowMenu } from './session-list-item'
import { useSessionListState } from './session-list-state'
import { SessionUnarchiveDialog } from './session-unarchive-dialog'
import { groupMenuItems } from './session-menu'
import type { MenuActionId } from './session-menu'
import type { SessionManagementTransport } from './transport'
import type { SessionGroup as SessionGroupType, SessionSummary } from './types'
import { useSessionCatalog } from './use-session-catalog'
import { useSessionGroups } from './use-session-groups'
import { useSessionMutations } from './use-session-mutations'

type ModalState =
  | { kind: 'none' }
  | { kind: 'archive'; session: SessionSummary }
  | { kind: 'unarchive'; session: SessionSummary }
  | { kind: 'delete'; session: SessionSummary }
  | { kind: 'clearArchived' }
  | { kind: 'renameSession'; session: SessionSummary }
  | { kind: 'renameGroup'; group: SessionGroupType }
  | { kind: 'deleteGroup'; group: SessionGroupType }
  | { kind: 'newGroup' }
  | { kind: 'newGroupFromSession'; session: SessionSummary }

export type SessionSidebarProps = {
  transport: SessionManagementTransport
  activeSessionId: string | null
  // Selecting a session. A second argument is supplied only for a just-created
  // draft: `null` for a top-level draft (Ungrouped), a group id for a group
  // draft. Omitted (undefined) when selecting an existing session, so the
  // parent can distinguish "clear any pending draft group" from "new draft".
  onSelect: (sessionId: string, draftGroupId?: string | null) => void
}

export function SessionSidebar({ transport, activeSessionId, onSelect }: SessionSidebarProps) {
  const { t } = useTranslation('agentV2')

  const [search, setSearch] = useState('')
  const [modal, setModal] = useState<ModalState>({ kind: 'none' })
  const [archivedExpanded, setArchivedExpanded] = useState(false)
  const [ungroupedMenuOpen, setUngroupedMenuOpen] = useState(false)
  const [archivedMenuOpen, setArchivedMenuOpen] = useState(false)
  const listState = useSessionListState()

  const { groups, counts, isLoading: groupsLoading, reload: reloadGroups } = useSessionGroups(transport)
  const active = useSessionCatalog(transport, { status: 'active', q: search })
  const archived = useSessionCatalog(transport, {
    status: 'archived',
    q: search,
    enabled: archivedExpanded,
  })
  const mutations = useSessionMutations(transport, {
    onVersionConflict: () => {
      reloadGroups()
      active.reload()
      archived.reload()
    },
  })

  const refreshAll = async () => {
    reloadGroups()
    active.reload()
    archived.reload()
  }

  const sessionsById = useMemo(() => {
    const map = new Map<string, SessionSummary>()
    for (const session of active.items) map.set(session.id, session)
    for (const session of archived.items) map.set(session.id, session)
    return map
  }, [active.items, archived.items])

  const ungroupedItems = useMemo(
    () => active.items.filter((session) => !session.group_id),
    [active.items],
  )

  const sortedGroups = useMemo(
    () => [...groups].sort((a, b) => a.name.localeCompare(b.name)),
    [groups],
  )

  const groupedSessions = useMemo(() => {
    const map = new Map<string, SessionSummary[]>()
    for (const session of active.items) {
      if (!session.group_id) continue
      const list = map.get(session.group_id) ?? []
      list.push(session)
      map.set(session.group_id, list)
    }
    return map
  }, [active.items])

  const orderedActiveIds = useMemo(() => {
    const ids: string[] = []
    for (const group of sortedGroups) {
      for (const session of groupedSessions.get(group.id) ?? []) ids.push(session.id)
    }
    for (const session of ungroupedItems) ids.push(session.id)
    return ids
  }, [sortedGroups, groupedSessions, ungroupedItems])

  const openFallbackAfterRemove = async (removedId: string) => {
    await refreshAll()
    if (removedId !== activeSessionId) return
    const fallback = pickFallbackSessionId(removedId, orderedActiveIds)
    if (fallback) onSelect(fallback)
    else {
      const { session_id } = await mutations.createSession()
      onSelect(session_id)
    }
  }

  const handleSessionAction = async (id: MenuActionId, sessionId: string) => {
    const session = sessionsById.get(sessionId)
    if (!session) return
    switch (id) {
      case 'resume':
        onSelect(session.id)
        break
      case 'new-group-from-session':
        setModal({ kind: 'newGroupFromSession', session })
        break
      case 'remove-from-group':
        await mutations.moveSession(session.id, null, session.revision)
        await refreshAll()
        break
      case 'rename':
        setModal({ kind: 'renameSession', session })
        break
      case 'mark-unread':
        await mutations.markUnread(session.id, session.revision)
        await refreshAll()
        break
      case 'archive':
        setModal({ kind: 'archive', session })
        break
      case 'unarchive':
        setModal({ kind: 'unarchive', session })
        break
      case 'delete-permanently':
        setModal({ kind: 'delete', session })
        break
      default:
        break
    }
  }

  const handleAddToGroup = async (groupId: string | null, sessionId: string) => {
    const session = sessionsById.get(sessionId)
    if (!session) return
    await mutations.moveSession(session.id, groupId, session.revision)
    await refreshAll()
  }

  const handleGroupAction = async (id: MenuActionId, groupId: string) => {
    const group = groups.find((candidate) => candidate.id === groupId)
    if (!group) return
    switch (id) {
      case 'start-in-group': {
        const { session_id } = await mutations.createGroupSession(groupId)
        onSelect(session_id, groupId)
        break
      }
      case 'rename-group':
        setModal({ kind: 'renameGroup', group })
        break
      case 'delete-group':
        setModal({ kind: 'deleteGroup', group })
        break
      default:
        break
    }
  }

  const handleNewSession = async () => {
    const { session_id } = await mutations.createSession()
    onSelect(session_id, null)
  }

  const confirmArchive = async () => {
    if (modal.kind !== 'archive') return
    const { session } = modal
    setModal({ kind: 'none' })
    await mutations.archiveSession(session.id, session.revision)
    await openFallbackAfterRemove(session.id)
  }

  const confirmDelete = async () => {
    if (modal.kind !== 'delete') return
    const { session } = modal
    setModal({ kind: 'none' })
    await mutations.deleteSession(session.id, session.revision)
    await openFallbackAfterRemove(session.id)
  }

  const confirmUnarchive = async () => {
    if (modal.kind !== 'unarchive') return
    const { session } = modal
    setModal({ kind: 'none' })
    await mutations.unarchiveSession(session.id, session.revision)
    await refreshAll()
  }

  const confirmClearArchived = async () => {
    setModal({ kind: 'none' })
    await mutations.clearArchived()
    await refreshAll()
  }

  const confirmRenameSession = async (title: string) => {
    if (modal.kind !== 'renameSession') return
    const { session } = modal
    setModal({ kind: 'none' })
    await mutations.renameSession(session.id, title, session.revision)
    await refreshAll()
  }

  const confirmRenameGroup = async (name: string) => {
    if (modal.kind !== 'renameGroup') return
    const { group } = modal
    setModal({ kind: 'none' })
    await mutations.renameGroup(group.id, name, group.revision)
    await refreshAll()
  }

  const confirmDeleteGroup = async () => {
    if (modal.kind !== 'deleteGroup') return
    const { group } = modal
    setModal({ kind: 'none' })
    await mutations.deleteGroup(group.id, group.revision)
    await refreshAll()
  }

  const confirmNewGroup = async (name: string) => {
    setModal({ kind: 'none' })
    await mutations.createGroup(name)
    await refreshAll()
  }

  const confirmNewGroupFromSession = async (name: string) => {
    if (modal.kind !== 'newGroupFromSession') return
    const { session } = modal
    setModal({ kind: 'none' })
    await mutations.newGroupFromSession(session.id, name, session.revision)
    await refreshAll()
  }

  const newSessionLabel = t(($) => $['agentDetail.configure.preview.sessionManagement.newSession'])
  const newGroupLabel = t(($) => $['agentDetail.configure.preview.sessionManagement.newGroup'])
  const searchPlaceholder = t(($) => $['agentDetail.configure.preview.sessionManagement.searchPlaceholder'])
  const emptyLabel = t(($) => $['agentDetail.configure.preview.sessionManagement.empty'])
  const loadMoreLabel = t(($) => $['agentDetail.configure.preview.sessionManagement.loadMore'])
  const ungroupedPartition = t(($) => $['agentDetail.configure.preview.sessionManagement.partition.ungrouped'])
  const archivedPartition = t(($) => $['agentDetail.configure.preview.sessionManagement.partition.archived'])

  const partitionMenuItems = (kind: 'ungrouped' | 'archived') =>
    groupMenuItems(kind).map((action) => ({
      action,
      label: action.id === 'new-session' ? newSessionLabel : t(($) => $['agentDetail.configure.preview.sessionManagement.menu.clearArchived']),
    }))

  const hasAnyActive = active.items.length > 0
  const hasAnyArchived = archived.items.length > 0
  const showEmpty = !groupsLoading && !active.isLoading && !hasAnyActive

  return (
    <div className="flex h-full flex-col gap-1 p-2">
      <div className="flex shrink-0 items-center gap-1">
        <button
          type="button"
          onClick={() => void handleNewSession()}
          className="flex flex-1 items-center gap-1.5 rounded-md px-2 py-1.5 text-left system-sm-medium text-text-secondary hover:bg-state-base-hover focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
        >
          <span aria-hidden className="i-ri-add-line size-4 shrink-0" />
          <span className="truncate">{newSessionLabel}</span>
        </button>
        <button
          type="button"
          onClick={() => setModal({ kind: 'newGroup' })}
          aria-label={newGroupLabel}
          className="shrink-0 rounded-md p-1.5 text-text-tertiary hover:bg-state-base-hover hover:text-text-secondary focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
        >
          <span aria-hidden className="i-ri-folder-add-line size-4" />
        </button>
      </div>

      <input
        value={search}
        onChange={(event) => setSearch(event.target.value)}
        placeholder={searchPlaceholder}
        className="w-full shrink-0 rounded-md border border-divider-subtle bg-components-input-bg px-2 py-1.5 body-sm-regular text-text-primary placeholder:text-text-quaternary focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
      />

      <div className="flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto">
        {sortedGroups.map((group) => {
          const sessions = groupedSessions.get(group.id) ?? []
          return (
            <div key={group.id}>
              <SessionGroup
                group={group}
                expanded={listState.expanded(group.id)}
                onToggle={() => listState.toggleCollapse(group.id)}
                onAction={(id, groupId) => void handleGroupAction(id, groupId)}
              />
              {listState.expanded(group.id) ? (
                <ul className="ml-2 flex flex-col gap-0.5">
                  {sessions.map((session) => (
                    <SessionListItem
                      key={session.id}
                      session={session}
                      isActive={session.id === activeSessionId}
                      groups={groups}
                      onSelect={onSelect}
                      onAction={(id, sid) => void handleSessionAction(id, sid)}
                      onAddToGroup={(groupId, sid) => void handleAddToGroup(groupId, sid)}
                    />
                  ))}
                </ul>
              ) : null}
            </div>
          )
        })}

        <div className="flex items-center rounded-md px-2 py-1.5">
          <button
            type="button"
            onClick={() => listState.toggleCollapse('ungrouped')}
            aria-expanded={listState.expanded('ungrouped')}
            className="flex min-w-0 flex-1 items-center gap-1.5 text-left system-2xs-medium-uppercase text-text-quaternary"
          >
            <span
              aria-hidden
              className={`i-ri-arrow-down-s-line size-3.5 shrink-0 transition-transform ${
                listState.expanded('ungrouped') ? '' : '-rotate-90'
              }`}
            />
            <span className="truncate">{ungroupedPartition}</span>
            <span className="ml-auto shrink-0">{counts?.ungrouped_count ?? ungroupedItems.length}</span>
          </button>
          <SessionRowMenu
            open={ungroupedMenuOpen}
            onOpenChange={setUngroupedMenuOpen}
            items={partitionMenuItems('ungrouped')}
            onAction={(id) => {
              if (id === 'new-session') void handleNewSession()
            }}
            ariaLabel={ungroupedPartition}
          />
        </div>
        {listState.expanded('ungrouped') ? (
          <ul className="ml-2 flex flex-col gap-0.5">
            {ungroupedItems.map((session) => (
              <SessionListItem
                key={session.id}
                session={session}
                isActive={session.id === activeSessionId}
                groups={groups}
                onSelect={onSelect}
                onAction={(id, sid) => void handleSessionAction(id, sid)}
                onAddToGroup={(groupId, sid) => void handleAddToGroup(groupId, sid)}
              />
            ))}
          </ul>
        ) : null}

        <div className="flex items-center rounded-md px-2 py-1.5">
          <button
            type="button"
            onClick={() => {
              setArchivedExpanded((value) => !value)
              listState.toggleCollapse('archived')
            }}
            aria-expanded={listState.expanded('archived')}
            className="flex min-w-0 flex-1 items-center gap-1.5 text-left system-2xs-medium-uppercase text-text-quaternary"
          >
            <span
              aria-hidden
              className={`i-ri-arrow-down-s-line size-3.5 shrink-0 transition-transform ${
                listState.expanded('archived') ? '' : '-rotate-90'
              }`}
            />
            <span className="truncate">{archivedPartition}</span>
            <span className="ml-auto shrink-0">{counts?.archived_count ?? 0}</span>
          </button>
          <SessionRowMenu
            open={archivedMenuOpen}
            onOpenChange={setArchivedMenuOpen}
            items={partitionMenuItems('archived')}
            onAction={(id) => {
              if (id === 'clear-archived') setModal({ kind: 'clearArchived' })
            }}
            ariaLabel={archivedPartition}
          />
        </div>
        {listState.expanded('archived') ? (
          <ul className="ml-2 flex flex-col gap-0.5">
            {archived.items.map((session) => (
              <SessionListItem
                key={session.id}
                session={session}
                variant="archived"
                isActive={session.id === activeSessionId}
                groups={groups}
                onSelect={onSelect}
                onAction={(id, sid) => void handleSessionAction(id, sid)}
                onAddToGroup={(groupId, sid) => void handleAddToGroup(groupId, sid)}
              />
            ))}
            {archived.hasMore ? (
              <li>
                <button
                  type="button"
                  onClick={archived.loadMore}
                  className="w-full rounded-md px-2 py-1 text-left system-sm-regular text-text-tertiary hover:bg-state-base-hover"
                >
                  {loadMoreLabel}
                </button>
              </li>
            ) : null}
          </ul>
        ) : null}

        {active.hasMore ? (
          <button
            type="button"
            onClick={active.loadMore}
            className="rounded-md px-2 py-1 text-left system-sm-regular text-text-tertiary hover:bg-state-base-hover"
          >
            {loadMoreLabel}
          </button>
        ) : null}

        {showEmpty ? (
          <div className="px-3 py-2 body-xs-regular text-text-tertiary">{emptyLabel}</div>
        ) : null}
      </div>

      <SessionArchiveDialog
        open={modal.kind === 'archive'}
        onConfirm={() => void confirmArchive()}
        onCancel={() => setModal({ kind: 'none' })}
      />
      <SessionUnarchiveDialog
        open={modal.kind === 'unarchive'}
        onConfirm={() => void confirmUnarchive()}
        onCancel={() => setModal({ kind: 'none' })}
      />
      <SessionDeleteDialog
        open={modal.kind === 'delete'}
        onConfirm={() => void confirmDelete()}
        onCancel={() => setModal({ kind: 'none' })}
      />
      <SessionClearArchivedDialog
        open={modal.kind === 'clearArchived'}
        onConfirm={() => void confirmClearArchived()}
        onCancel={() => setModal({ kind: 'none' })}
      />
      <PromptDialog
        open={modal.kind === 'renameSession'}
        title={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.rename.title'])}
        placeholder={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.rename.placeholder'])}
        initialValue={modal.kind === 'renameSession' ? modal.session.title : ''}
        confirmLabel={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.rename.confirm'])}
        cancelLabel={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.cancel'])}
        onConfirm={(value) => void confirmRenameSession(value)}
        onCancel={() => setModal({ kind: 'none' })}
      />
      <PromptDialog
        open={modal.kind === 'renameGroup'}
        title={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.renameGroup.title'])}
        placeholder={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.renameGroup.placeholder'])}
        initialValue={modal.kind === 'renameGroup' ? modal.group.name : ''}
        confirmLabel={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.renameGroup.confirm'])}
        cancelLabel={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.cancel'])}
        onConfirm={(value) => void confirmRenameGroup(value)}
        onCancel={() => setModal({ kind: 'none' })}
      />
      <PromptDialog
        open={modal.kind === 'newGroup' || modal.kind === 'newGroupFromSession'}
        title={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.newGroup.title'])}
        placeholder={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.newGroup.placeholder'])}
        confirmLabel={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.newGroup.confirm'])}
        cancelLabel={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.cancel'])}
        onConfirm={(value) => {
          if (modal.kind === 'newGroupFromSession') void confirmNewGroupFromSession(value)
          else void confirmNewGroup(value)
        }}
        onCancel={() => setModal({ kind: 'none' })}
      />
      <ConfirmDialog
        open={modal.kind === 'deleteGroup'}
        title={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.deleteGroup.title'])}
        body={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.deleteGroup.body'])}
        confirmLabel={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.deleteGroup.confirm'])}
        cancelLabel={t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.cancel'])}
        tone="danger"
        onConfirm={() => void confirmDeleteGroup()}
        onCancel={() => setModal({ kind: 'none' })}
      />
    </div>
  )
}
