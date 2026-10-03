import type { PendingInteraction } from '../../session-command-state'
import { render, screen } from '@testing-library/react'
import { userEvent } from '@testing-library/user-event'
import { ExitPlanCard } from '../exit-plan-card'

vi.mock('@/app/components/base/markdown', () => ({
  Markdown: ({ content }: { content: string }) => <div>{content}</div>,
}))

const pendingPlan: PendingInteraction = {
  requestId: 'request-1',
  runId: 'run-1',
  kind: 'exit_plan',
  takeoverPrincipal: null,
  payload: { plan: '# Implementation plan' },
}

describe('ExitPlanCard', () => {
  it.each([
    ['agentV2.agentDetail.configure.preview.hitl.plan.acceptAutoEdits', 'acceptEdits'],
    ['agentV2.agentDetail.configure.preview.hitl.plan.acceptManualEdits', 'default'],
  ] as const)('approves the plan with %s permission mode', async (buttonName, permissionMode) => {
    const user = userEvent.setup()
    const respondInteraction = vi.fn().mockResolvedValue(undefined)
    render(<ExitPlanCard interaction={pendingPlan} respondInteraction={respondInteraction} />)

    await user.click(screen.getByRole('button', { name: buttonName }))

    expect(respondInteraction).toHaveBeenCalledWith('request-1', {
      kind: 'exit_plan',
      behavior: 'allow',
      permission_mode: permissionMode,
    })
  })

  it('keeps planning without feedback', async () => {
    const user = userEvent.setup()
    const respondInteraction = vi.fn().mockResolvedValue(undefined)
    render(<ExitPlanCard interaction={pendingPlan} respondInteraction={respondInteraction} />)

    await user.click(
      screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.preview.hitl.plan.keepPlanning',
      }),
    )

    expect(respondInteraction).toHaveBeenCalledWith('request-1', {
      kind: 'exit_plan',
      behavior: 'deny',
      message: '',
    })
  })

  it('shows the approval actions when the plan text is empty', () => {
    render(
      <ExitPlanCard
        interaction={{ ...pendingPlan, payload: { plan: '' } }}
        respondInteraction={vi.fn()}
      />,
    )

    expect(
      screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.preview.hitl.plan.acceptAutoEdits',
      }),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.preview.hitl.plan.keepPlanning',
      }),
    ).toBeInTheDocument()
    expect(screen.queryByText('# Implementation plan')).not.toBeInTheDocument()
  })

  it('returns trimmed feedback while staying in plan mode', async () => {
    const user = userEvent.setup()
    const respondInteraction = vi.fn().mockResolvedValue(undefined)
    render(<ExitPlanCard interaction={pendingPlan} respondInteraction={respondInteraction} />)

    await user.type(
      screen.getByLabelText('agentV2.agentDetail.configure.preview.hitl.plan.feedback'),
      '  Add rollback steps  ',
    )
    await user.click(
      screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.preview.hitl.plan.sendFeedback',
      }),
    )

    expect(respondInteraction).toHaveBeenCalledWith('request-1', {
      kind: 'exit_plan',
      behavior: 'deny',
      message: 'Add rollback steps',
    })
  })
})
