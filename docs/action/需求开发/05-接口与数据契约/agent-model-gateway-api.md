# Agent Node 模型代理接口与数据契约

> 状态: 已完成 | 日期: 2026-09-20

## 关联文档

- PRD: [Agent Node 内嵌模型代理](../02-PRD/agent-model-gateway.md)
- 后端 TRD: [模型代理后端](../03-TRD/agent-model-gateway-backend.md)
- 数据 TRD: [数据与凭据解析](../03-TRD/agent-model-gateway-data.md)
- 流程: [模型访问与凭据切换流程](../06-交互与流程/agent-model-gateway.md)
- 决策记录: [模型代理决策](../10-决策记录/agent-model-gateway-decisions.md)

## 可达性

该接口仅存在于 Agent Node 的专用 Docker internal bridge listener，不是 Console、Service API 或公网接口。浏览器和控制面不得把它作为普通业务 API 调用。

## `POST /v1/messages`

请求采用 Anthropic Messages JSON。Node 只检查 `messages` 是数组、`max_tokens` 是大于 0 的整数，并拒绝客户端提交的 `api_key`、`api_base`、`base_url`、`custom_llm_provider`、`organization`、`api_version`、`client`、`extra_headers`。其余字段和消息内容原样交给 LiteLLM，协议是否合法、端点是否接受由 LiteLLM 和上游决定。`model` 可由客户端库携带但被 Node 权威值覆盖。客户端的 `anthropic-beta` 头会由 Node 写入上游请求，调用方不能在 JSON 里自行设置 `extra_headers`。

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
- `stream=true`：`Content-Type: text/event-stream`，每个事件以 `data:`/`event:` framing 输出；必须有单事件、累计流量和 idle timeout 限制。响应 prepare 后发生代理错误或超时时，在连接仍可写时发送合法 Anthropic `event: error` 后结束，不伪造 `message_stop`。
- 客户端取消：Node 关闭 upstream iterator，不继续计费式读取，并释放并发槽。

当前代码已实现请求体限制、SSE framing、非流式响应/单事件/累计流量限制，以及逐次流读取 idle timeout；断连和超限行为仍需真实场景验收。

## 错误契约

统一结构：

```json
{"type":"error","error":{"type":"stable_code","message":"stable_code"}}
```

实现中的稳定码统一使用 `model_*`：`model_invalid_request`、`model_runtime_identity_unavailable`、`model_runtime_unavailable`、`model_credential_unavailable`、`model_provider_unsupported`、`model_capability_unsupported`、`model_endpoint_unsafe`、`model_provider_invalid_request`（400）、`model_provider_authentication_failed`（401）、`model_provider_permission_denied`（403）、`model_provider_rate_limited`（429）、`model_provider_timeout`（504）、`model_provider_overloaded`（529）、`model_provider_failure`（502，兜底为 `model_proxy_error`）。拒绝不可信身份头也返回 `model_invalid_request`。错误不得包含 tenant id、credential id、密钥、上游 URL、SQL 或 Provider 原始 body。

## 保存与发布契约

Composer 保存 payload 的 `variant` 仅接受 `agent_app`，`agent_soul` 保持对象契约并由 service 使用 `AgentSoulConfig.model_validate` 完整校验。`model.credential_ref` 可省略；只有 Aihubmix 的短名称 `aihubmix` 在保存时规范化为 canonical provider，同时将 `plugin_id` 规范化为 canonical provider 所属 plugin id。其他 Provider 必须已是三段 canonical id，原样保留；缺失、格式非法或 provider/ref 不一致时稳定拒绝。省略 ref 时后端依次检查平台当前 `ProviderModel`、`Provider` 指针并固化完整 `{type,id,provider}`，接受这两类 ref。没有可用 ref 时稳定失败。保存后返回 new/current snapshot id、version、runtime readiness。发布读取 active Snapshot 并要求 ref 完整有效；运行时不隐式选择默认凭据。

保存与发布控制器不把内置 adapter registry 当作 Provider 白名单。凭据缺失、ref 不完整、已知 Provider 不支持该 ref type、跨 tenant/provider/model 或已删除返回 `model_credential_unavailable`；缺模型、空 prompt、无 active Snapshot 等一般就绪性问题返回 `agent_config_not_ready`。运行时只有 Aihubmix 使用 LiteLLM，其余 Provider 返回 `model_provider_unsupported`。Capability registry 只登记 Aihubmix，不是平台 Provider 白名单。

## Token 契约边界

- control listener：`AGENT_NODE_CONTROL_TOKEN`。
- Runner listener：Node 按 instance/generation 生成并在销毁时撤销的 Runner bearer token；无部署级配置。
- model listener：无 Gateway token，以物理身份授权。

三者不得互换；占位 Anthropic auth 不属于以上任何安全凭据。
