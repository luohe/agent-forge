import { screen, waitFor } from '@testing-library/react'
import { render } from '@/test/console/render'
import { SessionSidebar } from '../session-sidebar'
import type { SessionManagementTransport } from '../transport'

const label = (path: string) => `agentV2.agentDetail.configure.preview.sessionManagement.${path}`

function createFakeTransport(): SessionManagementTransport {
  const counts = { active_count: 0, ungrouped_count: 0, archived_count: 0 }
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
  it('loads groups + the active catalog, and renders the partitions', async () => {
    const transport = createFakeTransport()
    render(
      <SessionSidebar transport={transport} activeSessionId={null} onSelect={vi.fn()} />,
    )

    await screen.findByText(label('partition.ungrouped'))
    expect(screen.getByText(label('partition.archived'))).toBeInTheDocument()
    await screen.findByText(label('empty'))

    expect(transport.listGroups).toHaveBeenCalledTimes(1)
    await waitFor(() =>
      expect(transport.listCatalog).toHaveBeenCalledWith(
        expect.objectContaining({ status: 'active' }),
      ),
    )
    // Archived is lazy: not fetched until its partition is expanded.
    expect(transport.listCatalog).toHaveBeenCalledTimes(1)
  })
})
