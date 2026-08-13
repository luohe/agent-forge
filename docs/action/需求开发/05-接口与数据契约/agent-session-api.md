# Agent SDK MVP — 接口与数据契约

> 状态: 草稿 | 日期: 2026-08-13

## 关联文档

- PRD: [agent-sdk-mvp](../02-PRD/agent-sdk-mvp.md)（第 6 节 API 概要）
- TRD: [agent-sdk-mvp](../03-TRD/agent-sdk-mvp.md)（第 5 节 API 设计）
- 领域建模: [agent-sdk-mvp-domain-model](../04-架构设计/agent-sdk-mvp-domain-model.md)
- 决策记录: [架构决策](../10-决策记录/agent-sdk-mvp-architecture-decisions.md)（Q5 工作空间、Q7 执行模型）
- 决策记录: [压测记录](../03-TRD/agent-sdk-mvp-pressure-test.md)（G-5 session resume、G-13 竞态、G-15 通道独立性）

---

## 1. 通用约定

### 1.1 认证

| 调用方 | 认证方式 | Header |
|--------|---------|--------|
| Console（登录用户） | Session Cookie / JWT | `Authorization: Bearer <token>` |
| Service API（外部系统） | API Key | `Authorization: Bearer <api-key>` |

- API Key 通过 `POST /workspaces/current/app-keys` 创建，绑定特定 App。
- 所有接口均需认证，未认证返回 `401`。
- Console API 另需校验 `tenant_id`（从 Session 上下文读取），跨租户访问返回 `403`。

### 1.2 请求格式

- Content-Type: `application/json`
- 字符集: UTF-8
- 时间戳格式: ISO 8601，如 `2026-08-13T10:00:00Z`

### 1.3 错误响应

所有非流式接口的错误统一返回：

```json
{
    "code": "<error_code>",
    "message": "<human-readable message>",
    "status": <http_status_code>
}
```

| HTTP 状态码 | `code` | 含义 |
|-------------|--------|------|
| 400 | `invalid_param` | 请求参数不合法 |
| 401 | `unauthorized` | 未认证或认证失效 |
| 403 | `forbidden` | 无权限（租户隔离或角色限制） |
| 404 | `not_found` | App / Conversation / Message 不存在 |
| 409 | `conflict` | 并发冲突（同一会话有进行中的任务） |
| 429 | `rate_limited` | 超出并发上限或速率限制 |
| 500 | `internal_error` | 服务内部错误 |
| 503 | `agent_worker_unavailable` | Agent Worker 进程不可达 |

流式接口（SSE）的错误通过 `error` 事件推送，见第 4 节。

### 1.4 分页

列表接口统一使用 cursor-based 分页：

```
GET /xxx?limit=20&last_id=<上一页最后一条的 id>
```

响应体：

```json
{
    "data": [...],
    "has_more": true,
    "limit": 20
}
```

---

## 2. Console API

> 路径前缀: `/console/api`
> 调用方: 登录用户（Editor / Normal User / Tenant Admin）

### 2.1 创建 Agent App

**注：** 复用现有 `POST /console/api/apps`，新增 `mode="agent"` 分支。后端走分支：创建 `Agent` 记录 + 初始 `AgentConfigSnapshot` + workspace 目录（`/data/workspaces/{app_id}/`）。

```
POST /console/api/apps
```

**Request Body（仅 Agent 相关字段）：**

```json
{
    "name": "My Agent",
    "mode": "agent",
    "icon_type": "emoji",
    "icon": "🤖",
    "icon_background": "#FFEAD5",
    "description": ""
}
```

**Response `201`：**

```json
{
    "id": "<app_id>",
    "name": "My Agent",
    "mode": "agent",
    "icon": "🤖",
    "icon_background": "#FFEAD5",
    "description": "",
    "created_at": 1723536000
}
```

**创建后跳转：** 前端重定向到 `/agents/{app_id}/configure`（现有页面，零改动）。

---

### 2.2 发送消息（流式）

```
POST /console/api/agent-apps/{app_id}/chat-messages
```

**Path Params：**

| 参数 | 类型 | 说明 |
|------|------|------|
| `app_id` | UUID | Agent App ID |

**Request Body：**

