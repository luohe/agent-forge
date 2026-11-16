'use client'

// A single session row + its row-end 「···」 menu. The menu is CONTROLLED so the
// row's right-click (contextmenu) and the 「···」 button open the SAME menu —
// the browser context menu is suppressed via preventDefault. There is no
// drag/reorder anywhere; the menu contract lives in `session-menu.ts`.
//
// Typography mirrors the workspace file tree (`FileTreeLabel`/row): rows are
// h-6 / rounded-md, labels `system-sm-regular text-text-secondary`, selected
// rows `bg-state-base-active` + `system-sm-medium text-text-primary`. Renaming
// is inline (an `InlineNameInput` replaces the label) rather than a dialog.

import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { InlineNameInput } from './inline-name-input'
import {
  activeSessionMenuItems,
  archivedSessionMenuItems,
  visibleMenuActions,
} from './session-menu'
import type { MenuAction, MenuActionId } from './session-menu'
import type { SessionGroup, SessionSummary } from './types'

type MenuItemSpec = { action: MenuAction; label: string }

export type GroupPicker = {
  groups: SessionGroup[]
  ungroupedLabel: string
  // Whether the 移出分组/Ungrouped entry is offered. Hidden when the session is
  // already ungrouped — moving it to "no group" would be a no-op, the same
  // class of dead option as listing its own group.
  showUngrouped: boolean
  onAddToGroup: (groupId: string | null) => void
}

export type SessionRowMenuProps = {
  open: boolean
  onOpenChange: (open: boolean) => void
  items: MenuItemSpec[]
  groupPicker?: GroupPicker
  onAction: (id: MenuActionId) => void
  ariaLabel: string
}

const menuButtonClass =
  'flex w-full items-center rounded-md px-2 py-1 text-left system-sm-regular text-text-secondary hover:bg-state-base-hover focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden'

