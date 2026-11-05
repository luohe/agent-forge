import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { renderWithConsoleQuery as render } from '@/test/console/query-data'
import { AgentPreviewHeader } from '../header'

function renderHeader({
  isChatFeaturesOpen = false,
  onToggleChatFeatures = vi.fn(),
  onRefresh = vi.fn(),
  refreshDisabled = false,
  showChatFeaturesAction = true,
  trailingAction,
}: {
  isChatFeaturesOpen?: boolean
  onToggleChatFeatures?: () => void
  onRefresh?: () => void
  refreshDisabled?: boolean
  showChatFeaturesAction?: boolean
  trailingAction?: React.ReactNode
} = {}) {
  render(
    <AgentPreviewHeader
      isChatFeaturesOpen={isChatFeaturesOpen}
      onToggleChatFeatures={onToggleChatFeatures}
      onRefresh={onRefresh}
      refreshDisabled={refreshDisabled}
      showChatFeaturesAction={showChatFeaturesAction}
      trailingAction={trailingAction}
    />,
  )
}

describe('AgentPreviewHeader', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('should emit refresh from the restart button', async () => {
    const user = userEvent.setup()
    const onRefresh = vi.fn()
    renderHeader({ onRefresh })

    await user.click(
      screen.getByRole('button', { name: 'agentV2.agentDetail.configure.preview.restart' }),
    )

    expect(onRefresh).toHaveBeenCalledTimes(1)
  })

  it('should not emit refresh when the restart button is disabled', async () => {
    const user = userEvent.setup()
    const onRefresh = vi.fn()
    renderHeader({ onRefresh, refreshDisabled: true })

    await user.click(
      screen.getByRole('button', { name: 'agentV2.agentDetail.configure.preview.restart' }),
    )

    expect(onRefresh).not.toHaveBeenCalled()
  })

  it('should toggle chat features and reflect the open state', async () => {
    const user = userEvent.setup()
    const onToggleChatFeatures = vi.fn()
    renderHeader({ isChatFeaturesOpen: true, onToggleChatFeatures })

    const toggle = screen.getByRole('button', {
      name: 'agentV2.agentDetail.configure.preview.chatFeatures',
    })
    expect(toggle).toHaveAttribute('aria-pressed', 'true')

    await user.click(toggle)

    expect(onToggleChatFeatures).toHaveBeenCalledTimes(1)
  })

  it('should hide the chat features action when disabled', () => {
    renderHeader({ showChatFeaturesAction: false })

    expect(
      screen.queryByRole('button', { name: 'agentV2.agentDetail.configure.preview.chatFeatures' }),
    ).not.toBeInTheDocument()
  })

  it('should render the trailing action when provided', () => {
    renderHeader({ trailingAction: <button type="button">trailing</button> })

    expect(screen.getByRole('button', { name: 'trailing' })).toBeInTheDocument()
  })
})
