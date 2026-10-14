import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createStore, Provider } from 'jotai'
import { defaultAgentSoulConfigFormState } from '@/features/agent-v2/agent-composer/form-state'
import { agentComposerDraftAtom } from '@/features/agent-v2/agent-composer/store'
import { AgentPermissionMode } from '../permission-mode'

const renderPermissionMode = () => {
  const store = createStore()
  store.set(agentComposerDraftAtom, defaultAgentSoulConfigFormState)
  render(
    <Provider store={store}>
      <AgentPermissionMode />
    </Provider>,
  )
  return store
}

describe('AgentPermissionMode', () => {
  it('shows each mode with the same note used in the chat permission menu', async () => {
    const user = userEvent.setup()
    const store = renderPermissionMode()

    const trigger = screen.getByRole('combobox', {
      name: 'agentV2.agentDetail.configure.advancedSettings.permissionMode.label',
    })
    expect(trigger).toHaveTextContent('agentV2.agentDetail.configure.preview.hitl.runtime.default')
    expect(trigger).not.toHaveTextContent('defaultDescription')

    await user.click(trigger)

    for (const description of [
      'defaultDescription',
      'acceptEditsDescription',
      'planDescription',
      'autoDescription',
      'bypassPermissionsDescription',
      'dontAskDescription',
    ]) {
      expect(
        screen.getByRole('option', {
          name: new RegExp(
            `agentV2\\.agentDetail\\.configure\\.preview\\.hitl\\.runtime\\.${description}`,
          ),
        }),
      ).toBeInTheDocument()
    }

    await user.click(
      screen.getByRole('option', {
        name: /agentV2\.agentDetail\.configure\.preview\.hitl\.runtime\.dontAskDescription/,
      }),
    )

    expect(store.get(agentComposerDraftAtom).permissionMode).toBe('dontAsk')
    expect(trigger).toHaveTextContent('agentV2.agentDetail.configure.preview.hitl.runtime.dontAsk')
  })
})
