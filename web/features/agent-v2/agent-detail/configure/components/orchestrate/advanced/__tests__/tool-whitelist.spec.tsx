import { fireEvent, render, screen } from '@testing-library/react'
import { createStore, Provider } from 'jotai'
import { defaultAgentSoulConfigFormState } from '@/features/agent-v2/agent-composer/form-state'
import { agentComposerDraftAtom } from '@/features/agent-v2/agent-composer/store'
import { AgentToolWhitelist } from '../tool-whitelist'

const renderWhitelist = () => {
  const store = createStore()
  store.set(agentComposerDraftAtom, defaultAgentSoulConfigFormState)
  render(
    <Provider store={store}>
      <AgentToolWhitelist />
    </Provider>,
  )
  return store
}

const checkboxes = (tool: 'Read' | 'Bash') =>
  screen.getAllByRole('checkbox', { name: new RegExp(`tools\\.${tool}`) })

describe('AgentToolWhitelist', () => {
  it('shows available and auto-approve choices on the same row', () => {
    renderWhitelist()

    const readBoxes = checkboxes('Read')
    const bashBoxes = checkboxes('Bash')

    expect(readBoxes).toHaveLength(2)
    expect(readBoxes[0]).toBeChecked()
    expect(readBoxes[1]).toBeChecked()
    expect(readBoxes[1]).toBeEnabled()

    expect(bashBoxes[0]).toBeChecked()
    expect(bashBoxes[1]).not.toBeChecked()
    expect(bashBoxes[1]).toBeEnabled()
  })

  it('lets a tool that asks by default be auto-approved', () => {
    const store = renderWhitelist()

    fireEvent.click(checkboxes('Bash')[1]!)

    expect(checkboxes('Bash')[1]).toBeChecked()
    expect(store.get(agentComposerDraftAtom).sdkAutoApprovedTools).toEqual(
      expect.arrayContaining(['Read', 'Bash']),
    )
  })

  it('turns off auto-approve and disables that choice when the tool is unavailable', () => {
    renderWhitelist()

    fireEvent.click(checkboxes('Read')[0]!)

    expect(checkboxes('Read')[0]).not.toBeChecked()
    expect(checkboxes('Read')[1]).not.toBeChecked()
    expect(checkboxes('Read')[1]).toHaveAttribute('aria-disabled', 'true')
  })
})
