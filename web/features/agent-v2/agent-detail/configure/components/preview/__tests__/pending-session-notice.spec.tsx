import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AgentConfigurePendingSessionNotice } from '../pending-session-notice'

describe('AgentConfigurePendingSessionNotice', () => {
  it('tells the user the saved config starts a new session on the next message', () => {
    render(<AgentConfigurePendingSessionNotice onStartNewSession={vi.fn()} />)

    expect(
      screen.getByText('agentV2.agentDetail.configure.pendingNewSession.message'),
    ).toBeInTheDocument()
  })

  it('starts a new session through the explicit action while leaving history in place', async () => {
    const user = userEvent.setup()
    const onStartNewSession = vi.fn()
    render(<AgentConfigurePendingSessionNotice onStartNewSession={onStartNewSession} />)

    await user.click(
      screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.pendingNewSession.startNewSession',
      }),
    )

    expect(onStartNewSession).toHaveBeenCalledTimes(1)
  })
})
