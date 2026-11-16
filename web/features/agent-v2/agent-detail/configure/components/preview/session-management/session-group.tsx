'use client'

// A custom group row: collapse chevron, name, session count, and a row-end
// 「···」 menu whose fixed 3-item contract lives in `session-menu.ts`. The group
// row right-click opens the SAME menu (browser context menu suppressed).
// Renaming is inline (an `InlineNameInput` replaces the label). Typography
// mirrors the workspace file tree rows: h-6, `size-4 text-text-tertiary`
// chevron, `system-xs-regular text-text-tertiary` meta. The group name label is
// `system-xs-semibold text-text-secondary`, the same tone as the Ungrouped /
// Archived partition headers, so custom groups read as siblings of those
// partitions rather than as darker session-row text.

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { InlineNameInput } from './inline-name-input'
import { groupMenuItems, visibleMenuActions } from './session-menu'
import type { MenuActionId } from './session-menu'
import { SessionRowMenu } from './session-list-item'
import type { SessionGroup as SessionGroupType } from './types'

export type SessionGroupProps = {
  group: SessionGroupType
  // Client-side count of the sessions CURRENTLY listed under this group.
  // Passed while a search filter is active so the badge follows the filter
  // instead of the server's unfiltered `session_count`.
  countOverride?: number
  expanded: boolean
  onToggle: () => void
  onAction: (id: MenuActionId, groupId: string) => void
  onRename: (groupId: string, name: string) => Promise<void>
}

export function SessionGroup({ group, countOverride, expanded, onToggle, onAction, onRename }: SessionGroupProps) {
  const { t } = useTranslation('agentV2')
  const [menuOpen, setMenuOpen] = useState(false)
  const [editing, setEditing] = useState(false)

  const label = (id: MenuActionId): string => {
    switch (id) {
      case 'start-in-group':
        return t(($) => $['agentDetail.configure.preview.sessionManagement.menu.startInGroup'])
      case 'rename-group':
        return t(($) => $['agentDetail.configure.preview.sessionManagement.menu.renameGroup'])
      case 'delete-group':
        return t(($) => $['agentDetail.configure.preview.sessionManagement.menu.deleteGroup'])
      default:
        return id
    }
  }

  const items = visibleMenuActions(groupMenuItems('custom')).map((action) => ({
    action,
    label: label(action.id),
  }))

  const handleAction = (id: MenuActionId) => {
    if (id === 'rename-group') {
      setEditing(true)
      return
    }
    onAction(id, group.id)
  }

  const handleRenameCommit = (name: string) => {
    setEditing(false)
    if (name === group.name) return
    void onRename(group.id, name).catch(() => {
      // Parent surfaces the failure (and reloads on a version conflict).
    })
  }

  const buttonAria = t(($) => $['agentDetail.configure.preview.sessionManagement.menu.groupButtonAria'])
  const renameAria = t(($) => $['agentDetail.configure.preview.sessionManagement.dialog.renameGroup.title'])

  return (
    <li
      className="group relative flex items-center rounded-md hover:bg-state-base-hover"
      onContextMenu={(event) => {
        event.preventDefault()
        setMenuOpen((value) => !value)
      }}
    >
      {editing ? (
        <div className="min-w-0 flex-1 ps-1">
          <InlineNameInput
            initialValue={group.name}
            selectAll
            ariaLabel={renameAria}
            onCommit={handleRenameCommit}
            onCancel={() => setEditing(false)}
          />
        </div>
      ) : (
        <button
          type="button"
          onClick={onToggle}
          aria-expanded={expanded}
          className="flex h-6 min-w-0 flex-1 items-center gap-1.5 rounded-md px-2 text-start focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
        >
          <span
            aria-hidden
            className={`i-ri-arrow-down-s-line size-4 shrink-0 text-text-tertiary transition-transform ${
              expanded ? '' : '-rotate-90'
            }`}
          />
          <span className="min-w-0 flex-1 truncate system-xs-semibold text-text-secondary">
            {group.name}
          </span>
          <span className="ml-auto shrink-0 system-xs-regular text-text-tertiary">
            {countOverride ?? group.session_count}
          </span>
        </button>
      )}
      <SessionRowMenu
        open={menuOpen}
        onOpenChange={setMenuOpen}
        items={items}
        onAction={handleAction}
        ariaLabel={buttonAria}
      />
    </li>
  )
}
