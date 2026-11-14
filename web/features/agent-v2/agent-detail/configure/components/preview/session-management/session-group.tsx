'use client'

// A custom group row: collapse chevron, name, session count, and a row-end
// 「···」 menu whose fixed 3-item contract lives in `session-menu.ts`. The group
// row right-click opens the SAME menu (browser context menu suppressed).

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { groupMenuItems, visibleMenuActions } from './session-menu'
import type { MenuActionId } from './session-menu'
import { SessionRowMenu } from './session-list-item'
import type { SessionGroup as SessionGroupType } from './types'

export type SessionGroupProps = {
  group: SessionGroupType
  expanded: boolean
  onToggle: () => void
  onAction: (id: MenuActionId, groupId: string) => void
}

export function SessionGroup({ group, expanded, onToggle, onAction }: SessionGroupProps) {
  const { t } = useTranslation('agentV2')
  const [menuOpen, setMenuOpen] = useState(false)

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

  const buttonAria = t(($) => $['agentDetail.configure.preview.sessionManagement.menu.groupButtonAria'])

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
        onClick={onToggle}
        aria-expanded={expanded}
        className="flex min-w-0 flex-1 items-center gap-1.5 rounded-md px-2 py-1.5 text-left system-sm-medium text-text-secondary focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
      >
        <span
          aria-hidden
          className={`i-ri-arrow-down-s-line size-4 shrink-0 text-text-tertiary transition-transform ${
            expanded ? '' : '-rotate-90'
          }`}
        />
        <span className="truncate">{group.name}</span>
        <span className="ml-auto shrink-0 rounded-full px-1.5 body-xs-regular text-text-tertiary">
          {group.session_count}
        </span>
      </button>
      <SessionRowMenu
        open={menuOpen}
        onOpenChange={setMenuOpen}
        items={items}
        onAction={(id) => onAction(id, group.id)}
        ariaLabel={buttonAria}
      />
    </li>
  )
}
