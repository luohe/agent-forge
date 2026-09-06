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
import { Dialog, DialogCloseButton, DialogContent } from '@langgenius/dify-ui/dialog'
import { toast } from '@langgenius/dify-ui/toast'
import copy from 'copy-to-clipboard'
import { useState } from 'react'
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

// Render a tool value (args object or result) as pretty text: strings pass
// through verbatim; everything else is JSON-formatted.
function prettyValue(value: unknown): string {
  return typeof value === 'string' ? value : JSON.stringify(value, null, 2)
}

// One labelled section (IN / OUT) of a tool card. The content area is height-
// capped and scrolls internally so a large payload never stretches the thread;
// the header hosts copy + expand tools (revealed on card hover), and expand
// opens the full, unclamped content of THIS pane in a dialog.
function ToolPane({
  label,
  text,
  maxHeightClass,
}: {
  label: string
  text: string
  maxHeightClass: string
}) {
  const { t } = useTranslation('agentV2')
  const [expanded, setExpanded] = useState(false)
  const onCopy = () => {
    copy(text)
    toast.success(t(($) => $['agentDetail.configure.preview.actions.copied']))
  }
  const toolBtn =
    'flex size-6 items-center justify-center rounded-md text-text-tertiary opacity-0 transition-opacity hover:bg-state-base-hover hover:text-text-secondary focus-visible:opacity-100 focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden group-hover/tool:opacity-100'
  return (
    <div className="mt-1.5">
      <div className="flex items-center justify-between">
        <span className="body-xs-medium text-text-quaternary">{label}</span>
        <div className="flex items-center gap-0.5">
          <button
            type="button"
            aria-label={`${t(($) => $['agentDetail.configure.preview.actions.copy'])} ${label}`}
            onClick={onCopy}
            className={toolBtn}
          >
            <span aria-hidden className="i-ri-file-copy-line size-3.5" />
          </button>
          <button
            type="button"
            aria-label={`${t(($) => $['agentDetail.configure.preview.actions.expand'])} ${label}`}
            onClick={() => setExpanded(true)}
            className={toolBtn}
          >
            <span aria-hidden className="i-ri-fullscreen-line size-3.5" />
          </button>
        </div>
      </div>
      <pre className={`mt-0.5 overflow-auto break-words whitespace-pre-wrap ${maxHeightClass}`}>
        {text}
      </pre>
      <Dialog open={expanded} onOpenChange={setExpanded}>
        <DialogContent className="flex max-h-[80vh] w-[90vw] max-w-4xl flex-col rounded-xl p-6">
          <div className="flex items-center justify-between pr-8 pb-2">
            <span className="system-md-semibold text-text-primary">{label}</span>
            <button
              type="button"
              aria-label={`${t(($) => $['agentDetail.configure.preview.actions.copy'])} ${label}`}
              onClick={onCopy}
              className="flex size-7 items-center justify-center rounded-md text-text-tertiary hover:bg-state-base-hover hover:text-text-secondary focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
            >
              <span aria-hidden className="i-ri-file-copy-line size-4" />
            </button>
          </div>
          <DialogCloseButton className="top-4 right-4" />
          <pre className="min-h-0 flex-1 overflow-auto body-xs-regular break-words whitespace-pre-wrap text-text-secondary">
            {text}
          </pre>
        </DialogContent>
      </Dialog>
    </div>
  )
}

// Fallback renderer for every tool call (no per-tool UI registered yet): a
// compact card showing the tool name, its arguments (IN) and — once the result
// arrives — the returned content (OUT). `result === undefined` reads as
// "running"; `isError` flags a failed call so it is visibly distinct. Each
// pane caps its height and offers copy + expand; a description arg (if any) is
// surfaced next to the tool name for a readable one-line summary.
function ToolCallPart({ toolName, args, result, isError }: ToolCallMessagePartProps) {
  const running = result === undefined
  const hasArgs = !!args && Object.keys(args).length > 0
  const description =
    args && typeof (args as Record<string, unknown>).description === 'string'
      ? ((args as Record<string, unknown>).description as string)
      : null
  return (
    <div
      data-testid="preview-tool-call"
      data-error={isError ? 'true' : 'false'}
      className={`group/tool rounded-lg border px-3 py-2 body-xs-regular ${
        isError
          ? 'border-text-destructive/40 bg-state-destructive-hover text-text-destructive'
          : 'border-divider-subtle bg-background-section text-text-tertiary'
      }`}
    >
      <div className="flex items-center gap-1.5 body-xs-medium text-text-primary">
        <span
          aria-hidden
          className={`size-3.5 shrink-0 ${running ? 'i-ri-loader-4-line animate-spin' : isError ? 'i-ri-error-warning-line' : 'i-ri-checkbox-circle-line'}`}
        />
        <span className="shrink-0">{toolName}</span>
        {description ? <span className="truncate text-text-tertiary">{description}</span> : null}
      </div>
      {hasArgs ? <ToolPane label="IN" text={prettyValue(args)} maxHeightClass="max-h-32" /> : null}
      {!running ? (
        <ToolPane label="OUT" text={prettyValue(result)} maxHeightClass="max-h-64" />
      ) : null}
    </div>
  )
}

