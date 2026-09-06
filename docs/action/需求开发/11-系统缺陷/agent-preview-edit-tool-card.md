> 状态: 新建 | 严重度: 中 | 日期: 2026-09-06

# Preview 中 Edit 工具没有对应的专用工具卡片，只能退化为通用 IN/OUT 展示

## 关联

- 发现于需求: [Agent Preview Claude 原生 UI](../02-PRD/agent-preview-claude-native-ui.md)
- 相关技术方案: [Agent Chat assistant-ui 集成](../03-TRD/agent-chat-assistant-ui.md#45-工具调用渲染-ui)
- 相邻缺陷: [任务规划清单呈现缺陷](./agent-preview-todo-plan-surface.md)
- 代码位置:
  - Edit 已进入运行时内置工具白名单: `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py:82-89`
  - 前端工具展示配置仅单独定义 Read: `web/features/agent-v2/agent-detail/configure/components/preview/preview-thread.tsx:140-156`
  - 通用工具卡片渲染器: `web/features/agent-v2/agent-detail/configure/components/preview/preview-thread.tsx:171-209`
  - 所有未注册工具统一走 Fallback: `web/features/agent-v2/agent-detail/configure/components/preview/preview-thread.tsx:290-302`
  - 现有工具卡片测试未覆盖 Edit: `web/features/agent-v2/agent-detail/configure/components/preview/__tests__/preview-thread.spec.tsx`

## 现象

- Agent 调用 Claude Agent SDK 内置 `Edit` 工具时，Preview 没有与编辑行为对应的专用工具卡片。
- 当前 Edit 调用会退化到通用 `ToolCallPart`，仅展示工具名及原始 IN/OUT；用户不能直观看到目标文件、变更范围和编辑结果。
- 与 Read 已有“工具名 + 文件路径”的定制展示相比，Edit 缺少同类的行为语义呈现，也没有独立测试保护。

## 根因（已确认）

`preview-thread.tsx:145-147` 的 `TOOL_PRESENTATIONS` 只注册了 `Read`。`MessagePrimitive.Parts` 在 `preview-thread.tsx:297-301` 也只配置 `tools.Fallback`，没有通过 `by_name` 或等价分派为 Edit 注册专用组件。因此 Edit 虽已在后端内置工具白名单中启用，前端仍只能使用通用 IN/OUT 卡片。

现有 TRD 曾将 Bash/Read/Edit 定制卡片列为非 MVP 后续项，但当前 Preview 已开始为不同工具提供专门展示，Edit 仍未接入，形成工具能力与呈现能力不一致。

## 影响面

- 爆炸半径：Agent Preview 会话 UI 呈现层，影响所有触发 Edit 的预览会话。
- 不涉及工具执行正确性、数据持久化、安全或多租户边界。
- 用户难以快速确认编辑了哪个文件、发生了什么变化以及编辑是否成功；原始 IN/OUT 对长文本编辑的可读性较差。

## 处置

- 为 Edit 增加专用展示策略或 by-name 工具组件，至少展示目标文件路径、编辑状态和可读的变更摘要。
- 对可安全表达的编辑结果提供 diff/前后片段展示；长内容继续支持限高、展开与复制，避免撑破 Preview。
- 补充 Edit 的 running、done、error、长内容及刷新后历史恢复测试，并在真实 Preview 会话中完成视觉验收。
- 修复前需结合 SDK 实际 Edit 入参与返回结构确认卡片字段，不能仅依赖当前文档假设。
