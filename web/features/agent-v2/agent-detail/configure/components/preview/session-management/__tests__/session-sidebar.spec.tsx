import { fireEvent, screen, waitFor } from '@testing-library/react'
import { render } from '@/test/console/render'
import { SessionSidebar } from '../session-sidebar'
import type { SessionManagementTransport } from '../transport'
import type { SessionGroup, SessionSummary } from '../types'

const toastErrorMock = vi.fn()
vi.mock('@langgenius/dify-ui/toast', () => ({
  toast: { success: vi.fn(), error: (...args: unknown[]) => toastErrorMock(...args) },
}))

const label = (path: string) => `agentV2.agentDetail.configure.preview.sessionManagement.${path}`

function createFakeTransport(): SessionManagementTransport {
  const counts = { ungrouped_count: 0, archived_count: 0 }
  const page = { items: [], next_cursor: null, has_more: false, counts }
  return {
    listCatalog: vi.fn(async () => page),
    getSessionDetail: vi.fn(async () => ({ session_id: 'x', session: {}, messages: [] })),
    createSession: vi.fn(async () => ({ session_id: 'draft' })),
    renameSession: vi.fn(async () => ({})),
    archiveSession: vi.fn(async () => ({})),
    unarchiveSession: vi.fn(async () => ({})),
    deleteSession: vi.fn(async () => {}),
    markRead: vi.fn(async () => ({})),
    markUnread: vi.fn(async () => ({})),
    moveSession: vi.fn(async () => ({})),
    newGroupFromSession: vi.fn(async () => ({ group: {}, session: {} })),
    createGroup: vi.fn(async () => ({})),
    listGroups: vi.fn(async () => ({ items: [], counts })),
    createGroupSession: vi.fn(async () => ({ session_id: 'draft' })),
    renameGroup: vi.fn(async () => ({})),
    deleteGroup: vi.fn(async () => {}),
    clearArchived: vi.fn(async () => ({ deleted: 0, skipped_running: 0 })),
  } as unknown as SessionManagementTransport
}

