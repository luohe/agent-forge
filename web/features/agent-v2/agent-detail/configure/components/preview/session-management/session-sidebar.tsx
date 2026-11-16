'use client'

// Session-management sidebar: a compact toolbar (🔍 expandable search,
// ⚡ running-only toggle, ＋ New group, ＋ New session), custom groups, the
// Ungrouped partition, and a lazily-fetched Archived partition. Run status is
// a per-session attribute, never a grouping axis: the ⚡ toggle is a VIEW
// filter that narrows every partition in place (client-side over the loaded
// catalog, like search), while the partitions themselves always stay mounted.
// A green dot on the row marks the in-flight session regardless.
// It is a pure view over the Catalog: the Runner and Catalog remain the sources
// of truth, and every mutation goes through the management transport with
// If-Match.
//
// Groups are rendered from the group list; group sessions are partitioned
// client-side from the single active catalog (keyset-ordered by last activity).
//
// Create/rename are inline (an `InlineNameInput` on the row, or an inline
// new-group row) instead of dialogs; only destructive actions keep a confirm
// dialog. Typography mirrors the workspace file tree: `system-sm-regular
// text-text-secondary` labels, `system-xs-semibold-uppercase text-text-secondary`
// partition headers, `system-xs-regular text-text-tertiary` meta.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { pickFallbackSessionId } from './active-session-fallback'
import { ConfirmDialog } from './confirm-dialog'
import { InlineNameInput } from './inline-name-input'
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
  | { kind: 'deleteGroup'; group: SessionGroupType }

type NewGroupDraft =
  | { kind: 'plain' }
  | { kind: 'fromSession'; session: SessionSummary }

export type SessionSidebarProps = {
  transport: SessionManagementTransport
  activeSessionId: string | null
  // Selecting a session. A second argument is supplied only for a just-created
  // draft: `null` for a top-level draft (Ungrouped), a group id for a group
  // draft. Omitted (undefined) when selecting an existing session, so the
  // parent can distinguish "clear any pending draft group" from "new draft".
  onSelect: (sessionId: string, draftGroupId?: string | null) => void
  // Incremented by the parent after a message is sent. A just-created draft has
  // no catalog row until its first message, so the sidebar reloads on change to
  // surface it without a manual refresh.
  catalogRevision?: number
}

