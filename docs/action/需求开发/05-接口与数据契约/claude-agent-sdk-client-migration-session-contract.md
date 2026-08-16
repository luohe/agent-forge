# Claude Agent SDK Client 迁移 — Session 接口与数据契约

> 状态: 草稿 | 日期: 2026-08-16

## 关联文档

- PRD: [Claude Agent SDK Client 迁移](../02-PRD/claude-agent-sdk-client-migration/prd.md)
- 架构设计: [Claude Agent SDK Client 迁移架构设计](../04-架构设计/claude-agent-sdk-client-migration-architecture.md)
- 架构决策: [Claude Agent SDK Client 迁移架构决策](../10-决策记录/claude-agent-sdk-client-migration-architecture-decisions.md)
- 后端 TRD: [后端](../03-TRD/claude-agent-sdk-client-migration-backend.md)
- 数据 TRD: [数据与存储](../03-TRD/claude-agent-sdk-client-migration-data.md)
- 前端 TRD: [前端](../03-TRD/claude-agent-sdk-client-migration-frontend.md)
- 集成 TRD: [SDK 与外部集成](../03-TRD/claude-agent-sdk-client-migration-integration.md)
- 基础设施 TRD: [基础设施](../03-TRD/claude-agent-sdk-client-migration-infra.md)

## 1. 契约范围与兼容边界

本契约只定义 Agent Console Configure Preview 的 Claude Agent SDK Session Runtime。它替代旧 Agent Runtime 的 Redis List `TaskPayload`、CLI stream-json 和按 Message 持久化完整正文的做法。

不在本契约范围：

- Console Build/Debug；
- Console app-id Agent Chat；
- Service API；
- 历史 CLI Conversation/Message/AgentRuntimeSession 的迁移；
- 工具、MCP、Skills、Agents、Plugins 和背景 Agent Task 的用户界面；
- Session 列表、标题编辑、删除、TTL 管理、分享和分支。

新 Session 入口应使用 Preview 独立 surface，不得让已有 Service API 或 Build/Debug 因共享后端代码被静默切换。

## 2. 标识与命名空间

| 字段 | 所属 | 说明 |
|---|---|---|
| `session_id` | AgentForge | `AgentSession.id`，权限、存储前缀和前端刷新主键。 |
| `sdk_session_id` | Claude SDK | SDK/Claude Code 的 session 标识；不可替代 `session_id`。 |
| `client_message_id` | 浏览器 | 每次用户消息或 Stop 生成的 UUID；文本 MVP 只用于关联和诊断，不承诺去重。 |
| `run_id` | AgentForge 在线运行 | 从 SDK 开始处理到对应 Result 的输出阶段标识；多条 mid-turn 用户消息可共享同一 run。 |
| `sequence` | AgentForge Event Stream | 单个 Session 内单调递增输出序号，用于前端去重与旧输出过滤。 |
| `sdk_uuid` | Claude SDK | SDK Message/StreamEvent 的 UUID；用于诊断和 Session Reader 去重。 |
| `owner_generation` | AgentForge | Session Runner 接管代次；旧 generation 的迟到输出必须丢弃。 |
| `background_task_id` | Claude SDK | 后续 SDK 背景任务 ID；不得占用顶层 `task_id`。 |

过渡兼容字段：当前通用 Dify parser 使用 `task_id`、`conversation_id`、`id`。Preview Session Runtime 可以临时提供：

```text
task_id         = run_id
conversation_id = session_id
id              = sdk_uuid 或当前输出消息 ID
```

新代码必须优先使用 `session_id`、`run_id`、`sequence`。过渡字段的移除必须在前端 parser 完成 Session envelope 支持后单独发布。

## 3. HTTP API

### 3.1 发送 Preview 消息

```text
POST /console/api/agent/{agent_id}/preview/sessions/{session_id}/messages
```

首次发送可由后端创建 Session；具体可采用以下之一，最终 OpenAPI 必须固定一种：

```text
POST /console/api/agent/{agent_id}/preview/sessions
POST /console/api/agent/{agent_id}/preview/sessions/{session_id}/messages
```

请求：

```json
{
  "client_message_id": "550e8400-e29b-41d4-a716-446655440000",
  "text": "继续分析权限模块",
  "file_ids": []
}
```

规则：

- 当前 Console 登录态、tenant、Agent、Session owner 必须匹配；不匹配统一返回 404；
- `text` 以 UTF-8 字节计最大 65536；超限返回 HTTP 413；
- 空文本且没有文件引用返回 HTTP 422；
- `file_ids` 中每个文件必须属于当前 tenant、owner、Agent 和 Session 许可范围；
- 消息接受后原子写入 Session Input Stream 与 Wakeup Stream；
- 文本 MVP 接受客户端重试造成的偶发重复；
- HTTP 成功不表示 Claude 已经完成，只表示输入命令已被接受。

响应：

```json
{
  "session_id": "agentforge-session-uuid",
  "client_message_id": "550e8400-e29b-41d4-a716-446655440000",
  "input_sequence": 12,
  "stream_url": "/console/api/agent/{agent_id}/preview/sessions/{session_id}/events"
}
```

