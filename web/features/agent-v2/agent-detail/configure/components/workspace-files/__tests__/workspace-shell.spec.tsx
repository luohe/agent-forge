import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { AgentWorkspaceShell } from '../workspace-shell'

describe('AgentWorkspaceShell', () => {
  it('switches modules without unmounting their state', async () => {
    const user = userEvent.setup()
    render(
      <AgentWorkspaceShell
        conversation={<input aria-label="conversation draft" defaultValue="message" />}
        files={<input aria-label="file draft" defaultValue="content" />}
      />,
    )

    const conversationDraft = screen.getByRole('textbox', { name: 'conversation draft' })
    await user.clear(conversationDraft)
    await user.type(conversationDraft, 'unsent')

    await user.click(
      screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.workspaceFiles.title',
      }),
    )
    const fileDraft = screen.getByRole('textbox', { name: 'file draft' })
    await user.clear(fileDraft)
    await user.type(fileDraft, 'edited')

    await user.click(
      screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.preview.sessionList.title',
      }),
    )

    expect(screen.getByRole('textbox', { name: 'conversation draft' })).toHaveValue('unsent')
    expect(screen.getByRole('textbox', { name: 'file draft', hidden: true })).toHaveValue('edited')
  })

  it('shows search as a disabled module entry', () => {
    render(<AgentWorkspaceShell conversation={<div />} files={<div />} />)

    expect(screen.getByRole('button', { name: 'common.operation.search' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
  })
})
