// Pure menu contracts (PRD §6.1 / TRD §5). The exact item sets and their fixed
// order are acceptance criteria — keep them in this dependency-free module so
// tests assert them without rendering and the components cannot drift apart.
// No drag/reorder/group-reorder actions exist here or anywhere else in the UI.

export type GroupMenuKind = 'custom' | 'ungrouped' | 'archived'

export type MenuActionId =
  // custom group menu
  | 'start-in-group'
  | 'rename-group'
  | 'delete-group'
  // tree-level entry (never inside a group's own menu)
  | 'new-group'
  // system partition menu
  | 'new-session'
  | 'clear-archived'
  // active session menu
  | 'resume'
  | 'new-group-from-session'
  | 'add-to-group'
  | 'remove-from-group'
  | 'rename'
  | 'mark-unread'
  | 'archive'
  // archived session menu
  | 'unarchive'
  | 'delete-permanently'

export type MenuAction = {
  id: MenuActionId
  // Hidden items are dropped from the rendered menu but stay part of the
  // contract's ordered definition; they toggle with session/group state.
  hidden?: boolean
  disabled?: boolean
}

// Custom group menu — fixed order, exactly 3 items. `New group` is a tree-level
// entry (the group-list header "＋ 新建分组"), never a group-menu item.
export function groupMenuItems(kind: GroupMenuKind): MenuAction[] {
  if (kind === 'ungrouped') return [{ id: 'new-session' }]
  if (kind === 'archived') return [{ id: 'clear-archived' }]
  return [
    { id: 'start-in-group' },
    { id: 'rename-group' },
    { id: 'delete-group' },
  ]
}

// Active session menu — fixed order, exactly 7 items. The two state-dependent
// items are hidden (not removed) so the ordered contract stays one source of
// truth. No Delete / drag / reorder here by design.
export function activeSessionMenuItems(state: { inGroup: boolean; unread: boolean }): MenuAction[] {
  return [
    { id: 'resume' },
    { id: 'new-group-from-session' },
    { id: 'add-to-group' },
    { id: 'remove-from-group', hidden: !state.inGroup },
    { id: 'rename' },
    { id: 'mark-unread', hidden: state.unread },
    { id: 'archive' },
  ]
}

export function archivedSessionMenuItems(): MenuAction[] {
  return [
    { id: 'unarchive' },
    { id: 'delete-permanently' },
  ]
}

export function visibleMenuActions(actions: MenuAction[]): MenuAction[] {
  return actions.filter((action) => !action.hidden)
}