describe('SessionSidebar', () => {
  it('toasts and keeps the list when clearing archived sessions fails', async () => {
    const transport = createFakeTransport()
    transport.clearArchived = vi.fn(async () => {
      throw new Error('Internal Server Error')
    })
    render(
      <SessionSidebar transport={transport} activeSessionId={null} onSelect={vi.fn()} />,
    )

    await screen.findByText(label('partition.archived'))
    const menuButton = screen.getAllByRole('button', { name: label('partition.archived') })
      .find(button => button.getAttribute('aria-haspopup') === 'menu')
    expect(menuButton).toBeTruthy()
    fireEvent.click(menuButton!)
    fireEvent.click(screen.getByRole('menuitem', { name: label('menu.clearArchived') }))
    fireEvent.click(screen.getByRole('button', { name: label('dialog.clearArchived.confirm') }))

    await waitFor(() => expect(transport.clearArchived).toHaveBeenCalledTimes(1))
    expect(toastErrorMock).toHaveBeenCalledWith('agentV2.agentDetail.access.actionUnavailable')
    await waitFor(() => expect(transport.listCatalog).toHaveBeenCalledTimes(2))
  })

  it('starts every partition collapsed: a single archived click expands AND fetches', async () => {
    const transport = createFakeTransport()
    render(
      <SessionSidebar transport={transport} activeSessionId={null} onSelect={vi.fn()} />,
    )

    await screen.findByText(label('partition.ungrouped'))
    // The Archived partition (header + count) is always present at the bottom;
    // its items are fetched only once it is expanded.
    expect(screen.getByText(label('partition.archived'))).toBeInTheDocument()
    await screen.findByText(label('empty'))

    expect(transport.listGroups).toHaveBeenCalledTimes(1)
    await waitFor(() =>
      expect(transport.listCatalog).toHaveBeenCalledWith(
        expect.objectContaining({ status: 'active' }),
      ),
    )
    // Lazy: only the active catalog has been requested so far.
    expect(transport.listCatalog).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByText(label('partition.archived')))
    await waitFor(() =>
      expect(transport.listCatalog).toHaveBeenCalledWith(
        expect.objectContaining({ status: 'archived' }),
      ),
    )
  })

  it('makes the group badges follow the search filter (filtered counts, not server totals)', async () => {
    const transport = createFilteringTransport()
    render(
      <SessionSidebar transport={transport} activeSessionId={null} onSelect={vi.fn()} />,
    )

    // Unfiltered: badges come from the server's session_count totals.
    await screen.findByRole('button', { name: 'G1 2' })
    expect(screen.getByRole('button', { name: 'G2 1' })).toBeInTheDocument()

    // Searching (300ms debounce inside the catalog hook) narrows the list —
    // the badges must count the filtered view: 匹配 alpha 的每个分组各 1 条,
    // G2 的 beta 会话被过滤掉。
    fireEvent.click(screen.getByRole('button', { name: label('searchPlaceholder') }))
    fireEvent.change(screen.getByPlaceholderText(label('searchPlaceholder')), {
      target: { value: 'alpha' },
    })
    await screen.findByRole('button', { name: 'G1 1' }, { timeout: 2000 })
    expect(screen.getByRole('button', { name: 'G2 0' })).toBeInTheDocument()
  })

  it('narrows every partition in place while the running-only filter is pressed', async () => {
    const transport = createRunStatusTransport()
    render(
      <SessionSidebar transport={transport} activeSessionId={null} onSelect={vi.fn()} />,
    )

    // Every partition starts COLLAPSED — expand the ones this test inspects.
    await screen.findByText(label('partition.ungrouped'))
    fireEvent.click(screen.getByText(label('partition.ungrouped')))
    fireEvent.click(screen.getByRole('button', { name: 'G1 2' }))
    await screen.findByText('ungrouped busy')
    // Unfiltered: the 2/2 partition totals come from the server's counts.
    expect(partitionCount(label('partition.ungrouped'))).toBe(2)
    expect(partitionCount(label('partition.archived'))).toBe(2)
    // The chip reads 「运行中·N」 over the loaded catalogs: 2 running actives +
    // 1 archived that has not been lazy-fetched yet.
    const chip = screen.getByRole('button', { name: label('view.filterRunningAria') })
    expect(chip.textContent).toBe(`${label('view.running')}·2`)

    fireEvent.click(chip)

    // In place: partitions stay mounted, only running rows survive,
    // badges follow the filtered view. G1 holds one idle session only.
    expect(screen.getByText('grouped busy')).toBeInTheDocument()
    expect(screen.getByText('ungrouped busy')).toBeInTheDocument()
    expect(screen.queryByText('grouped idle')).not.toBeInTheDocument()
    expect(screen.queryByText('ungrouped idle')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'G1 1' })).toBeInTheDocument()
    expect(partitionCount(label('partition.ungrouped'))).toBe(1)
    // The archived catalog is fetched lazily once the filter is pressed, so
    // await its badge rather than assuming it is instant.
    await waitFor(() => expect(partitionCount(label('partition.archived'))).toBe(1), {
      timeout: 2000,
    })
    // …and the chip count picks the archived running session up.
    expect(chip.textContent).toBe(`${label('view.running')}·3`)

    // Toggled off, everything returns.
    fireEvent.click(screen.getByRole('button', { name: label('view.filterRunningAria') }))
    expect(screen.getByText('grouped idle')).toBeInTheDocument()
    expect(partitionCount(label('partition.ungrouped'))).toBe(2)
  })

  it('makes the Ungrouped and Archived partition counts follow the search filter', async () => {
    const transport = createPartitionFilteringTransport()
    render(
      <SessionSidebar transport={transport} activeSessionId={null} onSelect={vi.fn()} />,
    )

    await screen.findByText(label('partition.ungrouped'))
    // Unfiltered: partition badges show the server totals (ungrouped 2, archived 2).
    expect(partitionCount(label('partition.ungrouped'))).toBe(2)
    expect(partitionCount(label('partition.archived'))).toBe(2)

    fireEvent.click(screen.getByRole('button', { name: label('searchPlaceholder') }))
    fireEvent.change(screen.getByPlaceholderText(label('searchPlaceholder')), {
      target: { value: 'alpha' },
    })
    // Both partitions narrow to the filtered view: exactly one ungrouped and one
    // archived session match 'alpha'. The archived catalog is fetched lazily on
    // search (debounced), so await its badge rather than assuming it is instant.
    await waitFor(() => expect(partitionCount(label('partition.archived'))).toBe(1), {
      timeout: 2000,
    })
    expect(partitionCount(label('partition.ungrouped'))).toBe(1)
  })

  it('auto-marks the currently-viewed session read when it is unread', async () => {
    const transport = createUnreadTransport()
    render(
      <SessionSidebar transport={transport} activeSessionId="su1" onSelect={vi.fn()} />,
    )

    await screen.findByText(label('partition.ungrouped'))
    // Entering an unread session clears its badge via markRead (revision CAS).
    await waitFor(() => expect(transport.markRead).toHaveBeenCalledWith('su1', '1'))
  })
})

// Reads the count badge off a partition header button: the button's text content
// is the (chevron-less) label key immediately followed by the numeric count.
function partitionCount(partitionKey: string): number {
  const button = screen.getByText(partitionKey).closest('button')
  if (!button) throw new Error(`partition header button not found: ${partitionKey}`)
  return Number((button.textContent ?? '').slice(partitionKey.length))
}