export function SessionSidebar({
  transport,
  activeSessionId,
  onSelect,
  catalogRevision = 0,
}: SessionSidebarProps) {
  const { t } = useTranslation('agentV2')

  const [search, setSearch] = useState('')
  const [searchOpen, setSearchOpen] = useState(false)
  // Run-status view filter: narrows every partition to in-flight sessions
  // WITHOUT changing the grouping (client-side, like search — the catalog
  // query has no run_status dimension).
  const [runningOnly, setRunningOnly] = useState(false)
  const [modal, setModal] = useState<ModalState>({ kind: 'none' })
  const [newGroupDraft, setNewGroupDraft] = useState<NewGroupDraft | null>(null)
  const [archivedExpanded, setArchivedExpanded] = useState(false)
  const [ungroupedMenuOpen, setUngroupedMenuOpen] = useState(false)
  const [archivedMenuOpen, setArchivedMenuOpen] = useState(false)
  const searchInputRef = useRef<HTMLInputElement>(null)
  const listState = useSessionListState()
  // While a query is active the catalog items are already filtered server-side,
  // so the badges must count the FILTERED view (client-side), not the server's
  // unfiltered totals — otherwise the numbers never follow the search.
  const searching = search.trim() !== ''

  const { groups, counts, isLoading: groupsLoading, reload: reloadGroups } = useSessionGroups(transport)
  const active = useSessionCatalog(transport, { status: 'active', q: search })
  // Archived is lazy: fetched only when its partition is expanded, or while a
  // filter narrows the view (search / running-only), so its badge can show the
  // filtered count — archived sessions can be mid-run too.
  const archived = useSessionCatalog(transport, {
    status: 'archived',
    q: search,
    enabled: archivedExpanded || searching || runningOnly,
  })
  const activeReload = active.reload
  const archivedReload = archived.reload
  const mutations = useSessionMutations(transport, {
    onVersionConflict: () => {
      reloadGroups()
      activeReload()
      archivedReload()
    },
  })

  const refreshAll = useCallback(() => {
    reloadGroups()
    activeReload()
    archivedReload()
  }, [reloadGroups, activeReload, archivedReload])

  // Reload when the runtime reports a new message, so a draft's first message
  // (which creates its catalog row) surfaces the session in the list.
  const initialRevisionRef = useRef(catalogRevision)
  useEffect(() => {
    if (catalogRevision === initialRevisionRef.current) return
    void refreshAll()
  }, [catalogRevision, refreshAll])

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
  // 未过滤的 ungroupedItems 还供 fallback 导航使用；可见列表才是过滤后的。
  const matchesRun = useCallback(
    (session: SessionSummary) => !runningOnly || session.run_status === 'running',
    [runningOnly],
  )
  const visibleUngroupedItems = useMemo(
    () => ungroupedItems.filter(matchesRun),
    [ungroupedItems, matchesRun],
  )
  // The ⚡ chip reads "运行中·N": N is the running sessions across the LOADED
  // catalogs (active + archived). A search query narrows the catalogs first,
  // so the count follows the search view automatically; the archived side is
  // lazy and only joins once loaded/expanded/filtering.
  const runningCount = useMemo(
    () =>
      active.items.filter((session) => session.run_status === 'running').length
        + archived.items.filter((session) => session.run_status === 'running').length,
    [active.items, archived.items],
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
      case 'new-group-from-session':
        setNewGroupDraft({ kind: 'fromSession', session })
        break
      case 'remove-from-group':
        await mutations.moveSession(session.id, null, session.revision)
        await refreshAll()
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

  const handleRenameSession = async (sessionId: string, name: string) => {
    const session = sessionsById.get(sessionId)
    if (!session) return
    await mutations.renameSession(session.id, name, session.revision)
    await refreshAll()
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
      case 'delete-group':
        setModal({ kind: 'deleteGroup', group })
        break
      default:
        break
    }
  }

  const handleRenameGroup = async (groupId: string, name: string) => {
    const group = groups.find((candidate) => candidate.id === groupId)
    if (!group) return
    await mutations.renameGroup(group.id, name, group.revision)
    await refreshAll()
  }

  const handleNewSession = async () => {
    const { session_id } = await mutations.createSession()
    onSelect(session_id, null)
  }

  const commitNewGroup = async (draft: NewGroupDraft, name: string) => {
    setNewGroupDraft(null)
    if (draft.kind === 'fromSession') {
      await mutations.newGroupFromSession(draft.session.id, name, draft.session.revision)
    } else {
      await mutations.createGroup(name)
    }
    await refreshAll()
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

  const confirmDeleteGroup = async () => {
    if (modal.kind !== 'deleteGroup') return
    const { group } = modal
    setModal({ kind: 'none' })
    await mutations.deleteGroup(group.id, group.revision)
    await refreshAll()
  }

  const newSessionLabel = t(($) => $['agentDetail.configure.preview.sessionManagement.newSession'])
  const newGroupLabel = t(($) => $['agentDetail.configure.preview.sessionManagement.newGroup'])
  const searchCloseAria = t(($) => $['agentDetail.configure.preview.sessionManagement.searchCloseAria'])
  const newGroupPlaceholder = t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.newGroup.placeholder'])
  const searchPlaceholder = t(($) => $['agentDetail.configure.preview.sessionManagement.searchPlaceholder'])
  const emptyLabel = t(($) => $['agentDetail.configure.preview.sessionManagement.empty'])
  const loadMoreLabel = t(($) => $['agentDetail.configure.preview.sessionManagement.loadMore'])
  const ungroupedPartition = t(($) => $['agentDetail.configure.preview.sessionManagement.partition.ungrouped'])
  const archivedPartition = t(($) => $['agentDetail.configure.preview.sessionManagement.partition.archived'])
  const runningViewLabel = t(($) => $['agentDetail.configure.preview.sessionManagement.view.running'])
  const filterRunningAria = t(($) => $['agentDetail.configure.preview.sessionManagement.view.filterRunningAria'])

  const partitionMenuItems = (kind: 'ungrouped' | 'archived') =>
    groupMenuItems(kind).map((action) => ({
      action,
      label: action.id === 'new-session' ? newSessionLabel : t(($) => $['agentDetail.configure.preview.sessionManagement.menu.clearArchived']),
    }))

  const hasAnySessions = searching || runningOnly
    ? visibleUngroupedItems.length > 0
      || groupedSessions.size > 0
    : active.items.length > 0
  const showEmpty = !groupsLoading && !active.isLoading && !hasAnySessions

  const closeSearch = () => {
    setSearch('')
    setSearchOpen(false)
  }

  // Focus the inline search input as soon as it expands (🔍 click).
  useEffect(() => {
    if (searchOpen) searchInputRef.current?.focus()
  }, [searchOpen])

  return (
    <div className="flex h-full flex-col gap-1 p-2">
      {/* Toolbar: 🔍 expands into an inline search input, ＋ New group,
          ＋ New session. */}
      <div className="flex h-6 shrink-0 items-center gap-1">
        {searchOpen ? (
          <>
            <span aria-hidden className="i-ri-search-line ml-1 size-4 shrink-0 text-text-tertiary" />
            <input
              ref={searchInputRef}
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Escape') closeSearch()
              }}
              placeholder={searchPlaceholder}
              aria-label={searchPlaceholder}
              className="h-6 min-w-0 flex-1 rounded-md bg-components-input-bg px-1 system-sm-regular text-text-primary placeholder:text-text-quaternary outline-hidden"
            />
            <button
              type="button"
              aria-label={searchCloseAria}
              onClick={closeSearch}
              className="flex size-6 shrink-0 items-center justify-center rounded-md text-text-tertiary hover:bg-state-base-hover hover:text-text-secondary focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
            >
              <span aria-hidden className="i-ri-close-line size-4" />
            </button>
          </>
        ) : (
          <>
            <div className="ml-auto flex shrink-0 items-center gap-1">
              {/* 「运行中·N」chip: same capsule UI as the old ⚡ filter button
                  (h-6 rounded-md px-1.5, size-3.5 icon, xs-medium text), only
                  the semantics changed — it narrows every partition in place to
                  in-flight sessions instead of hiding the Archived partition. */}
              <button
                type="button"
                aria-pressed={runningOnly}
                aria-label={filterRunningAria}
                onClick={() => setRunningOnly((value) => !value)}
                className={`flex h-6 min-w-0 items-center gap-1 rounded-md px-1.5 system-xs-medium ${runningOnly ? 'bg-state-base-active text-text-primary' : 'text-text-secondary hover:bg-state-base-hover'} focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden`}
              >
                <span aria-hidden className="i-ri-flashlight-line size-3.5 shrink-0" />
                <span className="shrink-0">{`${runningViewLabel}·${runningCount}`}</span>
              </button>
              <button
                type="button"
                aria-label={searchPlaceholder}
                onClick={() => setSearchOpen(true)}
                className="flex size-6 shrink-0 items-center justify-center rounded-md text-text-tertiary hover:bg-state-base-hover hover:text-text-secondary focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
              >
                <span aria-hidden className="i-ri-search-line size-4" />
              </button>
              <button
                type="button"
                onClick={() => setNewGroupDraft({ kind: 'plain' })}
                className="flex h-6 shrink-0 items-center gap-1 rounded-md px-1.5 system-xs-medium text-text-secondary hover:bg-state-base-hover focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
              >
                <span aria-hidden className="i-ri-add-line size-3.5 shrink-0" />
                <span className="truncate">{newGroupLabel}</span>
              </button>
              <button
                type="button"
                aria-label={newSessionLabel}
                onClick={() => void handleNewSession()}
                className="flex size-6 shrink-0 items-center justify-center rounded-md text-text-tertiary hover:bg-state-base-hover hover:text-text-secondary focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
              >
                <span aria-hidden className="i-ri-chat-new-line size-4" />
              </button>
            </div>
          </>
        )}
      </div>

      <div className="flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto">
        {newGroupDraft ? (
          <div className="px-1 py-0.5">
            <InlineNameInput
              key={newGroupDraft.kind === 'fromSession' ? newGroupDraft.session.id : 'plain'}
              placeholder={newGroupPlaceholder}
              ariaLabel={newGroupLabel}
              onCommit={(name) => void commitNewGroup(newGroupDraft, name)}
              onCancel={() => setNewGroupDraft(null)}
            />
          </div>
        ) : null}

        {sortedGroups.map((group) => {
          const sessions = (groupedSessions.get(group.id) ?? []).filter(matchesRun)
          const filtering = searching || runningOnly
          return (
            <div key={group.id}>
              <SessionGroup
                group={group}
                countOverride={filtering ? sessions.length : undefined}
                expanded={listState.expanded(group.id)}
                onToggle={() => listState.toggleCollapse(group.id)}
                onAction={(id, groupId) => void handleGroupAction(id, groupId)}
                onRename={(groupId, name) => handleRenameGroup(groupId, name)}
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
                      onRename={(sid, name) => handleRenameSession(sid, name)}
                    />
                  ))}
                </ul>
              ) : null}
            </div>
          )
        })}

        <div className="flex items-center rounded-md px-2">
          <button
            type="button"
            onClick={() => listState.toggleCollapse('ungrouped')}
            aria-expanded={listState.expanded('ungrouped')}
            className="flex h-6 min-w-0 flex-1 items-center gap-1.5 text-left system-xs-semibold-uppercase text-text-secondary"
          >
            <span
              aria-hidden
              className={`i-ri-arrow-down-s-line size-4 shrink-0 text-text-tertiary transition-transform ${
                listState.expanded('ungrouped') ? '' : '-rotate-90'
              }`}
            />
            <span className="truncate">{ungroupedPartition}</span>
            <span className="ml-auto shrink-0 system-xs-regular text-text-tertiary">
              {searching || runningOnly ? visibleUngroupedItems.length : (counts?.ungrouped_count ?? ungroupedItems.length)}
            </span>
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
            {visibleUngroupedItems.map((session) => (
              <SessionListItem
                key={session.id}
                session={session}
                isActive={session.id === activeSessionId}
                groups={groups}
                onSelect={onSelect}
                onAction={(id, sid) => void handleSessionAction(id, sid)}
                onAddToGroup={(groupId, sid) => void handleAddToGroup(groupId, sid)}
                onRename={(sid, name) => handleRenameSession(sid, name)}
              />
            ))}
          </ul>
        ) : null}

        <div className="flex items-center rounded-md px-2">
          <button
            type="button"
            onClick={() => {
              setArchivedExpanded((value) => !value)
              listState.toggleCollapse('archived')
            }}
            aria-expanded={listState.expanded('archived')}
            className="flex h-6 min-w-0 flex-1 items-center gap-1.5 text-left system-xs-semibold-uppercase text-text-secondary"
          >
            <span
              aria-hidden
              className={`i-ri-arrow-down-s-line size-4 shrink-0 text-text-tertiary transition-transform ${
                listState.expanded('archived') ? '' : '-rotate-90'
              }`}
            />
            <span className="truncate">{archivedPartition}</span>
            <span className="ml-auto shrink-0 system-xs-regular text-text-tertiary">
              {searching || runningOnly
                ? archived.items.filter(matchesRun).length
                : (counts?.archived_count ?? 0)}
            </span>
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
            {archived.items.filter(matchesRun).map((session) => (
              <SessionListItem
                key={session.id}
                session={session}
                variant="archived"
                isActive={session.id === activeSessionId}
                groups={groups}
                onSelect={onSelect}
                onAction={(id, sid) => void handleSessionAction(id, sid)}
                onAddToGroup={(groupId, sid) => void handleAddToGroup(groupId, sid)}
                onRename={(sid, name) => handleRenameSession(sid, name)}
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
          <div className="px-3 py-2 system-xs-regular text-text-tertiary">{emptyLabel}</div>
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
