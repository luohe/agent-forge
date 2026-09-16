# Agent Service API 接口契约

> 状态: 已完成 | 日期: 2026-09-16

## 关联文档

- PRD: [agent-service-api](../02-PRD/agent-service-api.md)
- 后端 TRD: [agent-service-api-backend](../03-TRD/agent-service-api-backend.md)
- 决策记录: [agent-service-api-decisions](../10-决策记录/agent-service-api-decisions.md)

## 1. 发送消息

```http
POST /v1/chat-messages
Authorization: Bearer <app-api-key>
```

```json
{
  "inputs": {},
  "query": "分析这个问题",
  "user": "customer-123",
  "session_id": "optional-uuid",
  "response_mode": "streaming"
}
```

- `response_mode`: `blocking | streaming`，缺省为 `streaming`。
- 不接受 `conversation_id`、`task_id`、`workflow_id`。
- 无 `session_id` 时创建，响应事件/JSON返回新 ID。

### Blocking 成功

```json
{
  "event": "message_end",
  "session_id": "uuid",
  "run_id": "run-id",
  "answer": "完整答案",
  "metadata": {}
}
```

### Streaming

`Content-Type: text/event-stream`，每帧为 `data: <json>\n\n`。业务事件至少包括：`message_accepted`、`message`、`agent_thought`、`interaction_required`、`interaction_resolved`、`message_end`、`error`。所有 Run 事件携带 `session_id`、`run_id`；terminal 后 EOF。

## 2. Stop

```http
POST /v1/chat-messages/{session_id}/runs/{run_id}/stop
Authorization: Bearer <app-api-key>
```

Body 包含 `user` 与可选 `client_message_id`。仅停止匹配的活跃 Run。

## 3. HITL Resolve

```http
POST /v1/chat-messages/{session_id}/runs/{run_id}/interactions/{request_id}/resolve
Authorization: Bearer <app-api-key>
```

Body 复用共享 interaction decision：`kind`、`behavior`、`updated_input`、`permission_mode`、`message`、`interrupt`，并包含 `user`。Runner 必须核验 interaction 属于目标 Run。

## 4. 内部 Run 通道

Runner 与 Node 暴露 role/app scoped 的 `POST .../sessions/{session_id}/runs`，返回有限 SSE，并通过响应头及首帧携带同一 `run_id`。订阅先于消息入队，terminal 后关闭。

## 5. 错误

| code | HTTP |
|---|---:|
| `unauthorized` | 401 |
| `agent_not_found` | 404 |
| `app_instance_initializing` | 409 |
| `app_instance_maintenance` | 409 |
| `app_instance_unavailable` | 409 |
| `session_busy` | 409 |
| `run_not_active` | 409 |
| `permission_denied` | 403 |
| `run_timeout` | 504 |
| `interaction_not_found` | 404 |
| `interaction_already_resolved` | 409 |
| `approval_authority_transferred` | 409 |

## 6. 数据边界

不新增 Session/Message 数据表。API Key 绑定 App；`user` 仅用于 App-scoped EndUser 识别。Claude transcript 是 Session/历史事实源，Runtime 内存是活跃状态源。
