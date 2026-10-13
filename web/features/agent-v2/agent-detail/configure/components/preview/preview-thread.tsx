'use client'

// Claude-style assistant-ui Thread for the preview session. It keeps the
// production Dify Markdown renderer and Preview-specific tool timeline while
// using Dify tokens for all colors and interaction states. The parent
// (agent-preview-session-chat) owns the ExternalStoreRuntime; this component
// only renders the thread and composer.

import type { DataMessagePartProps, ToolCallMessagePartProps } from '@assistant-ui/react'
import type { DraftAttachment, MessageAttachment } from './attachments/types'
import type { KnowledgeStatus } from './hooks/use-agent-session'
import type { SessionTransport } from './session-transport'
import type { PreviewTask } from './task-list-state'
import {
  ComposerPrimitive,
  MessagePartPrimitive,
  MessagePrimitive,
  ThreadPrimitive,
  useAui,
  useAuiState,
  useMessagePartText,
} from '@assistant-ui/react'
import { Dialog, DialogCloseButton, DialogContent } from '@langgenius/dify-ui/dialog'
import { Popover, PopoverContent, PopoverTrigger } from '@langgenius/dify-ui/popover'
import { toast } from '@langgenius/dify-ui/toast'
import copy from 'copy-to-clipboard'
import { createContext, use, useCallback, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Markdown } from '@/app/components/base/markdown'
import { downloadBlob } from '@/utils/download'
import { AttachmentList } from './attachments/attachment-chip'
import { AttachmentImageDialog } from './attachments/image-dialog'
import { buildFileDiffFromArtifact, buildFileDiffResult } from './file-diff'
import { FileDiffCard } from './file-diff-view'
import {
  PREVIEW_ATTACHMENT_DATA_NAME,
  PREVIEW_TASK_LIST_TOOL_NAME,
  PREVIEW_THINKING_TOOL_NAME,
} from './preview-message-converter'

// Assistant text part → Dify Markdown. `useMessagePartText` yields the current
// text part (empty during a tool-only fragment); we pipe its text into the
// shared Markdown renderer so code blocks, lists and tables render like the
// rest of the product. An empty text part mounts the "germinating" waiting
// state via `MessagePartPrimitive.InProgress` — the legacy, per-part mechanism.
function KnowledgeStatusLine({ status }: { status: KnowledgeStatus }) {
  const { t } = useTranslation('agentV2')
  if (status.status === 'hidden') return null
  const label =
    status.status === 'loading'
      ? t(($) => $['agentDetail.configure.preview.knowledge.loading'])
      : status.status === 'ready'
        ? t(($) => $['agentDetail.configure.preview.knowledge.ready'])
        : t(($) => $['agentDetail.configure.preview.knowledge.failed'])
  return (
    <div
      role="status"
      aria-live="polite"
      className="mx-auto flex w-full max-w-3xl items-center gap-2 px-4 pb-2 text-[13px] leading-5 text-text-tertiary"
    >
      <span aria-hidden className="i-ri-book-open-line size-3.5 shrink-0" />
      <span>{label}</span>
    </div>
  )
}

function WaitingForResponse() {
  const { t } = useTranslation('agentV2')
  return (
    <MessagePartPrimitive.InProgress>
      <div
        role="status"
        aria-live="polite"
        className="flex h-5 items-center gap-2 text-[14px] leading-5 font-medium text-text-secondary"
      >
        <span
          aria-hidden
          className="i-ri-sparkling-fill size-3.5 shrink-0 animate-pulse text-text-warning"
        />
        <span>{t(($) => $['agentDetail.configure.preview.germinating'])}</span>
      </div>
    </MessagePartPrimitive.InProgress>
  )
}

function TextPart() {
  const part = useMessagePartText()
  if (part.text === '') return <WaitingForResponse />
  return <Markdown content={part.text} className="text-sm! leading-5!" />
}

// A standalone germinating indicator rendered as its own timeline row, driven
// directly by the thread running state (not by a per-part status). It is a
// fallback for content-bearing messages — the legacy empty-text-part marker
// (`WaitingForResponse`) already covers the empty-message case, so this only
// mounts when the message has real prose/tools and the run is still in
// flight (e.g. prose finished but tools are still executing).
function GerminatingRow() {
  const { t } = useTranslation('agentV2')
  return (
    <TimelineRow dot="running">
      <div
        role="status"
        aria-live="polite"
        className="flex h-5 items-center gap-2 text-[14px] leading-5 font-medium text-text-secondary"
      >
        <span
          aria-hidden
          className="i-ri-sparkling-fill size-3.5 shrink-0 animate-pulse text-text-warning"
        />
        <span>{t(($) => $['agentDetail.configure.preview.germinating'])}</span>
      </div>
    </TimelineRow>
  )
}

// Render a tool value (args object or result) as pretty text: strings pass
// through verbatim; everything else is JSON-formatted.
function prettyValue(value: unknown): string {
  if (typeof value === 'string') return value
  return JSON.stringify(value, null, 2) ?? ''
}