export function SessionRowMenu({
  open,
  onOpenChange,
  items,
  groupPicker,
  onAction,
  ariaLabel,
}: SessionRowMenuProps) {
  // The group picker is a HOVER-activated flyout (移入即展开; a click toggles it
  // too, for touch/keyboard). It renders with `position: fixed` anchored to the
  // item's bounding rect so it escapes the sidebar's overflow context — an
  // absolutely-positioned flyout inside the scrollable list is clipped, which
  // is exactly why the groups were invisible before.
  const [flyoutOpen, setFlyoutOpen] = useState(false)
  const groupItemRef = useRef<HTMLLIElement>(null)
  const flyoutCloseTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const rootRef = useRef<HTMLDivElement>(null)

  const closeMenu = () => {
    setFlyoutOpen(false)
    onOpenChange(false)
  }

  const openFlyout = () => {
    if (flyoutCloseTimerRef.current) {
      clearTimeout(flyoutCloseTimerRef.current)
      flyoutCloseTimerRef.current = null
    }
    setFlyoutOpen(true)
  }

  const scheduleFlyoutClose = () => {
    if (flyoutCloseTimerRef.current) clearTimeout(flyoutCloseTimerRef.current)
    // A short delay bridges the pointer gap between the menu item and the flyout.
    flyoutCloseTimerRef.current = setTimeout(() => setFlyoutOpen(false), 150)
  }

  useEffect(() => {
    if (!open) return
    const close = () => {
      setFlyoutOpen(false)
      onOpenChange(false)
    }
    const closeOnOutside = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) close()
    }
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') close()
    }
    // Any scroll detaches the fixed-position flyout from its anchor — close it.
    const closeFlyoutOnScroll = () => setFlyoutOpen(false)
    document.addEventListener('mousedown', closeOnOutside)
    document.addEventListener('keydown', closeOnEscape)
    document.addEventListener('scroll', closeFlyoutOnScroll, true)
    return () => {
      document.removeEventListener('mousedown', closeOnOutside)
      document.removeEventListener('keydown', closeOnEscape)
      document.removeEventListener('scroll', closeFlyoutOnScroll, true)
    }
  }, [open, onOpenChange])

  useEffect(() => () => {
    if (flyoutCloseTimerRef.current) clearTimeout(flyoutCloseTimerRef.current)
  }, [])

  // Layout read while the flyout is open: the anchor row is mounted at that
  // point, so the ref is always populated here.
  const flyoutRect = flyoutOpen ? groupItemRef.current?.getBoundingClientRect() : undefined

  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        aria-label={ariaLabel}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={(event) => {
          event.stopPropagation()
          if (open) closeMenu()
          else onOpenChange(true)
        }}
        className="ml-1 invisible shrink-0 rounded-md p-1 text-text-tertiary hover:bg-state-base-hover hover:text-text-secondary group-hover:visible focus-visible:visible focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
      >
        <span aria-hidden className="i-ri-more-2-fill size-4" />
      </button>

      {open ? (
        <ul
          role="menu"
          className="absolute top-full right-0 z-20 min-w-44 rounded-lg border border-divider-subtle bg-components-panel-bg py-1 shadow-lg"
        >
          {items.map((item) => {
            if (item.action.id === 'add-to-group' && groupPicker) {
              return (
                <li
                  key={item.action.id}
                  role="none"
                  ref={groupItemRef}
                  onMouseEnter={openFlyout}
                  onMouseLeave={scheduleFlyoutClose}
                >
                  <button
                    type="button"
                    role="menuitem"
                    aria-haspopup="menu"
                    aria-expanded={flyoutOpen}
                    onClick={() => setFlyoutOpen((value) => !value)}
                    className={`${menuButtonClass} justify-between`}
                  >
                    <span>{item.label}</span>
                    <span
                      aria-hidden
                      className="i-ri-arrow-right-s-line size-4 shrink-0 text-text-tertiary"
                    />
                  </button>
                  {flyoutOpen && flyoutRect ? (
                    <ul
                      role="menu"
                      aria-label={item.label}
                      style={{ left: flyoutRect.right - 4, top: flyoutRect.top - 4 }}
                      onMouseEnter={openFlyout}
                      onMouseLeave={scheduleFlyoutClose}
                      className="fixed z-30 max-h-64 min-w-44 overflow-y-auto rounded-lg border border-divider-subtle bg-components-panel-bg py-1 shadow-lg"
                    >
                      {groupPicker.groups.map((group) => (
                        <li key={group.id} role="none">
                          <button
                            type="button"
                            role="menuitem"
                            onClick={() => {
                              groupPicker.onAddToGroup(group.id)
                              closeMenu()
                            }}
                            className={menuButtonClass}
                          >
                            <span className="truncate">{group.name}</span>
                          </button>
                        </li>
                      ))}
                      {groupPicker.showUngrouped && groupPicker.groups.length > 0 ? (
                        <hr className="my-1 border-t border-divider-subtle" />
                      ) : null}
                      {groupPicker.showUngrouped ? (
                        <li role="none">
                          <button
                            type="button"
                            role="menuitem"
                            onClick={() => {
                              groupPicker.onAddToGroup(null)
                              closeMenu()
                            }}
                            className={menuButtonClass}
                          >
                            {groupPicker.ungroupedLabel}
                          </button>
                        </li>
                      ) : null}
                    </ul>
                  ) : null}
                </li>
              )
            }
            return (
              <li key={item.action.id} role="none">
                <button
                  type="button"
                  role="menuitem"
                  disabled={item.action.disabled}
                  onClick={() => {
                    onAction(item.action.id)
                    closeMenu()
                  }}
                  className={`${menuButtonClass} disabled:opacity-50`}
                >
                  {item.label}
                </button>
              </li>
            )
          })}
        </ul>
      ) : null}
    </div>
  )
}

export type SessionListItemProps = {
  session: SessionSummary
  variant?: 'active' | 'archived'
  isActive: boolean
  groups: SessionGroup[]
  onSelect: (id: string) => void
  onAction: (id: MenuActionId, sessionId: string) => void
  onAddToGroup: (groupId: string | null, sessionId: string) => void
  onRename: (sessionId: string, name: string) => Promise<void>
}

