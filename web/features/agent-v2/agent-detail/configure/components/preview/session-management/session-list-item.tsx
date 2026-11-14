'use client'

// A single session row + its row-end 「···」 menu. The menu is CONTROLLED so the
// row's right-click (contextmenu) and the 「···」 button open the SAME menu —
// the browser context menu is suppressed via preventDefault. There is no
// drag/reorder anywhere; the menu contract lives in `session-menu.ts`.

import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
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
  'rounded-md px-2 py-1 text-left system-sm-regular text-text-secondary hover:bg-state-base-hover focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden'

export function SessionRowMenu({
  open,
  onOpenChange,
  items,
  groupPicker,
  onAction,
  ariaLabel,
}: SessionRowMenuProps) {
  const [showGroupPicker, setShowGroupPicker] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    const closeOnOutside = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) onOpenChange(false)
    }
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onOpenChange(false)
    }
    document.addEventListener('mousedown', closeOnOutside)
    document.addEventListener('keydown', closeOnEscape)
    return () => {
      document.removeEventListener('mousedown', closeOnOutside)
      document.removeEventListener('keydown', closeOnEscape)
    }
  }, [open, onOpenChange])

  useEffect(() => {
    if (!open) setShowGroupPicker(false)
  }, [open])

  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        aria-label={ariaLabel}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={(event) => {
          event.stopPropagation()
          onOpenChange(!open)
        }}
        className="ml-1 hidden shrink-0 rounded-md p-1 text-text-tertiary hover:bg-state-base-hover hover:text-text-secondary group-hover:block focus-visible:block focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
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
                <li key={item.action.id} role="none" className="relative">
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => setShowGroupPicker((value) => !value)}
                    className={`flex w-full items-center justify-between ${menuButtonClass}`}
                  >
                    <span>{item.label}</span>
                    <span aria-hidden className="i-ri-arrow-right-s-line size-4" />
                  </button>
                  {showGroupPicker ? (
                    <ul
                      role="menu"
                      className="absolute top-0 left-full min-w-40 rounded-lg border border-divider-subtle bg-components-panel-bg py-1 shadow-lg"
                    >
                      {groupPicker.groups.map((group) => (
                        <li key={group.id} role="none">
                          <button
                            type="button"
                            role="menuitem"
                            onClick={() => {
                              groupPicker.onAddToGroup(group.id)
                              onOpenChange(false)
                            }}
                            className={`w-full ${menuButtonClass}`}
                          >
                            {group.name}
                          </button>
                        </li>
                      ))}
                      <li role="none">
                        <button
                          type="button"
                          role="menuitem"
                          onClick={() => {
                            groupPicker.onAddToGroup(null)
                            onOpenChange(false)
                          }}
                          className={`w-full ${menuButtonClass}`}
                        >
                          {groupPicker.ungroupedLabel}
                        </button>
                      </li>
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
                    onOpenChange(false)
                  }}
                  className={`w-full ${menuButtonClass} disabled:opacity-50`}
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
}

export function SessionListItem({
  session,
  variant = 'active',
  isActive,
  groups,
  onSelect,
  onAction,
  onAddToGroup,
}: SessionListItemProps) {
  const { t } = useTranslation('agentV2')
  const [menuOpen, setMenuOpen] = useState(false)

  const menuActions =
    variant === 'active'
      ? activeSessionMenuItems({ inGroup: session.group_id !== null, unread: session.unread })
      : archivedSessionMenuItems()

  const label = (id: MenuActionId): string => {
    switch (id) {
      case 'resume':
        return t(($) => $['agentDetail.configure.preview.sessionManagement.menu.resume'])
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

  const items: MenuItemSpec[] = visibleMenuActions(menuActions).map((action) => ({
    action,
    label: label(action.id),
  }))

  const draftLabel = t(($) => $['agentDetail.configure.preview.sessionManagement.draft'])
  const unreadAria = t(($) => $['agentDetail.configure.preview.sessionManagement.unreadAria'])
  const runningAria = t(($) => $['agentDetail.configure.preview.sessionManagement.runningAria'])
  const buttonAria = t(($) => $['agentDetail.configure.preview.sessionManagement.menu.buttonAria'])
  const ungroupedLabel = t(($) => $['agentDetail.configure.preview.sessionManagement.menu.ungroupedOption'])

  const groupPicker: GroupPicker = {
    groups,
    ungroupedLabel,
    onAddToGroup: (groupId) => onAddToGroup(groupId, session.id),
  }

  return (
    <li
      className="group relative flex items-center rounded-md hover:bg-state-base-hover"
      onContextMenu={(event) => {
        event.preventDefault()
        setMenuOpen((value) => !value)
      }}
    >
      <button
        type="button"
        onClick={() => onSelect(session.id)}
        aria-current={isActive}
        className="flex min-w-0 flex-1 items-center gap-2 rounded-md px-2 py-1.5 text-left system-sm-regular text-text-secondary focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden aria-[current=true]:bg-state-accent-active aria-[current=true]:text-text-accent"
      >
        <span
          aria-label={unreadAria}
          className={`size-2 shrink-0 rounded-full ${
            session.unread ? 'bg-state-accent-solid' : 'bg-transparent'
          }`}
        />
        <span className="truncate">{session.title || draftLabel}</span>
        {session.run_status === 'running' ? (
          <span
            aria-label={runningAria}
            className="i-ri-loader-4-line ml-auto size-3.5 shrink-0 animate-spin text-text-tertiary"
          />
        ) : null}
      </button>
      <SessionRowMenu
        open={menuOpen}
        onOpenChange={setMenuOpen}
        items={items}
        groupPicker={groupPicker}
        onAction={(id) => onAction(id, session.id)}
        ariaLabel={buttonAria}
      />
    </li>
  )
}
