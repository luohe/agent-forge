import { act, fireEvent, screen } from '@testing-library/react'
import { render } from '@/test/console/render'
import { SessionListItem } from '../session-list-item'
import type { SessionGroup, SessionSummary } from '../types'

const MENU_BUTTON = 'agentV2.agentDetail.configure.preview.sessionManagement.menu.buttonAria'

const label = (path: string) => `agentV2.agentDetail.configure.preview.sessionManagement.${path}`

// Archive moved off the dropdown menu into a dedicated row button (回收站 icon).
const ACTIVE_ORDER = [
  'menu.newGroupFromSession',
  'menu.addToGroup',
  'menu.removeFromGroup',
  'menu.rename',
  'menu.markUnread',
].map(label)

const noopRename = () => Promise.resolve()

function makeSession(overrides: Partial<SessionSummary> = {}): SessionSummary {
  return {
    id: 's1',
    title: 'hello',
    status: 'active',
    run_status: 'idle',
    group_id: null,
    unread: false,
    revision: '7',
    last_activity_at: '2026-01-01T00:00:00Z',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    archived_at: null,
    auto_archived: null,
    transcript_status: 'available',
    ...overrides,
  }
}

function makeGroup(overrides: Partial<SessionGroup> = {}): SessionGroup {
  return {
    id: 'g1',
    name: 'Alpha',
    revision: '1',
    session_count: 1,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  }
}

