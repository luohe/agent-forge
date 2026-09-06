> 状态: 已完成 | 严重度: 中 | 日期: 2026-09-06

# Preview 会话未呈现 agent 的任务规划清单：TaskCreate/TaskUpdate 调用被兜底渲染成生 JSON，用户看不到「要做哪些任务、还剩哪些」

agent 的多轮自主规划能力**已具备并一直在运行**（Task 工具组 hidden always-on），但其规划过程在 preview 里没有可读呈现：每次 `TaskCreate`/`TaskUpdate` 只被通用兜底组件渲染成一坨 JSON，无法聚合成图片里那种带勾选/删除线、能看出全局进度的清单。这是**呈现缺失**，不是能力缺失。

> **背景澄清（避免与相邻概念混淆）**：SDK 里三个都叫 "task" 的概念，本缺陷只涉及第 ② 个：
> - ① 后台任务生命周期 `task_started/progress/notification`（system 通道）——见 [agent-preview-task-lifecycle-surface](./agent-preview-task-lifecycle-surface.md)。
> - ② **待办清单/规划** `TaskCreate`/`TaskUpdate`/`TaskGet`/`TaskList`（工具调用）——本缺陷。替代已废弃的 `TodoWrite`（SDK v2.1.142+）。
> - ③ 普通子 agent `Agent` 工具——无缺陷。

## 关联

- 当前 UI 完成门禁: [agent-preview-claude-native-ui](../02-PRD/agent-preview-claude-native-ui.md)（其余通用聊天 UI 已收敛，本缺陷是最后一项 Task List 专用卡片）
- 发现于需求: [agent-preview-chatgpt-ui](../01-需求池/agent-preview-chatgpt-ui.md)（会话对话前端）、[agent-chat-assistant-ui](../01-需求池/agent-chat-assistant-ui.md)（assistant-ui 集成）
- 相邻缺陷（概念 ①，独立）: [agent-preview-task-lifecycle-surface](./agent-preview-task-lifecycle-surface.md)
- 工具白名单来源: [agent-builtin-tool-governance](../01-需求池/agent-builtin-tool-governance.md)
- 代码位置:
  - 工具白名单（Task 工具组 hidden always-on）: `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py:90-95`（`TaskCreate`/`TaskUpdate`/`TaskGet`/`TaskList`）
  - 前端唯一渲染入口（只用 Fallback，无 by-name）: `web/features/agent-v2/agent-detail/configure/components/preview/preview-thread.tsx:105`（`tools: { Fallback: ToolCallPart }`）
  - 兜底渲染器（JSON.stringify args/result）: `web/features/agent-v2/agent-detail/configure/components/preview/preview-thread.tsx:42-73`（`ToolCallPart`）
  - 历史投影 hydrate（tool_use 刷新后可复原）: `web/features/agent-v2/agent-detail/configure/components/preview/hooks/use-agent-session.ts:118-128`（`projectHistory`）
  - 后端 tool_use 透传（不因 hidden 丢弃）: `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py:307-320`（`_translate_assistant`）

## 现象

- agent 在多轮任务中调用 `TaskCreate`/`TaskUpdate` 做规划，preview 对话流里显示的是标题为 `TaskCreate`/`TaskUpdate` 的小框 + 其 `args`/`result` 的原始 `JSON.stringify`（`ToolCallPart`，`preview-thread.tsx:42-73`）。
- 没有图片里那种统一的待办清单 UI：看不到「共 N 项、已完成 X、进行中 Y、待办 Z」，也看不到删除线/勾选、依赖关系。
- 对最终用户而言，规划过程是「一串内部工具调用的 JSON」，可读性与价值都低——尽管 agent 事实上在按计划推进。

## 根因（已确认）