// One labelled section (IN / OUT) of a tool card. The content area is height-
// capped and scrolls internally so a large payload never stretches the thread;
// the header hosts copy + expand tools (revealed on card hover), and expand
// opens the full, unclamped content of THIS pane in a dialog.
function ToolPane({
  label,
  text,
  maxHeightClass,
  isError,
}: {
  label: string
  text: string
  maxHeightClass: string
  isError?: boolean
}) {
  const { t } = useTranslation('agentV2')
  const [expanded, setExpanded] = useState(false)
  const onCopy = () => {
    copy(text)
    toast.success(t(($) => $['agentDetail.configure.preview.actions.copied']))
  }
  const toolBtn =
    'flex size-5 items-center justify-center rounded text-text-tertiary opacity-0 transition-opacity hover:bg-state-base-hover hover:text-text-secondary focus-visible:opacity-100 focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden group-hover/tool-pane:opacity-100'
  return (
    <div className="group/tool-pane relative mt-1.5 flex min-w-0 items-start border-t border-divider-regular pt-1.5 first:mt-0 first:border-t-0 first:pt-0">
      <span className="w-8 shrink-0 font-mono text-[11px] leading-4 text-text-quaternary">
        {label}
      </span>
      <pre
        className={`min-w-0 flex-1 overflow-auto pr-12 font-mono text-[11px] leading-4 break-all whitespace-pre-wrap ${maxHeightClass} ${isError ? 'text-text-destructive' : 'text-text-secondary'}`}
      >
        {text}
      </pre>
      <div className="absolute top-0 right-0 flex items-center gap-0.5">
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
          <pre className="min-h-0 flex-1 overflow-auto font-mono text-[12px] leading-5 break-all whitespace-pre-wrap text-text-secondary">
            {text}
          </pre>
        </DialogContent>
      </Dialog>
    </div>
  )
}

type PreviewToolArtifact = {
  previewStatus?: TimelineDot
  structuredResult?: unknown
}

type ToolPresentation = {
  compact: boolean
  summaryKey?: string
}

const TOOL_PRESENTATIONS: Record<string, ToolPresentation> = {
  Read: { compact: true, summaryKey: 'file_path' },
}

const DEFAULT_TOOL_PRESENTATION: ToolPresentation = {
  compact: false,
  summaryKey: 'description',
}

function getToolPresentation(toolName: string) {
  return TOOL_PRESENTATIONS[toolName] ?? DEFAULT_TOOL_PRESENTATION
}

function getToolSummary(presentation: ToolPresentation, args: ToolCallMessagePartProps['args']) {
  if (!args || !presentation.summaryKey) return null
  const summary = (args as Record<string, unknown>)[presentation.summaryKey]
  return typeof summary === 'string' ? summary : null
}

function getToolStatus({ artifact, isError, result }: ToolCallMessagePartProps): TimelineDot {
  const status = (artifact as PreviewToolArtifact | undefined)?.previewStatus
  if (status === 'running' || status === 'done' || status === 'error') return status
  if (isError) return 'error'
  return result === undefined ? 'running' : 'done'
}

function subagentThinking(result: unknown): string {
  if (typeof result !== 'object' || result === null) return ''
  const thinking = (result as { subagent?: { thinking?: unknown } }).subagent?.thinking
  return typeof thinking === 'string' ? thinking : ''
}

export function ToolCallPart(props: ToolCallMessagePartProps) {
  const { toolName, args, result, isError } = props
  const status = getToolStatus(props)
  const presentation = getToolPresentation(toolName)
  const hasArgs = !!args && Object.keys(args).length > 0
  const summary = getToolSummary(presentation, args)
  const showDetails =
    (!presentation.compact || status === 'error') && (hasArgs || status !== 'running')
  const nestedThinking = subagentThinking(result)

  return (
    <div
      data-testid="preview-tool-call"
      data-error={isError ? 'true' : 'false'}
      className="group/tool min-w-0 body-xs-regular text-text-tertiary"
    >
      {nestedThinking ? (
        <ThinkingCard text={nestedThinking} streaming={status === 'running'} />
      ) : null}
      <div className="flex min-w-0 items-baseline gap-1.5 body-sm-medium text-text-primary">
        <span className="shrink-0">{toolName}</span>
        {summary ? (
          <span className="truncate body-sm-regular text-text-tertiary">{summary}</span>
        ) : null}
      </div>
      {showDetails ? (
        <div className="mt-1 min-w-0 rounded-md border border-divider-subtle bg-background-section px-2 py-1.5">
          {hasArgs ? (
            <ToolPane label="IN" text={prettyValue(args)} maxHeightClass="max-h-32" />
          ) : null}
          {status !== 'running' && result !== undefined ? (
            <ToolPane
              label="OUT"
              text={prettyValue(result)}
              maxHeightClass="max-h-64"
              isError={status === 'error'}
            />
          ) : null}
        </div>
      ) : null}
    </div>
  )
}

