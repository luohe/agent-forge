import type { RosterAgentResponse } from '@dify/contracts/api/console/agent/types.gen'
import type { ComponentProps } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AgentRosterList } from '../agent-roster-list'

const exportAppDslMock = vi.hoisted(() => vi.fn())
const exportAppDslState = vi.hoisted(() => ({ isExporting: false }))

vi.mock('@/app/components/app/use-export-app-dsl', () => ({
  useExportAppDsl: () => ({
    exportAppDsl: exportAppDslMock,
    isExporting: exportAppDslState.isExporting,
  }),
}))

vi.mock('@/hooks/use-timestamp', () => ({
  default: () => ({
    formatTime: () => '06/12/2026 12:00:00 PM',
  }),
}))

vi.mock('@/service/client', () => ({
  consoleQuery: {
    agent: {
      byAgentId: {
        delete: {
          mutationOptions: () => ({
            mutationFn: vi.fn(),
          }),
        },
      },
    },
  },
}))

const createAgent = (overrides: Partial<RosterAgentResponse> = {}): RosterAgentResponse => ({
  active_config_has_model: true,
  active_config_is_published: false,
  app_id: 'app-1',
  created_at: 1_700_000_000,
  description: 'Find and summarize market materials.',
  icon: '🧸',
  icon_background: '#F5F3FF',
  icon_type: 'emoji',
  id: 'agent-1',
  name: 'Research Agent',
  role: 'Research Assistant',
  scope: 'team',
  source: 'studio',
  status: 'normal',
  updated_at: 1_700_000_000,
  ...overrides,
})

const renderList = (
  agents: RosterAgentResponse[],
  overrides: Partial<ComponentProps<typeof AgentRosterList>> = {},
) => {
  const queryClient = new QueryClient()

  return render(
    <QueryClientProvider client={queryClient}>
      <AgentRosterList
        agents={agents}
        hasMore={false}
        isEmptySearch={false}
        isError={false}
        isFetching={false}
        isFetchingNextPage={false}
        isPending={false}
        label="Agent roster list"
        onLoadMore={vi.fn()}
        {...overrides}
      />
    </QueryClientProvider>,
  )
}

describe('AgentRosterList', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    exportAppDslMock.mockResolvedValue(undefined)
    exportAppDslState.isExporting = false
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('renders role under the card title', () => {
    renderList([createAgent()])

    expect(screen.getByText('Research Assistant')).toBeInTheDocument()
  })

  it('exposes each agent card with the agent name', () => {
    renderList([createAgent()])

    expect(screen.getByRole('article', { name: 'Research Agent' })).toBeInTheDocument()
  })

  it('uses the Figma-aligned card title and role typography', () => {
    renderList([createAgent()])

    expect(screen.getByRole('heading', { name: 'Research Agent' })).toHaveClass(
      'system-md-semibold',
    )
    expect(screen.getByText('Research Assistant')).toHaveClass('system-xs-regular')
    expect(screen.getByText('agentV2.roster.usageStatus.draft')).toHaveClass(
      'system-2xs-medium-uppercase',
    )
  })

  it('only renders the draft badge for unpublished agents', () => {
    renderList([
      createAgent({
        active_config_is_published: true,
        id: 'agent-published',
        name: 'Published Agent',
      }),
      createAgent({
        id: 'agent-draft',
        name: 'Draft Agent',
      }),
    ])

    expect(screen.getByText('agentV2.roster.usageStatus.draft')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Published Agent' })).toBeInTheDocument()
  })

  it('renders the Figma-aligned empty roster overlay', () => {
    const { container } = renderList([])
    const placeholderGrid = Array.from(container.querySelectorAll('.pointer-events-none')).find(
      (element) => element.className.includes('grid-rows-4'),
    )

    if (!placeholderGrid) throw new Error('Expected agent roster placeholder grid to render')

    expect(screen.getByRole('heading', { name: 'agentV2.roster.empty' })).toHaveClass(
      'system-sm-regular',
      'text-text-tertiary',
    )
    expect(container.querySelectorAll('.bg-background-default-lighter')).toHaveLength(16)
    expect(container.querySelector('.bg-linear-to-b')).toBeInTheDocument()
    expect(container.querySelector('.i-ri-robot-2-line')).toHaveClass(
      'size-6',
      'text-text-tertiary',
    )
    expect(placeholderGrid).toHaveClass(
      'grid',
      'grid-cols-[repeat(auto-fill,minmax(296px,1fr))]',
      'grid-rows-4',
    )
    expect(placeholderGrid).not.toHaveClass(
      'grid-cols-1',
      'sm:grid-cols-2',
      'lg:grid-cols-3',
      'xl:grid-cols-4',
    )
  })

  it('uses the same overlay treatment for empty search results', () => {
    const { container } = renderList([], { isEmptySearch: true })

    expect(screen.getByRole('heading', { name: 'agentV2.roster.emptySearch' })).toBeInTheDocument()
    expect(container.querySelectorAll('.bg-background-default-lighter')).toHaveLength(16)
    expect(screen.queryByText('agentV2.roster.emptySearchDescription')).not.toBeInTheDocument()
  })

  it('uses the same overlay treatment for loading errors', () => {
    const { container } = renderList([], { isError: true })

    expect(screen.getByRole('heading', { name: 'agentV2.roster.loadingError' })).toHaveClass(
      'system-sm-regular',
      'text-text-tertiary',
    )
    expect(container.querySelectorAll('.bg-background-default-lighter')).toHaveLength(16)
    expect(container.querySelector('.bg-linear-to-b')).toBeInTheDocument()
  })

  it('exports the Agent App DSL with the backing App id', async () => {
    const user = userEvent.setup()
    renderList([createAgent()])

    await user.click(screen.getByRole('button', { name: /agentV2\.roster\.moreActions/ }))
    await user.click(screen.getByRole('menuitem', { name: 'app.export' }))

    expect(exportAppDslMock).toHaveBeenCalledWith({
      appId: 'app-1',
      appName: 'Research Agent',
    })
  })

  it('disables export while an Agent App DSL export is pending', async () => {
    const user = userEvent.setup()
    exportAppDslState.isExporting = true
    renderList([createAgent()])

    await user.click(screen.getByRole('button', { name: /agentV2\.roster\.moreActions/ }))

    expect(screen.getByRole('menuitem', { name: 'app.export' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
  })

  it('opens the delete dialog from the card action menu', async () => {
    const user = userEvent.setup()
    renderList([createAgent()])

    await user.click(screen.getByRole('button', { name: /agentV2\.roster\.moreActions/ }))
    await user.click(screen.getByRole('menuitem', { name: 'common.operation.delete' }))

    expect(
      await screen.findByRole('alertdialog', { name: /agentV2\.roster\.deleteDialog\.title/ }),
    ).toBeInTheDocument()
  })
})
