import type { AgentPreviewSessionChatProps } from '../agent-preview-session-chat'
import type { AgentChatRuntimeProps } from '../chat-runtime'
import { render } from '@/test/console/render'
import { AgentConfigureRightPanelChat } from '../right-panel-chat'

const buildChatMock = vi.hoisted(() => vi.fn())
const sessionChatMock = vi.hoisted(() => vi.fn())

vi.mock('../build-chat', () => ({
  AgentBuildChat: (props: Pick<AgentChatRuntimeProps, 'agentId' | 'conversationId'>) => {
    buildChatMock(props)
    return null
  },
}))

vi.mock('../agent-preview-session-chat', () => ({
  AgentPreviewSessionChat: (props: AgentPreviewSessionChatProps) => {
    sessionChatMock(props)
    return null
  },
}))

vi.mock('../../workspace-files/panel', () => ({
  WorkspaceFilesPanel: () => null,
}))

// The soul-config hook pulls composer atoms we do not exercise here.
vi.mock('../../../hooks', () => ({
  useAgentPreviewSoulConfig: (config: unknown) => config,
}))

const commonProps = {
  agentId: 'agent-1',
  agentName: 'Research Agent',
  clearChatList: false,
  conversationIds: { build: 'build-conv', preview: 'preview-session' },
  onClearChatListChange: vi.fn(),
  onConversationIdChange: vi.fn(),
} as unknown as Parameters<typeof AgentConfigureRightPanelChat>[0]

describe('Agent right-panel chat mode routing', () => {
  beforeEach(() => {
    buildChatMock.mockClear()
    sessionChatMock.mockClear()
  })

  it('routes Build mode to the legacy Build chat runtime', () => {
    render(<AgentConfigureRightPanelChat {...commonProps} mode="build" />)

    expect(buildChatMock).toHaveBeenCalledWith(
      expect.objectContaining({ conversationId: 'build-conv' }),
    )
    expect(sessionChatMock).not.toHaveBeenCalled()
  })

  it('routes Preview mode to the App runtime session chat with the preview session id', () => {
    render(<AgentConfigureRightPanelChat {...commonProps} mode="preview" />)

    expect(sessionChatMock).toHaveBeenCalledWith(
      expect.objectContaining({
        agentId: 'agent-1',
        sessionId: 'preview-session',
        agentSoulConfig: commonProps.agentSoulConfig,
      }),
    )
    expect(buildChatMock).not.toHaveBeenCalled()
  })
})
