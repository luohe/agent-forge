# TRD — Agent 会话前端接入 assistant-ui

> 状态: 已完成 | 日期: 2026-09-02 | 范围: 仅 agent-v2 新 SSE preview 会话路渲染层
>
> **结项同步（2026-09-06）：** 随需求 [agent-chat-assistant-ui](../01-需求池/agent-chat-assistant-ui.md) 一并结项。前端渲染层已落地：`agent-preview-session-chat.tsx` 接入 assistant-ui（`AssistantRuntimeProvider`+`useExternalStoreRuntime`+`<PreviewThread>`），工具调用经 `session-stream-adapter.ts`→`session-command-state.ts`→`preview-message-converter.ts` 贯通。当前消息链路不是“发送 POST 返回 SSE”：`sendMessage` 以 `POST .../messages` 注入并接收 JSON ack，`subscribeEvents` 另以 `GET .../events` 建立 Session 级长连接，承载所有 Run 事件与系统通知。Composer 附件入口当前仍禁用。Phase 3 后端 HITL 双向通道 + 前端审批 UI 已转独立需求 [agent-permission-hitl](../01-需求池/agent-permission-hitl.md)（P0）跟进，不在本 TRD 范围。下方 2026-08-30 的“现状/目标”描述是历史实施快照；与本段或 [Session 契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md) 冲突时，以当前代码与契约为准。

## 关联文档

- 需求来源 / 实现选型: [agent-chat-assistant-ui](../01-需求池/agent-chat-assistant-ui.md)
- 上游需求（8 项交互）: [agent-edit-publish-frontend](../01-需求池/agent-edit-publish-frontend.md)
- 后端地基决策: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)

---

## 0. 前置结论（承接需求池，不再论证）

- **方案 = A 完全接入，路线②**：preview 路渲染层 100% 换 assistant-ui，底层保留自研 SSE 状态栈，通过 `ExternalStoreRuntime` 的 `convertMessage` 喂给它。
- **Phase 0 spike = GO**：依赖无冲突（zod 两侧 4.4.3）、流式增量 PASS（我方引用稳定性命中 assistant-ui WeakMap 缓存）。
- **范围铁律**：只动 agent-v2 新 SSE preview 路；build 旧路（`chat-conversation.tsx`/`chat-session.tsx`/`chat-runtime.tsx`）与共享 `@/app/components/base/chat`（73 消费者）**一行不改**。
- **版本**：assistant-ui v0.15.17，**锁版本**；`unstable_`/`@deprecated` API（slash）自封隔离层。

---

## 1. 技术目标与非目标

**目标**：
1. preview 路消息渲染改用 assistant-ui，不再经 Dify `<Chat>`。
2. 补齐工具调用实时渲染（第2项）——含其前置的自研状态层改造。
3. send/stop（第5项）接 assistant-ui Composer。
4. 为 Phase 2（附件/会话）、Phase 3（HITL）留出干净接口。

**非目标（本 TRD 不覆盖）**：
- 后端 HITL 双向通道（Phase 3，另立 TRD，后端为主）。
- 文件编辑（第1项，独立需求，Monaco/CodeMirror）、slash（第3项，unstable 自封）。
- build 旧路的任何改动。

---

## 2. 现状事实基线（代码查实 2026-08-30）

### 2.1 preview 路数据流现状

```
session-transport.ts (SSE fetch+行缓冲)
  → parseSessionEvent (session-stream-adapter.ts:46)  → SessionStreamEvent
  → reduceSessionState (session-command-state.ts:40)   → SessionState
  → useAgentSession (hooks/use-agent-session.ts)        → PreviewChatMessage[]
  → toChatList (agent-preview-session-chat.tsx:36)      → ChatItem[]
  → Dify <Chat> (dynamic import :20) 渲染
```

### 2.2 关键类型现状

| 类型 | 位置 | 形态 |
|---|---|---|
| `SessionStreamEvent` | [session-stream-adapter.ts:18](../../../../web/features/agent-v2/agent-detail/configure/components/preview/session-stream-adapter.ts) | 通用信封 + `raw: Record<string,unknown>`（tool 数据全在 raw，**未解析**） |
| `SessionState` | session-command-state.ts:18 | `{sessionId, sdkSessionId, currentRunId, isRunning, answer, error, lastSequence}`——**无 tool 字段** |
| `PreviewChatMessage` | use-agent-session.ts:27 | `{id, role, content:string, clientMessageId?, status?}`——**扁平纯文本，无 tool** |

### 2.3 三处硬事实（决定改造点）