```json
{
    "query": "帮我创建一个 hello world 的 Python 文件",
    "conversation_id": "<uuid>",
    "files": [],
    "response_mode": "streaming"
}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `query` | string | ✅ | 用户输入，不可为空 |
| `conversation_id` | UUID \| null | ❌ | 不传则新建 Conversation |
| `files` | array | ❌ | 保留字段，MVP 阶段传空数组 |
| `response_mode` | string | ❌ | 固定为 `"streaming"`，其他值报 400 |

**Response `200 text/event-stream`：** 见第 4 节 SSE 事件格式。

**错误场景（在首包 SSE 前返回）：**

| 场景 | HTTP | code |
|------|------|------|
| `app_id` 不存在 | 404 | `not_found` |
| `app_id` 不属于当前 tenant | 403 | `forbidden` |
| `query` 为空 | 400 | `invalid_param` |
| 同一 conversation 有进行中 task | 409 | `conflict` |
| Worker 不可达 | 503 | `agent_worker_unavailable` |
| 超出并发上限（Semaphore 排队后超时） | 429 | `rate_limited` |

---

### 2.3 停止任务

```
POST /console/api/agent-apps/{app_id}/chat-messages/{task_id}/stop
```

**Path Params：**

| 参数 | 类型 | 说明 |
|------|------|------|
| `app_id` | UUID | Agent App ID |
| `task_id` | UUID | 发送消息时返回的 task ID（从 SSE 首包获取） |

**Response `200`：**

```json
{
    "result": "success"
}
```

**错误场景：**

| 场景 | HTTP | code |
|------|------|------|
| `task_id` 不属于当前用户 | 403 | `forbidden` |
| `task_id` 已完成（幂等） | 200 | — |

---

### 2.4 获取会话列表

```
GET /console/api/agent-apps/{app_id}/conversations
```

**Query Params：**

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `limit` | int | 20 | 每页条数，最大 100 |
| `last_id` | UUID | — | 分页游标（上一页最后一条 conversation_id） |

**Response `200`：**

```json
{
    "data": [
        {
            "id": "<conversation_id>",
            "name": "对话 1",
            "status": "normal",
            "created_at": 1723536000,
            "updated_at": 1723536100
        }
    ],
    "has_more": false,
    "limit": 20
}
```

---

### 2.5 删除会话

```
DELETE /console/api/agent-apps/{app_id}/conversations/{conversation_id}
```

**Response `204`：** No Content

**错误场景：**

| 场景 | HTTP | code |
|------|------|------|
| `conversation_id` 不存在 | 404 | `not_found` |
| 跨租户访问 | 403 | `forbidden` |
| 会话有进行中 task | 409 | `conflict` |

---

### 2.6 获取消息历史

```
GET /console/api/agent-apps/{app_id}/conversations/{conversation_id}/messages
```

**Query Params：**

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `limit` | int | 20 | 每页条数，最大 100 |
| `last_id` | UUID | — | 分页游标（上一页最后一条 message_id） |

**Response `200`：**

```json
{
    "data": [
        {
            "id": "<message_id>",
            "conversation_id": "<conversation_id>",
            "query": "帮我创建一个 hello world 的 Python 文件",
            "answer": "文件已创建完成。",
            "message_files": [],
            "agent_thoughts": [
                {
                    "id": "<thought_id>",
                    "message_id": "<message_id>",
                    "position": 1,
                    "thought": "",
                    "tool": "Write",
                    "tool_input": "{\"path\": \"hello.py\", \"content\": \"print('hello')\"}",
                    "observation": "File written successfully",
                    "created_at": 1723536050
                }
            ],
            "status": "normal",
            "created_at": 1723536000
        }
    ],
    "has_more": false,
    "limit": 20
}
```

**`agent_thoughts` 字段说明：**

| 字段 | 类型 | 说明 |
|------|------|------|
| `position` | int | 同一 message 内的工具调用顺序（从 1 开始） |
| `tool` | string | 工具名，如 `Write`、`Bash`、`Read` |
| `tool_input` | string (JSON) | 工具入参 JSON 字符串 |
| `observation` | string | 工具执行结果，**最大 32KB**（超出截断） |

---

## 3. Service API

> 路径前缀: `/v1/agent`
> 调用方: 外部系统（End User，API Key 认证）

### 3.1 发送消息（流式）

```
POST /v1/agent/chat-messages
```

**Request Body：**

```json
{
    "query": "帮我创建一个 hello world 的 Python 文件",
    "conversation_id": "<uuid>",
    "user": "<end_user_identifier>",
    "files": [],
    "response_mode": "streaming"
}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `query` | string | ✅ | 用户输入 |
| `user` | string | ✅ | End User 唯一标识（调用方负责去重） |
| `conversation_id` | UUID \| null | ❌ | 不传则新建 |
| `files` | array | ❌ | MVP 阶段传空数组 |
| `response_mode` | string | ❌ | 固定 `"streaming"` |

**Response `200 text/event-stream`：** 见第 4 节。

---

### 3.2 停止任务

