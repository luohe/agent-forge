'use client'

// Claude-style assistant-ui Thread for the preview session (需求一 / TRD
// agent-preview-chatgpt-ui-frontend).
//
// Built from assistant-ui primitives (not the shadcn generator) so the markup
// carries Dify tokens. The Claude look — cream canvas, ochre accent, serif body,
// centered column, right-aligned user bubble, full-width assistant prose — is
// applied through preview-scoped CSS variables (--color-preview-*, defined in
// themes/manual-{light,dark}.css) so it never leaks into global Dify tokens.
//
// Assistant text renders through Dify's own Markdown stack (code highlight +
// LaTeX), NOT @assistant-ui/react-markdown. Copy is a pure-client ActionBar
// button. The three-state ToolCallPart is our own increment (the demo has no
// tool rendering) and is preserved. The ExternalStoreRuntime is provided by the
// parent (agent-preview-session-chat); this only renders thread + composer.

import type { ToolCallMessagePartProps } from '@assistant-ui/react'
import {
  ActionBarPrimitive,
  ComposerPrimitive,
  MessagePrimitive,
  ThreadPrimitive,
  useMessagePartText,
} from '@assistant-ui/react'
import { useTranslation } from 'react-i18next'
import { Markdown } from '@/app/components/base/markdown'

// Assistant text part → Dify Markdown. `useMessagePartText` yields the current
// text part (empty during a tool-only fragment); we pipe its text into the
// shared Markdown renderer so code blocks, lists and tables render like the
// rest of the product.
function TextPart() {
  const part = useMessagePartText()
  return <Markdown content={part.text} />
}

// Fallback renderer for every tool call (no per-tool UI registered yet): a
// compact card showing the tool name, its arguments, and — once the result
// arrives — the returned content. `result === undefined` reads as "running";
// `isError` flags a failed call so it is visibly distinct.
function ToolCallPart({ toolName, args, result, isError }: ToolCallMessagePartProps) {
  const running = result === undefined
  return (
    <div
      data-testid="preview-tool-call"
      data-error={isError ? 'true' : 'false'}
      className={`rounded-lg border px-3 py-2 body-xs-regular ${
        isError
          ? 'border-[var(--color-preview-accent)]/40 bg-[var(--color-preview-accent)]/10 text-[var(--color-preview-accent)]'
          : 'border-[var(--color-preview-border)] bg-[var(--color-preview-surface)] text-[var(--color-preview-muted)]'
      }`}
    >
      <div className="flex items-center gap-1.5 body-xs-medium text-[var(--color-preview-fg)]">
        <span
          aria-hidden
          className={`size-3.5 ${running ? 'i-ri-loader-4-line animate-spin' : isError ? 'i-ri-error-warning-line' : 'i-ri-checkbox-circle-line'}`}
        />
        <span>{toolName}</span>
      </div>
      {args && Object.keys(args).length > 0 ? (
        <pre className="mt-1 overflow-x-auto break-words whitespace-pre-wrap text-[var(--color-preview-muted)]">
          {JSON.stringify(args, null, 2)}
        </pre>
      ) : null}
      {!running ? (
        <pre className="mt-1 overflow-x-auto break-words whitespace-pre-wrap">
          {typeof result === 'string' ? result : JSON.stringify(result, null, 2)}
        </pre>
      ) : null}
    </div>
  )
}

function MessageActionBar() {
  const { t } = useTranslation('agentV2')
  return (
    <ActionBarPrimitive.Root
      autohide="not-last"
      className="mt-1 flex gap-1 opacity-0 transition-opacity group-hover/message:opacity-100 data-[floating=true]:opacity-100"
    >
      <ActionBarPrimitive.Copy
        aria-label={t(($) => $['agentDetail.configure.preview.actions.copy'])}
        className="flex size-7 items-center justify-center rounded-md text-[var(--color-preview-muted)] hover:bg-[var(--color-preview-border)]/60 hover:text-[var(--color-preview-fg)] focus-visible:ring-2 focus-visible:ring-[var(--color-preview-accent)] focus-visible:outline-hidden"
      >
        <span aria-hidden className="i-ri-file-copy-line size-4 in-data-[copied=true]:hidden" />
        <span aria-hidden className="i-ri-check-line hidden size-4 in-data-[copied=true]:block" />
      </ActionBarPrimitive.Copy>
    </ActionBarPrimitive.Root>
  )
}