1. **tool 数据当前完全不进 `messages`**：`agent_thought` 在 reducer 只推进 sequence（session-command-state.ts:68-71），`messages` memo 只读 `history`+`runState.answer`（use-agent-session.ts:347-361）。
2. **流式引用稳定性已满足**：`messages` memo 每帧新数组、`...history` 引用稳定、仅 streaming 那条（`id=run-${currentRunId}`）每帧换新——命中 assistant-ui WeakMap（key=源对象引用）复用条件。
3. **send/stop 与事件订阅已接后端（当前实现修正）**：`sendMessage`→`transport.sendMessage`，`POST /messages` 只返回 JSON ack；独立 `transport.subscribeEvents` 通过 `GET /events` 维护 Session 级 SSE 长连接，承载所有 Run 与系统通知。`stop`→`transport.stop` POST `/stop`，**故意不 abort 独立 events SSE**，等待 `agent_stopped` 终帧。

---

## 3. 目标架构

### 3.1 目标数据流

```
session-transport.ts (不变)
  → parseSessionEvent (★扩: 从 raw 提取 tool 字段)
  → reduceSessionState (★扩: 折叠 tool 状态入 SessionState)
  → useAgentSession (★扩: messages 输出带 tool 的 PreviewChatMessage)
  → toThreadMessageLike (★新: converter, useCallback/模块级常量)
  → useExternalStoreRuntime + AssistantRuntimeProvider (★新)
  → <Thread> (assistant-ui, 替掉 Dify <Chat>)
```

**保留不变**：transport 职责、reducer 的 run 跟踪骨架、hook 的 two-tier（history + runState）结构、send/stop 语义。当前 transport 已收敛为“命令与事件分离”：`sendMessage` POST ack + `subscribeEvents` GET SSE；Stop 不 abort 该独立事件订阅。

### 3.2 分层职责（改造后）

| 层 | 文件 | 改动 |
|---|---|---|
| SSE 解析 | session-stream-adapter.ts | **扩**：`SessionStreamEvent` 加可选 tool 字段，`parseSessionEvent` 从 payload 提取 |
| Reducer | session-command-state.ts | **扩**：`SessionState` 加 tool 累积；`agent_thought` case 落 tool 状态 |
| Hook | hooks/use-agent-session.ts | **扩**：`PreviewChatMessage` 加 tool parts；`messages` memo 组装 |
| Converter | preview-message-converter.ts（新） | **新**：`PreviewChatMessage`→`ThreadMessageLike` |
| Runtime 挂载 | agent-preview-session-chat.tsx | **改**：`useExternalStoreRuntime`+`AssistantRuntimeProvider`+`<Thread>` 替 `toChatList`+`<Chat>` |
| Thread UI | components/assistant-ui/（新，shadcn 生成后改挂 Dify Tailwind） | **新** |

---

## 4. 详细设计

### 4.1 SSE adapter 扩展（tool 提取）

后端 `agent_thought` wire JSON 顶层字段（查实，全 snake_case）：

| wire key | 类型 | 说明 |
|---|---|---|
| `kind` | `"tool_use"｜"tool_result"` | 区分键 |
| `tool_use_id` | string | call↔result 配对键 |
| `name` | string | 工具名；**tool_result 恒为 `""`** |
| `payload` | object | tool_use=入参 object；tool_result=`{content: string｜list, is_error?: bool}` |

`SessionStreamEvent` 增可选字段（仅 `agent_thought` 时有值）：
```ts
export type SessionToolEvent = {
  kind: 'tool_use' | 'tool_result'
  toolUseId: string
  name?: string           // tool_use 有；tool_result 空
  input?: Record<string, unknown>   // kind=tool_use: payload
  resultContent?: unknown            // kind=tool_result: payload.content (string | list)
  isError?: boolean                  // kind=tool_result: payload.is_error
}
// SessionStreamEvent 增: tool?: SessionToolEvent
```
`parseSessionEvent`：当 `payload.event === 'agent_thought'` 且有 `kind` 时，按 kind 从 `payload`/`payload.payload` 提取上述字段填 `tool`。其余事件 `tool` 为 undefined。**不改现有信封字段与去重逻辑。**

### 4.2 Reducer 扩展（折叠 tool 状态）

