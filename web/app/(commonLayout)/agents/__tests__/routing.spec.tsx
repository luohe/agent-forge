import type { ReactElement } from 'react'
import { render, screen } from '@testing-library/react'

const mocks = vi.hoisted(() => ({
  redirect: vi.fn(),
  notFound: vi.fn(() => {
    throw new Error('NEXT_NOT_FOUND')
  }),
}))

vi.mock('@/next/navigation', () => ({
  redirect: (path: string) => mocks.redirect(path),
  notFound: () => mocks.notFound(),
}))

vi.mock('@/features/agent-v2/roster/page', () => ({
  default: () => <h1>Agents</h1>,
}))

vi.mock('@/features/agent-v2/agent-detail/page', () => ({
  AgentDetailPage: ({ agentId, section }: { agentId: string; section: string }) => (
    <div>{`Agent detail ${agentId} ${section}`}</div>
  ),
}))

describe('agents app router', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('renders the roster at /agents', async () => {
    const { default: AgentsPage } = await import('../page')

    render(<AgentsPage />)

    expect(screen.getByRole('heading', { name: /agents/i })).toBeInTheDocument()
  })

  it('redirects /agents/{agentId} to the configure section', async () => {
    const { default: AgentDetailIndexPage } = await import('../[agentId]/page')

    await AgentDetailIndexPage({ params: Promise.resolve({ agentId: 'agent-1' }) })

    expect(mocks.redirect).toHaveBeenCalledWith('/agents/agent-1/configure')
    expect(mocks.notFound).not.toHaveBeenCalled()
  })

  it('forwards the configure section to the agent detail page', async () => {
    const { default: AgentDetailSectionPage } = await import('../[agentId]/[section]/page')

    const element = await AgentDetailSectionPage({
      params: Promise.resolve({ agentId: 'agent-1', section: 'configure' }),
    })
    render(element as ReactElement)

    expect(screen.getByText('Agent detail agent-1 configure')).toBeInTheDocument()
    expect(mocks.notFound).not.toHaveBeenCalled()
  })

  it('forwards the access section to the agent detail page', async () => {
    const { default: AgentDetailSectionPage } = await import('../[agentId]/[section]/page')

    const element = await AgentDetailSectionPage({
      params: Promise.resolve({ agentId: 'agent-1', section: 'access' }),
    })
    render(element as ReactElement)

    expect(screen.getByText('Agent detail agent-1 access')).toBeInTheDocument()
    expect(mocks.notFound).not.toHaveBeenCalled()
  })

  it('forwards the skills section to the agent detail page', async () => {
    const { default: AgentDetailSectionPage } = await import('../[agentId]/[section]/page')

    const element = await AgentDetailSectionPage({
      params: Promise.resolve({ agentId: 'agent-1', section: 'skills' }),
    })
    render(element as ReactElement)

    expect(screen.getByText('Agent detail agent-1 skills')).toBeInTheDocument()
    expect(mocks.notFound).not.toHaveBeenCalled()
  })

  it.each(['logs', 'monitoring', 'unknown'])(
    'calls notFound for the unavailable %s section',
    async (section) => {
      const { default: AgentDetailSectionPage } = await import('../[agentId]/[section]/page')

      await expect(
        AgentDetailSectionPage({
          params: Promise.resolve({ agentId: 'agent-1', section }),
        }),
      ).rejects.toThrow('NEXT_NOT_FOUND')

      expect(mocks.notFound).toHaveBeenCalledTimes(1)
    },
  )
})