// One node on the assistant timeline. The fixed gutter owns the outgoing rail;
// the message container decides whether its final rail stops or continues into
// an immediately following assistant fragment. All dots keep the same footprint
// so streaming status changes never shift the content column.
type TimelineDot = 'text' | 'running' | 'done' | 'error'

function TimelineRow({ dot, children }: { dot: TimelineDot; children: React.ReactNode }) {
  const dotClass =
    dot === 'text'
      ? 'border-[1.5px] border-text-primary bg-background-default'
      : dot === 'running'
        ? 'border border-text-quaternary bg-text-quaternary'
        : dot === 'error'
          ? 'border border-text-destructive bg-text-destructive'
          : 'border border-text-success bg-text-success'

  return (
    <div className="flex gap-2.5 pb-4 last:pb-0" data-timeline-row data-timeline-dot={dot}>
      <div
        data-timeline-gutter
        className="relative flex w-3 shrink-0 justify-center pt-0.5 before:absolute before:top-[11px] before:bottom-[-17px] before:left-1/2 before:w-px before:-translate-x-1/2 before:bg-divider-regular before:content-['']"
      >
        <span
          aria-hidden
          className={`relative z-1 mt-[7px] block size-2 shrink-0 rounded-full shadow-[0_0_0_3px_var(--color-background-default)] ${dotClass}`}
        />
      </div>
      <div className="min-w-0 flex-1 pt-0.5">{children}</div>
    </div>
  )
}

function getTimelineDot(props: ToolCallMessagePartProps): TimelineDot {
  return getToolStatus(props)
}

function ThinkingCard({ text, streaming = false }: { text: string; streaming?: boolean }) {
  const label = streaming ? 'Thinking...' : 'Thought'
  return (
    <details className="group mb-2">
      <summary className="inline-flex cursor-pointer list-none items-center gap-1 text-[13px] leading-5 font-normal text-text-tertiary select-none marker:content-none [&::-webkit-details-marker]:hidden">
        {label}
        <svg
          aria-hidden
          className="size-3 shrink-0 transition-transform duration-200 group-open:rotate-90"
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
        >
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5l7 7-7 7" />
        </svg>
      </summary>
      <div className="mt-1 text-[13px] leading-5 font-normal whitespace-pre-wrap text-text-tertiary">
        {text}
      </div>
    </details>
  )
}

function thinkingFromArtifact(artifact: unknown): { text: string; streaming: boolean } | null {
  if (typeof artifact !== 'object' || artifact === null) return null
  const value = artifact as { kind?: unknown; thinking?: unknown; streaming?: unknown }
  if (value.kind !== 'preview-thinking' || typeof value.thinking !== 'string' || !value.thinking)
    return null
  return { text: value.thinking, streaming: value.streaming === true }
}

function TimelineThinkingPart({ artifact }: ToolCallMessagePartProps) {
  const thinking = thinkingFromArtifact(artifact)
  if (!thinking) return null
  return (
    <TimelineRow dot={thinking.streaming ? 'running' : 'text'}>
      <ThinkingCard text={thinking.text} streaming={thinking.streaming} />
    </TimelineRow>
  )
}

function TimelineTextPart() {
  return (
    <TimelineRow dot="text">
      <TextPart />
    </TimelineRow>
  )
}

function ToolStatusAnnouncement({ toolName, status }: { toolName: string; status: TimelineDot }) {
  const { t } = useTranslation(['agentV2', 'workflow', 'dataset'] as const)
  const statusLabel =
    status === 'running'
      ? t(($) => $['common.running'], { ns: 'workflow' })
      : status === 'error'
        ? t(($) => $['newKnowledge.processingTaskState.failed'], { ns: 'dataset' })
        : t(($) => $['newKnowledge.processingTaskState.succeeded'], { ns: 'dataset' })
  return <span className="sr-only">{`${toolName}: ${statusLabel}`}</span>
}

function TimelineToolCallPart(props: ToolCallMessagePartProps) {
  const status = getTimelineDot(props)
  return (
    <TimelineRow dot={status}>
      <ToolStatusAnnouncement toolName={props.toolName} status={status} />
      <ToolCallPart {...props} />
    </TimelineRow>
  )
}