const baseSession: SessionSummary = {
  id: 's',
  title: '',
  status: 'active',
  run_status: 'idle',
  group_id: null,
  unread: false,
  revision: '1',
  last_activity_at: '2026-01-01T00:00:00Z',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  archived_at: null,
  auto_archived: null,
  transcript_status: 'available',
}

function makeFilteringSession(
  id: string,
  title: string,
  groupId: string | null,
  status: SessionSummary['status'] = 'active',
): SessionSummary {
  return { ...baseSession, id, title, group_id: groupId, status }
}

function makeFilteringGroup(id: string, name: string, sessionCount: number): SessionGroup {
  return {
    id,
    name,
    session_count: sessionCount,
    revision: '1',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  }
}

function createRunStatusTransport(): SessionManagementTransport {
  const base = createFakeTransport()
  const counts = { ungrouped_count: 2, archived_count: 2 }
  const sessions: SessionSummary[] = [
    { ...baseSession, id: 's1', title: 'grouped busy', group_id: 'g1', run_status: 'running' },
    { ...baseSession, id: 's2', title: 'grouped idle', group_id: 'g1', run_status: 'idle' },
    { ...baseSession, id: 's3', title: 'ungrouped busy', run_status: 'running' },
    { ...baseSession, id: 's4', title: 'ungrouped idle', run_status: 'idle' },
    { ...baseSession, id: 's5', title: 'archived busy', status: 'archived', run_status: 'running' },
    { ...baseSession, id: 's6', title: 'archived idle', status: 'archived', run_status: 'idle' },
  ]
  return {
    ...base,
    listCatalog: vi.fn(async (query: { status?: string }) => ({
      items: sessions.filter((s) => (query.status === 'archived' ? s.status === 'archived' : s.status === 'active')),
      next_cursor: null,
      has_more: false,
      counts,
    })),
    listGroups: vi.fn(async () => ({
      items: [makeFilteringGroup('g1', 'G1', 2)],
      counts,
    })),
  } as unknown as SessionManagementTransport
}

function createFilteringTransport(): SessionManagementTransport {
  const base = createFakeTransport()
  const sessions = [
    makeFilteringSession('s1', 'alpha one', 'g1'),
    makeFilteringSession('s2', 'beta two', 'g1'),
    makeFilteringSession('s3', 'beta three', 'g2'),
  ]
  const counts = { ungrouped_count: 0, archived_count: 0 }
  return {
    ...base,
    listCatalog: vi.fn(async (query: { q?: string }) => ({
      items: query.q ? sessions.filter((s) => s.title.includes(query.q!)) : sessions,
      next_cursor: null,
      has_more: false,
      counts,
    })),
    listGroups: vi.fn(async () => ({
      items: [makeFilteringGroup('g1', 'G1', 2), makeFilteringGroup('g2', 'G2', 1)],
      counts,
    })),
  } as unknown as SessionManagementTransport
}

function createPartitionFilteringTransport(): SessionManagementTransport {
  const base = createFakeTransport()
  const active = [
    makeFilteringSession('sa1', 'alpha one', 'g1'),
    makeFilteringSession('sa2', 'beta two', 'g1'),
    makeFilteringSession('su1', 'alpha ungrouped', null),
    makeFilteringSession('su2', 'beta ungrouped', null),
  ]
  const archived = [
    makeFilteringSession('sh1', 'alpha archived', null, 'archived'),
    makeFilteringSession('sh2', 'beta archived', null, 'archived'),
  ]
  const counts = { ungrouped_count: 2, archived_count: 2 }
  return {
    ...base,
    listCatalog: vi.fn(async (query: { q?: string; status?: string }) => {
      const pool = query.status === 'archived' ? archived : active
      const items = query.q ? pool.filter((s) => s.title.includes(query.q!)) : pool
      return { items, next_cursor: null, has_more: false, counts }
    }),
    listGroups: vi.fn(async () => ({
      items: [makeFilteringGroup('g1', 'G1', 2)],
      counts,
    })),
  } as unknown as SessionManagementTransport
}

function createUnreadTransport(): SessionManagementTransport {
  const base = createFakeTransport()
  const counts = { ungrouped_count: 1, archived_count: 0 }
  return {
    ...base,
    listCatalog: vi.fn(async (query: { q?: string; status?: string }) => {
      if (query.status === 'archived') return { items: [], next_cursor: null, has_more: false, counts }
      return {
        items: [{ ...baseSession, id: 'su1', title: 'unread draft', unread: true, revision: '1' }],
        next_cursor: null,
        has_more: false,
        counts,
      }
    }),
    listGroups: vi.fn(async () => ({ items: [], counts })),
  } as unknown as SessionManagementTransport
}