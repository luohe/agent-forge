import type { PendingInteraction } from '../../session-command-state'
import { render, screen, waitFor } from '@testing-library/react'
import { userEvent } from '@testing-library/user-event'
import { SessionCommandError } from '../../session-transport'
import { ToolPermissionCard } from '../tool-permission-card'

const pendingTool: PendingInteraction = {
  requestId: 'request-1',
  runId: 'run-1',
  kind: 'tool_permission',
  takeoverPrincipal: null,
  payload: {
    tool_name: 'Bash',
    title: 'Run command',
    tool_input: { command: 'pnpm test' },
  },
}

const allowName = 'agentV2.agentDetail.configure.preview.hitl.allow'

describe('ToolPermissionCard', () => {
  it('shows the file path and hides redacted type summaries', () => {
    render(
      <ToolPermissionCard
        interaction={{
          ...pendingTool,
          payload: {
            tool_name: 'Edit',
            title: 'Edit',
            description: 'hello.js',
            tool_input: {
              file_path: '/app-data/workspace/hello.js',
              old_string: '<str>',
              new_string: '<str>',
              replace_all: '<bool>',
            },
          },
        }}
        respondInteraction={vi.fn()}
      />,
    )

    expect(screen.getByText('/app-data/workspace/hello.js')).toBeInTheDocument()
    expect(screen.queryByText('<str>')).not.toBeInTheDocument()
    expect(screen.queryByText('<bool>')).not.toBeInTheDocument()
    expect(screen.queryByText('old_string')).not.toBeInTheDocument()
  })

  it('sends an allow decision', async () => {
    const user = userEvent.setup()
    const respondInteraction = vi.fn().mockResolvedValue(undefined)
    render(<ToolPermissionCard interaction={pendingTool} respondInteraction={respondInteraction} />)

    await user.click(screen.getByRole('button', { name: allowName }))

    expect(respondInteraction).toHaveBeenCalledWith('request-1', {
      kind: 'tool_permission',
      behavior: 'allow',
      interrupt: false,
    })
  })

  it.each([
    [
      'approval_authority_transferred',
      'authorityTransferred',
      new Response(JSON.stringify({ code: 'approval_authority_transferred' }), {
        status: 409,
        headers: { 'Content-Type': 'application/json' },
      }),
    ],
    [
      'interaction_already_resolved',
      'alreadyResolved',
      new SessionCommandError('interaction_already_resolved', 409),
    ],
  ])('becomes read-only for %s', async (_code, labelKey, error) => {
    const user = userEvent.setup()
    const respondInteraction = vi.fn().mockRejectedValue(error)
    render(<ToolPermissionCard interaction={pendingTool} respondInteraction={respondInteraction} />)

    await user.click(screen.getByRole('button', { name: allowName }))

    expect(
      await screen.findByText(`agentV2.agentDetail.configure.preview.hitl.${labelKey}`),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: allowName })).toBeDisabled()
  })

  it.each([
    ['not found', new SessionCommandError('interaction_not_found', 404)],
    ['server failure', new SessionCommandError('internal_server_error', 500)],
    ['network failure', new TypeError('Failed to fetch')],
    ['unknown conflict', new SessionCommandError('other_conflict', 409)],
  ])('shows a retryable error for %s', async (_name, error) => {
    const user = userEvent.setup()
    const respondInteraction = vi.fn().mockRejectedValueOnce(error).mockResolvedValueOnce(undefined)
    render(<ToolPermissionCard interaction={pendingTool} respondInteraction={respondInteraction} />)

    await user.click(screen.getByRole('button', { name: allowName }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'agentV2.agentDetail.configure.preview.hitl.submitFailed',
    )
    expect(screen.getByRole('button', { name: allowName })).toBeDisabled()

    await user.click(
      screen.getByRole('button', { name: 'agentV2.agentDetail.configure.preview.hitl.retry' }),
    )
    await waitFor(() => expect(screen.getByRole('button', { name: allowName })).toBeEnabled())
  })
})