describe('SessionListItem', () => {
  it('shows a green run-status dot only while a run is in flight', () => {
    const aid = label('runningAria')
    const { rerender } = render(
      <SessionListItem
        session={makeSession({ run_status: 'running' })}
        isActive={false}
        groups={[]}
        onSelect={vi.fn()}
        onAction={vi.fn()}
        onAddToGroup={vi.fn()}
        onRename={noopRename}
      />,
    )
    expect(screen.getByLabelText(aid)).toBeInTheDocument()

    rerender(
      <SessionListItem
        session={makeSession({ run_status: 'idle' })}
        isActive={false}
        groups={[]}
        onSelect={vi.fn()}
        onAction={vi.fn()}
        onAddToGroup={vi.fn()}
        onRename={noopRename}
      />,
    )
    expect(screen.queryByLabelText(aid)).not.toBeInTheDocument()
  })

  it('shows an orange unread marker for an unread idle session', () => {
    const unreadAid = label('unreadAria')
    render(
      <SessionListItem
        session={makeSession({ unread: true })}
        isActive={false}
        groups={[]}
        onSelect={vi.fn()}
        onAction={vi.fn()}
        onAddToGroup={vi.fn()}
        onRename={noopRename}
      />,
    )
    const marker = screen.getByLabelText(unreadAid)
    expect(marker).toBeInTheDocument()
    // Unread dot matches the send button (bg-text-warning).
    expect(marker).toHaveClass('bg-text-warning')
  })

  it('collapses running + unread into one marker, running takes precedence', () => {
    const runningAid = label('runningAria')
    const unreadAid = label('unreadAria')
    render(
      <SessionListItem
        session={makeSession({ run_status: 'running', unread: true })}
        isActive={false}
        groups={[]}
        onSelect={vi.fn()}
        onAction={vi.fn()}
        onAddToGroup={vi.fn()}
        onRename={noopRename}
      />,
    )
    expect(screen.getByLabelText(runningAid)).toBeInTheDocument()
    expect(screen.queryByLabelText(unreadAid)).not.toBeInTheDocument()
  })

  it('selects the session on row click', () => {
    const onSelect = vi.fn()
    render(
      <SessionListItem
        session={makeSession()}
        isActive={false}
        groups={[]}
        onSelect={onSelect}
        onAction={vi.fn()}
        onAddToGroup={vi.fn()}
        onRename={noopRename}
      />,
    )
    fireEvent.click(screen.getByText('hello'))
    expect(onSelect).toHaveBeenCalledWith('s1')
  })

  it('opens the active-session menu (5 items, fixed order) from the ⋯ button', () => {
    render(
      <SessionListItem
        session={makeSession({ group_id: 'g1', unread: false })}
        isActive={false}
        groups={[makeGroup()]}
        onSelect={vi.fn()}
        onAction={vi.fn()}
        onAddToGroup={vi.fn()}
        onRename={noopRename}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: MENU_BUTTON }))
    expect(screen.getAllByRole('menuitem').map((el) => el.textContent)).toEqual(ACTIVE_ORDER)
  })

  it('opens the SAME menu via row right-click (contextmenu is suppressed)', () => {
    render(
      <SessionListItem
        session={makeSession({ group_id: 'g1', unread: false })}
        isActive={false}
        groups={[makeGroup()]}
        onSelect={vi.fn()}
        onAction={vi.fn()}
        onAddToGroup={vi.fn()}
        onRename={noopRename}
      />,
    )
    const row = screen.getByText('hello').closest('li')!
    fireEvent.contextMenu(row)
    expect(screen.getAllByRole('menuitem').map((el) => el.textContent)).toEqual(ACTIVE_ORDER)
  })

  it('omits remove-from-group from the rendered menu when ungrouped', () => {
    render(
      <SessionListItem
        session={makeSession({ group_id: null, unread: false })}
        isActive={false}
        groups={[makeGroup()]}
        onSelect={vi.fn()}
        onAction={vi.fn()}
        onAddToGroup={vi.fn()}
        onRename={noopRename}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: MENU_BUTTON }))
    const ids = screen.getAllByRole('menuitem').map((el) => el.textContent)
    expect(ids).not.toContain(label('menu.removeFromGroup'))
    expect(ids).not.toContain(label('menu.archive'))
    expect(ids).toHaveLength(4)
  })

  it('renders the archived-session menu as unarchive then delete-permanently', () => {
    render(
      <SessionListItem
        session={makeSession({ status: 'archived' })}
        variant="archived"
        isActive={false}
        groups={[]}
        onSelect={vi.fn()}
        onAction={vi.fn()}
        onAddToGroup={vi.fn()}
        onRename={noopRename}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: MENU_BUTTON }))
    expect(screen.getAllByRole('menuitem').map((el) => el.textContent)).toEqual([
      label('menu.unarchive'),
      label('menu.deletePermanently'),
    ])
    // The dedicated archive row button exists only on ACTIVE rows.
    expect(screen.queryByRole('button', { name: label('menu.archive') })).not.toBeInTheDocument()
  })

  it('renames the session inline (no dialog)', () => {
    const onRename = vi.fn(() => Promise.resolve())
    render(
      <SessionListItem
        session={makeSession({ group_id: 'g1', unread: false })}
        isActive={false}
        groups={[]}
        onSelect={vi.fn()}
        onAction={vi.fn()}
        onAddToGroup={vi.fn()}
        onRename={onRename}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: MENU_BUTTON }))
    fireEvent.click(screen.getByRole('menuitem', { name: label('menu.rename') }))
    const input = screen.getByRole('textbox')
    fireEvent.change(input, { target: { value: 'new name' } })
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(onRename).toHaveBeenCalledWith('s1', 'new name')
  })

  it('reveals the group picker as a hover flyout, closing again on mouse leave', () => {
    vi.useFakeTimers()
    render(
      <SessionListItem
        session={makeSession({ group_id: null, unread: false })}
        isActive={false}
        groups={[makeGroup(), makeGroup({ id: 'g2', name: 'Beta' })]}
        onSelect={vi.fn()}
        onAction={vi.fn()}
        onAddToGroup={vi.fn()}
        onRename={noopRename}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: MENU_BUTTON }))
    const addToGroup = screen.getByRole('menuitem', { name: label('menu.addToGroup') })
    // No groups are rendered until the item is hovered.
    expect(screen.queryByRole('menuitem', { name: 'Alpha' })).not.toBeInTheDocument()
    fireEvent.mouseEnter(addToGroup.closest('li')!)
    expect(screen.getByRole('menuitem', { name: 'Alpha' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Beta' })).toBeInTheDocument()
    // 未分组的会话不再提供「移出分组」（no-op 选项同属问题 2）。
    expect(screen.queryByRole('menuitem', { name: label('menu.ungroupedOption') })).not.toBeInTheDocument()
    // 移出后经过短暂延迟关闭（延迟用于桥接指针移向弹出层的空隙）。
    fireEvent.mouseLeave(addToGroup.closest('li')!)
    act(() => {
      vi.advanceTimersByTime(200)
    })
    expect(screen.queryByRole('menuitem', { name: 'Alpha' })).not.toBeInTheDocument()
    vi.useRealTimers()
  })

  it('exposes archive as a dedicated row button (回收站 icon), not a menu item', () => {
    const onAction = vi.fn()
    render(
      <SessionListItem
        session={makeSession({ group_id: 'g1', unread: false })}
        isActive={false}
        groups={[makeGroup()]}
        onSelect={vi.fn()}
        onAction={onAction}
        onAddToGroup={vi.fn()}
        onRename={noopRename}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: label('menu.archive') }))
    expect(onAction).toHaveBeenCalledWith('archive', 's1')
  })

  it('excludes the session\'s own group from the flyout (cannot move into where it already is)', () => {
    render(
      <SessionListItem
        session={makeSession({ group_id: 'g1', unread: false })}
        isActive={false}
        groups={[makeGroup(), makeGroup({ id: 'g2', name: 'Beta' })]}
        onSelect={vi.fn()}
        onAction={vi.fn()}
        onAddToGroup={vi.fn()}
        onRename={noopRename}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: MENU_BUTTON }))
    const addToGroup = screen.getByRole('menuitem', { name: label('menu.addToGroup') })
    fireEvent.mouseEnter(addToGroup.closest('li')!)
    expect(screen.queryByRole('menuitem', { name: 'Alpha' })).not.toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Beta' })).toBeInTheDocument()
    // 已分组的会话仍可从弹出层直接「移出分组」。
    expect(screen.getByRole('menuitem', { name: label('menu.ungroupedOption') })).toBeInTheDocument()
  })
})
