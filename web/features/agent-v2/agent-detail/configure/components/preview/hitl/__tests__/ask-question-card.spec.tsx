import type { PendingInteraction } from '../../session-command-state'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { userEvent } from '@testing-library/user-event'
import { AskQuestionCard } from '../ask-question-card'

const pendingQuestion: PendingInteraction = {
  requestId: 'request-1',
  runId: 'run-1',
  kind: 'ask_question',
  takeoverPrincipal: null,
  payload: {
    questions: [
      {
        question: 'Which database?',
        header: 'Database',
        multiSelect: false,
        options: [
          { label: 'Postgres', description: 'Recommended' },
          { label: 'SQLite', description: 'Local only' },
        ],
      },
      {
        question: 'Which features?',
        header: 'Features',
        multiSelect: true,
        options: [{ label: 'Search' }, { label: 'Export' }],
      },
    ],
  },
}

describe('AskQuestionCard', () => {
  it('submits answers keyed by the complete question text', async () => {
    const user = userEvent.setup()
    const respondInteraction = vi.fn().mockResolvedValue(undefined)
    render(
      <AskQuestionCard interaction={pendingQuestion} respondInteraction={respondInteraction} />,
    )

    await user.click(screen.getByRole('radio', { name: /Postgres/ }))
    await user.click(screen.getByRole('checkbox', { name: /Search/ }))
    await user.click(
      screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.preview.hitl.question.submit',
      }),
    )

    expect(respondInteraction).toHaveBeenCalledWith('request-1', {
      kind: 'ask_question',
      behavior: 'allow',
      updated_input: {
        questions: pendingQuestion.payload.questions,
        answers: {
          'Which database?': 'Postgres',
          'Which features?': ['Search'],
        },
      },
    })
  })

  it('submits a free-form response when choices are incomplete', async () => {
    const user = userEvent.setup()
    const respondInteraction = vi.fn().mockResolvedValue(undefined)
    render(
      <AskQuestionCard interaction={pendingQuestion} respondInteraction={respondInteraction} />,
    )

    fireEvent.change(
      screen.getByLabelText('agentV2.agentDetail.configure.preview.hitl.question.other'),
      {
        target: { value: 'Use the existing stack' },
      },
    )
    await user.click(
      screen.getByRole('button', {
        name: 'agentV2.agentDetail.configure.preview.hitl.question.submit',
      }),
    )

    await waitFor(() =>
      expect(respondInteraction).toHaveBeenCalledWith('request-1', {
        kind: 'ask_question',
        behavior: 'allow',
        updated_input: {
          questions: pendingQuestion.payload.questions,
          response: 'Use the existing stack',
        },
      }),
    )
  })
})
