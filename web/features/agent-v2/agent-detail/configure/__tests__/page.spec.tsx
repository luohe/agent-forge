import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AgentConfigurePage } from '../page'

const mocks = vi.hoisted(() => ({
  configureData: {
    isPending: true,
    agentQuery: { data: undefined, isFetching: false },
    composerQuery: { isSuccess: false, data: undefined },
    agentSoulConfig: undefined,
  } as Record<string, unknown>,
  modelOptions: {
    currentModel: undefined,
    setConfigureModel: vi.fn(),
    textGenerationModelList: [],
  } as Record<string, unknown>,
  sync: {
    isPublishing: false,
    publishDraft: vi.fn(async () => {}),
    saveDraft: vi.fn(async () => {}),
    saveState: 'clean',
  } as Record<string, unknown>,
  chatRestart: vi.fn(),
  chatProps: [] as Array<Record<string, unknown>>,
  orchestrateProps: [] as Array<Record<string, unknown>>,
}))

vi.mock('../hooks', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../hooks')>()

  return {
    ...actual,
    useAgentConfigureData: () => mocks.configureData,
    useAgentConfigureModelOptions: () => mocks.modelOptions,
  }
})

vi.mock('../use-agent-configure-sync', () => ({
  useAgentConfigureSync: () => mocks.sync,
}))

vi.mock('../components/orchestrate', () => ({
  AgentOrchestratePanel: (props: Record<string, unknown>) => {
    mocks.orchestrateProps.push(props)
    return <div data-testid="orchestrate-panel" />
  },
}))

vi.mock('../components/preview/right-panel-chat', () => ({
  AgentConfigureRightPanelChat: (props: {
    controllerRef?: { current: unknown }
    onSessionIdChange: (sessionId: string | null) => void
    sessionId: string | null
  }) => {
    mocks.chatProps.push(props)
    if (props.controllerRef) props.controllerRef.current = { restart: mocks.chatRestart }

    return (
      <button type="button" onClick={() => props.onSessionIdChange('session-1')}>
        start session
      </button>
    )
  },
}))

vi.mock('../components/preview/chat-features-panel', () => ({
  AgentChatFeaturesPanel: (props: { show: boolean; onClose: () => void }) =>
    props.show ? (
      <div role="region" aria-label="chat-features-panel">
        <button type="button" onClick={props.onClose}>
          close features
        </button>
      </div>
    ) : null,
}))

const loadComposerPage = () => {
  mocks.configureData = {
    isPending: false,
    agentQuery: {
      isFetching: false,
      data: {
        icon: '🧪',
        icon_background: '#E0F2FE',
        icon_type: 'emoji',
        name: 'Research Agent',
      },
    },
    composerQuery: { isSuccess: true, data: {} },
    agentSoulConfig: undefined,
  }
}

describe('AgentConfigurePage', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.configureData = {
      isPending: true,
      agentQuery: { data: undefined, isFetching: false },
      composerQuery: { isSuccess: false, data: undefined },
      agentSoulConfig: undefined,
    }
    mocks.chatProps = []
    mocks.orchestrateProps = []
  })

  it('shows the page loading region while composer data is pending', () => {
    render(<AgentConfigurePage agentId="agent-1" />)

    expect(
      screen.getByRole('region', { name: 'agentV2.agentDetail.sections.configure' }),
    ).toBeInTheDocument()
    expect(screen.queryByTestId('orchestrate-panel')).not.toBeInTheDocument()
  })

  it('renders the orchestrate panel and preview chat after data loads', () => {
    loadComposerPage()
    render(<AgentConfigurePage agentId="agent-1" />)

    expect(screen.getByTestId('orchestrate-panel')).toBeInTheDocument()
    expect(mocks.orchestrateProps.at(-1)).toMatchObject({
      agentId: 'agent-1',
      readOnly: false,
    })
    expect(mocks.chatProps.at(-1)).toMatchObject({
      agentId: 'agent-1',
      agentName: 'Research Agent',
      sessionId: null,
    })
  })

  it('toggles the chat features panel from the preview header', async () => {
    const user = userEvent.setup()
    loadComposerPage()
    render(<AgentConfigurePage agentId="agent-1" />)

    await user.click(
      screen.getByRole('button', { name: 'agentV2.agentDetail.configure.preview.chatFeatures' }),
    )
    expect(screen.getByRole('region', { name: 'chat-features-panel' })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'close features' }))
    expect(screen.queryByRole('region', { name: 'chat-features-panel' })).not.toBeInTheDocument()
  })

  it('restarts the preview chat and clears the session from the header action', async () => {
    const user = userEvent.setup()
    loadComposerPage()
    render(<AgentConfigurePage agentId="agent-1" />)

    const restartButton = screen.getByRole('button', {
      name: 'agentV2.agentDetail.configure.preview.restart',
    })
    expect(restartButton).toBeDisabled()

    await user.click(screen.getByRole('button', { name: 'start session' }))
    expect(mocks.chatProps.at(-1)?.sessionId).toBe('session-1')
    expect(restartButton).toBeEnabled()

    await user.click(restartButton)

    expect(mocks.chatRestart).toHaveBeenCalledTimes(1)
    expect(mocks.chatProps.at(-1)?.sessionId).toBeNull()
  })
})
