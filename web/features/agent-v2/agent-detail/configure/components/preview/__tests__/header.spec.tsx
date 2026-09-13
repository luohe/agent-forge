import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { renderWithConsoleQuery as render } from '@/test/console/query-data'
import { AgentPreviewHeader } from '../header'

function renderHeader({
  mode = 'preview',
  previewEnabled = true,
  onModeChange = vi.fn(),
  onToggleChatFeatures = vi.fn(),
  onRefresh = vi.fn(),
  refreshDisabled = false,
}: {
  mode?: 'build' | 'preview'
  previewEnabled?: boolean
  onModeChange?: (mode: 'build' | 'preview') => void
  onToggleChatFeatures?: () => void
  onRefresh?: () => void
  refreshDisabled?: boolean
} = {}) {
  render(
    <AgentPreviewHeader
      mode={mode}
      previewEnabled={previewEnabled}
      isChatFeaturesOpen={false}
      onModeChange={onModeChange}
      onToggleChatFeatures={onToggleChatFeatures}
      onRefresh={onRefresh}
      refreshDisabled={refreshDisabled}
    />,
  )
}

describe('AgentPreviewHeader', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('should confirm before emitting refresh from the restart button', async () => {
    const user = userEvent.setup()
    const onRefresh = vi.fn()
    renderHeader({ mode: 'build', onRefresh })

    await user.click(
      screen.getByRole('button', { name: 'agentV2.agentDetail.configure.preview.restart' }),
    )

    expect(onRefresh).not.toHaveBeenCalled()
    expect(
      screen.getByRole('alertdialog', {
        name: 'agentV2.agentDetail.configure.clearSessionConfirm.title',
      }),
    ).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'common.operation.confirm' }))

    expect(onRefresh).toHaveBeenCalledTimes(1)
  })

  it('should emit refresh without confirmation in preview mode', async () => {
    const user = userEvent.setup()
    const onRefresh = vi.fn()
    renderHeader({ mode: 'preview', onRefresh })

    await user.click(
      screen.getByRole('button', { name: 'agentV2.agentDetail.configure.preview.restart' }),
    )

    expect(onRefresh).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  })

  it('should not emit refresh when the restart button is disabled', async () => {
    const user = userEvent.setup()
    const onRefresh = vi.fn()
    renderHeader({ mode: 'preview', onRefresh, refreshDisabled: true })

    await user.click(
      screen.getByRole('button', { name: 'agentV2.agentDetail.configure.preview.restart' }),
    )

    expect(onRefresh).not.toHaveBeenCalled()
  })

  it('should show chat features in build mode', async () => {
    const user = userEvent.setup()
    const onToggleChatFeatures = vi.fn()
    renderHeader({ mode: 'build', onToggleChatFeatures })

    await user.click(
      screen.getByRole('button', { name: 'agentV2.agentDetail.configure.preview.chatFeatures' }),
    )

    expect(onToggleChatFeatures).toHaveBeenCalledTimes(1)
  })

  it('should disable preview mode when preview is unavailable', async () => {
    const user = userEvent.setup()
    const onModeChange = vi.fn()
    renderHeader({
      mode: 'build',
      previewEnabled: false,
      onModeChange,
    })

    const modeControl = screen.getByRole('group', {
      name: 'agentV2.agentDetail.configure.rightPanel.modeLabel',
    })

    await user.click(
      within(modeControl).getByRole('button', {
        name: 'agentV2.agentDetail.configure.rightPanel.preview',
      }),
    )

    expect(onModeChange).not.toHaveBeenCalled()
  })

  it('should explain disabled preview mode on hover', async () => {
    const user = userEvent.setup()
    renderHeader({
      mode: 'build',
      previewEnabled: false,
    })

    await user.hover(
      screen.getByLabelText('agentV2.agentDetail.configure.rightPanel.previewDisabledTip'),
    )

    expect(
      await screen.findByText('agentV2.agentDetail.configure.rightPanel.previewDisabledTip'),
    ).toBeInTheDocument()
  })
})