`SessionState` 增 `toolEvents`，按 `tool_use_id` 累积并配对：
```ts
export type ToolInvocation = {
  toolUseId: string
  name: string
  args?: Record<string, unknown>
  result?: unknown          // 收到 tool_result 后回填
  isError?: boolean
  status: 'running' | 'done' | 'error'
}
// SessionState 增: toolInvocations: ToolInvocation[]
```
`agent_thought` case（替原 `return base`）：
- `kind=tool_use`：push 一条 `{toolUseId, name, args:input, status:'running'}`。
- `kind=tool_result`：按 `tool_use_id` 找到对应条，回填 `result`+`isError`+`status`（`is_error?'error':'done'`）；**`name` 用已存的**（tool_result 无 name）。
- `message_accepted`（新 run）重置 `toolInvocations: []`（与 `answer:''` 同）。

**引用稳定性纪律**：只对变化的那条 `ToolInvocation` 造新对象，其余保持同引用（配合 4.3 的映射与 assistant-ui 缓存）。

### 4.3 Converter（核心映射表）

`PreviewChatMessage` 增 `toolInvocations?: ToolInvocation[]`（assistant 消息才有）。`messages` memo 把 runState.toolInvocations 挂到 streaming 那条。

converter 签名与稳定性：**模块级常量或 `useCallback([])`**（否则 assistant-ui 转换缓存整体丢弃、全量重算）。

映射表：
| PreviewChatMessage | ThreadMessageLike | 备注 |
|---|---|---|
| `role` | `role`（'user'｜'assistant'） | 直传 |
| `id` | `id` | keyed diff 用 |
| `content`(string) | content parts 追加 `{type:'text', text}` | 空 text part 会被丢弃（assistant-ui 行为） |
| `toolInvocations[]` | 每条追加 `{type:'tool-call', toolCallId:toolUseId, toolName:name, args, result, isError}` | args 缺 argsText 时 assistant-ui 自动 `JSON.stringify(args)` |
| `status='streaming'` | 靠 `isRunning` 驱动 auto-status | 打字机库内 `useSmooth`，不用我方驱动 |

一条 assistant 消息的 content = `[...tool-call parts, ...文本 part]`：**tool-call 在前、答复文本在后**（工具调用先于答复生成）。答复为空（工具仍在跑、尚无文本）时不产出文本 part，避免空行。已落地 [preview-message-converter.ts](../../../../web/features/agent-v2/agent-detail/configure/components/preview/preview-message-converter.ts)。

### 4.4 Runtime 挂载与渲染

`agent-preview-session-chat.tsx` 改造：
- 删 `toChatList`、`PREVIEW_CHAT_CONFIG`、Dify `<Chat>` dynamic import。
- `useExternalStoreRuntime<PreviewChatMessage>({ messages, isRunning, onNew, onCancel, convertMessage })`：
  - `messages` = hook 的 `messages`
  - `isRunning` = hook 的 `isRunning`
  - `onNew` = 适配 hook 的 `sendMessage`（从 `AppendMessage.content` 取 text；附件 Phase 2）
  - `onCancel` = hook 的 `stop`
  - `convertMessage` = 模块级 `toThreadMessageLike`
- `<AssistantRuntimeProvider runtime={runtime}><Thread/></AssistantRuntimeProvider>`。
- session 列表 Popover（现有）保留在 Provider 外层或内层皆可，不依赖 runtime。
- degraded/initializing/empty 三态通知（现有）保留，仅替换 ready 态的 `<Chat>`。

**controllerRef**（`send`/`stop`/`restart`）：现由父组件通过 `useImperativeHandle` 调用（:173）。改造后 send/stop 走 runtime，但 controllerRef 契约对外不变——内部改为调 hook 方法（hook 仍暴露 sendMessage/stop/refresh）。

### 4.5 工具调用渲染 UI

MVP（**实现修正**）：不生成 shadcn 的 `tool-fallback.aui.tsx`，而是给 `<MessagePrimitive.Parts>` 传 `components={{ tools: { Fallback } }}`，`Fallback` 是自拼的 `ToolCallPart`（`ComponentType<ToolCallMessagePartProps>`），读 `toolName/args/result/isError` 渲染紧凑卡片：`result===undefined` 读作 running（转圈图标）、`isError` 走 destructive 态、否则 done（勾选图标）；string result 直显、非 string `JSON.stringify`。挂 Dify Tailwind token。已落地 [preview-thread.tsx](../../../../web/features/agent-v2/agent-detail/configure/components/preview/preview-thread.tsx)。后续可用 `makeAssistantToolUI` 为 Bash/Read/Edit 定制卡片——**非 MVP**。

---

## 5. 样式与依赖