```
POST /v1/agent/chat-messages/{task_id}/stop
```

**Request Body：**

```json
{
    "user": "<end_user_identifier>"
}
```

**Response `200`：**

```json
{
    "result": "success"
}
```

---

### 3.3 获取会话列表

```
GET /v1/agent/conversations
```

**Query Params：**

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `user` | string | — | End User 标识（必填） |
| `limit` | int | 20 | 每页条数 |
| `last_id` | UUID | — | 分页游标 |

**Response `200`：** 结构同 2.4。

---

### 3.4 获取消息历史

```
GET /v1/agent/conversations/{conversation_id}/messages
```

**Query Params：**

| 参数 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `user` | string | — | End User 标识（必填） |
| `limit` | int | 20 | 每页条数 |
| `last_id` | UUID | — | 分页游标 |

**Response `200`：** 结构同 2.6。

---

### 3.5 删除会话

```
DELETE /v1/agent/conversations/{conversation_id}
```

**Request Body：**

```json
{
    "user": "<end_user_identifier>"
}
```

**Response `200`：**

```json
{
    "result": "success"
}
```

---

## 4. SSE 流式事件格式

> 基于 Server-Sent Events 标准（`Content-Type: text/event-stream`）。
> 每条事件格式：`event: <type>\ndata: <json>\n\n`

**获取 `task_id` 的时机：** 流的第一个事件（`message` 或 `tool_call`）的 `data` 中包含 `task_id`，前端需在此时保存，用于后续停止调用。

### 4.1 事件类型总览

| 事件类型 | 触发时机 | 是否终止流 |
|---------|---------|-----------|
| `message` | Agent 输出文本片段 | 否 |
| `tool_call` | Agent 开始调用工具 | 否 |
| `tool_result` | 工具调用完成，返回结果 | 否 |
| `reasoning_chunk` | Agent 思考片段（effort=high 时） | 否 |
| `message_end` | 本轮对话全部完成 | **是** |
| `error` | 发生错误（含用户主动停止） | **是** |

---

### 4.2 `message` — 文本片段

```
event: message
data: {"event": "message", "task_id": "550e8400-...", "id": "<message_id>", "conversation_id": "<conv_id>", "answer": "我来帮你创建", "created_at": 1723536010}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `task_id` | UUID | 任务 ID，用于停止调用 |
| `id` | UUID | Message ID |
| `conversation_id` | UUID | 会话 ID（新建时由首包确定） |
| `answer` | string | 增量文本片段，前端需追加拼接 |
| `created_at` | int | Unix 时间戳（秒） |

---

### 4.3 `tool_call` — 工具调用开始

```
event: tool_call
data: {"event": "tool_call", "task_id": "550e8400-...", "id": "<message_id>", "tool_name": "Write", "tool_input": {"path": "hello.py", "content": "print('hello')"}, "position": 1, "created_at": 1723536020}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `tool_name` | string | 工具名，如 `Write`、`Bash`、`Read`、`Grep` |
| `tool_input` | object | 工具入参（原始 JSON object，非字符串） |
| `position` | int | 同一 message 内第几次工具调用（从 1 开始） |

---

### 4.4 `tool_result` — 工具执行结果

```
event: tool_result
data: {"event": "tool_result", "task_id": "550e8400-...", "id": "<message_id>", "tool_name": "Write", "observation": "File written successfully", "position": 1, "created_at": 1723536025}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `observation` | string | 工具执行结果，**最大 32KB**（超出截断，末尾附 `...[truncated]`） |
| `position` | int | 与 `tool_call` 的 `position` 对应 |

---

### 4.5 `reasoning_chunk` — Agent 思考片段

```
event: reasoning_chunk
data: {"event": "reasoning_chunk", "task_id": "550e8400-...", "data": {"message_id": "<message_id>", "reasoning": "用户想要一个 Python hello world 文件。", "is_final": false}}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `data.reasoning` | string | 思考内容增量片段，前端追加拼接 |
| `data.is_final` | bool | `true` 表示本次思考结束，前端关闭折叠面板计时器 |

**前端处理：** `handleStream` 已有 `onReasoning` 回调，渲染到 `ReasoningPanel`（"Thinking · Xs" 折叠面板，思考中自动展开，`is_final=true` 后收起）。**无需新组件。**

**注：** 仅在 `AgentSoulSdkConfig.effort` 为 `"high"` 且 SDK 返回 thinking 内容时出现，非必然事件。SDK 原始事件名为 `thinking`，Worker 的 `EventTranslator` 负责将其翻译为 `reasoning_chunk` 以对齐前端约定。

---

### 4.6 `message_end` — 本轮完成

