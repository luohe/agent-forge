# Agent 会话历史投影契约 — SessionMessageView 工具事件与回合聚合

> 状态: 已完成 | 日期: 2026-09-06 | 范围: 仅 agent-v2 `preview/sessions` 历史投影路

> 口径说明：本文同时保留目标契约和历史实测背景；凡与“当前实现”小节冲突者，以当前代码为准。当前实现只按相同 `message.id` 聚合，不推断跨 `message.id` 回合。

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
| `content` | string | 同一 `message.id` 分组内 text block 拼接；**tool-only assistant row 当前允许为空串** | 当前事实 |
| `run_id` | string \| null | 当前不保证用户/assistant 共享真实回合 ID；不得据此跨 `message.id` 聚合 | 当前事实 |
| `tool_events` | `ToolEventView[]` | **该回合调用的工具（配对后）** | ✅ 由恒 `[]` 变为实际工具项 |
| `info` | object[] | 产生该行的官方 SessionMessage。思考正文留在 `message.content` 的 `thinking` 块里；`signature` 与附件 `source` 写入前去掉。外层 `content` 仍只含答复文本 | 当前事实 |

## 4. ToolEventView 结构（本契约新规范）

一条 assistant 消息的 `tool_events` 是数组，**每个工具一项**（tool_use 与其 tool_result 已配对合并），字段与实时 SSE 侧 `SdkToolEvent`/前端 `ToolInvocation` 对齐：

| 字段 | 类型 | 来源 | 说明 |
|---|---|---|---|
| `tool_use_id` | string | transcript ToolUseBlock.id | 配对键 |
| `name` | string | ToolUseBlock.name | 工具名 |
| `args` | object | ToolUseBlock.input | 调用参数 |
| `result` | unknown | ToolResultBlock.content | 结果内容；string 直显，非 string 前端 `JSON.stringify` |
| `structured_result` | object（可选） | SDK `toolUseResult` 经平台规范化 | 仅 exact `Edit` 成功且可唯一绑定时返回 `edit_patch` v1；绝不透传原始对象 |
| `is_error` | bool | ToolResultBlock.is_error | 失败标志；无则 false |

### 4.1 Edit Patch v1

```json
{
  "kind": "edit_patch",
  "version": 1,
  "file_path": "/app-data/workspace/src/example.ts",
  "hunks": [
    {
      "old_start": 79,
      "old_lines": 2,
      "new_start": 82,
      "new_lines": 2,
      "lines": [" context", "-before", "+after"]
    }
  ],
  "truncated": false
}
```

适用协议面为 Console `/console/api/agent/{agent_id}/preview/sessions/{session_id}` 历史响应及同一会话 SSE 的 `agent_thought.payload.structured_result`。认证、租户归属与错误协议均沿用现有 Session surface，无新增端点或数据库。该对象是平台自有版本化契约：后端只接受 camelCase/snake_case 的已知 patch 字段，校验正/非负整数、行前缀、old/new 行计数、hunk/总行/单行/UTF-8 总字节预算；`originalFile` 和其他未知字段一律丢弃。失败、歧义、坏 shape 或超限时省略字段并回退普通工具展示。

历史路径使用当前 SDK 0.2.152 的公开 `get_session_messages` 投影消息，并在本 adapter 内通过 SDK 私有 `_resolve_session_file_path` 对同一 `directory + UUID session_id` 定位 JSONL，以补取公开 `SessionMessage` 丢弃的顶层 `toolUseResult`。坏行、文件缺失、字符串结果及格式漂移只降级，不阻断历史。升级 Claude Agent SDK 时必须用脱敏 JSONL fixture 回归路径解析、单结果绑定和 `toolUseResult` 字段兼容；不得读取用户真实 transcript，也不得将源码内容写日志。

> **配对语义（已定决策）**：`tool_use` 与 `tool_result` 在返回结构里**配成一项**（非各占一项），与实时 SSE 的 reducer 折叠结果一致。前端 `projectHistory` 把每项映射为 `ToolInvocation`：`tool_use_id→toolUseId`、`name→name`、`args→args`、`result→result`、`is_error→isError`、`status` 由 `result` 是否存在 + `is_error` 推导（`running`/`done`/`error`）。