function TimelineEditToolCallPart(props: ToolCallMessagePartProps) {
  const { t } = useTranslation('agentV2')
  const status = getTimelineDot(props)
  const structuredResult = (props.artifact as PreviewToolArtifact | undefined)?.structuredResult
  const artifactModel =
    status === 'done' && props.isError !== true ? buildFileDiffFromArtifact(structuredResult) : null
  const result =
    artifactModel !== null
      ? { kind: 'diff' as const, model: artifactModel, showGutter: true }
      : status === 'done' && props.isError !== true
        ? (() => {
            const fallback = buildFileDiffResult(props.args)
            return fallback.kind === 'diff' ? { ...fallback, showGutter: false } : fallback
          })()
        : { kind: 'invalid' as const }
  if (result.kind === 'invalid') return <TimelineToolCallPart {...props} />
  return (
    <TimelineRow dot={status}>
      <ToolStatusAnnouncement toolName={props.toolName} status={status} />
      {result.kind === 'diff' ? (
        <FileDiffCard model={result.model} showGutter={result.showGutter} />
      ) : (
        <div className="min-w-0 body-xs-regular text-text-tertiary">
          <div className="flex min-w-0 items-baseline gap-1.5 body-sm-medium text-text-primary">
            <span className="shrink-0">Edit</span>
            <span className="truncate body-sm-regular text-text-tertiary">
              {result.args.file_path}
            </span>
          </div>
          <div
            role="status"
            className="mt-1 rounded-md border border-divider-subtle bg-background-section px-2 py-1.5"
          >
            <p>{t(($) => $['agentDetail.configure.preview.editDiff.tooLarge'])}</p>
            <p className="mt-1 font-mono text-[11px]">
              {t(($) => $['agentDetail.configure.preview.editDiff.sizes'], {
                oldSize: result.args.old_string.length,
                newSize: result.args.new_string.length,
              })}
            </p>
            <ToolPane label="IN" text={prettyValue(props.args)} maxHeightClass="max-h-64" />
            {props.result !== undefined ? (
              <ToolPane label="OUT" text={prettyValue(props.result)} maxHeightClass="max-h-64" />
            ) : null}
          </div>
        </div>
      )}
    </TimelineRow>
  )
}

function isPreviewTask(value: unknown): value is PreviewTask {
  if (typeof value !== 'object' || value === null) return false
  const task = value as Partial<PreviewTask>
  return (
    typeof task.id === 'string' &&
    typeof task.subject === 'string' &&
    (task.status === 'pending' || task.status === 'in_progress' || task.status === 'completed') &&
    Array.isArray(task.blocks) &&
    Array.isArray(task.blockedBy)
  )
}

function taskListFromArtifact(artifact: unknown): PreviewTask[] | null {
  if (typeof artifact !== 'object' || artifact === null) return null
  const value = artifact as { kind?: unknown; tasks?: unknown }
  if (value.kind !== 'preview-task-list' || !Array.isArray(value.tasks)) return null
  return value.tasks.every(isPreviewTask) ? value.tasks : null
}

function TaskListCard({ tasks }: { tasks: PreviewTask[] }) {
  const { t } = useTranslation('agentV2')
  if (tasks.length === 0) return null
  const title = t(($) => $['agentDetail.configure.preview.taskList.title'])
  const completed = tasks.filter((task) => task.status === 'completed').length
  const inProgress = tasks.filter((task) => task.status === 'in_progress').length
  const pending = tasks.length - completed - inProgress
  const status = inProgress > 0 ? 'running' : completed === tasks.length ? 'done' : 'text'

  return (
    <section
      aria-label={title}
      className="rounded-lg border border-divider-subtle bg-background-section px-3 py-2.5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 body-sm-medium text-text-primary">
          <span
            aria-hidden
            className={`i-ri-list-check-3 size-4 ${status === 'done' ? 'text-text-success' : 'text-text-tertiary'}`}
          />
          <span>{title}</span>
        </div>
        <div className="body-xs-regular text-text-tertiary">
          {t(($) => $['agentDetail.configure.preview.taskList.summary'], {
            completed,
            total: tasks.length,
            active: inProgress,
            pending,
          })}
        </div>
      </div>
      <ol className="mt-2 space-y-1.5">
        {tasks.map((task) => {
          const isCompleted = task.status === 'completed'
          const isRunning = task.status === 'in_progress'
          const label = isRunning && task.activeForm ? task.activeForm : task.subject
          const statusLabel = t(
            ($) =>
              $[
                isCompleted
                  ? 'agentDetail.configure.preview.taskList.status.completed'
                  : isRunning
                    ? 'agentDetail.configure.preview.taskList.status.inProgress'
                    : 'agentDetail.configure.preview.taskList.status.pending'
              ],
          )
          return (
            <li key={task.id} className="flex min-w-0 items-start gap-2 text-[13px] leading-5">
              <span className="sr-only">{`${task.subject}: ${statusLabel}`}</span>
              <span
                aria-hidden
                className={`${
                  isCompleted
                    ? 'i-ri-checkbox-circle-fill text-text-success'
                    : isRunning
                      ? 'i-ri-loader-4-line animate-spin text-text-tertiary'
                      : 'i-ri-checkbox-blank-circle-line text-text-quaternary'
                } mt-0.5 size-4 shrink-0`}
              />
              <div className="min-w-0 flex-1">
                <div
                  className={isCompleted ? 'text-text-tertiary line-through' : 'text-text-primary'}
                >
                  {label}
                </div>
                {task.owner || task.blockedBy.length > 0 ? (
                  <div className="body-xs-regular text-text-quaternary">
                    {task.owner ? `@${task.owner}` : null}
                    {task.owner && task.blockedBy.length > 0 ? ' · ' : null}
                    {task.blockedBy.length > 0
                      ? t(($) => $['agentDetail.configure.preview.taskList.blockedBy'], {
                          ids: task.blockedBy.join(', '),
                        })
                      : null}
                  </div>
                ) : null}
              </div>
            </li>
          )
        })}
      </ol>
    </section>
  )
}