```
event: message_end
data: {"event": "message_end", "task_id": "550e8400-...", "id": "<message_id>", "conversation_id": "<conv_id>", "metadata": {"usage": {"prompt_tokens": 1234, "completion_tokens": 567, "total_tokens": 1801}, "retriever_resources": []}}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `metadata.usage.prompt_tokens` | int | 输入 token 数 |
| `metadata.usage.completion_tokens` | int | 输出 token 数 |
| `metadata.usage.total_tokens` | int | 合计 token 数 |
| `metadata.retriever_resources` | array | MVP 阶段为空数组，预留给知识库引用 |

**此事件到达后前端关闭 SSE 连接。**

---

### 4.7 `error` — 错误或主动停止

```
event: error
data: {"event": "error", "task_id": "550e8400-...", "status": 500, "code": "internal_error", "message": "Agent subprocess crashed"}
```

| `code` | 含义 |
|--------|------|
| `agent_stopped` | 用户主动停止（调用了 `/stop` 接口） |
| `agent_timeout` | Session idle 超时（5 分钟无事件） |
| `budget_exceeded` | 超出 `max_budget_tokens` 限制 |
| `api_key_invalid` | ANTHROPIC_API_KEY 无效或额度耗尽 |
| `subprocess_error` | CLI 进程非正常退出 |
| `internal_error` | Worker 内部未预期错误 |

**此事件到达后前端关闭 SSE 连接。**

---

### 4.8 完整事件序列示例

```
event: message
data: {"event": "message", "task_id": "550e8400-e29b-41d4-a716-446655440000", "id": "msg-001", "conversation_id": "conv-001", "answer": "我来帮你创建", "created_at": 1723536010}

event: reasoning_chunk
data: {"event": "reasoning_chunk", "task_id": "550e8400-...", "data": {"message_id": "msg-001", "reasoning": "用户想要一个 Python hello world 文件。", "is_final": false}}

event: tool_call
data: {"event": "tool_call", "task_id": "550e8400-...", "id": "msg-001", "tool_name": "Write", "tool_input": {"path": "hello.py", "content": "print('hello world')\n"}, "position": 1, "created_at": 1723536020}

event: tool_result
data: {"event": "tool_result", "task_id": "550e8400-...", "id": "msg-001", "tool_name": "Write", "observation": "File written successfully", "position": 1, "created_at": 1723536025}

event: message
data: {"event": "message", "task_id": "550e8400-...", "id": "msg-001", "conversation_id": "conv-001", "answer": "文件 `hello.py` 已创建完成。", "created_at": 1723536030}

