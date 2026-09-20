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

请求采用 Anthropic Messages JSON。P0 必填 `messages: array`、`max_tokens: integer`；`max_tokens > 0` 且布尔值非法，`temperature` 为 0..1，`top_p` 为 (0,1]，`top_k > 0`，messages 最多 1000 条、stop_sequences 最多 100 条且单条 1..1024 字符。允许字段为 `system`、`stream`、`metadata`、`stop_sequences`、`temperature`、`thinking`、`tool_choice`、`tools`、`top_k`、`top_p`。`model` 可由客户端库携带但被 Node 权威值覆盖。text/tool_use/tool_result 使用严格 discriminated union 并校验必填字段与 user/assistant 角色组合；图片和文档等多模态本批不实现，稳定返回 `model_capability_unsupported`。其他字段拒绝。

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

Composer 保存 payload 的 `variant` 仅接受 `agent_app`，`agent_soul` 保持对象契约并由 service 使用 `AgentSoulConfig.model_validate` 完整校验。`model.credential_ref` 可省略；已知 short provider alias 在保存时规范化为 canonical provider，同时将 `plugin_id` 规范化为 canonical provider 所属 plugin id，动态 canonical provider 原样保留；缺失、格式非法或 provider/ref 不一致时稳定拒绝。对已有内置 adapter 的 Provider，后端按其 capability 声明的 `credential_scopes` 顺序选择当前有效指针，并把完整 `{type,id,provider}` 固化到新 Snapshot：Anthropic/OpenAI 为 model→provider，Azure OpenAI 仅 model，Gemini/DeepSeek 仅 provider。对尚无内置 adapter 的动态 Provider，后端依次检查平台当前 `ProviderModel`、`Provider` 指针并固化 ref，不因 adapter 缺失提前拒绝。若调用方显式提交则按原值验证；已知 Provider 额外校验 capability scope，未知 Provider 接受平台现有的 provider/model 两类 ref。没有可用 ref 时稳定失败。保存后返回 new/current snapshot id、version、runtime readiness。发布读取 active Snapshot 并要求 ref 完整有效；运行时不隐式选择默认凭据。

保存与发布控制器不把内置 adapter registry 当作 Provider 白名单。凭据缺失、ref 不完整、已知 Provider 不支持该 ref type、跨 tenant/provider/model 或已删除返回 `model_credential_unavailable`；缺模型、空 prompt、无 active Snapshot 等一般就绪性问题返回 `agent_config_not_ready`。运行时按内置 registry 分流：五类内置 Provider 使用 LiteLLM adapter，其余使用 Plugin runtime fallback。插件 Provider/schema 不可用返回 `model_provider_unsupported`，模型缺少请求所需 tool/stream-tool 能力返回 `model_capability_unsupported`。当前内置 capability 仅描述 Anthropic、OpenAI、Azure OpenAI、Gemini、DeepSeek adapter 的 scope 策略，不是平台 Provider 白名单。

## Token 契约边界

- control listener：`AGENT_NODE_CONTROL_TOKEN`。
- Runner listener：Node 按 instance/generation 生成并在销毁时撤销的 Runner bearer token；无部署级配置。
- model listener：无 Gateway token，以物理身份授权。

三者不得互换；占位 Anthropic auth 不属于以上任何安全凭据。
