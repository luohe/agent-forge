// Preview session message converter (TRD §4.3): maps our self-owned
// `PreviewChatMessage` into assistant-ui's `ThreadMessageLike`, so the
// ExternalStoreRuntime can render our SSE-driven state without us adopting its
// runtime.
//
// Reference stability contract (TRD §6, spike-critical): assistant-ui caches
// converted messages in a WeakMap keyed by the SOURCE object reference. This
// module-level function keeps a stable identity so the whole conversion cache is
// not discarded on every render; callers must pass it as-is (never wrap inline).
// Our `messages` memo already keeps history objects referentially stable and
// only rebuilds the streaming message each frame, which matches the cache's
// reuse condition.

import type { ThreadMessageLike } from '@assistant-ui/react'
import type { PreviewChatMessage } from './hooks/use-agent-session'
import type { ToolInvocation } from './session-command-state'
import { displayedThinking } from './thinking'

type MessagePart = Extract<ThreadMessageLike['content'], readonly unknown[]>[number]
type ToolCallArgs = Extract<MessagePart, { type: 'tool-call' }>['args']

export const PREVIEW_TASK_LIST_TOOL_NAME = '__preview_task_list__'
export const PREVIEW_ATTACHMENT_DATA_NAME = 'preview-attachment'
export const PREVIEW_THINKING_TOOL_NAME = '__preview_thinking__'

type PreviewToolArtifact = {
  previewStatus: ToolInvocation['status']
  structuredResult?: unknown
  bytesWritten?: number
  bytesTotal?: number | null
}

// A tool invocation becomes assistant-ui's native `tool-call` part. toolCallId
// pairs the call with its result cell; result/isError are omitted while the
// tool is still running (result undefined) so the part reads as in-flight.
// A Task/Agent tool that spawned a subagent folds the subagent's own answer
// text (`childText`) and nested tool calls (`children`) into the result so its
// activity is visible under the parent tool card (assistant-ui parts are flat,
// so the subagent is surfaced through the result rather than a nested part).
function toToolCallPart(inv: ToolInvocation): MessagePart {
  const subagentThinking = inv.childThinking ?? ''
  const hasSubagent =
    (inv.childText !== undefined && inv.childText !== '') ||
    subagentThinking !== '' ||
    (inv.children !== undefined && inv.children.length > 0)
  const result = hasSubagent
    ? {
        ...(inv.result !== undefined ? { result: inv.result } : {}),
        subagent: {
          ...(inv.childText ? { text: inv.childText } : {}),
          ...(subagentThinking ? { thinking: subagentThinking } : {}),
          ...(inv.children && inv.children.length > 0
            ? {
                tools: inv.children.map((c) => ({
                  name: c.name,
                  args: c.args,
                  result: c.result,
                  status: c.status,
                })),
              }
            : {}),
        },
      }
    : inv.result
  return {
    type: 'tool-call',
    toolCallId: inv.toolUseId,
    toolName: inv.name,
    // args originate from JSON tool input, so they are JSON-safe at runtime; the
    // cast bridges our Record<string, unknown> to the part's JSON-object type.
    args: (inv.args ?? {}) as ToolCallArgs,
    artifact: {
      previewStatus: inv.status,
      ...(inv.structuredResult !== undefined ? { structuredResult: inv.structuredResult } : {}),
      ...(inv.bytesWritten !== undefined ? { bytesWritten: inv.bytesWritten } : {}),
      ...(inv.bytesTotal !== undefined && inv.bytesTotal !== null
        ? { bytesTotal: inv.bytesTotal }
        : {}),
    } satisfies PreviewToolArtifact,
    ...(result !== undefined ? { result } : {}),
    ...(inv.isError !== undefined ? { isError: inv.isError } : {}),
  }
}

function thinkingPart(message: PreviewChatMessage): MessagePart | null {
  if (message.role !== 'assistant') return null
  const thinking = displayedThinking(message)
  if (!thinking) return null
  return {
    type: 'tool-call',
    toolCallId: `thinking:${message.id}`,
    toolName: PREVIEW_THINKING_TOOL_NAME,
    args: {},
    result: null,
    artifact: { kind: 'preview-thinking', thinking, streaming: message.status === 'streaming' },
  }
}

export function toThreadMessageLike(message: PreviewChatMessage): ThreadMessageLike {
  const tools = message.toolInvocations ?? []
  const attachments = message.attachments ?? []
  const thinking = thinkingPart(message)
  if (tools.length === 0 && !message.taskList?.length && attachments.length === 0 && !thinking) {
    return {
      id: message.id,
      role: message.role,
      content: [{ type: 'text', text: message.content }],
    }
  }
  // Thinking comes first, then the tools that run to produce the answer.
  // An empty answer (tool still running, no text yet) contributes no text part
  // so the message does not render a blank trailing line.
  const parts: MessagePart[] = []
  if (thinking) parts.push(thinking)
  parts.push(
    ...attachments.map((attachment) => ({
      type: 'data' as const,
      name: PREVIEW_ATTACHMENT_DATA_NAME,
      data: { attachment, messageId: message.id },
    })),
  )
  parts.push(...tools.map(toToolCallPart))
  if (message.taskList && message.taskList.length > 0) {
    parts.push({
      type: 'tool-call',
      toolCallId: `task-list:${message.id}`,
      toolName: PREVIEW_TASK_LIST_TOOL_NAME,
      args: {},
      result: null,
      isError: false,
      artifact: { kind: 'preview-task-list', tasks: message.taskList },
    })
  }
  if (message.content !== '') parts.push({ type: 'text', text: message.content })
  return { id: message.id, role: message.role, content: parts }
}