event: message_end
data: {"event": "message_end", "task_id": "550e8400-...", "id": "msg-001", "conversation_id": "conv-001", "metadata": {"usage": {"prompt_tokens": 128, "completion_tokens": 64, "total_tokens": 192}, "retriever_resources": []}}
```

---

## 5. 内部数据结构（Flask → Worker 投递）

> 本节不是对外 API，是 Flask 主服务与 Agent Worker 之间通过 Redis List 传递的 Task Payload 格式。前后端实现均不需要感知此结构，仅供 Worker 和 Service 层开发参考。

```json
{
    "task_id": "<uuid>",
    "app_id": "<uuid>",
    "agent_id": "<uuid>",
    "config_snapshot_id": "<uuid>",
    "conversation_id": "<uuid>",
    "message_id": "<uuid>",
    "query": "用户输入文本",
    "resume_session_id": "<sdk-session-id | null>",
    "tenant_id": "<uuid>",
    "user_id": "<uuid>",
    "user_type": "account | end_user",
    "invoke_from": "web_app | service_api",
    "created_at": 1723536000
}
```

**安全约束（ADR: 领域建模不变量 E5）：** `ANTHROPIC_API_KEY` **不得**出现在 TaskPayload 中，Worker 运行时通过 `ProviderManager.get_configurations(tenant_id)` 独立读取（防止 API Key 明文落入 Redis）。

**Redis 相关格式：**

| Key 格式 | 类型 | TTL | 用途 |
|---------|------|-----|------|
| `agent_tasks` | List | — | Flask → Worker 任务队列 |
| `agent:stream:{task_id}` | Stream | 600s | Worker → Flask 事件回传 |
| `generate_task_stopped:{task_id}` | String | 600s | 停止信号 |
| `generate_task_belong:{task_id}` | String | 3600s | 校验 task 归属（user_id） |
| `agent_task_running:{conversation_id}` | String | 3600s | 防同一 Conversation 并发 task |
| `agent_worker:heartbeat:{worker_id}` | String | 60s | Worker 心跳健康检查 |

---

## 6. 约束与边界条件

### 6.1 并发约束

| 约束 | 值 | 配置项 |
|------|---|--------|
| 单 Worker 最大并发 session | 10 | `AGENT_WORKER_CONCURRENCY` |
| 单 App 最大 session | — | MVP 不限，由 Worker 全局 Semaphore 管理 |
| 同一 Conversation 并发 task | **1**（超出返回 409） | 硬约束，不可配置 |

### 6.2 超时约束

| 场景 | 超时 | 处理 |
|------|-----|------|
| Session idle（无事件输出） | 5 分钟 | Worker 推送 `error(agent_timeout)` 并终止 |
| Worker graceful shutdown | 60s | SIGTERM → 等待在飞 task → 超时 SIGKILL |
| CLI 进程停止后等待 | 5s | SIGTERM → 等待 → SIGKILL |

### 6.3 数据截断

| 场景 | 截断限制 | 说明 |
|------|---------|------|
| `tool_result.observation` | 32KB | SSE 推送及 DB 持久化均截断，末尾附 `...[truncated]` |
| `system_prompt` | 128KB | Linux 进程 env 上限，超出使用 `SystemPromptFile` |

### 6.4 多轮对话（Session Resume）

前端无需感知 SDK session 概念，仅需在请求体中传 `conversation_id`：

```
首次对话:    conversation_id = null  → 后端新建 Conversation + SDK 新 session
后续对话:    conversation_id = <id>  → 后端查 AgentRuntimeSession，取 backend_run_id 作为 resume token
```

**Resume 查询逻辑（Service 层内部，对前端透明）：**
```python
AgentRuntimeSession.query.filter_by(
    conversation_id=conversation_id,
    status="ACTIVE"
).order_by(created_at.desc()).first()
```

---

## 7. 断线重连协议

> 对齐现有 RAG 任务流的重连模式（`web/features/new-rag/task-event-observer.tsx`）。

### 7.1 事件 ID 格式

Worker 通过 `redis.xadd` 写入 Redis Stream 时，每条消息获得一个 Stream entry ID（格式 `<毫秒时间戳>-<序号>`，如 `1723536025123-0`）。Flask 的 `stream_topic_events` 在推送 SSE 时需将此 entry ID 透传为 SSE 的 `id` 字段：

```
id: 1723536025123-0
event: message
data: {...}
```

### 7.2 前端保存游标

前端每收到一条 SSE 事件，将 `id` 字段写入 `lastEventId`（对应 `resumeEventIdRef.current`）。SSE 连接意外断开时，发起重连请求，在 HTTP 请求头中携带：

```
last-event-id: 1723536025123-0
```

### 7.3 后端从断点续流

Flask 收到重连请求时，检查 `last-event-id` header：
- 有值：用该值作为 `stream_topic_events` 的 `last_id` 参数（从此 ID 之后回放）
- 无值或首次连接：用 `"0"` 作为 `last_id`（从 Stream 头部开始，含已发布事件）

Redis Stream TTL 为 600s（10 分钟），窗口内的事件均可回放。

### 7.4 重连策略（前端）

对齐 RAG 任务流的指数退避策略：

| 参数 | 值 |
|------|---|
| 初始重连延迟 | 1s |
| 最大重连延迟 | 30s |
| 退避策略 | `delay = min(delay × 2, 30s)` |
| 成功后重置 | delay 归 1s |
| 403 权限错误 | 不重连，显示错误 |

### 7.5 约束

- `message_end` 或 `error` 事件收到后，**不**发起重连（流已正常终止）
- 任务完成后 Stream key 在 10 分钟内仍可回放；超过 TTL 后重连只能收到"流已过期"错误，前端降级为显示"会话已过期，请重新发送"

---

## 8. 开放问题

| # | 问题 | 影响范围 | 优先级 | 状态 |
|---|------|---------|--------|------|
| O-1 | `thinking` 事件的前端渲染方案 | 前端 M4 | P1 | ✅ **已解决**：用 `reasoning_chunk` 事件名对齐现有 `ReasoningPanel`，无需新组件 |
| O-2 | `tool_call.tool_input` 是 object 还是 JSON 字符串 | 前后端均影响 | P0 | ⏳ **待 M1 实测**：CLI 实际输出以实测为准，届时更新本文档 |
| O-3 | `message_end.metadata.retriever_resources` 格式 | Service API M5 | P2 | ⏳ **待 M2**：知识库工具接入后定义 |
| O-4 | SSE 断线重连回放协议 | 前端健壮性 | P2 | ✅ **已解决**：见第 7 节，对齐 RAG 任务流重连模式 |
