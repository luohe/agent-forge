import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it } from 'vitest'
import { AgentWorkspaceShell } from '../workspace-shell'

function ConversationHarness({ active }: { active: boolean }) {
  const [sessionState, setSessionState] = useState('idle')

  return (
    <div data-testid="conversation-business-state" data-session-state={sessionState}>
      <button type="button" onClick={() => setSessionState('running')}>
        start run
      </button>
      {active && <div data-testid="assistant-viewport">assistant viewport</div>}
    </div>
  )
}

describe('AgentWorkspaceShell', () => {
  it('unmounts the chat viewport while preserving chat business and workspace draft state', async () => {
    const user = userEvent.setup()
    render(
      <AgentWorkspaceShell
        conversation={(_sidebarCollapsed, active) => <ConversationHarness active={active} />}
        files={(sidebarCollapsed) => (
          <div data-testid="files" data-sidebar-collapsed={sidebarCollapsed}>
            <input aria-label="file draft" defaultValue="content" />
          </div>
        )}
      />,
    )

    await user.click(screen.getByRole('button', { name: 'start run' }))
    expect(screen.getByTestId('assistant-viewport')).toBeInTheDocument()

    await user.click(
      screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.workspaceFiles.title',
      }),
    )
    expect(screen.queryByTestId('assistant-viewport')).not.toBeInTheDocument()
    expect(screen.getByTestId('conversation-business-state')).toHaveAttribute(
      'data-session-state',
      'running',
    )
    const fileDraft = screen.getByRole('textbox', { name: 'file draft' })
    await user.clear(fileDraft)
    await user.type(fileDraft, 'edited')

    await user.click(
      screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.preview.sessionList.title',
      }),
    )

    expect(screen.getByTestId('assistant-viewport')).toBeInTheDocument()
    expect(screen.getByTestId('conversation-business-state')).toHaveAttribute(
      'data-session-state',
      'running',
    )
    expect(screen.getByRole('textbox', { name: 'file draft', hidden: true })).toHaveValue('edited')
  })

  it('uses the active module button to collapse, expand, and reopen the sidebar', async () => {
    const user = userEvent.setup()
    render(
      <AgentWorkspaceShell
        conversation={(sidebarCollapsed) => (
          <div data-testid="conversation" data-sidebar-collapsed={sidebarCollapsed} />
        )}
        files={(sidebarCollapsed) => (
          <div data-testid="files" data-sidebar-collapsed={sidebarCollapsed} />
        )}
      />,
    )

    const sessions = screen.getByRole('button', {
      name: 'agentV2.agentDetail.configure.preview.sessionList.title',
    })
    const files = screen.getByRole('button', {
      name: 'agentV2.agentDetail.configure.workspaceFiles.title',
    })

    expect(sessions).toHaveAttribute('aria-current', 'page')
    expect(screen.getByTestId('conversation')).toHaveAttribute('data-sidebar-collapsed', 'false')

    await user.click(sessions)
    expect(sessions).toHaveAttribute('aria-current', 'page')
    expect(screen.getByTestId('conversation')).toHaveAttribute('data-sidebar-collapsed', 'true')

    await user.click(files)
    expect(files).toHaveAttribute('aria-current', 'page')
    expect(screen.getByTestId('files')).toHaveAttribute('data-sidebar-collapsed', 'false')

    await user.click(files)
    expect(files).toHaveAttribute('aria-current', 'page')
    expect(screen.getByTestId('files')).toHaveAttribute('data-sidebar-collapsed', 'true')

    await user.click(sessions)
    expect(sessions).toHaveAttribute('aria-current', 'page')
    expect(screen.getByTestId('conversation')).toHaveAttribute('data-sidebar-collapsed', 'false')
  })

  it('shows search as a disabled module entry', () => {
    render(<AgentWorkspaceShell conversation={() => <div />} files={() => <div />} />)

    expect(screen.getByRole('button', { name: 'common.operation.search' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
  })
})