export function SessionListItem({
  session,
  variant = 'active',
  isActive,
  groups,
  onSelect,
  onAction,
  onAddToGroup,
  onRename,
}: SessionListItemProps) {
  const { t } = useTranslation('agentV2')
  const [menuOpen, setMenuOpen] = useState(false)
  const [editing, setEditing] = useState(false)

  const menuActions =
    variant === 'active'
      ? activeSessionMenuItems({ inGroup: session.group_id !== null, unread: session.unread })
      : archivedSessionMenuItems()

  const label = (id: MenuActionId): string => {
    switch (id) {
      case 'new-group-from-session':
        return t(($) => $['agentDetail.configure.preview.sessionManagement.menu.newGroupFromSession'])
      case 'add-to-group':
        return t(($) => $['agentDetail.configure.preview.sessionManagement.menu.addToGroup'])
      case 'remove-from-group':
        return t(($) => $['agentDetail.configure.preview.sessionManagement.menu.removeFromGroup'])
      case 'rename':
        return t(($) => $['agentDetail.configure.preview.sessionManagement.menu.rename'])
      case 'mark-unread':
        return t(($) => $['agentDetail.configure.preview.sessionManagement.menu.markUnread'])
      case 'archive':
        return t(($) => $['agentDetail.configure.preview.sessionManagement.menu.archive'])
      case 'unarchive':
        return t(($) => $['agentDetail.configure.preview.sessionManagement.menu.unarchive'])
      case 'delete-permanently':
        return t(($) => $['agentDetail.configure.preview.sessionManagement.menu.deletePermanently'])
      default:
        return id
    }
  }

  // With no custom groups at all the picker would be empty — drop the item.
  const items: MenuItemSpec[] = visibleMenuActions(menuActions)
    .filter((action) => action.id !== 'add-to-group' || groups.length > 0)
    .map((action) => ({
      action,
      label: label(action.id),
    }))

  const handleAction = (id: MenuActionId) => {
    // Rename edits the row inline; everything else forwards to the sidebar.
    if (id === 'rename') {
      setEditing(true)
      return
    }
    onAction(id, session.id)
  }

  const handleRenameCommit = (name: string) => {
    setEditing(false)
    if (name === session.title) return
    void onRename(session.id, name).catch(() => {
      // Parent surfaces the failure (and reloads on a version conflict).
    })
  }

  const draftLabel = t(($) => $['agentDetail.configure.preview.sessionManagement.draft'])
  const unreadAria = t(($) => $['agentDetail.configure.preview.sessionManagement.unreadAria'])
  const runningAria = t(($) => $['agentDetail.configure.preview.sessionManagement.runningAria'])
  const buttonAria = t(($) => $['agentDetail.configure.preview.sessionManagement.menu.buttonAria'])
  const archiveAria = t(($) => $['agentDetail.configure.preview.sessionManagement.menu.archive'])
  const renameAria = t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.rename.title'])
  const ungroupedLabel = t(($) => $['agentDetail.configure.preview.sessionManagement.menu.ungroupedOption'])

  const groupPicker: GroupPicker = {
    // The session's own group is not a valid move target — exclude it so the
    // flyout never offers "move into where it already is".
    groups: groups.filter((group) => group.id !== session.group_id),
    ungroupedLabel,
    showUngrouped: session.group_id !== null,
    onAddToGroup: (groupId) => onAddToGroup(groupId, session.id),
  }

  return (
    <li
      className="group relative flex items-center rounded-md"
      onContextMenu={(event) => {
        event.preventDefault()
        setMenuOpen((value) => !value)
      }}
    >
      {editing ? (
        <div className="min-w-0 flex-1">
          <InlineNameInput
            initialValue={session.title}
            selectAll
            ariaLabel={renameAria}
            onCommit={handleRenameCommit}
            onCancel={() => setEditing(false)}
          />
        </div>
      ) : (
        <button
          type="button"
          onClick={() => onSelect(session.id)}
          aria-current={isActive}
          className={`flex h-6 min-w-0 flex-1 items-center gap-2 rounded-md px-2 text-start outline-hidden hover:bg-state-base-hover focus-visible:ring-2 focus-visible:ring-state-accent-solid ${
            isActive ? 'bg-state-base-active' : ''
          }`}
        >
          {/* One marker slot in front of the title: a green dot marks an in-flight
              (long) run, an orange dot marks an unread session. Run status takes
              precedence — a running session reads as "running" even while it is
              also unread — so the two states never render side-by-side. */}
          <span
            aria-label={session.run_status === 'running' ? runningAria : unreadAria}
            className={`size-2 shrink-0 rounded-full ${
              session.run_status === 'running'
                ? 'bg-components-badge-status-light-success-bg'
                : session.unread
                  ? 'bg-text-warning'
                  : 'bg-transparent'
            }`}
          />
          <span
            className={`w-0 min-w-0 flex-1 truncate ${
              isActive
                ? 'system-sm-medium text-text-primary'
                : 'system-sm-regular text-text-secondary'
            }`}
          >
            {session.title || draftLabel}
          </span>
        </button>
      )}
      {/* Archive is a dedicated row button (回收站-style icon), not a menu
          item — one click from the list, executes directly (no confirm dialog). */}
      {variant === 'active' ? (
        <button
          type="button"
          aria-label={archiveAria}
          onClick={(event) => {
            event.stopPropagation()
            handleAction('archive')
          }}
          className="ml-1 invisible shrink-0 rounded-md p-1 text-text-tertiary hover:bg-state-base-hover hover:text-text-secondary group-hover:visible focus-visible:visible focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
        >
          <span aria-hidden className="i-ri-delete-bin-line size-4" />
        </button>
      ) : null}
      <SessionRowMenu
        open={menuOpen}
        onOpenChange={setMenuOpen}
        items={items}
        groupPicker={groupPicker}
        onAction={handleAction}
        ariaLabel={buttonAria}
      />
    </li>
  )
}
