# Agent Node 模型代理接口与数据契约

> 状态: 草稿 | 日期: 2026-09-17

## 关联文档

- PRD: [Agent Node 内嵌模型代理](../02-PRD/agent-model-gateway.md)
- 后端 TRD: [模型代理后端](../03-TRD/agent-model-gateway-backend.md)
- 数据 TRD: [数据与凭据解析](../03-TRD/agent-model-gateway-data.md)
- 流程: [模型访问与凭据切换流程](../06-交互与流程/agent-model-gateway.md)
- 决策记录: [模型代理决策](../10-决策记录/agent-model-gateway-decisions.md)

## 可达性

该接口仅存在于 Agent Node 的专用 Docker internal bridge listener，不是 Console、Service API 或公网接口。浏览器和控制面不得把它作为普通业务 API 调用。

## `POST /v1/messages`

请求采用 Anthropic Messages JSON。P0 必填 `messages: array`、`max_tokens: integer`；允许字段为 `system`、`stream`、`metadata`、`stop_sequences`、`temperature`、`thinking`、`tool_choice`、`tools`、`top_k`、`top_p`。`model` 可由客户端库携带但被 Node 权威值覆盖。其他字段拒绝。

认证不使用请求 bearer token。`Authorization`/`x-api-key` 中的固定占位值仅满足客户端启动契约，不参与授权。禁止 `Forwarded`、`X-Forwarded-For`、`X-Real-IP`。

## 服务端授权上下文

服务端从连接和存储构造，不接受 body 传入：

```text
RuntimePhysicalIdentity(node_id, app_id, runtime_role, instance_id, generation)
RuntimeModel(tenant_id, app_id, agent_id, role, instance_id, generation,
             snapshot_id, snapshot_fingerprint, provider, model,
             credential_type, credential_ref)
```

`credential_ref` 契约：

```json
{"type":"provider|provider_credential|model|provider_model|model_credential","id":"...","provider":"langgenius/anthropic/anthropic"}
```

其中 id/provider 均是定位信息，不得返回给模型响应或错误消息。

## 响应

- `stream=false`：Anthropic-compatible JSON，需施加最大响应字节数。
- `stream=true`：`Content-Type: text/event-stream`，每个事件以 `data:`/`event:` framing 输出；必须有单事件、累计流量和 idle timeout 限制。
- 客户端取消：Node 关闭 upstream iterator，不继续计费式读取，并释放并发槽。

当前代码已有请求体限制和 SSE framing；响应限制与真实 idle timeout 仍是待完成契约，不能视为已交付。

## 错误契约

统一结构：

```json
{"type":"error","error":{"type":"stable_code","message":"stable_code"}}
```

建议稳定码：`invalid_request`、`untrusted_identity_header`、`runtime_identity_unavailable`、`runtime_model_unavailable`、`credential_unavailable`、`provider_unsupported`、`provider_timeout`、`provider_failure`。错误不得包含 tenant id、credential id、密钥、上游 URL、SQL 或 Provider 原始 body。

## 保存与发布契约

Composer 保存 payload 中 `model.credential_ref` 必须显式存在。保存后返回新/current snapshot id、version、runtime readiness。发布读取 active snapshot 再次校验 ref；缺失、provider mismatch 或 credential 不可用均阻断。旧 snapshot 不接受隐式 default credential。

## Token 契约边界

- control listener：`AGENT_NODE_CONTROL_TOKEN`。
- Runner listener：Runner bearer token，目标 per-instance/generation。
- model listener：无 Gateway token，以物理身份授权。

三者不得互换；占位 Anthropic auth 不属于以上任何安全凭据。