- **新增依赖**：`@assistant-ui/react`（带 `radix-ui`/`zustand`/`zod`/`react-textarea-autosize` 等）。zod/zustand/react 版本兼容（Phase 0 验），`radix-ui` 纯新增。**锁精确版本**。
- **Thread/Composer/Tool UI 组件（实现修正）**：**不走 shadcn 生成器**，直接用导出的 primitive（`ThreadPrimitive`/`MessagePrimitive`/`MessagePartPrimitive`/`ComposerPrimitive`）自拼最小 `PreviewThread`，markup 直接挂 Dify Tailwind token（`bg-components-*`/`text-text-*` 等）——避免引入 shadcn 自带样式。已落地 [preview-thread.tsx](../../../../web/features/agent-v2/agent-detail/configure/components/preview/preview-thread.tsx)。
- 保留可见 focus indicator（web CLAUDE.md 约束）。

---

## 6. 测试策略

| 现有测试 | 处置 | 落地 |
|---|---|---|
| `session-stream-adapter.spec.ts` | **扩**：加 tool 字段提取用例；原信封用例保留 | ✅ 9→11 |
| `session-command-state.spec.ts` | **扩**：加 tool 折叠/配对用例 | ✅ 8→12 |
| `use-agent-session.spec.tsx` | **改**：messages 输出带 tool 的断言；send/stop 契约不变 | ✅ 19→21（+2 tool 可见/冻结） |
| `agent-preview-session-chat.spec.tsx` | **改**：断言 assistant-ui 真实渲染替原 stub `<Chat>` | ✅ 6 |
| `chat.spec.tsx`（build 路） | **不动** | ✅ 未改 |
| `preview-message-converter.spec.ts`（新） | **新**：映射表逐条（含 tool-call）+ 引用稳定性 | ✅ 9 |
| `preview-thread.spec.tsx`（新） | **新**：tool-call fallback 组件级（running/done/error 三态） | ✅ 3 |

新增：converter 的引用稳定性单测（保证不触发 assistant-ui 全量重算）是关键契约测试。全量 preview 131 测试全绿（16 文件），`tsc --noEmit` 零错误。

遵循 `web/docs/test.md` 政策；用 `frontend-testing` skill 写 Vitest/RTL。

---

## 7. 分阶段落地（对齐需求池路线图）

**本 TRD = Phase 1 + Phase 2 的前端部分**：

- **Phase 1（核心）**：4.1–4.5 全部 + 第5项 send/stop。验收：发消息、流式、**工具调用实时可见**、视觉对齐 Dify。
- **Phase 2（部分完成）**：session 切换/新建已走现有旁路；`transport.uploadFile` 后端调用能力存在，但 Composer 附件按钮当前为 disabled / “coming soon”，未接 `AttachmentAdapter`，因此附件门禁仍关闭，不属于当前已交付 UI 能力。
- **Phase 3（另立 TRD）**：HITL——前端 converter 扩 `approval` part + `respondToToolApproval` 回调走我方 SSE；**依赖后端双向通道先通**。

### 实现进度（分支 `feat/agent-preview-assistant-ui-spike`，2026-08-30）

**Phase 1 文本 + 工具链路已端到端落地（单测级，131 测试全绿 + typecheck 零错误）**：
- ✅ converter [preview-message-converter.ts](../../../../web/features/agent-v2/agent-detail/configure/components/preview/preview-message-converter.ts)：`PreviewChatMessage`→`ThreadMessageLike`（text 映射 + **tool-call part 映射**：tool 在前、文本在后；空答复不出文本 part）。
- ✅ 最小 Thread [preview-thread.tsx](../../../../web/features/agent-v2/agent-detail/configure/components/preview/preview-thread.tsx)：primitive 自拼 + Dify Tailwind；**含 tool-call fallback 组件**（running/done/error 三态图标 + args/result 展示）。
- ✅ [agent-preview-session-chat.tsx](../../../../web/features/agent-v2/agent-detail/configure/components/preview/agent-preview-session-chat.tsx)：`useExternalStoreRuntime`+`AssistantRuntimeProvider`+`PreviewThread` 替掉 `toChatList`+Dify `<Chat>`；onNew 取 text（`content[0].type==='text'`）接 sendMessage；onCancel 接 stop。
- ✅ 死代码已删：`toChatList`/`PREVIEW_CHAT_CONFIG`/Dify `<Chat>` dynamic import。