function UserMessage() {
  return (
    <MessagePrimitive.Root className="group/message mx-auto flex w-full max-w-3xl justify-end px-4 py-2">
      <div className="max-w-[80%] rounded-2xl bg-[var(--color-preview-user-bubble)] px-4 py-2.5 font-serif text-[15px] leading-relaxed text-[var(--color-preview-fg)]">
        <MessagePrimitive.Parts />
      </div>
    </MessagePrimitive.Root>
  )
}

function AssistantMessage() {
  return (
    <MessagePrimitive.Root className="group/message mx-auto flex w-full max-w-3xl flex-col px-4 py-2">
      <div className="space-y-2 font-serif text-[15px] leading-[1.65rem] text-[var(--color-preview-fg)]">
        <MessagePrimitive.Parts
          components={{ Text: TextPart, tools: { Fallback: ToolCallPart } }}
        />
      </div>
      <MessageActionBar />
    </MessagePrimitive.Root>
  )
}

function ScrollToBottom() {
  const { t } = useTranslation('agentV2')
  return (
    <ThreadPrimitive.ScrollToBottom
      aria-label={t(($) => $['agentDetail.configure.preview.actions.scrollToBottom'])}
      className="absolute -top-10 left-1/2 flex size-9 -translate-x-1/2 items-center justify-center rounded-full border border-[var(--color-preview-border)] bg-[var(--color-preview-surface)] text-[var(--color-preview-fg)] shadow-md focus-visible:ring-2 focus-visible:ring-[var(--color-preview-accent)] focus-visible:outline-hidden disabled:invisible"
    >
      <span aria-hidden className="i-ri-arrow-down-line size-4" />
    </ThreadPrimitive.ScrollToBottom>
  )
}

export type PreviewThreadProps = {
  inputPlaceholder?: string
  inputDisabled?: boolean
  emptyState?: React.ReactNode
}

export function PreviewThread({ inputPlaceholder, inputDisabled, emptyState }: PreviewThreadProps) {
  return (
    <ThreadPrimitive.Root className="flex h-full min-h-0 flex-col bg-[var(--color-preview-canvas)] font-serif">
      <ThreadPrimitive.Viewport className="flex min-h-0 flex-1 flex-col overflow-y-auto py-4">
        {emptyState ? <ThreadPrimitive.Empty>{emptyState}</ThreadPrimitive.Empty> : null}
        <ThreadPrimitive.Messages components={{ UserMessage, AssistantMessage }} />
      </ThreadPrimitive.Viewport>
      <div className="relative mx-auto w-full max-w-3xl px-4 pb-4">
        <ScrollToBottom />
        <ComposerPrimitive.Root className="flex items-end gap-2 rounded-2xl border border-[var(--color-preview-border)] bg-[var(--color-preview-surface)] p-2">
          <ComposerPrimitive.Input
            disabled={inputDisabled}
            placeholder={inputPlaceholder}
            className="min-h-10 flex-1 resize-none bg-transparent px-2 py-2 font-serif text-[15px] text-[var(--color-preview-fg)] outline-hidden placeholder:text-[var(--color-preview-muted)]"
          />
          <ThreadPrimitive.If running={false}>
            <ComposerPrimitive.Send
              disabled={inputDisabled}
              className="flex size-9 items-center justify-center rounded-lg bg-[var(--color-preview-accent)] text-[var(--color-preview-accent-fg)] focus-visible:ring-2 focus-visible:ring-[var(--color-preview-accent)] focus-visible:outline-hidden disabled:opacity-40"
            >
              <span aria-hidden className="i-ri-arrow-up-line size-4" />
            </ComposerPrimitive.Send>
          </ThreadPrimitive.If>
          <ThreadPrimitive.If running>
            <ComposerPrimitive.Cancel className="flex size-9 items-center justify-center rounded-lg bg-[var(--color-preview-accent)] text-[var(--color-preview-accent-fg)] focus-visible:ring-2 focus-visible:ring-[var(--color-preview-accent)] focus-visible:outline-hidden">
              <span aria-hidden className="i-ri-stop-fill size-4" />
            </ComposerPrimitive.Cancel>
          </ThreadPrimitive.If>
        </ComposerPrimitive.Root>
      </div>
    </ThreadPrimitive.Root>
  )
}
