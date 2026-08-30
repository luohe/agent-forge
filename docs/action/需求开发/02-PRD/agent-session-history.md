# Agent 会话历史按回合聚合 + 工具记录回显 — PRD

> 状态: 已完成 | 日期: 2026-08-31

## 关联文档

- 需求来源: [agent-session-history](../01-需求池/agent-session-history.md)
- 姊妹需求（界面层）: [agent-preview-chatgpt-ui](../01-需求池/agent-preview-chatgpt-ui.md)
- 相关背景: [agent-preview-session-resume](../01-需求池/agent-preview-session-resume.md)
- TRD: [后端](../03-TRD/agent-session-history-backend.md) / [前端](../03-TRD/agent-session-history-frontend.md)
- 接口契约: [agent-session-history-projection](../05-接口与数据契约/agent-session-history-projection.md)
- 决策记录: [agent-session-history-decisions](../10-决策记录/agent-session-history-decisions.md)

---

## 1. 目标与背景

preview 会话是编辑者测试 Agent 的地方。当前存在两个同源缺陷（浏览器实测）：刷新后工具调用记录消失；一个 Agent 回合在历史里被拆成十几条空 `content` 消息。二者都源于后端历史投影层 `_session_message_to_row` 只抽了 4 个字段、丢弃了工具块与回合归属（详见[需求池根因](../01-需求池/agent-session-history.md)）。

**成功标准（一句话）**：刷新页面后，历史会话与实时流式看到的内容一致——每个 Agent 回合是一条完整消息，内含它调用过的工具（及结果）和最终文本答复，不再有空白碎片、不再丢工具记录。

## 2. 目标模型（产品语言）

一次「用户提问 → Agent 干活 → 给出答复」是**一个回合**。一个回合在历史里应表现为：

- **一条用户消息**（用户的提问）。
- **一条 assistant 消息**，包含：
  - 这一回合调用的每个工具（如 Read、Write、Bash），每个工具显示其调用参数与返回结果，成功/失败状态可辨。
  - 最终的文本答复。

不应该出现：同一回合被拆成多条空 `content` 消息；工具调用只在实时可见、刷新即丢。

## 3. 用户故事

- **US-1**：作为编辑者，刷新页面后我仍能看到 Agent 这一回合用了哪些工具、参数和结果，这样我能复盘 Agent 的行为，不用重跑。
- **US-2**：作为编辑者，我希望历史里一个回合是一条清晰的消息，而不是一堆空白气泡，这样长会话可读。
- **US-3**：作为编辑者，我希望刷新前后看到的会话内容一致（实时流式 vs 历史回显对齐），这样我信任 preview 反映的就是真实行为。

## 4. 功能范围与验收标准

### 4.1 P0 — 必做

| 编号 | 功能 | 验收标准 |
|---|---|---|
| F-1 | 历史工具回显 | `GET .../sessions/{id}` 返回的 assistant 消息，其 `tool_events` 含该回合所有工具项（`tool_use_id`/`name`/`args`/`result`/`is_error`）；刷新后前端工具卡片与实时一致 |
| F-2 | 按回合聚合 | 一个回合（run）投影为一条 assistant 消息，`content` 为最终答复文本、`tool_events` 为该回合工具；不再产出空 `content` 碎片消息 |
| F-3 | 工具配对 | 每个 `tool_use` 与其 `tool_result` 在 `tool_events` 里配成一项（含 result/is_error），与实时 SSE 的 `SessionToolEvent` 结构一致 |
| F-4 | 前端历史映射 | `projectHistory` 把返回的 `tool_events` 映射为 `toolInvocations`，喂给已落地的 converter；刷新后工具卡片正常渲染 |
| F-5 | 实时路径不回归 | 实时 SSE 流式（发消息即时显示工具/文本）行为不变 |

### 4.2 边界内的降级

- **tool_result 富内容**：MVP 只处理 string / `JSON.stringify` 兜底；list[dict]（图片等）降级为文本（延续上游 TRD 的现状约束）。

## 5. 非目标

- 不建自建消息表（数据源仍是 SDK transcript）。
- 不改实时 SSE 解析路径与 reducer 实时折叠逻辑。
- 不做界面视觉对齐（归 [agent-preview-chatgpt-ui](../01-需求池/agent-preview-chatgpt-ui.md)）。
- 不做 HITL/审批历史（归上游 Phase 3）。

## 6. 依赖与前提

- 依赖上游已落地的前端工具渲染链路（`ToolInvocation` 类型、reducer 折叠、converter tool-call 映射、PreviewThread 工具卡片）——历史映射复用同一套下游。
- 契约层 `SessionMessageView` 已有 `run_id`/`tool_events` 字段，无需改契约结构（只需上游 row builder 产出）。

## 7. 关键风险 / 已定结论（2026-08-30 真实 transcript 实测）

原阻塞项已实测解除，方案定稿（[ADR-4](../10-决策记录/agent-session-history-decisions.md) / [接口契约 §6](../05-接口与数据契约/agent-session-history-projection.md)）：

1. **聚合键（原阻塞级，已解）**：用 **Anthropic `message.id`** 分组（同回合 assistant 碎片共享，Claude Code 同款做法）；run_id 不可用。实测 session `90a36a35...` 确认。
2. **回合边界（已解）**：靠 `message.id` 分组 + 噪音行过滤（`queue-operation`/`attachment`/`ai-title` 丢弃）；空碎片真凶就是当前投影没过滤这些噪音行。
3. **配对键（已解）**：`tool_use.id` ↔ `tool_result.tool_use_id`，实测在 content block 内有效。
4. **tool_result 富内容（保留降级）**：MVP 只处理 string / `str()` 兜底；`toolUseResult` 富结构、list[dict]（图片）后续迭代。
5. **thinking block（新决策）**：MVP **丢弃**（不透出）；未来如需折叠展示另期。

## 8. 验收方式

- 后端单测：`_session_message_to_row` 按回合聚合 + 工具块解析用例；投影层配对用例。
- 前端单测：`projectHistory` 映射 `tool_events → toolInvocations` 用例。
- 真实浏览器：起服务，发多个含工具调用的回合 → 刷新页面 → 核对工具卡片与回合结构与刷新前一致。