**第2项工具渲染已完成（本次切片，2026-08-30）**——三段 TDD 全绿：
- ✅ **4.1 SSE adapter**（[session-stream-adapter.ts](../../../../web/features/agent-v2/agent-detail/configure/components/preview/session-stream-adapter.ts)）：`SessionToolEvent` 联合类型 + `SessionStreamEvent.tool?`；`extractTool` 从 `agent_thought` payload 顶层 `kind`/`tool_use_id`/`name` + 内层 `payload`（tool_use=入参、tool_result=`{content,is_error}`）提取。非 agent_thought 事件 tool 为 undefined。11 测试绿。
- ✅ **4.2 Reducer**（[session-command-state.ts](../../../../web/features/agent-v2/agent-detail/configure/components/preview/session-command-state.ts)）：`ToolInvocation` 类型 + `SessionState.toolInvocations`；`reduceToolEvent` tool_use 追加 running 条、tool_result 按 `toolUseId` 配对回填 result/isError/status（**只造变化的那条新对象**，其余保持同引用）；`message_accepted` 重置。12 测试绿。
- ✅ **4.3 Hook**（[use-agent-session.ts](../../../../web/features/agent-v2/agent-detail/configure/components/preview/hooks/use-agent-session.ts)）：`PreviewChatMessage.toolInvocations?`；`commitAssistantTurn` 终态冻结 tool 快照进 history；`messages` memo 在有 tool（即使 answer 为空）时也吐 streaming 那条并挂 `runState.toolInvocations`。21 测试绿（+2 新：工具先于文本可见、结束后冻结持久）。
- ✅ **4.3 Converter + 4.5 UI**：converter 5→9 测试（+running/顺序/error/纯文本）；PreviewThread 新增 3 组件级测试（running 名可见、done 与文本并存、error 态 `data-error=true`）。
- ✅ 全量 preview **131 测试全绿**（16 文件）；`tsc --noEmit` 零错误。

**Phase 1 未完成（切片外，待续）**：
- ⬜ **真实 SSE 流式打字机**：以上均单测级（jsdom 真实渲染），未启后端容器跑真实流式；`onNew` 入向结构已按官方 example 核实。
- ⬜ **tool_result 富内容**：MVP 只处理 string / `JSON.stringify` 兜底；list[dict]（图片等）富内容降级为文本，后续迭代。
- ⬜ 限流等系统消息透出（Layer1 补翻译）。

---

## 8. 风险与回退

| 风险 | 处置 |
|---|---|
| converter 引用不稳定 → 全量重渲/打字机断 | 模块级常量 + 引用稳定性单测（6 节）守住 |
| `useRemoteThreadListRuntime` 接不上我方 session 端点 | 旁路：保留现有 session-list.tsx，只换消息区（session 切换现状 EXISTS） |
| Dify Tailwind 挂 assistant-ui primitive 样式成本超预期 | MVP 先用生成的默认样式跑通，样式对齐迭代 |
| assistant-ui 表层 API 漂移（slash 等 unstable） | 锁版本；unstable API 自封隔离层；Tool UI/approval 用稳定 API（非 unstable） |
| tool_result 富内容（list[dict] 图片等） | MVP 只渲染 string content；富内容降级为文本摘要，后续迭代 |

---

## 9. 待核实项（实现前回查）

**验证切片已证（2026-08-30，分支 `feat/agent-preview-assistant-ui-spike`）**：
- ✅ **依赖无冲突（实装）**：`pnpm add @assistant-ui/react@0.15.17` 成功，+81 包，无致命 peer 冲突；catalog 锁 `0.15.17`，react 19.2.8 对齐。
- ✅ **tool-call part 字段名（实装包核实）**：`ThreadMessageLike` 的 tool-call part = `{type:'tool-call', toolCallId?, toolName, args?, argsText?, result?, isError?, approval?}`——与 §4.3 映射表一致；`toolCallId`/`args`/`argsText` **均可选**（`fromThreadMessageLike` 自动补 argsText）。额外确认 `approval` 字段原生存在（Phase 3 HITL 用，稳定 API 非 unstable）。
- ✅ **converter 类型对齐（typecheck 零错误）**：`toThreadMessageLike` 返回结构在 TS 层满足 `ThreadMessageLike`（`import type ... from '@assistant-ui/react'` 编译期解析通过）。
- ✅ **引用稳定性契约（单测）**：converter 为模块级稳定引用 + 不同源对象独立转换，5 测试全绿。

**仍待 Phase 1 实机回查**：
- `AppendMessage.content` 取 text 的确切结构（onNew 适配 sendMessage）——切片只验了 converter 出向，入向 onNew 未接。
- `<Thread>` 组件由 shadcn 注册表生成的确切路径与内部 primitive 组成，及挂 Dify Tailwind 的成本。
- 流式实机表现（打字机 + 引用稳定性在真实 SSE 下）——切片为单测级验证，未在真实会话跑通。
- 文档不等同代码事实：实现前回查两侧当前代码。
