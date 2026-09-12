import type { AppendMessage } from '@assistant-ui/react'
import type { PreviewChatMessage } from '../../hooks/use-agent-session'
import type { PreviewThreadProps } from '../../preview-thread'
import { AssistantRuntimeProvider, useExternalStoreRuntime } from '@assistant-ui/react'
import { render, screen } from '@testing-library/react'
import { toThreadMessageLike } from '../../preview-message-converter'
import { PreviewThread } from '../../preview-thread'

function ThreadHarness(props: PreviewThreadProps) {
  const runtime = useExternalStoreRuntime({
    messages: [] as PreviewChatMessage[],
    isRunning: true,
    onNew: async (_message: AppendMessage) => {},
    convertMessage: toThreadMessageLike,
  })
  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <PreviewThread {...props} />
    </AssistantRuntimeProvider>
  )
}

describe('PreviewThread HITL slot', () => {
  it('shows the fixed interaction panel and persistent controls instead of the composer', () => {
    render(
      <ThreadHarness
        composerHidden
        hitlBar={<section aria-label="Approval request" />}
        composerFooter={<button type="button">Manual</button>}
      />,
    )

    expect(screen.getByRole('region', { name: 'Approval request' })).toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: 'Message' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Manual' })).toBeInTheDocument()
  })

  it('shows persistent controls inside the regular composer', () => {
    render(<ThreadHarness composerFooter={<button type="button">Manual</button>} />)

    expect(screen.getByRole('textbox', { name: 'Message' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Manual' })).toBeInTheDocument()
  })
})
