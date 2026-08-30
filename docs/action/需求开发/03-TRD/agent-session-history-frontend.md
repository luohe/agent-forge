# Agent 会话历史工具回显 — 前端 TRD

> 状态: 已完成 | 日期: 2026-08-31

## 关联文档

- PRD: [agent-session-history](../02-PRD/agent-session-history.md)
- 决策记录: [agent-session-history-decisions](../10-决策记录/agent-session-history-decisions.md)
- 接口契约: [agent-session-history-projection](../05-接口与数据契约/agent-session-history-projection.md)
- 后端 TRD: [agent-session-history-backend](./agent-session-history-backend.md)
- 上游（工具渲染链路已落地）: [agent-chat-assistant-ui](./agent-chat-assistant-ui.md)

## 概述

前端改动**极薄**：`projectHistory` 把后端返回的 `tool_events` 映射成 `ToolInvocation[]` 挂到历史消息上，复用上游已落地的下游渲染链路（converter tool-call 映射 + PreviewThread 工具卡片）。刷新后历史工具卡片即可复用实时同一套 UI。

## 现状事实基线（代码查实 2026-08-30）

- **缺口点**：[use-agent-session.ts:103-110](../../../web/features/agent-v2/agent-detail/configure/components/preview/hooks/use-agent-session.ts) `projectHistory` 只映射 `content`，丢弃 `tool_events`：
  ```ts
  function projectHistory(messages: ProjectedMessage[]): PreviewChatMessage[] {
    return messages.map((m) => ({ id, role, content, status: 'done' }))  // ✗ 无 toolInvocations
  }
  ```
- **下游已就绪**（上游需求落地，本需求直接复用，不改）：
  - `ToolInvocation` 类型（`session-command-state.ts:20-27`）：`{toolUseId, name, args?, result?, isError?, status}`。
  - `PreviewChatMessage.toolInvocations?`（`use-agent-session.ts:33`）已存在。
  - converter `toThreadMessageLike`（`preview-message-converter.ts`）已把 `toolInvocations` 映射成 assistant-ui tool-call part。
  - `PreviewThread` 的 `ToolCallPart` 三态卡片已渲染 running/done/error。
- **transport 类型**：`ProjectedMessage`（`session-transport.ts:39-43`）是 `{role?, content?, [key]: unknown}`——`tool_events` 已随 `[key]: unknown` 透传，只需在类型上显式化并读取。

## 核心设计

### projectHistory 补工具映射

把后端 `tool_events`（[接口契约 §4](../05-接口与数据契约/agent-session-history-projection.md)）1:1 映射为 `ToolInvocation`：

| 后端 tool_events 项 | ToolInvocation | 备注 |
|---|---|---|
| `tool_use_id` | `toolUseId` | |
| `name` | `name` | |
| `args` | `args` | |
| `result` | `result` | 缺省 undefined |
| `is_error` | `isError` | |
| —（推导） | `status` | `result===undefined ? 'running' : is_error ? 'error' : 'done'`（历史已终态，通常 done/error） |

映射后挂到该历史消息的 `toolInvocations`；无工具的消息不带该字段（与现状 optional 一致）。

### 类型对齐

- `session-transport.ts` 的 `ProjectedMessage` 显式加 `tool_events?: ToolEventWire[]`（`run_id?: string | null` 可选），避免 `as` 断言。
- 映射函数放 `use-agent-session.ts`（就近 `projectHistory`）或抽到 converter 同层的小工具，保持纯函数、易测。

### 数据流（改造后）

```
getSession → messages[]（含 tool_events, 后端已聚合）
  → projectHistory: content + toolInvocations(映射 tool_events)
  → history state → messages memo → toThreadMessageLike(不变) → PreviewThread 工具卡片(不变)
```

刷新后历史工具卡片 = 实时同一套渲染，视觉一致。

## 修改清单

| 文件 | 变更 | 原因 |
|------|------|------|
| `hooks/use-agent-session.ts` `projectHistory`（:103-110） | 扩：映射 `tool_events → toolInvocations` | 修刷新后工具丢失（F-4） |
| `session-transport.ts` `ProjectedMessage`（:39-43） | 加 `tool_events?`/`run_id?` 显式类型 | 类型对齐,免断言 |
| `__tests__/use-agent-session.spec.tsx` | 扩：projectHistory 映射 tool_events、无工具消息不带字段、status 推导 | 验收 |

> **无新依赖、无新组件**——纯复用上游已落地渲染链路。

## 验证方式

1. **Vitest/RTL**：`use-agent-session.spec.tsx` 扩测——喂含 `tool_events` 的 `getSession` mock，断言 `messages` 里对应消息带正确 `toolInvocations`（含 status 推导、多工具、is_error）。沿用 `web/docs/test.md`。
2. **真实浏览器**：发含工具的回合 → 刷新 → 工具卡片与刷新前一致（配合后端聚合）。
3. `tsc --noEmit` 零错误。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|------|------|------|
| 后端 `tool_events` 结构与契约 §4 不符 | 映射取不到字段 | 前端映射按契约 §4 写；后端先落地并对齐契约；映射函数单测用契约示例做 fixture |
| `status` 推导错误（历史无 running 但边界情况） | 卡片显示错状态 | 按「result 有无 + is_error」推导,与实时 reducer 同规则（`session-command-state.ts:74-77`） |
| result 非 string 富内容 | 渲染异常 | PreviewThread `ToolCallPart` 已 `JSON.stringify` 兜底（现状） |

## 依赖与顺序

- **依赖后端先落地**：`tool_events` 有值前，前端映射无数据可显。但前端映射按[契约 §4](../05-接口与数据契约/agent-session-history-projection.md)可独立开发+单测（用契约示例 fixture），不必等后端跑通。
- 前端映射**不依赖 `run_id` 语义**（只读 `tool_events`），故不被后端聚合键不确定性（ADR-4）阻塞。

## 待核实项（实现前回查）

- 后端最终产出的 `tool_events` 字段名与契约 §4 是否完全一致（snake_case：`tool_use_id`/`is_error`）。
- `projectHistory` 当前签名与调用点（`use-agent-session.ts` 内多处 hydrate）——确保映射在所有 hydrate 路径生效。
- 文档不等同代码事实：实现前回查 `use-agent-session.ts`、`session-transport.ts` 当前实现。
