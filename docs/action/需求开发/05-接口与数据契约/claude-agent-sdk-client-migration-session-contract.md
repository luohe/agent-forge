# Claude Agent SDK Client 迁移 — Session 接口与数据契约

> 状态: 已完成 | 日期: 2026-09-06

> 口径说明：本文以“当前实现 / 目标约束 / 历史设计快照”分层记录。未明确标为当前实现的设计项，不得据此宣称已落地；当前事实以 `api/core/agent_sdk/`、Console API 与 agent-v2 Preview 前端代码为准。

> 本契约对齐 [App 容器运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md) 与 [压测](../03-TRD/claude-agent-sdk-client-migration-app-runtime-pressure-test.md)。此前基于 Redis List `TaskPayload`、Redis Wakeup/Input/Event Streams、对象存储 SessionStore 的契约已被取代。
>
> **后续需求状态（2026-09-20）**：[Agent Session 管理](../01-需求池/agent-session-management.md) 已正式立项，当前为“已确认、待实施”。其 [ADR](../10-决策记录/agent-session-management-decisions.md) 确认 Claude Transcript 是全项目唯一消息源，禁止 SessionStore、PostgreSQL fallback、旧 `Conversation` / `Message` 副本或其他消息恢复副本；MVP 平台 Session ID 与 Claude SDK Session ID 使用同一 ID，不做解耦。分组与物理删除属于该新需求，不构成本迁移契约的已完成事实。

## 关联文档

- 架构设计: [App 容器运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- 设计压测: [App 容器运行时压测](../03-TRD/claude-agent-sdk-client-migration-app-runtime-pressure-test.md)
- 后端 TRD: [后端](../03-TRD/claude-agent-sdk-client-migration-backend.md)
- 数据 TRD: [数据与存储](../03-TRD/claude-agent-sdk-client-migration-data.md)
- 前端 TRD: [前端](../03-TRD/claude-agent-sdk-client-migration-frontend.md)
- 集成 TRD: [SDK 与外部集成](../03-TRD/claude-agent-sdk-client-migration-integration.md)
- 基础设施 TRD: [基础设施](../03-TRD/claude-agent-sdk-client-migration-infra.md)
- 已正式立项的管理需求: [Agent Session 管理](../01-需求池/agent-session-management.md)
- 新管理契约: [Agent Session 管理 API 与数据契约](./agent-session-management-api.md)
- 新管理决策（取代旧 SessionStore/PG fallback 方向）: [Agent Session 管理决策记录](../10-决策记录/agent-session-management-decisions.md)

## 1. 契约范围与边界

本契约定义 Agent Console Configure Preview 的容器化 App 运行时。它替代旧 Agent Runtime 的 Redis List `TaskPayload`、CLI stream-json、对象存储 SessionStore 及跨 Worker 恢复。旧 SessionStore 接口、materialization 与 fallback 验证仅为历史项，已由新 Session 管理 ADR 取代，不再是当前或目标契约。

三段链路：

```text
浏览器 ↔ Console API      # 第 3 节：Preview HTTP/SSE（对外契约）
Console API ↔ Node Agent  # 第 4 节：内网 HTTP（控制面到节点）
Node Agent ↔ Agent Runner # 第 5 节：容器内 HTTP（节点到容器）
```

不在范围：Console Build/Debug、Console app-id Chat、Service API、历史 CLI Conversation/Message/AgentRuntimeSession 迁移、多终端用户对外访问与每用户独立实例、Session 重命名/分组/归档恢复/物理删除/分享、前端独立文件管理面板。分组与物理删除已纳入新立项的 Agent Session 管理需求，当前待实施，不得标记为本迁移已完成。

第一期只做 Preview / 单一使用者，一个 App 共享单一文件空间。

## 2. 标识与命名空间

| 字段 | 所属 | 说明 |
|---|---|---|
| `app_id` | AgentForge | App 主键，路由到绑定 Node，定位本地目录。 |
| `session_id` | AgentForge / Claude SDK | 平台生成 UUID，路由与前端 Session 主键；**当前实现与 Session 管理 MVP 均把同一个值用于 SDK 新会话 `session_id`、后续 `resume` 和 Transcript 定位，即平台 ID = SDK ID，MVP 不解耦、不建立映射层**。 |
| `sdk_session_id` | 事件诊断字段 | SDK 消息可回传该值供在线诊断；当前不持久化，也不进入 Session list/detail，更不构成第二身份。平台 `session_id` 是 create/resume 使用的唯一会话标识。 |
| `client_message_id` | 浏览器 | 每条消息或 Stop 的 UUID；关联与诊断，不承诺去重。 |
| `run_id` | AgentForge | 一次 Run 的输出阶段标识；多条 mid-turn 消息可共享。 |
| `sequence` | AgentForge | **当前仅为 Runner 进程内 actor epoch 的局部递增值**；Client/actor 重建后可重置，不是持久游标、全 Session 顺序或 replay offset。 |
| `sdk_uuid` | Claude SDK | SDK Message/StreamEvent 的 UUID，用于诊断；不能替代持久 replay 游标。 |
| `node_id` | AgentForge | 绑定节点，部署固定。 |
| `generation` | 目标态 AppInstance 字段 | 原设计用于容器代次 fencing；**当前未实现 generation fencing**，不得据此假设迟到回写会被拦截。 |

## 3. Preview HTTP/SSE（浏览器 ↔ Console API）

新建独立 Preview surface，不复用旧 `chat-messages`。以下为示意，最终 OpenAPI 由生成契约固定。

### 3.1 发送消息（当前返回 JSON ACK）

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
  "session_revision": "7",
  "text": "分析这个文件",
  "files": [
    { "path": "uploads/report.pdf", "name": "report.pdf" }
  ]
}
```

规则：

- Console 登录态、tenant、Agent、App 归属必须匹配；不匹配统一 404。
- Session Catalog 上线后，`session_revision` 为必填 opaque revision；服务端在向 Runtime 投递前以它执行 `active + idle → running` CAS。旧客户端兼容只存在于灰度窗口，切换门禁及下线时点由 [Agent Session 管理发布方案](../09-发布运维/agent-session-management.md) 定义。
- `text` UTF-8 字节 ≤ 65536，超限 413；空文本且无文件 422。
- 请求模型仍接收 `files`，但**当前 Console → Node → Runner → runtime 调用链没有把附件传入 SDK runtime**；上传成功不等于 Agent 本轮可读取附件。附件注入是目标态缺口。
- AppInstance 不可用（节点离线/维护）返回 409 `app_instance_unavailable`。
- **当前响应为 JSON ACK**（消息已被接受/入队），不承载流式事件；实时事件由独立 `GET .../events` Session SSE 通道提供。POST 与 GET 分离，不经 Redis。
- **当前权限态**：runtime 使用 `bypassPermissions`，并将同一工具集合同时传入 `tools` 与 `allowed_tools`；当前没有可用的 HITL 审批契约。目标态必须把 `tools` 定义为模型可见集合、`allowed_tools` 定义为无需审批子集、`disallowed_tools` 定义为禁止集合，其余工具才可进入权限规则和 `can_use_tool`。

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
[ { "session_id": "...", "title": "...", "updated_at": 0 } ]
```

