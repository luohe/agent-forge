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

type MessagePart = Extract<ThreadMessageLike['content'], readonly unknown[]>[number]
type ToolCallArgs = Extract<MessagePart, { type: 'tool-call' }>['args']

export const PREVIEW_TASK_LIST_TOOL_NAME = '__preview_task_list__'
export const PREVIEW_ATTACHMENT_TOOL_NAME = '__preview_attachment__'

type PreviewToolArtifact = {
  previewStatus: ToolInvocation['status']
}

// A tool invocation becomes assistant-ui's native `tool-call` part. toolCallId
// pairs the call with its result cell; result/isError are omitted while the
// tool is still running (result undefined) so the part reads as in-flight.
// A Task/Agent tool that spawned a subagent folds the subagent's own answer
// text (`childText`) and nested tool calls (`children`) into the result so its
// activity is visible under the parent tool card (assistant-ui parts are flat,
// so the subagent is surfaced through the result rather than a nested part).
function toToolCallPart(inv: ToolInvocation): MessagePart {
  const hasSubagent =
    (inv.childText !== undefined && inv.childText !== '') ||
    (inv.children !== undefined && inv.children.length > 0)
  const result = hasSubagent
    ? {
        ...(inv.result !== undefined ? { result: inv.result } : {}),
        subagent: {
          ...(inv.childText ? { text: inv.childText } : {}),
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
    artifact: { previewStatus: inv.status } satisfies PreviewToolArtifact,
    ...(result !== undefined ? { result } : {}),
    ...(inv.isError !== undefined ? { isError: inv.isError } : {}),
  }
}

export function toThreadMessageLike(message: PreviewChatMessage): ThreadMessageLike {
  const tools = message.toolInvocations ?? []
  const attachments = message.attachments ?? []
  if (tools.length === 0 && !message.taskList?.length && attachments.length === 0) {
    return {
      id: message.id,
      role: message.role,
      content: [{ type: 'text', text: message.content }],
    }
  }
  // Tools run to produce the answer, so their parts precede the answer text.
  // An empty answer (tool still running, no text yet) contributes no text part
  // so the message does not render a blank trailing line.
  const parts: MessagePart[] = attachments.map((attachment, index) => ({
    type: 'tool-call',
    toolCallId: `attachment:${message.id}:${attachment.blockIndex ?? index}`,
    toolName: PREVIEW_ATTACHMENT_TOOL_NAME,
    args: {},
    result: null,
    artifact: { kind: 'preview-attachment', attachment, messageId: message.id },
  }))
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
