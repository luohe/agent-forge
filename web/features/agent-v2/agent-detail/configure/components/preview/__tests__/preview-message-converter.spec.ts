import type { PreviewChatMessage } from '../hooks/use-agent-session'
import { PREVIEW_THINKING_TOOL_NAME, toThreadMessageLike } from '../preview-message-converter'

function msg(overrides: Partial<PreviewChatMessage> & { id: string }): PreviewChatMessage {
  return {
    id: overrides.id,
    role: overrides.role ?? 'assistant',
    content: overrides.content ?? '',
    clientMessageId: overrides.clientMessageId,
    status: overrides.status,
    toolInvocations: overrides.toolInvocations,
    taskList: overrides.taskList,
    attachments: overrides.attachments,
    info: overrides.info,
    thinking: overrides.thinking,
  }
}

describe('toThreadMessageLike', () => {
  it('maps a user message to a user ThreadMessageLike with a text part', () => {
    const out = toThreadMessageLike(msg({ id: 'u1', role: 'user', content: 'hello' }))
    expect(out.role).toBe('user')
    expect(out.id).toBe('u1')
    expect(out.content).toEqual([{ type: 'text', text: 'hello' }])
  })

  it('maps a system message to exactly one text part (assistant-ui system contract)', () => {
    const out = toThreadMessageLike(
      msg({ id: 's1', role: 'system', content: '[Request interrupted by user for tool use]' }),
    )
    expect(out.role).toBe('system')
    expect(out.id).toBe('s1')
    expect(out.content).toEqual([{ type: 'text', text: '[Request interrupted by user for tool use]' }])
  })

  it('maps user attachments before text using a user-compatible data part', () => {
    const attachment = {
      blockIndex: 2,
      kind: 'image' as const,
      name: 'photo.png',
      mediaType: 'image/png',
      size: 42,
      width: 10,
      height: 20,
      previewable: true,
      downloadable: true,
    }
    const out = toThreadMessageLike(
      msg({ id: 'u1', role: 'user', content: 'look', attachments: [attachment] }),
    )
    expect(out.content).toEqual([
      {
        type: 'data',
        name: 'preview-attachment',
        data: { attachment, messageId: 'u1' },
      },
      { type: 'text', text: 'look' },
    ])
  })

  it('maps an assistant message to an assistant ThreadMessageLike with a text part', () => {
    const out = toThreadMessageLike(msg({ id: 'a1', role: 'assistant', content: 'hi there' }))
    expect(out.role).toBe('assistant')
    expect(out.id).toBe('a1')
    expect(out.content).toEqual([{ type: 'text', text: 'hi there' }])
  })

  it('preserves the message id for keyed diffing', () => {
    const out = toThreadMessageLike(msg({ id: 'run-r1', content: 'partial' }))
    expect(out.id).toBe('run-r1')
  })

  // Reference-stability contract (TRD §6): the converter is a module-level
  // function with a stable identity — so assistant-ui never discards its whole
  // conversion cache. Distinct source objects must still convert independently
  // (the WeakMap is keyed by source reference, not by our function).
  it('is a stable module-level reference across imports', async () => {
    const again = (await import('../preview-message-converter')).toThreadMessageLike
    expect(again).toBe(toThreadMessageLike)
  })

  it('converts distinct source objects independently', () => {
    const a = toThreadMessageLike(msg({ id: 'a', content: 'first' }))
    const b = toThreadMessageLike(msg({ id: 'b', content: 'second' }))
    expect(a.content).toEqual([{ type: 'text', text: 'first' }])
    expect(b.content).toEqual([{ type: 'text', text: 'second' }])
    expect(a).not.toBe(b)
  })

  it('maps a running tool invocation to a tool-call part (no result yet)', () => {
    const out = toThreadMessageLike(
      msg({
        id: 'a1',
        content: '',
        toolInvocations: [
          { toolUseId: 'tu-1', name: 'Read', args: { file_path: '/x' }, status: 'running' },
        ],
      }),
    )
    // A tool that has produced no answer text yet renders as just the tool-call
    // part — no empty trailing text part to leave a blank line.
    expect(out.content).toEqual([
      {
        type: 'tool-call',
        toolCallId: 'tu-1',
        toolName: 'Read',
        args: { file_path: '/x' },
        artifact: { previewStatus: 'running' },
      },
    ])
  })

  it('emits tool-call parts before the answer text, in call order', () => {
    const out = toThreadMessageLike(
      msg({
        id: 'a1',
        content: 'here is the file',
        toolInvocations: [
          {
            toolUseId: 'tu-1',
            name: 'Read',
            args: { file_path: '/x' },
            result: 'contents',
            isError: false,
            status: 'done',
          },
        ],
      }),
    )
    // Tools run to produce the answer, so their parts precede the answer text.
    expect(out.content).toEqual([
      {
        type: 'tool-call',
        toolCallId: 'tu-1',
        toolName: 'Read',
        args: { file_path: '/x' },
        artifact: { previewStatus: 'done' },
        result: 'contents',
        isError: false,
      },
      { type: 'text', text: 'here is the file' },
    ])
  })

  it('places an aggregate task list inside its anchor message before answer text', () => {
    const tasks = [
      {
        id: '1',
        subject: 'Anchored task',
        status: 'pending' as const,
        blocks: [],
        blockedBy: [],
      },
    ]
    const out = toThreadMessageLike(msg({ id: 'a1', content: 'after tasks', taskList: tasks }))

    expect(out.content).toEqual([
      {
        type: 'tool-call',
        toolCallId: 'task-list:a1',
        toolName: '__preview_task_list__',
        args: {},
        result: null,
        isError: false,
        artifact: { kind: 'preview-task-list', tasks },
      },
      { type: 'text', text: 'after tasks' },
    ])
  })

  it('marks an errored tool result with isError on the part', () => {
    const out = toThreadMessageLike(
      msg({
        id: 'a1',
        content: '',
        toolInvocations: [
          {
            toolUseId: 'tu-9',
            name: 'Bash',
            args: {},
            result: 'boom',
            isError: true,
            status: 'error',
          },
        ],
      }),
    )
    expect(out.content).toEqual([
      {
        type: 'tool-call',
        toolCallId: 'tu-9',
        toolName: 'Bash',
        args: {},
        artifact: { previewStatus: 'error' },
        result: 'boom',
        isError: true,
      },
    ])
  })

  it('preserves an explicit terminal status when the result payload is absent', () => {
    const out = toThreadMessageLike(
      msg({
        id: 'a1',
        content: '',
        toolInvocations: [
          { toolUseId: 'tu-done', name: 'Read', args: {}, status: 'done' },
          { toolUseId: 'tu-error', name: 'Bash', args: {}, isError: true, status: 'error' },
        ],
      }),
    )
    expect(out.content).toEqual([
      {
        type: 'tool-call',
        toolCallId: 'tu-done',
        toolName: 'Read',
        args: {},
        artifact: { previewStatus: 'done' },
      },
      {
        type: 'tool-call',
        toolCallId: 'tu-error',
        toolName: 'Bash',
        args: {},
        artifact: { previewStatus: 'error' },
        isError: true,
      },
    ])
  })

  it('passes a normalized edit patch to the assistant-ui artifact', () => {
    const patch = {
      kind: 'edit_patch',
      version: 1,
      file_path: '/workspace/a.ts',
      hunks: [],
      truncated: false,
    }
    const out = toThreadMessageLike(
      msg({
        id: 'a-edit',
        content: '',
        toolInvocations: [
          {
            toolUseId: 'tu-edit',
            name: 'Edit',
            args: { file_path: '/workspace/a.ts' },
            result: 'ok',
            structuredResult: patch,
            status: 'done',
          },
        ],
      }),
    )
    expect(out.content).toEqual([
      expect.objectContaining({ artifact: { previewStatus: 'done', structuredResult: patch } }),
    ])
  })

  it('places thinking from info ahead of the answer', () => {
    const out = toThreadMessageLike(
      msg({
        id: 'a1',
        content: 'done',
        info: [{ message: { content: [{ type: 'thinking', thinking: 'plan the edit' }] } }],
      }),
    )
    expect(out.content).toEqual([
      {
        type: 'tool-call',
        toolCallId: 'thinking:a1',
        toolName: PREVIEW_THINKING_TOOL_NAME,
        args: {},
        result: null,
        artifact: { kind: 'preview-thinking', thinking: 'plan the edit', streaming: false },
      },
      { type: 'text', text: 'done' },
    ])
  })

  it('keeps a plain text part when there are no tool invocations', () => {
    const out = toThreadMessageLike(msg({ id: 'a1', content: 'just text' }))
    expect(out.content).toEqual([{ type: 'text', text: 'just text' }])
  })
})
