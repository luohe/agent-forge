import { describe, expect, it } from 'vitest'
import {
  activeSessionMenuItems,
  archivedSessionMenuItems,
  groupMenuItems,
  visibleMenuActions,
} from '../session-menu'

describe('session menu contract', () => {
  it('custom group menu has exactly 3 items in fixed order', () => {
    expect(groupMenuItems('custom').map((action) => action.id)).toEqual([
      'start-in-group',
      'rename-group',
      'delete-group',
    ])
  })

  it('ungrouped partition menu exposes only new-session', () => {
    expect(groupMenuItems('ungrouped').map((action) => action.id)).toEqual(['new-session'])
  })

  it('archived partition menu exposes only clear-archived', () => {
    expect(groupMenuItems('archived').map((action) => action.id)).toEqual(['clear-archived'])
  })

  it('active session menu has exactly 5 items in fixed order for a grouped, read session (archive is a row button, not a menu item)', () => {
    const ids = activeSessionMenuItems({ inGroup: true, unread: false }).map((action) => action.id)
    expect(ids).toEqual([
      'new-group-from-session',
      'add-to-group',
      'remove-from-group',
      'rename',
      'mark-unread',
    ])
    expect(ids).toHaveLength(5)
    expect(ids).not.toContain('archive')
  })

  it('hides remove-from-group when the session is ungrouped (item stays in the 5-item definition)', () => {
    const actions = activeSessionMenuItems({ inGroup: false, unread: false })
    expect(actions).toHaveLength(5)
    expect(actions.find((action) => action.id === 'remove-from-group')?.hidden).toBe(true)
  })

  it('hides mark-unread when the session is already unread (item stays in the 5-item definition)', () => {
    const actions = activeSessionMenuItems({ inGroup: true, unread: true })
    expect(actions).toHaveLength(5)
    expect(actions.find((action) => action.id === 'mark-unread')?.hidden).toBe(true)
  })

  it('archived session menu is unarchive then delete-permanently', () => {
    expect(archivedSessionMenuItems().map((action) => action.id)).toEqual([
      'unarchive',
      'delete-permanently',
    ])
  })

  it('visibleMenuActions drops hidden items but keeps order', () => {
    const actions = activeSessionMenuItems({ inGroup: false, unread: true })
    expect(visibleMenuActions(actions).map((action) => action.id)).toEqual([
      'new-group-from-session',
      'add-to-group',
      'rename',
    ])
  })

  it('never offers delete / drag / reorder on an active session', () => {
    const ids = visibleMenuActions(activeSessionMenuItems({ inGroup: true, unread: false })).map(
      (action) => action.id,
    )
    expect(ids).not.toContain('delete-permanently')
    expect(ids).not.toContain('delete')
    expect(ids.some((id) => id.includes('drag') || id.includes('reorder'))).toBe(false)
  })
})
