import type { AgentSessionChatProps } from '@/features/agent-v2/agent-detail/configure/components/preview/agent-session-chat'
import { render, screen } from '@testing-library/react'

const agentSessionChatMock = vi.hoisted(() => vi.fn())

// Assert the wrapper's contract (inject published transport + web-app display
// metadata) without rendering the whole runtime-agnostic chat subtree.
vi.mock('@/features/agent-v2/agent-detail/configure/components/preview/agent-session-chat', () => ({
  AgentSessionChat: (props: AgentSessionChatProps) => {
    agentSessionChatMock(props)
    return <div data-testid="agent-session-chat">{props.agentName ?? 'no-name'}</div>
  },
}))

vi.mock('@/features/agent-v2/agent-detail/configure/components/workspace-files/panel', () => ({
  WorkspaceFilesPanel: () => <div data-testid="workspace-files" />,
}))

const createPublishedSessionTransportMock = vi.hoisted(() =>
  vi.fn((_code: string) => ({ kind: 'published' })),
)
vi.mock('@/features/agent-v2/agent-detail/configure/components/preview/session-transport', () => ({
  createPublishedSessionTransport: (code: string) => createPublishedSessionTransportMock(code),
}))

const createPublishedWorkspaceTransportMock = vi.hoisted(() =>
  vi.fn((_code: string) => ({ cacheIdentity: 'published', surface: 'published' })),
)
vi.mock('@/features/agent-v2/agent-detail/configure/components/workspace-files/transport', () => ({
  createPublishedWorkspaceTransport: (code: string) => createPublishedWorkspaceTransportMock(code),
}))

const webAppStoreState = vi.hoisted(() => ({ shareCode: 'share-code-9' as string | null }))
vi.mock('@/context/web-app-context', () => ({
  useWebAppStore: (selector: (s: typeof webAppStoreState) => unknown) => selector(webAppStoreState),
}))

const appInfo = vi.hoisted(() => ({
  data: {
    app_id: 'app-1',
    custom_config: null,
    site: { title: 'Support Agent', icon: '🤖', icon_type: 'emoji', icon_background: '#fff' },
  } as unknown,
}))
vi.mock('@/service/use-share', () => ({
  useGetWebAppInfo: () => appInfo,
}))

const availabilityState = vi.hoisted(() => ({
  current: { data: { available: true as boolean, reason: null as string | null } },
}))
vi.mock(
  '@/features/agent-v2/agent-detail/configure/components/preview/use-runtime-availability',
  () => ({
    usePublishedRuntimeAvailability: () => availabilityState.current,
  }),
)

describe('PublishedAgentSessionChat', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    webAppStoreState.shareCode = 'share-code-9'
    availabilityState.current = { data: { available: true, reason: null } }
  })

  it('binds a published transport for the current share code and passes site metadata', async () => {
    const { PublishedAgentSessionChat } = await import('../published-agent-session-chat')
    render(<PublishedAgentSessionChat />)

    expect(createPublishedSessionTransportMock).toHaveBeenCalledWith('share-code-9')
    expect(createPublishedWorkspaceTransportMock).toHaveBeenCalledWith('share-code-9')
    const firstCall = agentSessionChatMock.mock.calls.at(0)
    expect(firstCall).toBeDefined()
    const props = firstCall![0] as AgentSessionChatProps
    expect(props.transport).toEqual({ kind: 'published' })
    expect(props.agentName).toBe('Support Agent')
    expect(props.agentIcon).toBe('🤖')
    expect(screen.getByTestId('agent-session-chat')).toHaveTextContent('Support Agent')
  })

  it('shows node maintenance without mounting chat or workspace while the node is offline', async () => {
    availabilityState.current = { data: { available: false, reason: 'node_maintenance' } }
    const { PublishedAgentSessionChat } = await import('../published-agent-session-chat')
    render(<PublishedAgentSessionChat />)

    expect(
      screen.getByText('agentV2.agentDetail.configure.preview.nodeMaintenanceTitle'),
    ).toBeInTheDocument()
    expect(screen.queryByTestId('agent-session-chat')).not.toBeInTheDocument()
    expect(screen.queryByTestId('workspace-files')).not.toBeInTheDocument()
    expect(agentSessionChatMock).not.toHaveBeenCalled()
  })

  it('falls back to an empty share code without crashing when none is set', async () => {
    webAppStoreState.shareCode = null
    const { PublishedAgentSessionChat } = await import('../published-agent-session-chat')
    render(<PublishedAgentSessionChat />)

    expect(createPublishedSessionTransportMock).toHaveBeenCalledWith('')
    expect(createPublishedWorkspaceTransportMock).toHaveBeenCalledWith('')
  })
})
