import type { AgentAppDetailResponse } from '@dify/contracts/api/console/agent/types.gen'
import { render, screen } from '@testing-library/react'
import { AgentAccessPage } from '../page'

const mocks = vi.hoisted(() => ({
  queryData: undefined as AgentAppDetailResponse | undefined,
}))

vi.mock('@tanstack/react-query', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@tanstack/react-query')>()

  return {
    ...actual,
    useQuery: () => ({
      data: mocks.queryData,
      isPending: !mocks.queryData,
    }),
  }
})

vi.mock('@/service/client', () => ({
  consoleQuery: {
    agent: {
      byAgentId: {
        get: {
          queryOptions: () => ({ queryKey: ['agent-detail'] }),
        },
      },
    },
  },
}))

vi.mock('@/next/link', () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}))

vi.mock('../components/service-api-access-card', () => ({
  ServiceApiAccessCard: () => <div data-testid="service-api-access-card" />,
}))

vi.mock('../components/web-app-access-card', () => ({
  WebAppAccessCard: () => <div data-testid="web-app-access-card" />,
}))

vi.mock('@/app/components/app/overview/trigger-card', () => ({
  default: () => <div data-testid="trigger-card" />,
}))

vi.mock('../components/openapi-authorization-modal', () => ({
  OpenApiAuthorizationButton: () => null,
}))

const createAgent = (overrides: Partial<AgentAppDetailResponse> = {}): AgentAppDetailResponse => ({
  active_config_has_model: true,
  active_config_is_published: true,
  app_id: 'app-1',
  created_at: 1_700_000_000,
  description: 'Find and summarize market materials.',
  enable_api: true,
  enable_site: true,
  has_published_config: true,
  icon: '🧪',
  icon_background: '#E0F2FE',
  icon_type: 'emoji',
  id: 'agent-1',
  icon_url: null,
  mode: 'agent',
  name: 'Research Agent',
  role: 'Research Assistant',
  scope: 'team',
  source: 'studio',
  status: 'normal',
  updated_at: 1_700_000_000,
  ...overrides,
})

describe('AgentAccessPage', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.queryData = createAgent()
  })

  it('shows publish guidance instead of access cards for a never-published agent', () => {
    mocks.queryData = createAgent({
      active_config_is_published: false,
      has_published_config: false,
    })

    render(<AgentAccessPage agentId="agent-1" />)

    expect(screen.getByRole('status')).toBeInTheDocument()
    expect(screen.getByText('agentV2.agentDetail.access.unpublished.title')).toBeInTheDocument()
    expect(
      screen.getByText('agentV2.agentDetail.access.unpublished.description'),
    ).toBeInTheDocument()
    const cta = screen.getByRole('link', { name: 'agentV2.agentDetail.access.unpublished.cta' })
    expect(cta).toHaveAttribute('href', '/agents/agent-1/configure')
    expect(screen.queryByTestId('service-api-access-card')).not.toBeInTheDocument()
    expect(screen.queryByTestId('web-app-access-card')).not.toBeInTheDocument()
    expect(screen.queryByTestId('trigger-card')).not.toBeInTheDocument()
  })

  it('keeps access cards for a published agent with unsaved draft edits', () => {
    // active_config_is_published is the draft-dirty flag: published agents flip
    // it back to false on every draft edit. Gating must read has_published_config
    // instead, or published access surfaces would vanish after any edit.
    mocks.queryData = createAgent({
      active_config_is_published: false,
      has_published_config: true,
    })

    render(<AgentAccessPage agentId="agent-1" />)

    expect(screen.getByTestId('service-api-access-card')).toBeInTheDocument()
    expect(screen.getByTestId('web-app-access-card')).toBeInTheDocument()
    expect(screen.getByTestId('trigger-card')).toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('renders access cards in loading state while agent data is pending', () => {
    mocks.queryData = undefined

    render(<AgentAccessPage agentId="agent-1" />)

    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    expect(screen.getByTestId('service-api-access-card')).toBeInTheDocument()
  })
})