`GET /preview/sessions/{session_id}` 返回 App 实例状态 + `SessionMessageView[]`：

```json
{
  "session_id": "...",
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

### 3.4 Session SSE 契约（当前为独立 GET）

```text
GET /console/api/agent/{agent_id}/preview/sessions/{session_id}/events
```

沿用 Dify 单行 `data: {json}\n\n`。该连接订阅 Session actor 后续事件，与 3.1 的 JSON ACK POST 分离。

公共字段以当前事件模型为准；其中 `sequence` 只是 actor epoch 内局部序号。当前没有 `Last-Event-ID`、持久事件日志、服务端 replay 或自动 history hydration。

事件：

```text
message_accepted   # 首事件，消息已入队
message            # answer 文本增量（只来自 StreamEvent text_delta）
thinking           # 思考增量（只来自 StreamEvent thinking_delta）；signature_delta 不转发。完整 AssistantMessage 不再另发一份
agent_thought      # 工具调用/结果，关联键 tool_use_id
message_end        # 当前 Run 成功结束（usage/model/stop_reason 等 metadata），Session 不结束
error              # 失败或中性 Stop（agent_stopped，status=499）
system             # init、rate-limit、conversation-reset、hook、mirror-error 等系统通知
```

- `answer` 为增量，非累计；完整 AssistantMessage.TextBlock 与 ResultMessage.result 不重复追加。
- `thinking` 为增量，实时回复只靠这些增量显示。子代理（带 `parent_tool_use_id`）的思考挂在父工具卡片上。刷新后的历史思考从 `info` 读取，不从这条实时事件补。
- SDK 原始消息与翻译结果尚未逐字段对账，见 [翻译层对账缺陷](../11-系统缺陷/agent-session-sdk-translation-gap.md)。
- 当前无 SSE replay：断线期间事件不会补发，`sequence` 也不能作为跨 actor 的续传游标；客户端在 Actor 重建或后续实现 history hydration 时必须重置已见 sequence 水位。
- 当前无自动 hydration：前端建立/重建 events 连接不会自动调用历史接口合并缺失消息；需要显式刷新/读取 history，且仍不等价于事件 replay。
- Session SSE 是独立订阅通道，不再是“每个 Run 绑定发起 POST 响应”的流。

### 3.5 文件上传

```text
POST /console/api/agent/{agent_id}/preview/sessions/files    # 或 App 级上传端点
```

**当前实现：**

- 一次请求只处理一个 `file`；Console API 与 Node Agent 两跳均读取整文件后再转发/写入，并非端到端流式传输；不经 Dify Storage/OSS。
- 当前没有应用层文件大小上限，也没有多文件数量门禁；“单文件 ≤ 10 MB / 单次 ≤ 10 个”不是已生效保障。
- 上传接口与消息请求中的 `files` 尚未接通 runtime，文件不会自动进入本轮 prompt/SDK 调用。

**目标约束（尚未落地）：** 若继续采用 10 MB/10 文件策略，必须在 Console 与 Node 边界补齐可测试的限制、错误码和流式代理后，才可升级为当前契约。

## 4. Console API ↔ Node Agent（内网 HTTP）

- 内网 HTTP，第一期无应用层认证，靠网络层限定仅控制面 IP 可访问；Node Agent 端口不暴露公网。
- Console API 传递已校验的最小上下文（app_id、session_id、node 定位）。
- Node Agent 负责：容器生命周期（创建/自检/启停/删除）、路径与容器归属校验、SSE/上传流式代理、心跳与资源上报。
- 典型端点（示意）：

```text
POST /nodes/apps/{app_id}/ensure         # 确保容器就绪（冷启动重建）
POST /nodes/apps/{app_id}/sessions/{session_id}/messages   # 代理到 Runner，返回 JSON ACK
GET  /nodes/apps/{app_id}/sessions/{session_id}/events     # Session SSE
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
POST /sessions/{session_id}/messages     # 入队并返回 JSON ACK
GET  /sessions/{session_id}/events       # Session SSE，订阅后续事件；无 replay
POST /sessions/{session_id}/stop         # interrupt 当前 Run → { "accepted": true }
POST /drain                              # app 级 best-effort drain
GET  /sessions                            # list_sessions 投影
GET  /sessions/{session_id}/messages      # get_session_messages 投影 → SessionMessageView[]
POST /sessions/{session_id}/close         # disconnect Client，不删文件 → { "closed": true }
```

- 文件管理不经 Runner，由 Node Agent 直读写宿主机目录。
- events SSE 与第 3.4 节同构，Node Agent 代理该独立 GET 通道。
- `POST /drain` 是显式生命周期操作；**当前没有后台 idle sweep** 自动回收空闲 Client/App 容器。
- AppInstance 虽有 `generation` 设计字段，**当前没有 generation fencing** 校验旧容器或旧进程迟到回写。

## 6. SessionMessageView

前端与投影统一使用，不复用旧 MessageDetailResponse，不从旧 Message 表重建正文：

```json
{
  "id": "sdk_uuid 或平台消息 id",
  "role": "user | assistant",
  "content": "文本",
  "run_id": "可空",
  "tool_events": []
}
```

正文来源为 Claude SDK `get_session_messages` 对唯一 Claude Transcript 的投影；平台不解析私有会话文件格式。Claude Transcript 是全项目唯一消息源：用户/助手消息、工具调用与结果、上下文及 resume 所需记录不得写入 SessionStore、PostgreSQL fallback、旧 `Conversation` / `Message` 或其他恢复副本；Transcript 丢失、损坏或不兼容时必须明确报错，不得从其他消息持久层兜底。当前投影仅聚合同一 `message.id` 的记录；工具调用可形成 `content=""` 的 tool-only assistant row。官方 `SessionMessage` 没有每条消息的时间，响应不包含 `created_at`。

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