前端对所有工具统一用兜底渲染：`AssistantMessage` 的 `MessagePrimitive.Parts` 只配置了 `tools: { Fallback: ToolCallPart }`（`preview-thread.tsx:105`），**未按 `toolName` 分派**（assistant-ui 支持 `tools: { by_name: { TaskCreate: ..., TaskUpdate: ... } }`，当前未使用）。因此 Task 规划工具走与 Read/Bash 相同的通用卡片，只能打印 JSON。

数据侧无阻碍（关键，使本缺陷易修）：
- `TaskCreate`/`TaskUpdate` 是普通 `tool_use`，`_translate_assistant`（`claude_agent_sdk_runtime.py:307-320`）对所有 `ToolUseBlock` 一视同仁透传，**不因工具 hidden 而丢弃**（hidden 只影响白名单开关 UI，不影响运行时事件流）。
- 结构清晰可用于渲染清单：`TaskCreate` 入参 `subject`/`description`/`activeForm`，`TaskUpdate` 入参 `taskId`/`status(pending|in_progress|completed|deleted)`/`addBlocks`/`addBlockedBy`（SDK 文档 `python.md:2936-3016`）。`status` + `blockedBy` 足以表达「进度」与「后面还有哪些/依赖」。

## 影响面

- 爆炸半径：单 agent 预览会话 UI 呈现层；不涉及安全、多租户、数据正确性。
- 体验缺陷：用户无法直观看到 agent 的任务规划与进度，削弱「多轮自主规划」的可感知价值。

## 处置

已纳入 Claude 原生 Preview UI 的剩余完成门禁，并于 2026-09-06 完成代码、自动化测试和真实 Preview 验收。后端新增 `UserMessage.tool_use_result` 的保守透传：仅消息中存在单个 `ToolResultBlock` 时，将结构化结果写入对应 `tool_result.payload.structured_result`，避免多结果块错误关联；刷新恢复继续使用既有历史 `args + result`，不新增数据库或第二套任务持久化。前端采用统一纯投影器，让实时结构化结果和历史文本结果生成同一份任务清单。

### 路子甲：聚合成实时清单（已完成）

- `session-stream-adapter.ts` 与 `session-command-state.ts` 将实时 `structured_result` 配对到对应 `tool_use_id` 的 `ToolInvocation`。
- `task-list-state.ts` 作为单一纯投影器，按消息顺序处理 `TaskCreate`、`TaskUpdate`、`TaskGet`、`TaskList`；实时与刷新历史共用该算法。
- 成功投影的 Task 调用从通用 IN/OUT 卡片中隐藏；运行中、失败或无法解析的调用保留原始卡片用于诊断。
- `TaskList` 历史文本 `#ID [status] subject` 和 `TaskGet` 的 `Task #ID / Status / Description` 文本均可恢复；结构化 `TaskGet`/`TaskList` 可修正状态并保留已知详情。
- Task List 以会话当前状态面板呈现，展示完成/进行中/待处理汇总、任务状态、负责人和依赖；规划 Task 与后台任务生命周期继续保持独立。
- 自动化验证：后端 adapter 单测 44 项通过；Preview 目录 17 个测试文件、216 项通过；相关前端文件通过 `vp check`。
- 真实验收：新会话中创建两项任务并更新首项为进行中，实时仅显示一张聚合清单；首次刷新后状态与原始卡片隐藏保持一致；继续执行 `TaskGet → TaskUpdate(completed) → TaskList` 后汇总正确为完成 1/2、进行中 0、待处理 1；针对刷新后历史 `TaskGet` 文本曾重新出现 IN/OUT 卡的问题补充解析后，再次刷新验证通过。

### 路子乙：逐卡片美化（简易）

- 不聚合，只为 `TaskCreate`/`TaskUpdate` 注册 by-name 组件，把每次调用渲染成好看的小卡（「✓ 完成 X」「新建任务 Y」），取代生 JSON。成本低，纯前端换皮；但用户看到的是卡片流，看不到全局清单。

### 备选：隐藏

- 若判定规划过程对配置预览是噪音，可像 `hook.*` 那样在转换阶段过滤掉这些工具卡片，让预览更干净。