### 3.2 Stop 当前运行

```text
POST /console/api/agent/{agent_id}/preview/sessions/{session_id}/stop
```

请求：

```json
{
  "client_message_id": "550e8400-e29b-41d4-a716-446655440001"
}
```

后端将 Stop 命令按输入序列写入同一 Input Stream。成功接受后返回：

```json
{
  "session_id": "agentforge-session-uuid",
  "accepted": true
}
```

Stop 不删除 Session、不清空 Transcript、不取消 Stop 后的用户输入。Runner 收到 Stop 后调用 SDK `interrupt()`，静默 drain 当前运行旧输出，最终在 SSE 发布 `error(code=agent_stopped, status=499)`。

### 3.3 读取 Preview Session

```text
GET /console/api/agent/{agent_id}/preview/sessions/{session_id}
```

响应：

```json
{
  "session_id": "agentforge-session-uuid",
  "title": "分析权限模块",
  "status": "idle",
  "sdk_session_id": "sdk-session-id",
  "current_model": "claude-sonnet-5",
  "messages": [],
  "pending_inputs": []
}
```

`messages` 来自 Shared Session Store 经过后端转换的 Preview Message View；`pending_inputs` 来自尚未确认并尚未进入 SDK Transcript 的 Input Stream。服务端合并并去重后可直接返回单一 `messages` 数组，前端不需要了解私有 Transcript 格式。

错误：

| code | HTTP | 含义 |
|---|---:|---|
| `session_deleted` | 410 | Session 被删除。 |
| `session_expired` | 410 | Session 已过期。 |
| `session_store_unavailable` | 503 | Shared Session Store 不可用。 |
| `session_incompatible` | 409 | SDK/Transcript 版本不兼容。 |
| `session_access_revoked` | 404 | owner/tenant/Agent 访问已失效。 |

### 3.4 Restart Preview

```text
POST /console/api/agent/{agent_id}/preview/sessions/{session_id}/restart
```

Restart 创建新的 AgentForge Session。旧 Session 保留，不在本期提供列表或删除 UI。新 Session 使用当前 active config；旧 Session 同样会在下一次运行时读取当前 active config。

## 4. Redis 输入与唤醒契约

### 4.1 Wakeup Stream

```text
key: agent:session:wakeup:v1
group: agent-session-workers-v1
```

字段：

```json
{
  "contract_version": "1",
  "session_id": "agentforge-session-uuid",
  "created_at": 1786850000
}
```

Wakeup 允许重复。它不携带正文、file ref、tenant、模型、凭证或 SDK Session ID。

### 4.2 Input Stream

```text
key: agent:session:input:{session_id}
```

普通消息：

```json
{
  "contract_version": "1",
  "sequence": 12,
  "type": "user_message",
  "client_message_id": "uuid",
  "text": "继续分析权限模块",
  "files": []
}
```

带文件消息：

```json
{
  "contract_version": "1",
  "sequence": 13,
  "type": "user_message",
  "client_message_id": "uuid",
  "text": "分析这个文件",
  "files": [
    {
      "type": "document",
      "transfer_method": "local_file",
      "upload_file_id": "dify-upload-id",
      "name": "report.pdf",
      "workspace_path": "uploads/report.pdf"
    }
  ]
}
```

`files` 字段规则：

- 文件通过现有 Dify 文件上传 API 上传，目标路径为 Agent Workspace；
- `workspace_path` 是文件相对于 Workspace（cwd）的路径；
- Session Runner 在将消息交给 SDK 前，自动将 `files` 中的路径注入消息文本尾部，使 Claude 知道文件位置后通过内置 Read 工具自行读取；
- 平台不需要自行把文件内容传给 SDK；Claude 通过 Read/Grep/Glob 访问 Workspace 内所有文件；
- `transfer_method`、`upload_file_id`、`name` 沿用现有 Dify 文件上传协议，保持前端兼容。

Stop：

```json
{
  "contract_version": "1",
  "sequence": 14,
  "type": "stop",
  "client_message_id": "uuid"
}
```

Input 和 Wakeup 必须通过 Lua 或 Redis transaction 原子写入。Runner 成功将 Input 交给 SDK 输入流后 XACK。重复 delivery 本期允许；Bash/MCP/外部副作用启用前必须升级为严格幂等。

## 5. SSE 契约

SSE 仍使用当前 Dify 单行：

```text
data: {"event":"...", ...}\n\n
```

不使用 SSE `event:` 行。所有新事件共享：

```json
{
  "contract_version": "1",
  "session_id": "agentforge-session-uuid",
  "sdk_session_id": "sdk-session-id",
  "run_id": "agentforge-run-id",
  "owner_generation": 4,
  "sequence": 18,
  "sdk_uuid": "sdk-message-uuid"
}
```

### 5.1 文本增量

```json
{
  "event": "message",
  "contract_version": "1",
  "session_id": "...",
  "sdk_session_id": "...",
  "run_id": "...",
  "owner_generation": 4,
  "sequence": 18,
  "sdk_uuid": "...",
  "task_id": "...",
  "conversation_id": "...",
  "id": "...",
  "answer": "新增文本"
}
```

