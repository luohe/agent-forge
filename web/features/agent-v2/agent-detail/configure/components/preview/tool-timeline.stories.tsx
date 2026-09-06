import type { Meta, StoryObj } from '@storybook/nextjs-vite'
import type { PreviewChatMessage } from './hooks/use-agent-session'
import { AssistantRuntimeProvider, useExternalStoreRuntime } from '@assistant-ui/react'
import { toThreadMessageLike } from './preview-message-converter'
import { PreviewThread } from './preview-thread'

// ────────────────────────────────────────────────────────────────────────────
// Live preview of the production PreviewThread timeline, fed by a fixed fake
// session (no SSE hook). This renders the REAL component — the same AssistantMessage
// timeline, ToolCallPart cards, and rail/dot markup shipped to users — so the
// story stays truthful to production instead of drifting from a hand-drawn mock.
// Use it to eyeball the timeline while tuning styles.
// ────────────────────────────────────────────────────────────────────────────

const FIXTURE: PreviewChatMessage[] = [
  { id: 'u1', role: 'user', content: '检查 AppInstanceStatus 枚举值,修一下预览的状态映射。' },
  {
    id: 'a1',
    role: 'assistant',
    content: '路径不对,映射其实在 `use-agent-session.ts`。改完后跑测试套件验证。',
    toolInvocations: [
      {
        toolUseId: 't1',
        name: 'Read',
        args: { file_path: 'web/…/preview-thread.tsx', offset: 151, limit: 75 },
        result:
          'function ToolCallPart({ toolName, args, result }) {\n  const running = result === undefined\n  return (…)',
        isError: false,
        status: 'done',
      },
      {
        toolUseId: 't2',
        name: 'Bash',
        args: {
          command: 'grep -n "class AppInstanceStatus" models/',
          description: 'Read AppInstanceStatus enum values',
        },
        result:
          '39:    ONLINE = "online"\n40:    OFFLINE = "offline"\n43:    INITIALIZING = "initializing"\n44:    UNAVAILABLE = "unavailable"',
        isError: false,
        status: 'done',
      },
      {
        toolUseId: 't3',
        name: 'Read',
        args: { file_path: 'web/…/preview/status-map.ts' },
        result: 'Error: ENOENT — 文件不存在: web/…/preview/status-map.ts',
        isError: true,
        status: 'error',
      },
      {
        toolUseId: 't4',
        name: 'Bash',
        args: { command: 'pnpm vitest run …/preview', run_in_background: true },
        status: 'running',
      },
    ],
  },
]

function TimelinePreview() {
  const runtime = useExternalStoreRuntime({
    messages: FIXTURE,
    isRunning: true,
    onNew: async () => {},
    convertMessage: toThreadMessageLike,
  })
  return (
    <div className="h-[600px]">
      <AssistantRuntimeProvider runtime={runtime}>
        <PreviewThread />
      </AssistantRuntimeProvider>
    </div>
  )
}

const meta = {
  title: 'AgentV2/Preview/ToolTimeline',
  component: TimelinePreview,
  parameters: {
    layout: 'fullscreen',
    docs: {
      description: {
        component:
          '生产 PreviewThread 的时间线呈现,喂固定假数据。渲染的是真实组件(AssistantMessage 时间线 + ToolCallPart 卡片),含 done / error / running 三态圆点与贯穿竖线。',
      },
    },
  },
} satisfies Meta<typeof TimelinePreview>

export default meta
type Story = StoryObj<typeof meta>

export const Timeline: Story = {}
