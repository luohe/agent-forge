# Claude Agent SDK Client 迁移 — Session 接口与数据契约

> 状态: 已确认 | 日期: 2026-08-18

> 本契约对齐 [App 容器运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md) 与 [压测](../03-TRD/claude-agent-sdk-client-migration-app-runtime-pressure-test.md)。此前基于 Redis List `TaskPayload`、Redis Wakeup/Input/Event Streams、对象存储 SessionStore 的契约已被取代。

## 关联文档

- 架构设计: [App 容器运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- 设计压测: [App 容器运行时压测](../03-TRD/claude-agent-sdk-client-migration-app-runtime-pressure-test.md)
- 后端 TRD: [后端](../03-TRD/claude-agent-sdk-client-migration-backend.md)
- 数据 TRD: [数据与存储](../03-TRD/claude-agent-sdk-client-migration-data.md)
- 前端 TRD: [前端](../03-TRD/claude-agent-sdk-client-migration-frontend.md)
- 集成 TRD: [SDK 与外部集成](../03-TRD/claude-agent-sdk-client-migration-integration.md)
- 基础设施 TRD: [基础设施](../03-TRD/claude-agent-sdk-client-migration-infra.md)

## 1. 契约范围与边界

本契约定义 Agent Console Configure Preview 的容器化 App 运行时。它替代旧 Agent Runtime 的 Redis List `TaskPayload`、CLI stream-json、对象存储 SessionStore 及跨 Worker 恢复。

三段链路：

```text
浏览器 ↔ Console API      # 第 3 节：Preview HTTP/SSE（对外契约）
Console API ↔ Node Agent  # 第 4 节：内网 HTTP（控制面到节点）
Node Agent ↔ Agent Runner # 第 5 节：容器内 HTTP（节点到容器）
```

不在范围：Console Build/Debug、Console app-id Chat、Service API、历史 CLI Conversation/Message/AgentRuntimeSession 迁移、多终端用户对外访问与每用户独立实例、Session 删除/重命名/分享、前端独立文件管理面板。

第一期只做 Preview / 单一使用者，一个 App 共享单一文件空间。

## 2. 标识与命名空间

| 字段 | 所属 | 说明 |
|---|---|---|
| `app_id` | AgentForge | App 主键，路由到绑定 Node，定位本地目录。 |
| `session_id` | AgentForge | 平台生成 UUID，路由与前端 Session 主键；创建时即定。 |
| `sdk_session_id` | Claude SDK | SDK 回传的会话标识，用于 resume/诊断；首条回传后回填，未回传留空；不作路由主键。 |
| `client_message_id` | 浏览器 | 每条消息或 Stop 的 UUID；关联与诊断，不承诺去重。 |
| `run_id` | AgentForge | 一次 Run 的输出阶段标识；多条 mid-turn 消息可共享。 |
| `sequence` | AgentForge | 单 Session 内单调递增输出序号，用于前端去重与旧输出过滤。 |
| `sdk_uuid` | Claude SDK | SDK Message/StreamEvent 的 UUID，用于诊断与去重。 |
| `node_id` | AgentForge | 绑定节点，部署固定。 |
| `generation` | AgentForge | AppInstance 容器代次，丢弃旧容器迟到回写。 |

## 3. Preview HTTP/SSE（浏览器 ↔ Console API）

新建独立 Preview surface，不复用旧 `chat-messages`。以下为示意，最终 OpenAPI 由生成契约固定。

### 3.1 发送消息（返回 SSE）

```text
POST /console/api/agent/{agent_id}/preview/sessions/{session_id}/messages
```

首次可先创建 Session：

```text
POST /console/api/agent/{agent_id}/preview/sessions   # 创建，返回 session_id
```

请求：

```json
{
  "client_message_id": "550e8400-e29b-41d4-a716-446655440000",
  "text": "分析这个文件",
  "files": [
    { "path": "uploads/report.pdf", "name": "report.pdf" }
  ]
}
```

规则：

- Console 登录态、tenant、Agent、App 归属必须匹配；不匹配统一 404。
- `text` UTF-8 字节 ≤ 65536，超限 413；空文本且无文件 422。
- `files[].path` 必须位于 workspace 内，由 Node Agent/Runner 再校验。
- AppInstance 不可用（节点离线/维护）返回 409 `app_instance_unavailable`。
- 响应直接返回 `text/event-stream`（见 3.4），不经 Redis。

### 3.2 Stop

```text
POST /console/api/agent/{agent_id}/preview/sessions/{session_id}/stop
Body: { "client_message_id": "uuid" } → { "accepted": true }
```

Stop 调用 SDK `interrupt()`，drain 到 ResultMessage，Session 保留可继续。

### 3.3 读取 Session

```text
GET  /console/api/agent/{agent_id}/preview/sessions                  # list_sessions 投影
GET  /console/api/agent/{agent_id}/preview/sessions/{session_id}     # 单 Session + messages
```

`GET /preview/sessions` 返回：

```json
[ { "session_id": "...", "sdk_session_id": "...", "title": "...", "updated_at": 0 } ]
```

`GET /preview/sessions/{session_id}` 返回 App 实例状态 + `SessionMessageView[]`：

```json
{
  "session_id": "...",
  "sdk_session_id": "...",
  "instance_status": "ready|running|initializing|unavailable|maintenance",
  "messages": []
}
```

错误码：

| code | HTTP | 含义 |
|---|---:|---|
| `app_instance_unavailable` | 409 | 绑定节点/容器不可用，稍后重试。 |
| `app_instance_maintenance` | 409 | 超配额维护模式，仅可删文件。 |
| `session_incompatible` | 409 | SDK/会话版本不兼容。 |
| `access_revoked` | 404 | tenant/owner/Agent 访问失效或不匹配。 |

### 3.4 SSE 契约

沿用 Dify 单行 `data: {json}\n\n`，不使用 SSE `event:` 行。每 15 秒发送 `: ping` 注释心跳。

公共字段：`session_id`、`sdk_session_id`、`run_id`、`sequence`、`sdk_uuid`。

事件：

```text
message_accepted   # 首事件，消息已入队
message            # answer 文本增量（只来自 StreamEvent text_delta）
agent_thought      # 工具调用/结果，关联键 tool_use_id
message_end        # 当前 Run 成功结束（usage/model/stop_reason 等 metadata），Session 不结束
error              # 失败或中性 Stop（agent_stopped，status=499）
```

- `answer` 为增量，非累计；完整 AssistantMessage.TextBlock 与 ResultMessage.result 不重复追加。
- 浏览器断开不 interrupt，Run 继续；重连后调 `GET /preview/sessions/{session_id}` 恢复历史，不做断点续传。
- 每个 Run 的实时事件只绑定发起该消息的 SSE。

### 3.5 文件上传

```text
POST /console/api/agent/{agent_id}/preview/sessions/files    # 或 App 级上传端点
```

- Console API 校验后流式代理到绑定 Node Agent；不经 Dify Storage/OSS。
- 节点不可用返回 409 `app_instance_unavailable`。
- 单文件 ≤ 10 MB，单次 ≤ 10 个，不限扩展名。
- 写入 `workspace/uploads/{安全原文件名}`，重名追加 `-v1`、`-v2`，权限 0755。
- 返回：`{ "path": "uploads/report.pdf", "name": "report.pdf", "size": 12345 }`。

## 4. Console API ↔ Node Agent（内网 HTTP）

- 内网 HTTP，第一期无应用层认证，靠网络层限定仅控制面 IP 可访问；Node Agent 端口不暴露公网。
- Console API 传递已校验的最小上下文（app_id、session_id、node 定位）。
- Node Agent 负责：容器生命周期（创建/自检/启停/删除）、路径与容器归属校验、SSE/上传流式代理、心跳与资源上报。
- 典型端点（示意）：

```text
POST /nodes/apps/{app_id}/ensure         # 确保容器就绪（冷启动重建）
POST /nodes/apps/{app_id}/sessions/{session_id}/messages   # 代理到 Runner，透传 SSE
POST /nodes/apps/{app_id}/sessions/{session_id}/stop
GET  /nodes/apps/{app_id}/sessions
GET  /nodes/apps/{app_id}/sessions/{session_id}/messages
POST /nodes/apps/{app_id}/files          # 上传写入 workspace/uploads
GET  /nodes/apps/{app_id}/files          # 文件列表/下载（不依赖容器）
DELETE /nodes/apps/{app_id}/files        # 删除（含维护模式）
```

## 5. Node Agent ↔ Agent Runner（容器内 HTTP）

容器内 :8080，随机绑定宿主 127.0.0.1，per-container 随机 Bearer Token。Runner 只服务本容器 app_id。

```text
GET  /health
POST /sessions/{session_id}/messages     # 入队并返回 SSE，首事件 message_accepted
POST /sessions/{session_id}/stop         # interrupt 当前 Run → { "accepted": true }
POST /drain                               # app 级：优雅 drain 全 session 在途 Run（重建前）→ { "drained": n }
GET  /sessions                            # list_sessions 投影
GET  /sessions/{session_id}/messages      # get_session_messages 投影 → SessionMessageView[]
POST /sessions/{session_id}/close         # disconnect Client，不删文件 → { "closed": true }
```

- 文件管理不经 Runner，由 Node Agent 直读写宿主机目录。
- 消息 SSE 与第 3.4 节事件同构，Node Agent 原样转发。
- `POST /drain`（app 级）：保存配置触发容器重建前，Node Agent `/recreate` 在 `destroy` 前 best-effort 调用它，优雅 interrupt 全部在途 Run 并 drain 到 `agent_stopped` 终态（5s 封顶），使前端在既有 events 长连收到中性停止而非流被硬切。best-effort——超时/不可达照常 destroy；用 `self_check` 解析端点，绝不冷启动正被销毁的容器。

## 6. SessionMessageView

前端与投影统一使用，不复用旧 MessageDetailResponse，不从旧 Message 表重建正文：

```json
{
  "id": "sdk_uuid 或平台消息 id",
  "role": "user | assistant",
  "content": "文本",
  "created_at": 0,
  "run_id": "可空",
  "tool_events": []
}
```

正文来源为 Claude SDK `get_session_messages` 投影；平台不解析私有会话文件格式。

## 7. AppInstance 数据契约摘要

长期 PostgreSQL 只保存实例元数据（详见 data TRD）：

```text
agent_app_instances:
  id, app_id(唯一), tenant_id, node_id, status, generation,
  container_id, local_data_path, created_at, updated_at

nodes:
  node_id, internal_url, status, created_at, updated_at
```

心跳、磁盘水位、活跃计数、last_active_at、runtime_url 等易变字段写 Redis，不入主表。不保存 Session 正文、Provider Key、内部 Token。
