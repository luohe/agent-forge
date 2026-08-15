import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AgentConfigureSaveStatus } from '../save-status'

describe('AgentConfigureSaveStatus', () => {
  it('tells the user the config is saved and ready to debug when clean', () => {
    render(<AgentConfigureSaveStatus saveState="clean" onRetry={vi.fn()} />)

    expect(screen.getByText('agentV2.agentDetail.configure.saveStatus.clean')).toBeInTheDocument()
  })

  it('surfaces unsaved changes while dirty', () => {
    render(<AgentConfigureSaveStatus saveState="dirty" onRetry={vi.fn()} />)

    expect(screen.getByText('agentV2.agentDetail.configure.saveStatus.dirty')).toBeInTheDocument()
  })

  it('shows in-progress feedback while saving', () => {
    render(<AgentConfigureSaveStatus saveState="saving" onRetry={vi.fn()} />)

    expect(screen.getByText('agentV2.agentDetail.configure.saveStatus.saving')).toBeInTheDocument()
  })

  it('offers a retry action when a save fails', async () => {
    const user = userEvent.setup()
    const onRetry = vi.fn()
    render(<AgentConfigureSaveStatus saveState="error" onRetry={onRetry} />)

    expect(screen.getByText('agentV2.agentDetail.configure.saveStatus.error')).toBeInTheDocument()

    await user.click(
      screen.getByRole('button', { name: 'agentV2.agentDetail.configure.saveStatus.retry' }),
    )

    expect(onRetry).toHaveBeenCalledTimes(1)
  })
})