function MessageActionBar() {
  const { t } = useTranslation('agentV2')
  return (
    <ActionBarPrimitive.Root className="mt-1 flex gap-1 opacity-0 transition-opacity group-hover/message:opacity-100 data-[floating=true]:opacity-100">
      <ActionBarPrimitive.Copy
        aria-label={t(($) => $['agentDetail.configure.preview.actions.copy'])}
        className="flex size-7 items-center justify-center rounded-md text-text-tertiary hover:bg-state-base-hover hover:text-text-primary focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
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
      <div className="max-w-[80%] rounded-2xl bg-background-section px-4 py-2.5 text-[15px] leading-relaxed text-text-primary">
        <MessagePrimitive.Parts />
      </div>
    </MessagePrimitive.Root>
  )
}

function AssistantMessage() {
  return (
    <MessagePrimitive.Root className="group/message mx-auto flex w-full max-w-3xl flex-col px-4 py-2">
      <div className="space-y-2 text-[15px] leading-[1.65rem] text-text-primary">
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
      className="absolute -top-10 left-1/2 flex size-9 -translate-x-1/2 items-center justify-center rounded-full border border-divider-regular bg-background-default text-text-secondary shadow-md focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden disabled:invisible"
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
  const { t } = useTranslation('agentV2')
  return (
    <ThreadPrimitive.Root className="flex h-full min-h-0 flex-col bg-background-default">
      <ThreadPrimitive.Viewport className="flex min-h-0 flex-1 flex-col overflow-y-auto py-4">
        {emptyState ? <ThreadPrimitive.Empty>{emptyState}</ThreadPrimitive.Empty> : null}
        <ThreadPrimitive.Messages components={{ UserMessage, AssistantMessage }} />
      </ThreadPrimitive.Viewport>
      <div className="relative mx-auto w-full max-w-3xl px-4 pb-4">
        <ScrollToBottom />
        <ComposerPrimitive.Root className="flex items-end gap-2 rounded-2xl border border-divider-regular bg-background-default p-2">
          <ComposerPrimitive.Input
            disabled={inputDisabled}
            placeholder={inputPlaceholder}
            className="min-h-10 flex-1 resize-none bg-transparent px-2 py-2 text-[15px] text-text-primary outline-hidden placeholder:text-text-tertiary"
          />
          {/* Send is always available (mid-turn: a message sent while a run is
              streaming is injected as a new turn, not queued) — so it stays
              shown even when running. Cancel appears alongside it only while a
              run is in flight, to interrupt the current turn. */}
          <ThreadPrimitive.If running>
            <ComposerPrimitive.Cancel
              aria-label={t(($) => $['agentDetail.configure.preview.actions.stop'])}
              className="flex size-9 items-center justify-center rounded-lg border border-divider-regular text-text-secondary hover:bg-state-base-hover focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
            >
              <span aria-hidden className="i-ri-stop-fill size-4" />
            </ComposerPrimitive.Cancel>
          </ThreadPrimitive.If>
          <ComposerPrimitive.Send
            disabled={inputDisabled}
            className="flex size-9 items-center justify-center rounded-lg bg-[var(--color-preview-accent)] text-[var(--color-preview-accent-fg)] focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden disabled:opacity-40"
          >
            <span aria-hidden className="i-ri-arrow-up-line size-4" />
          </ComposerPrimitive.Send>
        </ComposerPrimitive.Root>
      </div>
    </ThreadPrimitive.Root>
  )
}
