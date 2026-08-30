# Agent 会话历史按回合聚合 + 工具记录回显

> 状态: 已完成 | 日期: 2026-08-31 | 用途: 需求入口

## 关联文档

- **姊妹需求（界面层，先做）**: [agent-preview-chatgpt-ui](./agent-preview-chatgpt-ui.md)
- 上游实现选型: [agent-chat-assistant-ui](./agent-chat-assistant-ui.md)
- 相关背景（同一 SDK transcript 架构）: [agent-preview-session-resume](./agent-preview-session-resume.md)
- PRD: [agent-session-history](../02-PRD/agent-session-history.md)
- TRD（后端）: [agent-session-history-backend](../03-TRD/agent-session-history-backend.md)
- TRD（前端）: [agent-session-history-frontend](../03-TRD/agent-session-history-frontend.md)
- 接口契约: [agent-session-history-projection](../05-接口与数据契约/agent-session-history-projection.md)
- 决策记录: [agent-session-history-decisions](../10-决策记录/agent-session-history-decisions.md)

---

## 一句话需求

修复 preview 会话历史的两个同源缺陷：① 刷新后工具调用记录消失；② 一个 Agent 回合被拆成一堆空 `content` 消息。目标模型 = **一个 assistant 回合 = 一条 message，内含多个 tool_use（各带 tool_result）+ 最终文本答复**。

**优先级**：中（第二期可用性；排在 [agent-preview-chatgpt-ui](./agent-preview-chatgpt-ui.md) 之后）。

---

## 问题现象（浏览器实测 2026-08-30）

1. **刷新后工具记录消失**：实时 SSE 流式过程中工具卡片正常显示（`agent_thought` 事件驱动），但刷新页面重新拉历史后，所有工具卡片消失。
2. **消息被拆碎**：`GET .../preview/sessions/{id}` 返回的 messages 里，一次「帮我写 txt 文件」到最终「已创建 hello.txt」之间，落了十几条 `content:""` 的空消息（user/assistant 都有），只有最后一条 assistant 带真正文本。每条消息的 `run_id` 恒 `null`、`tool_events` 恒 `[]`。

## 根因（全链路代码核实 2026-08-30）

两个症状**同源**，都出在后端**投影层单一函数** `_session_message_to_row`：

```
Claude SDK transcript 文件（含完整 tool_use/tool_result 块、含 run 归属）
      │
      ▼  _session_message_to_row（api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py:335-347）
      │     只抽 id/role/content/created_at 四个字段：
      │       ✗ 丢工具块 → tool_events 恒 []
      │       ✗ 丢 run 归属 → run_id 恒 null
      │       ✗ 逐条 SDK message 投影 → tool_use/tool_result 消息抽不出 text → content:""
      ▼
project_messages（application/runner/message_projection.py:30-44）
      │  SessionMessageView 已备好 run_id / tool_events 字段，但上游不喂
      ▼
接口返回：一堆 content:"" + tool_events:[] 的碎片
```

**关键事实**：
- 后端**不建自建消息表**，历史完全依赖 SDK transcript（见 `contracts.py:108-124` 注释「never parses the private session-file format nor rebuilds bodies from a legacy Message table」）。所以数据「已存在 transcript 里」，缺口是**投影没解析**，不是持久化没存。
- 契约层 `SessionMessageView`（`contracts.py:108-124`）**已预留** `run_id`、`tool_events` 字段，投影层 `project_messages` 也会读——缺口只在最上游 row builder 没产出这俩键。
- 实时 SSE 走**另一条解析路径**（`claude_agent_sdk_runtime.py:135-171` 把 tool 块解析成 `SdkToolEvent`），所以实时正常、历史丢失。

## 目标模型

```
一条 assistant message（对应一个 run/回合）
├─ tool_use: Read   + tool_result（配对）
├─ tool_use: Write  + tool_result（配对）
└─ text: "最终答复文本"
```

而非当前的「一回合 = 十几条空 content 碎片」。

## 已定关键决策（2026-08-30 用户确认）

1. **工具事件配对进 `tool_events`**：一条 message 的 `tool_events` 数组里，每个工具一项，含 `tool_use_id`/`name`/`args`/`result`/`is_error`——与实时 SSE 的 `SessionToolEvent` 结构统一，前端 reducer 处理实时流的逻辑可复用到历史投影。（非「tool_use 与 tool_result 各占一项」）
2. **范围只修历史投影**：后端 row builder 按回合聚合 + 解析工具块；前端 `projectHistory` 补 `tool_events → toolInvocations` 映射。实时 SSE 路径已正常，**不动**。

## 范围边界

- **在范围**：后端 `_session_message_to_row`（按 run 聚合 + 解析工具块）；前端 `projectHistory`（`use-agent-session.ts:103-110`）补工具映射。
- **不在范围、不碰**：实时 SSE 解析路径（`_translate_*`）、reducer 实时折叠逻辑、上游需求的界面渲染。
- **数据源不变**：仍是 SDK transcript，不建消息表（延续 [agent-preview-session-resume](./agent-preview-session-resume.md) 的架构方向）。

## 分组键已实测坐实（2026-08-30，原阻塞项已解）

「按回合聚合」的分组键 = **Anthropic `message.id`**（同回合 assistant 碎片共享，Claude Code 同款做法），**不是** `run_id`（transcript 无 run_id、`parent_tool_use_id` 恒 None）。真实 transcript 实测确认（session `90a36a35...`）：`message.id` 存在于 `SessionMessage.message` raw dict、同回合共享；`tool_use.id ↔ tool_result.tool_use_id` 配对有效；空碎片真凶是投影未过滤 `queue-operation`/`attachment`/`ai-title` 噪音行。定稿见 [ADR-4](../10-决策记录/agent-session-history-decisions.md) 与[接口契约 §6](../05-接口与数据契约/agent-session-history-projection.md)。

## 排序

先做 [agent-preview-chatgpt-ui](./agent-preview-chatgpt-ui.md)（纯前端界面），再做本需求（前后端数据层）。
