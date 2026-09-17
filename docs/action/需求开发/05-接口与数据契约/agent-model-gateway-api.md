# Agent 多模型统一网关接口与数据契约

> 状态: 草稿 | 日期: 2026-09-17

## 关联文档

- PRD: [Agent 多模型统一网关](../02-PRD/agent-model-gateway.md)
- 架构设计: [Agent 多模型统一网关架构](../04-架构设计/agent-model-gateway-architecture.md)
- 后端 TRD: [模型网关后端](../03-TRD/agent-model-gateway-backend.md)
- Integration TRD: [模型协议集成](../03-TRD/agent-model-gateway-integration.md)
- 决策记录: [Agent 多模型统一网关决策](../10-决策记录/agent-model-gateway-decisions.md)

## 1. 入口约定

所有 Runtime 请求使用：

```http
Authorization: Bearer <runtime-short-token>
```

客户端不得提交 tenant ID、Provider credential ID 或上游 endpoint 来改变 token 绑定身份。协议 body 中的 `model` 是逻辑模型 ID。

## 2. Anthropic Messages

### 消息

```http
POST /v1/messages
Authorization: Bearer <runtime-short-token>
anthropic-version: 2023-06-01
anthropic-beta: <open capability list>
Content-Type: application/json
```

请求与响应遵循 Anthropic Messages API。Gateway 只校验身份和逻辑模型，不修改 system/messages/tools 的结构和顺序。

### Token count（P1）

```http
POST /v1/messages/count_tokens
```

使用同一 token、模型 ACL 和审计上下文。

### 模型发现（P1）

```http
GET /v1/models?limit=1000
```

响应仅包含 token 可访问且满足 Runtime 环境门禁的模型：

```json
{
  "data": [
    {
      "id": "agentforge-claude-default",
      "display_name": "Default Claude Runtime Model",
      "description": "Production verified"
    }
  ]
}
```

不得重定向；目标响应时间小于 3 秒。

## 3. OpenAI Responses

### 创建 Response

```http
POST /v1/responses
Authorization: Bearer <runtime-short-token>
Content-Type: application/json
```

请求与响应遵循 OpenAI Responses API。支持非流式和 SSE 流式返回。`model` 使用逻辑模型 ID。

### 状态接口（P1，启用服务端状态后）

```http
GET    /v1/responses/{response_id}
DELETE /v1/responses/{response_id}
```

`response_id` 必须绑定原 tenant/app/runtime/token identity。跨身份访问按防枚举策略返回 404。

## 4. Runtime Token Claims

建议 JWT/JWS payload：

```json
{
  "iss": "agentforge-control-plane",
  "aud": "agentforge-model-gateway",
  "sub": "runtime-instance-id",
  "jti": "unique-id",
  "tenant_id": "tenant-id",
  "app_id": "app-id",
  "agent_id": "agent-id",
  "runtime": "claude",
  "role": "published",
  "models": ["agentforge-claude-default"],
  "instance_id": "instance-id",
  "generation": 7,
  "policy_version": 12,
  "iat": 0,
  "nbf": 0,
  "exp": 0
}
```

规则：

- `runtime`: `claude | codex | <future-runtime>`。
- `models` 不能为空；空集合不得解释为全部模型。
- 不包含 Provider key、credential ID、endpoint 或 LiteLLM master key。
- claims 只用于授权，正文协议字段不能覆盖 claims。

## 5. 逻辑模型契约

```json
{
  "id": "agentforge-claude-default",
  "display_name": "Default Claude Runtime Model",
  "enabled": true,
  "runtime_compatibility": {
    "claude": {
      "level": "FULL",
      "verified_runtime_version": "pinned-version",
      "verified_gateway_version": "pinned-version",
      "verified_at": "2026-09-17T00:00:00Z"
    },
    "codex": {
      "level": "UNSUPPORTED"
    }
  }
}
```

兼容等级：`FULL | STANDARD | BASIC | UNSUPPORTED`。

## 6. 配置投影契约

Dify 控制面到 LiteLLM 的投影对象概念上包含：

```json
{
  "source_identity": "tenant/provider/model/credential",
  "source_version": "opaque-version",
  "logical_model_id": "agentforge-claude-default",
  "deployment_id": "internal-deployment-id",
  "provider": "anthropic",
  "provider_model": "provider-model-id",
  "credential_ref": "secret-manager-reference",
  "enabled": true
}
```

此对象属于受信管理面，不得发送到 Agent 容器。`credential_ref` 只能是引用，不得是明文 secret。

## 7. 错误契约

Gateway 自身拒绝使用稳定 envelope：

```json
{
  "error": {
    "type": "model_not_allowed",
    "message": "The runtime is not allowed to use the requested model.",
    "request_id": "request-id"
  }
}
```

| 错误类型 | HTTP |
|---|---:|
| `gateway_token_invalid` | 401 |
| `gateway_token_expired` | 401 |
| `model_not_allowed` | 403 |
| `runtime_identity_stale` | 409 |
| `model_not_compatible` | 409 |
| `model_not_configured` | 409 |
| `budget_exceeded` | 429 |
| `rate_limit_exceeded` | 429 |
| `gateway_unavailable` | 503 |
| `provider_unavailable` | 502/503 |

已经进入模型协议后的上游错误应尽量保持原协议响应，避免破坏 Runtime 自动恢复逻辑；Gateway 业务拒绝发生在转发前。

## 8. 审计上下文

Gateway 可消费但不信任为身份来源的协议 header 包括：

- `x-claude-code-session-id`；
- `x-claude-code-agent-id`；
- `x-claude-code-parent-agent-id`。

可信 tenant/app/runtime 仍来自 token。审计中只保存 token JTI hash，不保存令牌明文。

## 9. Guardrail 扩展事件预留

本期不执行内容安全审核，也不要求客户端处理新事件；但事件模型保留后续增加以下语义的兼容空间：

- `content_blocked`：内容被阻断；
- `content_redacted`：内容被脱敏后继续；
- `content_replaced`：返回策略预设内容；
- `safety_error`：审核服务失败，按策略 fail-open/fail-closed。

事件应携带 `stage`、`reason`、`rule_id`、`audit_id`，不得包含安全服务密钥。现有客户端必须按开放事件集合处理未知事件，而不是因新增 Guardrail 事件崩溃。

流式响应不承诺每个上游 chunk 永远立即到达客户端；未来策略可引入有限缓冲审核，但必须维持明确终态和连接心跳。

## 10. 明确禁止字段

Runtime 请求、响应和日志不得包含：

- Provider API key/auth token；
- LiteLLM master key；
- Dify credential encrypted/plain config；
-任意可用于访问 LiteLLM admin API 的凭据。