function TimelineTaskListPart({ artifact }: ToolCallMessagePartProps) {
  const tasks = taskListFromArtifact(artifact)
  if (!tasks || tasks.length === 0) return null
  const completed = tasks.filter((task) => task.status === 'completed').length
  const inProgress = tasks.some((task) => task.status === 'in_progress')
  const status = inProgress ? 'running' : completed === tasks.length ? 'done' : 'text'
  return (
    <TimelineRow dot={status}>
      <TaskListCard tasks={tasks} />
    </TimelineRow>
  )
}

type AttachmentPartData = {
  attachment?: MessageAttachment
  messageId?: string
}

const AttachmentOpenContext = createContext<
  ((attachment: MessageAttachment, messageId: string) => void) | undefined
>(undefined)

function MessageAttachmentPart({ data }: DataMessagePartProps<AttachmentPartData>) {
  const openAttachment = use(AttachmentOpenContext)
  if (!data.attachment || !data.messageId) return null
  return (
    <div data-message-attachment className="mr-1.5 mb-1.5 inline-block align-top">
      <AttachmentList
        attachments={[data.attachment]}
        onOpen={() => openAttachment?.(data.attachment!, data.messageId!)}
      />
    </div>
  )
}

function UserMessage() {
  return (
    <MessagePrimitive.Root
      data-preview-role="user"
      className="group/message flex w-full min-w-0 justify-end px-6 py-2"
    >
      <div className="w-full rounded-lg border border-divider-subtle bg-background-section px-2 py-1.5 text-[13px] leading-5 font-normal text-text-primary has-[[data-message-attachment]]:[&>p]:border-t has-[[data-message-attachment]]:[&>p]:border-divider-subtle has-[[data-message-attachment]]:[&>p]:pt-1.5">
        <MessagePrimitive.Parts
          components={{
            data: { by_name: { [PREVIEW_ATTACHMENT_DATA_NAME]: MessageAttachmentPart } },
          }}
        />
      </div>
    </MessagePrimitive.Root>
  )
}

