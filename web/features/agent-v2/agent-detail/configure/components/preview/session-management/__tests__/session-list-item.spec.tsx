import { fireEvent, screen } from '@testing-library/react'
import { render } from '@/test/console/render'
import { SessionListItem } from '../session-list-item'
import type { SessionSummary } from '../types'

const MENU_BUTTON = 'agentV2.agentDetail.configure.preview.sessionManagement.menu.buttonAria'

const label = (path: string) => `agentV2.agentDetail.configure.preview.sessionManagement.${path}`

const ACTIVE_ORDER = [
  'menu.resume',
  'menu.newGroupFromSession',
  'menu.addToGroup',
  'menu.removeFromGroup',
  'menu.rename',
  'menu.markUnread',
  'menu.archive',
].map(label)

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

describe('SessionListItem', () => {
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
      />,
    )
    fireEvent.click(screen.getByText('hello'))
    expect(onSelect).toHaveBeenCalledWith('s1')
  })

  it('opens the active-session menu (7 items, fixed order) from the ⋯ button', () => {
    render(
      <SessionListItem
        session={makeSession({ group_id: 'g1', unread: false })}
        isActive={false}
        groups={[]}
        onSelect={vi.fn()}
        onAction={vi.fn()}
        onAddToGroup={vi.fn()}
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
        groups={[]}
        onSelect={vi.fn()}
        onAction={vi.fn()}
        onAddToGroup={vi.fn()}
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
        groups={[]}
        onSelect={vi.fn()}
        onAction={vi.fn()}
        onAddToGroup={vi.fn()}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: MENU_BUTTON }))
    const ids = screen.getAllByRole('menuitem').map((el) => el.textContent)
    expect(ids).not.toContain(label('menu.removeFromGroup'))
    expect(ids).toHaveLength(6)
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
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: MENU_BUTTON }))
    expect(screen.getAllByRole('menuitem').map((el) => el.textContent)).toEqual([
      label('menu.unarchive'),
      label('menu.deletePermanently'),
    ])
  })
})
