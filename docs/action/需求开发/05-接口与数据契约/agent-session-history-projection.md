# Agent 会话历史投影契约 — SessionMessageView 工具事件与回合聚合

> 状态: 已完成 | 日期: 2026-08-31 | 范围: 仅 agent-v2 `preview/sessions` 历史投影路

## 关联文档

- 需求来源: [agent-session-history](../01-需求池/agent-session-history.md)
- PRD: [agent-session-history](../02-PRD/agent-session-history.md)
- TRD: [后端](../03-TRD/agent-session-history-backend.md) / [前端](../03-TRD/agent-session-history-frontend.md)
- 决策记录: [agent-session-history-decisions](../10-决策记录/agent-session-history-decisions.md)
- 上游 session 契约: [claude-agent-sdk-client-migration-session-contract](./claude-agent-sdk-client-migration-session-contract.md)

> **注意**：本契约针对 agent-v2 **新** `preview/sessions` 路（数据源 = Claude SDK transcript）。与 [agent-session-api](../99-归档/agent-sdk-mvp-legacy/05-agent-session-api.md)（旧 Agent SDK MVP，基于 Dify Conversation/Message 模型，已废弃归档）是**两条不同的路**，勿混。

---

## 1. 契约范围

规范 `GET /console/api/agent/{agent_id}/preview/sessions/{session_id}` 返回的历史消息投影结构，重点是 `SessionMessageView.tool_events` 的字段与「一回合一条消息」的聚合规则。

**不改契约结构**：`SessionMessageView`（`api/core/agent_sdk/application/contracts.py:108-124`）已有 `run_id`、`tool_events` 字段，本需求只让上游 row builder 正确产出这两个键的值，不新增/改名字段。

## 2. 端点

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/console/api/agent/{agent_id}/preview/sessions/{session_id}` | 返回 `{session_id, instance_status, messages: SessionMessageView[]}` |

## 3. SessionMessageView 结构

字段沿用现有契约（`contracts.py:108-124`），本需求赋予 `run_id`/`tool_events` 实际值：

| 字段 | 类型 | 说明 | 本需求变化 |
|---|---|---|---|
| `id` | string | 消息 id（sdk_uuid 或平台 id） | 不变 |
| `role` | `"user"｜"assistant"` | 角色 | 不变 |
| `content` | string | **该回合最终文本答复**（聚合后，不再是空串碎片） | ✅ 语义收敛 |
| `created_at` | int | 时间戳 | 不变（现恒 0，可选修） |
| `run_id` | string \| null | **回合标识**；同一回合的用户消息与 assistant 消息共享 | ✅ 由 null 变为实际值（前提见 §6） |
| `tool_events` | `ToolEventView[]` | **该回合调用的工具（配对后）** | ✅ 由恒 `[]` 变为实际工具项 |

## 4. ToolEventView 结构（本契约新规范）

一条 assistant 消息的 `tool_events` 是数组，**每个工具一项**（tool_use 与其 tool_result 已配对合并），字段与实时 SSE 侧 `SdkToolEvent`/前端 `ToolInvocation` 对齐：

| 字段 | 类型 | 来源 | 说明 |
|---|---|---|---|
| `tool_use_id` | string | transcript ToolUseBlock.id | 配对键 |
| `name` | string | ToolUseBlock.name | 工具名 |
| `args` | object | ToolUseBlock.input | 调用参数 |
| `result` | unknown | ToolResultBlock.content | 结果内容；string 直显，非 string 前端 `JSON.stringify` |
| `is_error` | bool | ToolResultBlock.is_error | 失败标志；无则 false |

> **配对语义（已定决策）**：`tool_use` 与 `tool_result` 在返回结构里**配成一项**（非各占一项），与实时 SSE 的 reducer 折叠结果一致。前端 `projectHistory` 把每项映射为 `ToolInvocation`：`tool_use_id→toolUseId`、`name→name`、`args→args`、`result→result`、`is_error→isError`、`status` 由 `result` 是否存在 + `is_error` 推导（`running`/`done`/`error`）。

### 4.1 与实时侧结构对照（确保两路一致）

| 历史 ToolEventView | 实时 SdkToolEvent（后端） | 前端 ToolInvocation |
|---|---|---|
| `tool_use_id` | `tool_use_id` | `toolUseId` |
| `name` | `name`（tool_use 有） | `name` |
| `args` | `payload`（tool_use） | `args` |
| `result` | `payload.content`（tool_result） | `result` |
| `is_error` | `payload.is_error` | `isError` |

## 5. 示例

### 5.1 聚合后的一个回合（目标形态）

用户「帮我写 hello.txt」→ Agent 调 Write → 答复：

```json
{
  "messages": [
    { "id": "u-1", "role": "user", "content": "帮我在项目中写一个 hello.txt", "run_id": "run-abc", "tool_events": [] },
    {
      "id": "a-1", "role": "assistant",
      "content": "已创建 /app-data/workspace/hello.txt，内容为 hello auto dify。",
      "run_id": "run-abc",
      "tool_events": [
        { "tool_use_id": "toolu_01", "name": "Write", "args": { "file_path": "/app-data/workspace/hello.txt", "content": "hello auto dify" }, "result": "File created successfully", "is_error": false }
      ]
    }
  ]
}
```

### 5.2 一个回合多个工具（Read + Bash）

```json
{
  "id": "a-2", "role": "assistant",
  "content": "文件内容为 hello auto dify；目录下只有这一个文件。",
  "run_id": "run-def",
  "tool_events": [
    { "tool_use_id": "toolu_02", "name": "Read", "args": { "file_path": "/app-data/workspace/hello.txt" }, "result": "hello auto dify", "is_error": false },
    { "tool_use_id": "toolu_03", "name": "Bash", "args": { "command": "ls -l /app-data/workspace" }, "result": "-rw-r--r-- 1 dify dify 16 ...", "is_error": false }
  ]
}
```

### 5.3 当前（错误）形态 — 供对照

```json
{"id":"...","role":"assistant","content":"","run_id":null,"tool_events":[]}   // 十几条这样的空碎片
```

## 6. 回合聚合规则（✅ 真实 transcript 实测定稿 2026-08-30）

分组键 = **Anthropic `message.id`**（藏在 `SessionMessage.message` raw dict 的 `id` 字段），同 Claude Code 做法。实测依据见 [ADR-4](../10-决策记录/agent-session-history-decisions.md)。**run_id 不可用**（`SessionMessage` 无 run_id，`parent_tool_use_id` 恒 None）——`SessionMessageView.run_id` 可填 `message.id` 或留 null，语义降级为"回合标识"。

### 6.1 transcript 真实结构（实测 session `90a36a35...`）

transcript JSONL 每行 = 一条 raw record，`type` 分四类：
| type | 含义 | 处理 |
|---|---|---|
| `user` | 用户提问（content=str）或 tool_result（content=[tool_result block]） | 保留 |
| `assistant` | 答复碎片（content=[text] / [thinking] / [tool_use]），**同回合碎片共享 `message.id`** | 保留 |
| `queue-operation` / `attachment` / `ai-title` | 噪音行 | **丢弃**（当前投影没丢→产生空碎片） |

一行的关键字段：`type`、`uuid`、`parentUuid`、`timestamp`（顶层）、`message.id`、`message.role`、`message.content[]`、`message.stop_reason`（message 内）。

### 6.2 聚合算法

```
1. 过滤：只保留 type ∈ {user, assistant}，丢弃 queue-operation/attachment/ai-title。
2. 解析每行 message.content 的 blocks:
     text      → 该消息的文本
     thinking  → 丢弃（MVP 不透出；TRD 可选折叠）
     tool_use  → {tool_use_id=block.id, name=block.name, args=block.input}
     tool_result(在 user 行) → 按 block.tool_use_id 配对回填 {result=block.content, is_error=block.is_error}