// Assistant turn rendered as a vertical timeline. Every part is a node. A row's
// rail naturally spans its content and the message padding; only the last row in
// an assistant run is stopped. An immediately following assistant fragment keeps
// that last rail alive, while a user message ends it. Pure CSS, no measurement.
function AssistantMessage() {
  const isLast = useAuiState((s) => s.message.isLast)
  const isRunning = useAuiState((s) => s.thread.isRunning)
  const hasContent = useAuiState((s) =>
    s.message.parts.some((part) => part.type === 'text' && part.text !== ''),
  )
  return (
    <MessagePrimitive.Root
      data-preview-role="assistant"
      className="group/message relative flex w-full min-w-0 flex-col px-6 py-2 [&:not(:has(+[data-preview-role=assistant]))_[data-timeline-row]:last-child_[data-timeline-gutter]::before]:hidden"
    >
      <div className="min-w-0 text-[14px] leading-5 text-text-primary">
        <MessagePrimitive.Parts
          components={{
            Text: TimelineTextPart,
            tools: {
              by_name: {
                Edit: TimelineEditToolCallPart,
                [PREVIEW_TASK_LIST_TOOL_NAME]: TimelineTaskListPart,
                [PREVIEW_THINKING_TOOL_NAME]: TimelineThinkingPart,
              },
              Fallback: TimelineToolCallPart,
            },
          }}
        />
        {isLast && isRunning && hasContent ? <GerminatingRow /> : null}
      </div>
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
  submitDisabled?: boolean
  attachments?: DraftAttachment[]
  onAddAttachments?: (files: File[]) => void
  onRemoveAttachment?: (attachment: DraftAttachment) => void
  onRetryAttachment?: (attachment: DraftAttachment) => void
  sessionId?: string | null
  transport?: SessionTransport
  modelLabel?: string
  effortLabel?: string
  permissionLabel?: string
  knowledgeStatus?: KnowledgeStatus
  runPending?: boolean
  stopPending?: boolean
  onSubmit?: (message: string) => Promise<void>
  onStop?: () => Promise<void>
  emptyState?: React.ReactNode
  hitlBar?: React.ReactNode
  composerFooter?: React.ReactNode
  composerHidden?: boolean
}

const DEFAULT_INPUT_PLACEHOLDER = 'How can I help you today?'
const PASTE_IMAGE_EXTENSIONS: Record<string, string> = {
  'image/gif': 'gif',
  'image/jpeg': 'jpg',
  'image/png': 'png',
  'image/webp': 'webp',
}

function pastedImageFiles(clipboardData: DataTransfer): File[] {
  const itemFiles = Array.from(clipboardData.items)
    .filter((item) => item.kind === 'file' && item.type in PASTE_IMAGE_EXTENSIONS)
    .map((item) => item.getAsFile())
    .filter((file): file is File => file !== null)
  const files =
    itemFiles.length > 0
      ? itemFiles
      : Array.from(clipboardData.files).filter((file) => file.type in PASTE_IMAGE_EXTENSIONS)

  return files.map((file, index) => {
    const extension = PASTE_IMAGE_EXTENSIONS[file.type]
    const acceptedExtensions = file.type === 'image/jpeg' ? ['jpg', 'jpeg'] : [extension]
    const currentExtension = file.name.match(/\.([^.]+)$/)?.[1]?.toLowerCase()
    const hasFriendlyName =
      Boolean(file.name.trim()) &&
      acceptedExtensions.includes(currentExtension ?? '') &&
      !/^(?:blob|image)(?:\.[^.]+)?$/i.test(file.name.trim())
    if (hasFriendlyName) return file
    const timestamp = file.lastModified > 0 ? file.lastModified : 0
    return new File([file], `pasted-image-${timestamp}-${index + 1}.${extension}`, {
      type: file.type,
      lastModified: file.lastModified,
    })
  })
}

const composerToolClass =
  'flex h-4 shrink-0 items-center gap-1 rounded px-1.5 text-[10px] leading-4 font-medium text-text-secondary'
const primaryActionClass =
  'flex size-5 shrink-0 items-center justify-center rounded bg-text-warning text-white focus-visible:ring-1 focus-visible:ring-state-accent-solid focus-visible:ring-offset-1 focus-visible:outline-hidden disabled:cursor-not-allowed disabled:bg-components-button-destructive-primary-bg-disabled disabled:text-components-button-destructive-primary-text-disabled'

function RuntimeSubmitButton({
  inputDisabled,
  submitDisabled,
  hasAttachments,
  onSubmit,
}: Pick<PreviewThreadProps, 'inputDisabled' | 'submitDisabled' | 'onSubmit'> & {
  hasAttachments: boolean
}) {
  const aui = useAui()
  // oxlint-disable-next-line eslint-react/use-state -- useAuiState is an external-store selector, not React useState.
  const isComposerEmpty = useAuiState((state) => state.composer.isEmpty)
  const handleSubmit = async () => {
    const composer = aui.composer
    const text = composer.getState().text.trim()
    if ((!text && !hasAttachments) || inputDisabled || submitDisabled || !onSubmit) return
    try {
      await onSubmit(text)
      composer.setText('')
    } catch {
      // Keep the draft available for retry; the session hook owns transport errors.
    }
  }

  return (
    <button
      type="button"
      aria-label="Send message"
      disabled={inputDisabled || submitDisabled || (isComposerEmpty && !hasAttachments)}
      onClick={() => void handleSubmit()}
      className={primaryActionClass}
    >
      <span aria-hidden className="i-ri-arrow-up-line size-3" />
    </button>
  )
}

function ReadOnlyComposerMeta({
  modelLabel,
  effortLabel,
  permissionLabel,
}: Pick<PreviewThreadProps, 'modelLabel' | 'effortLabel' | 'permissionLabel'>) {
  return (
    <>
      {modelLabel || effortLabel ? (
        <span className={`${composerToolClass} border border-divider-subtle bg-background-section`}>
          <span aria-hidden className="i-ri-sparkling-line size-3" />
          {modelLabel ? <span>{modelLabel}</span> : null}
          {modelLabel && effortLabel ? (
            <span aria-hidden className="text-text-quaternary">
              ·
            </span>
          ) : null}
          {effortLabel ? <span>{effortLabel}</span> : null}
        </span>
      ) : null}
      {permissionLabel ? (
        <span className={`${composerToolClass} border border-divider-subtle bg-background-section`}>
          <span aria-hidden className="i-ri-shield-check-line size-3" />
          <span>{permissionLabel}</span>
        </span>
      ) : null}
    </>
  )
}

export function PreviewThread({
  inputPlaceholder = DEFAULT_INPUT_PLACEHOLDER,
  inputDisabled,
  submitDisabled = false,
  attachments = [],
  onAddAttachments,
  onRemoveAttachment,
  onRetryAttachment,
  sessionId,
  transport,
  modelLabel,
  effortLabel,
  permissionLabel,
  knowledgeStatus = { status: 'hidden' },
  runPending = false,
  stopPending = false,
  onSubmit,
  onStop,
  emptyState,
  hitlBar,
  composerFooter,
  composerHidden = false,
}: PreviewThreadProps) {
  const aui = useAui()
  const { t } = useTranslation('agentV2')
  const inputRef = useRef<HTMLInputElement>(null)
  const [preview, setPreview] = useState<{
    attachment: MessageAttachment
    messageId: string
  } | null>(null)
  const openAttachment = useCallback(
    async (attachment: MessageAttachment, messageId: string) => {
      if (attachment.kind === 'image' && attachment.previewable) {
        setPreview({ attachment, messageId })
        return
      }
      if (
        !attachment.downloadable ||
        !transport?.getAttachmentContent ||
        !sessionId ||
        !messageId ||
        attachment.blockIndex === undefined
      ) {
        toast.error(t(($) => $['agentDetail.access.actionUnavailable']))
        return
      }
      try {
        const blob = await transport.getAttachmentContent(
          { sessionId, messageId, blockIndex: attachment.blockIndex },
          true,
        )
        downloadBlob({ data: blob, fileName: attachment.originalName || attachment.name })
      } catch (error) {
        toast.error(error instanceof Error ? error.message : 'Attachment download failed')
      }
    },
    [sessionId, t, transport],
  )
  const loadPreview = useCallback(() => {
    if (!preview) return Promise.reject(new Error('attachment unavailable'))
    const { attachment, messageId } = preview
    if (
      messageId &&
      sessionId &&
      transport?.getAttachmentContent &&
      attachment.blockIndex !== undefined
    ) {
      return transport.getAttachmentContent({
        sessionId,
        messageId,
        blockIndex: attachment.blockIndex,
      })
    }
    if (!messageId && attachment.localUrl)
      return fetch(attachment.localUrl).then((response) => response.blob())
    return Promise.reject(new Error(t(($) => $['agentDetail.access.actionUnavailable'])))
  }, [preview, sessionId, t, transport])
  const handlePreviewOpenChange = useCallback((open: boolean) => {
    if (!open) setPreview(null)
  }, [])
  // oxlint-disable-next-line eslint-react/use-state -- useAuiState is an external-store selector, not React useState.
  const isRunning = useAuiState((state) => state.thread.isRunning)
  // oxlint-disable-next-line eslint-react/use-state -- useAuiState is an external-store selector, not React useState.
  const isComposerEmpty = useAuiState((state) => state.composer.isEmpty)
  return (
    <AttachmentOpenContext value={openAttachment}>
      <ThreadPrimitive.Root
        className="flex h-full min-h-0 flex-col bg-background-default"
        onDragOver={(event) => {
          if (event.dataTransfer.types.includes('Files')) event.preventDefault()
        }}
        onDrop={(event) => {
          if (!onAddAttachments || inputDisabled) return
          event.preventDefault()
          onAddAttachments(Array.from(event.dataTransfer.files))
        }}
      >
        <ThreadPrimitive.Viewport className="flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto pt-4 pb-6">
          <KnowledgeStatusLine status={knowledgeStatus} />
          {emptyState ? <ThreadPrimitive.Empty>{emptyState}</ThreadPrimitive.Empty> : null}
          <ThreadPrimitive.Messages components={{ UserMessage, AssistantMessage }} />
        </ThreadPrimitive.Viewport>
        <div className="relative z-10 shrink-0 before:pointer-events-none before:absolute before:right-0 before:bottom-full before:left-0 before:h-12 before:bg-gradient-to-t before:from-background-default before:to-transparent before:content-['']">
          <div className="relative mx-auto w-full max-w-3xl p-3 pt-0">
            <ScrollToBottom />
            {hitlBar}
            {!composerHidden ? (
              <ComposerPrimitive.Root className="overflow-hidden rounded-lg border border-divider-regular bg-background-default shadow-sm transition-colors focus-within:border-text-warning">
                <div className="max-h-40 overflow-y-auto px-2 pt-1.5 pb-0.5">
                  <AttachmentList
                    attachments={attachments}
                    onRemove={onRemoveAttachment}
                    onRetry={onRetryAttachment}
                    onOpen={(attachment) => {
                      if (attachment.localUrl && attachment.kind === 'image')
                        setPreview({ attachment, messageId: '' })
                    }}
                  />
                  {attachments.length > 0 ? (
                    <div className="-mx-2 my-1.5 h-px bg-divider-subtle" />
                  ) : null}
                  <ComposerPrimitive.Input
                    aria-label="Message"
                    disabled={inputDisabled}
                    placeholder={inputPlaceholder}
                    submitMode={onSubmit ? 'none' : 'enter'}
                    onPaste={(event) => {
                      if (inputDisabled || !onAddAttachments) return
                      const images = pastedImageFiles(event.clipboardData)
                      if (images.length === 0) return
                      event.preventDefault()
                      onAddAttachments(images)
                    }}
                    onKeyDown={(event) => {
                      if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing)
                        return
                      if (!onSubmit) return
                      event.preventDefault()
                      const text = event.currentTarget.value.trim()
                      if ((!text && attachments.length === 0) || inputDisabled || submitDisabled)
                        return
                      void onSubmit(text)
                        .then(() => aui.composer.setText(''))
                        .catch(() => {
                          // Keep the draft available for retry; the session hook owns transport errors.
                        })
                    }}
                    maxRows={8}
                    className="block min-h-5 w-full resize-none bg-transparent text-[13px] leading-5 font-normal text-text-primary outline-hidden placeholder:text-text-tertiary"
                  />
                </div>
                <div className="h-px bg-divider-subtle" />
                <div className="flex min-w-0 items-center gap-1 px-1.5 py-0.5">
                  <div className="flex min-w-0 flex-1 items-center gap-0.5 overflow-x-auto whitespace-nowrap">
                    <input
                      ref={inputRef}
                      type="file"
                      multiple
                      hidden
                      accept="image/png,image/jpeg,image/webp,image/gif,application/pdf,.txt,.md,.csv,.json,.log,.py,.js,.ts,.tsx,.jsx,.yaml,.yml,.xml,.html,.css"
                      onChange={(event) => {
                        onAddAttachments?.(Array.from(event.currentTarget.files ?? []))
                        event.currentTarget.value = ''
                      }}
                    />
                    <Popover>
                      <PopoverTrigger
                        disabled={inputDisabled || !onAddAttachments}
                        aria-label={t(($) => $['agentDetail.configure.preview.attachments.add'])}
                        className="flex size-6 shrink-0 items-center justify-center rounded-md text-text-tertiary hover:bg-state-base-hover hover:text-text-secondary focus-visible:ring-2 focus-visible:ring-state-accent-solid focus-visible:outline-hidden disabled:cursor-not-allowed disabled:text-text-quaternary data-popup-open:bg-state-base-hover data-popup-open:text-text-secondary"
                      >
                        <span aria-hidden className="i-ri-add-line size-4" />
                      </PopoverTrigger>
                      <PopoverContent
                        placement="top-start"
                        sideOffset={6}
                        popupClassName="w-48 rounded-lg bg-components-panel-bg p-1 shadow-lg"
                      >
                        <button
                          type="button"
                          onClick={() => inputRef.current?.click()}
                          className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left body-sm-regular text-text-primary hover:bg-state-base-hover focus-visible:ring-1 focus-visible:ring-state-accent-solid focus-visible:outline-hidden"
                        >
                          <span aria-hidden className="i-ri-upload-2-line size-4" />
                          {t(
                            ($) =>
                              $['agentDetail.configure.preview.attachments.uploadFromComputer'],
                          )}
                        </button>
                      </PopoverContent>
                    </Popover>
                    {composerFooter ?? (
                      <ReadOnlyComposerMeta
                        modelLabel={modelLabel}
                        effortLabel={effortLabel}
                        permissionLabel={permissionLabel}
                      />
                    )}
                  </div>
                  {runPending ? (
                    <button
                      type="button"
                      disabled
                      aria-label="Starting response"
                      aria-busy="true"
                      className={primaryActionClass}
                    >
                      <span aria-hidden className="i-ri-loader-4-line size-3 animate-spin" />
                    </button>
                  ) : isRunning && isComposerEmpty ? (
                    onStop ? (
                      <button
                        type="button"
                        aria-label={stopPending ? 'Stopping response' : 'Stop response'}
                        aria-busy={stopPending}
                        disabled={inputDisabled || stopPending}
                        onClick={() => void onStop()}
                        className={primaryActionClass}
                      >
                        <span
                          aria-hidden
                          className={`${stopPending ? 'i-ri-loader-4-line animate-spin' : 'i-ri-stop-fill'} size-3`}
                        />
                      </button>
                    ) : (
                      <ComposerPrimitive.Cancel
                        aria-label={stopPending ? 'Stopping response' : 'Stop response'}
                        aria-busy={stopPending}
                        disabled={inputDisabled || stopPending}
                        className={primaryActionClass}
                      >
                        <span
                          aria-hidden
                          className={`${stopPending ? 'i-ri-loader-4-line animate-spin' : 'i-ri-stop-fill'} size-3`}
                        />
                      </ComposerPrimitive.Cancel>
                    )
                  ) : onSubmit ? (
                    <RuntimeSubmitButton
                      inputDisabled={inputDisabled}
                      submitDisabled={submitDisabled}
                      hasAttachments={attachments.length > 0}
                      onSubmit={onSubmit}
                    />
                  ) : (
                    <ComposerPrimitive.Send
                      aria-label="Send message"
                      disabled={inputDisabled}
                      className={primaryActionClass}
                    >
                      <span aria-hidden className="i-ri-arrow-up-line size-3" />
                    </ComposerPrimitive.Send>
                  )}
                </div>
              </ComposerPrimitive.Root>
            ) : (
              <div className="rounded-xl border border-divider-subtle bg-background-default p-1 shadow-sm">
                {composerFooter}
              </div>
            )}
          </div>
        </div>
        {preview ? (
          <AttachmentImageDialog
            open
            name={preview.attachment.name}
            onOpenChange={handlePreviewOpenChange}
            load={loadPreview}
          />
        ) : null}
      </ThreadPrimitive.Root>
    </AttachmentOpenContext>
  )
}
