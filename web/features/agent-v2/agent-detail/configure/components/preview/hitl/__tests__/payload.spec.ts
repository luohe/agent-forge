import type { PendingInteraction } from '../../session-command-state'
import { getAskQuestionPayload, getExitPlanPayload, getToolPermissionPayload } from '../payload'

function interaction(
  kind: PendingInteraction['kind'],
  payload: Record<string, unknown>,
): PendingInteraction {
  return {
    requestId: 'request-1',
    runId: 'run-1',
    kind,
    takeoverPrincipal: null,
    payload,
  }
}

describe('HITL payload parsing', () => {
  it('keeps only safe string tool input fields', () => {
    const result = getToolPermissionPayload(
      interaction('tool_permission', {
        tool_name: 'Bash',
        title: 'Run command',
        tool_input: { command: 'pnpm test', timeout: 1000, nested: { secret: true } },
      }),
    )

    expect(result).toEqual({
      toolName: 'Bash',
      title: 'Run command',
      description: undefined,
      blockedPath: undefined,
      toolInput: { command: 'pnpm test' },
    })
  })

  it('normalizes valid questions and drops malformed options', () => {
    const result = getAskQuestionPayload(
      interaction('ask_question', {
        questions: [
          {
            question: 'Which database?',
            header: 'Database',
            multiSelect: false,
            options: [{ label: 'Postgres', description: 'Recommended' }, { description: 'bad' }],
          },
        ],
      }),
    )

    expect(result).toEqual({
      questions: [
        {
          question: 'Which database?',
          header: 'Database',
          multiSelect: false,
          options: [{ label: 'Postgres', description: 'Recommended' }],
        },
      ],
    })
  })

  it('keeps an empty plan so the approval actions can still render', () => {
    expect(getExitPlanPayload(interaction('exit_plan', { plan: '# Plan' }))).toEqual({
      plan: '# Plan',
    })
    expect(getExitPlanPayload(interaction('exit_plan', { plan: '' }))).toEqual({ plan: '' })
    expect(getExitPlanPayload(interaction('exit_plan', {}))).toEqual({ plan: '' })
  })
})