3. 分组:相邻 assistant 行按 message.id 归并为一条 assistant SessionMessageView：
     - content = 该组 text blocks 拼接（最终答复）
     - tool_events = 该组所有 tool_use（已配对上 tool_result）
     - run_id = message.id（或 null）
     - created_at = 顶层 timestamp
   user 提问（content=str）单独成一条 user SessionMessageView。
4. tool_result 所在的 user 行不单独成消息——它只提供配对数据，回填到对应 tool_use。
```

### 6.3 一个回合的实测形态（对照 §5.2）

transcript 行 #33→#40 一个回合：
- #33 user(str 提问) → 1 条 user View
- #35/#37 assistant tool_use（同 `message.id=msg_011CeYttju4`）+ #36/#38 user tool_result（配对） + #40 assistant text（新 `message.id`，最终答复）
- → 归并为 **1 条 assistant View**：content=#40 文本，tool_events=[Read, Bash 两项已配对]

> 前端 `projectHistory` 只依赖 §4 的 `tool_events` 结构，不依赖分组内部逻辑，故前端可独立落地。

## 7. 边界与降级

- **tool_result 富内容**：MVP `result` 仅规范 string；list[dict]（图片等）后端可先 `str()`/摘要降级，前端 `JSON.stringify` 兜底。富内容结构化后续迭代。
- **截断**：如需对大 result 截断，遵循既有策略（参考旧契约 32KB），本需求不新增截断规则，除非 transcript 结果过大在 TRD 阶段补充。

## 8. 待核实项（实现前回查）

- `SessionMessageView` 当前字段（`contracts.py:108-124`）—— 确认 `tool_events` 元素无 `extra="forbid"` 冲突（`SessionMessageView` 用了 `ConfigDict(extra="forbid")`，`tool_events` 是 `list[dict[str,Any]]` 无子模型约束，§4 字段可直接放入）。
- ~~transcript 原始 message 的 run 归属字段~~ → **已实测定稿**（§6：用 `message.id` 分组，见 [ADR-4](../10-决策记录/agent-session-history-decisions.md)）。
- transcript 回读时 `tool_use_id` 是否与实时一致（配对键有效性）。