`answer` 是增量，不是累计全文。正文只从 `StreamEvent` text delta 输出；完整 AssistantMessage.TextBlock 和 ResultMessage.result 不得重复追加。

### 5.2 当前 Run 成功结束

```json
{
  "event": "message_end",
  "contract_version": "1",
  "session_id": "...",
  "sdk_session_id": "...",
  "run_id": "...",
  "owner_generation": 4,
  "sequence": 19,
  "sdk_uuid": "...",
  "task_id": "...",
  "conversation_id": "...",
  "id": "...",
  "metadata": {
    "usage": {
      "prompt_tokens": 100,
      "completion_tokens": 50,
      "total_tokens": 150,
      "cache_creation_input_tokens": 0,
      "cache_read_input_tokens": 0
    },
    "model": "claude-sonnet-5",
    "stop_reason": "end_turn",
    "terminal_reason": "completed",
    "duration_ms": 1200,
    "duration_api_ms": 900,
    "num_turns": 2,
    "total_cost_usd": 0.01,
    "model_usage": {}
  }
}
```

`message_end` 只表示当前 Claude Run 结束。Session 仍可继续接收输入。

### 5.3 错误和中性 Stop

```json
{
  "event": "error",
  "contract_version": "1",
  "session_id": "...",
  "sdk_session_id": "...",
  "run_id": "...",
  "owner_generation": 4,
  "sequence": 20,
  "task_id": "...",
  "conversation_id": "...",
  "message_id": "...",
  "status": 500,
  "code": "runtime_call_failed",
  "message": "Agent 运行失败，请稍后重试。",
  "diagnostic_code": "diag_xxx",
  "terminal_reason": "api_error"
}
```

用户 Stop：

```json
{
  "event": "error",
  "status": 499,
  "code": "agent_stopped",
  "terminal_reason": "aborted_streaming"
}
```

`agent_stopped` 是中性停止，前端保留已展示文本且不显示失败 toast。

### 5.4 后续事件预留

| SDK 内容 | 未来 Dify 事件 |
|---|---|
| ThinkingBlock | `reasoning_chunk` |
| ToolUseBlock / ToolResultBlock | `agent_thought`，关联键为 tool_use_id |
| Background Task lifecycle | `agent_log`，SDK task ID 命名为 `background_task_id` |
| RateLimitEvent | `rate_limit` 或 `agent_log` |
| ConversationResetMessage | `conversation_reset` |

`tool_call/tool_result` 不作为新契约，因为当前 Preview parser 没有消费分支。

## 6. 存储布局

### Workspace（工作目录 = cwd）

```text
workspaces/{app_id}/
├── CLAUDE.md
├── .claude/skills/rules/agents/commands/
├── 项目文件
└── 用户上传文件
```

- 跨 Session 共享；
- 通过 `ClaudeAgentOptions.cwd` 指定；
- Skills/Rules/Agents 等配置文件放在此处，由 SDK `setting_sources=["project"]` 加载；
- 用户上传附件存入 Workspace；
- 生命周期绑定 App；
- Session 删除不影响 Workspace。

### SessionStore（SDK Transcript 镜像）

```text
agent-sessions/v1/
  tenant-{tenant_id}/
    owner-{owner_type}-{owner_id}/
      agent-{agent_id}/
        sdk-project-{project_key_hash}/
          session-{sdk_session_id}/
            main entries
            subkeys/{encoded-subagent-subpath} entries
```

- DifySessionStore 实现 SDK `SessionStore` 接口；
- `SessionKey` 包含 `project_key + session_id + 可选 subpath`；
- `project_key` 由服务端基于 tenant + agent + app 稳定生成（精确规则由 Contract Probe 确认）；
- 子 Agent Transcript 作为 `subpath` subkey 保存和恢复；
- 所有 entries 是 opaque JSON-safe 对象，业务代码不得解析；
- `session_store_flush="batched"`，接受少量尾帧损失；
- Resume 时 SDK 调用 `load(key)` 和 `list_subkeys(key)` 自动恢复。

### 安全与隔离

- Storage prefix 仅由服务端生成；
- `session_id`、`project_key` 或 object key 不是授权依据；
- 每次 Storage read/write/delete 前重新校验 tenant/owner/Agent/App owner chain；
- SessionStore 不保存 Provider 明文凭证；
- 本地开发复用 Dify Local/OpenDAL 持久卷；
- 生产多 Worker 必须使用所有 Worker 可共享的 Dify Storage 后端。

## 7. AgentSession 数据契约摘要

长期 PostgreSQL 只保存一 Session 一条元数据：

```text
id, sdk_session_id, tenant_id, owner_type, owner_id, agent_id, app_id,
title, storage_prefix, status, runtime_owner, owner_generation,
owner_heartbeat_at, last_input_sequence, last_output_sequence,
current_model, last_config_snapshot_id, last_error_category,
diagnostic_code, created_at, updated_at, last_active_at, expires_at, deleted_at
```

不保存完整 prompt、answer、工具结果、文件内容、内容哈希或 per-turn 执行记录。完整对话由 Shared Session Store 保存。