### 4.2 与实时侧结构对照（确保两路一致）

| 历史 ToolEventView | 实时 SdkToolEvent（后端） | 前端 ToolInvocation |
|---|---|---|
| `tool_use_id` | `tool_use_id` | `toolUseId` |
| `name` | `name`（tool_use 有） | `name` |
| `args` | `payload`（tool_use） | `args` |
| `result` | `payload.content`（tool_result） | `result` |
| `is_error` | `payload.is_error` | `isError` |

## 5. 示例

### 5.1 跨多个 `message.id` 聚合后的一个回合（目标形态，当前未实现）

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

### 5.3 当前合法形态：tool-only row 可为空文本

```json
{
  "id": "msg_tool_only",
  "role": "assistant",
  "content": "",
  "run_id": null,
  "tool_events": [
    { "tool_use_id": "toolu_01", "name": "Read", "args": { "file_path": "hello.txt" }, "result": "hello", "is_error": false }
  ]
}
```

空 `content` 本身不是错误；只要该 `message.id` 分组包含工具事件，就应保留为 tool-only assistant row。

## 6. 当前聚合规则（按代码事实修订 2026-09-06）

当前唯一聚合键是 **Anthropic `message.id`**。实现只合并具有相同 `message.id` 的 SDK rows；不会依据相邻关系、`parentUuid`、tool result 链或“同一用户回合”跨不同 `message.id` 再聚合。`run_id` 不承担跨 message 分组语义。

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
     thinking  → 正文留在该行 info.message.content；不进入外层 content。signature 去掉
     tool_use  → {tool_use_id=block.id, name=block.name, args=block.input}
     tool_result(在 user 行) → 按 block.tool_use_id 配对回填 {result=block.content, is_error=block.is_error}
3. 分组：只按完全相同的 `message.id` 合并 SDK rows，不跨 ID：
     - content = 该组 text blocks 拼接；没有 text 但有工具时允许 `""`
     - tool_events = 该组可配对的 tool_use/tool_result
     - run_id = 当前不承诺真实回合关联
   user 提问单独成一条 user SessionMessageView。响应不包含 `created_at`：官方 `SessionMessage` 没有每条消息的时间。
4. tool_result 用于回填对应 tool_use；是否产生独立用户可见消息以当前 row builder 为准。
5. 同一用户回合里若最终文本使用新的 `message.id`，当前会保留为另一条 assistant row，不与前一 tool-only row 合并。
```

### 6.3 一个回合的实测形态（对照 §5.2）

transcript 行 #33→#40 一个回合：
- #33 user(str 提问) → 1 条 user View
- #35/#37 assistant tool_use（同 `message.id=msg_011CeYttju4`）+ #36/#38 user tool_result（配对） + #40 assistant text（新 `message.id`，最终答复）
- **历史目标**曾希望归并为 1 条 assistant View。
- **当前实现**因 #35/#37 与 #40 的 `message.id` 不同，至少保留为 tool-only assistant row + 最终文本 assistant row；不会跨 ID 合并。

> 前端 `projectHistory` 只依赖 §4 的 `tool_events` 结构；它不负责把不同 history row 二次合并。

## 7. 边界与降级

- **tool_result 富内容**：MVP `result` 仅规范 string；list[dict]（图片等）后端可先 `str()`/摘要降级，前端 `JSON.stringify` 兜底。富内容结构化后续迭代。
- **截断**：如需对大 result 截断，遵循既有策略（参考旧契约 32KB），本需求不新增截断规则，除非 transcript 结果过大在 TRD 阶段补充。

## 8. 待核实项（实现前回查）

- `SessionMessageView` 当前字段（`contracts.py:108-124`）—— 确认 `tool_events` 元素无 `extra="forbid"` 冲突（`SessionMessageView` 用了 `ConfigDict(extra="forbid")`，`tool_events` 是 `list[dict[str,Any]]` 无子模型约束，§4 字段可直接放入）。
- `message.id` 仅是当前分组键，不等于完整用户回合 ID；跨 ID 聚合若未来需要，必须另立可验证规则。
- transcript 回读时 `tool_use_id` 是否与实时一致（配对键有效性）。
