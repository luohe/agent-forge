# Agent SDK MVP — 接口与数据契约

> 状态: 已废弃 | 日期: 2026-09-02
>
> **本文档属 agent-sdk-mvp 旧方案（Claude session 走数据库 + 全局 Worker + CLI subprocess），已于 2026-09-02 整族废弃归档。** 设计方向已被 app-runtime 容器化方案取代；但对应旧运行时代码（`api/core/agent_sdk/worker.py`、`adapter.py`、`event_translator.py` 等）仍部分存在于仓库且仍是主聊天链路，退役见活跃需求 [remove-legacy-agent-runtime](../../01-需求池/remove-legacy-agent-runtime.md)。取代方案见活跃目录 `04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md`，本族索引见 [README](./README.md)。
>
> （原状态行：状态: 已完成 | 日期: 2026-08-14）

## 关联文档

- 总体规划: [roadmap](../../00-总体规划/roadmap.md)
- PRD: [agent-sdk-mvp](./02-PRD-agent-sdk-mvp.md)
- TRD: [agent-sdk-mvp](./03-TRD-agent-sdk-mvp.md)
- 任务拆解: [agent-sdk-mvp](./07-agent-sdk-mvp.md)
- 测试验收: [agent-sdk-mvp](./08-agent-sdk-mvp.md)

## 1. 契约范围

本文件收口 Agent SDK MVP 已实现的最小接口与数据契约。当前实现复用 Dify 现有 `App`、`Agent`、`AgentConfigSnapshot`、`Conversation`、`Message`、`MessageAgentThought`、`AgentRuntimeSession` 模型，不新增独立 Agent Session 表。

## 2. API 契约

### 2.1 创建 Agent App

复用 Console 应用创建接口：

| 方法 | 路径 | 关键字段 | 说明 |
|---|---|---|---|
| `POST` | `/console/api/apps` | `mode: "agent"` | 创建 Agent App，并创建 bound `Agent`、初始 `AgentConfigSnapshot` 与 app workspace。 |

### 2.2 Console Agent Chat

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/console/api/agent-apps/{app_id}/chat-messages` | 发送消息，返回 SSE。 |
| `POST` | `/console/api/agent-apps/{app_id}/chat-messages/{task_id}/stop` | 中断指定 task。 |
| `GET` | `/console/api/agent-apps/{app_id}/conversations` | 获取当前用户在该 Agent App 下的会话列表。 |
| `GET` | `/console/api/agent-apps/{app_id}/conversations/{conversation_id}/messages` | 获取会话消息历史。 |
| `DELETE` | `/console/api/agent-apps/{app_id}/conversations/{conversation_id}` | 删除当前用户在该 Agent App 下的会话。 |

### 2.3 Service Agent Chat

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/v1/agent/chat-messages` | 通过 API Key 发送消息，返回 SSE。 |
| `POST` | `/v1/agent/chat-messages/{task_id}/stop` | 中断指定 task。 |
| `GET` | `/v1/agent/conversations` | 获取 API Key 绑定 Agent App 的会话列表。 |
| `GET` | `/v1/agent/conversations/{conversation_id}/messages` | 获取会话消息历史。 |
| `DELETE` | `/v1/agent/conversations/{conversation_id}` | 删除会话。 |

### 2.4 发送消息请求体

```json
{
  "query": "创建 hello.txt，内容为 hello agent",
  "conversation_id": "uuid，可选",
  "files": []
}
```

### 2.5 SSE 事件

| event | data 关键字段 | 契约 |
|---|---|---|
| `message` | `content`, `task_id` | Agent 文本增量或片段。 |
| `tool_call` | `tool_name`, `tool_input`, `task_id` | `tool_input` 对外固定为 object。 |
| `tool_result` | `tool_name`, `output`, `task_id` | `output` 推送前按 32KB 截断。 |
| `thinking` | `content`, `task_id` | Agent reasoning/thinking 片段。 |
| `error` | `message`, `code`, `task_id` | stop 场景使用 `code=agent_stopped`。 |
| `message_end` | `task_id`, `usage`, `metadata` | 终止事件；`metadata.retriever_resources` 在 MVP 中为 `[]`。 |

### 2.6 消息历史响应中的 Agent Thought

消息历史包含工具调用摘要：

| 字段 | 类型 | 说明 |
|---|---|---|
| `position` | integer | 工具调用顺序。 |
| `tool` | string | 工具名。 |
| `tool_input` | object/string | DB 中复用 `MessageAgentThought.tool_input` 字符串存储，API 展示层按既有模型返回。 |
| `observation` | string | 工具结果，持久化前按 32KB 截断。 |
| `created_at` | integer | Unix timestamp。 |

## 3. 数据契约

### 3.1 Redis TaskPayload

Worker 消费的 task payload 不允许包含明文 Anthropic API key：

```json
{
  "task_id": "uuid-or-client-task-id",
  "app_id": "uuid",
  "agent_id": "uuid",
  "config_snapshot_id": "uuid",
  "conversation_id": "uuid",
  "message_id": "uuid",
  "query": "用户输入文本",
  "resume_session_id": "sdk-session-id 或 null",
  "tenant_id": "uuid",
  "user_id": "uuid",
  "user_type": "account 或 end_user"
}
```

### 3.2 AgentRuntimeSession

| 字段 | 用途 |
|---|---|
| `backend_run_id` | Claude SDK session id，用作后续 `resume_session_id`。 |
| `session_snapshot` | SDK session 状态快照。 |
| `owner_type` | conversation 级运行时 session。 |
| `conversation_id` | 绑定现有会话。 |
| `agent_config_snapshot_id` | 绑定创建消息时使用的配置快照。 |
| `status` | active/cleaned 等既有状态。 |

## 4. Open Questions / 收口状态

| ID | 问题 | 影响面 | 优先级 | 当前结论 |
|---|---|---|---|---|
| O-2 | `tool_call.tool_input` 是 object 还是 JSON 字符串 | 前后端均影响 | P0 | ⚠️ **部分收口**：单元测试已覆盖 object / JSON string 输入并验证 Worker `EventTranslator` 会规范化为 object；SSE 契约按第 2.5 节固定返回 object。尚未执行真实 M1 CLI fixture observation，不能声明已由真实 CLI 输出验证。 |
| O-3 | `message_end.metadata.retriever_resources` 字段结构 | 知识库工具、前端引用展示 | P1 | MVP 固定返回空数组；知识库工具接入后再定义文档名、片段、score、dataset_id 等字段。 |

## 5. 验证记录

- 2026-08-14：`uv run --project api --dev pytest api/tests/unit_tests/core/agent_sdk api/tests/unit_tests/services/test_agent_app_service.py api/tests/unit_tests/services/test_app_service_agent_creation.py api/tests/unit_tests/controllers/console/test_agent_app_chat.py api/tests/unit_tests/controllers/service_api/test_agent_chat.py -v` 通过，覆盖 O-2 的 object / JSON string 单元级规范化、SSE 分发、stop、session persistence、跨 app/user scope 校验；尚未执行真实 M1 CLI fixture observation。
- 2026-08-14：前端测试与前端 type-check 因本机 Node.js v16.20.2 低于 pnpm 要求的 v18.12 未运行成功。
- 2026-08-14：`make type-check` 失败，包含既有无关 TS/type 错误与当前 Agent SDK typing 待收口项；详见测试验收文档。
