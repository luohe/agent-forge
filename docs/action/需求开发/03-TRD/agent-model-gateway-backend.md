# Agent 多模型统一网关 — 后端 TRD

> 状态: 草稿 | 日期: 2026-09-17

## 关联文档

- PRD: [Agent 多模型统一网关](../02-PRD/agent-model-gateway.md)
- 架构设计: [Agent 多模型统一网关架构](../04-架构设计/agent-model-gateway-architecture.md)
- 决策记录: [Agent 多模型统一网关决策](../10-决策记录/agent-model-gateway-decisions.md)
- Integration TRD: [模型协议集成](./agent-model-gateway-integration.md)
- Infra TRD: [模型网关基础设施](./agent-model-gateway-infra.md)
- Data TRD: [模型网关数据](./agent-model-gateway-data.md)
- 接口契约: [Agent 多模型统一网关 API](../05-接口与数据契约/agent-model-gateway-api.md)

## 概述

后端负责 AgentForge 业务信任边界：从可信 App owner chain 解析 Runtime 身份和模型授权，签发短期令牌，将 Dify Model 控制面投影为逻辑模型配置，并记录调用归属。模型协议转换由 LiteLLM 承担。

## 模块结构

建议按用例组织，具体文件名实施时结合现有 package 校准：

```text
api/core/agent_model_gateway/
├── domain/
│   ├── runtime_identity.py
│   ├── logical_model.py
│   └── compatibility.py
├── application/
│   ├── authorize_inference.py
│   ├── issue_runtime_token.py
│   ├── resolve_logical_model.py
│   └── project_model_deployment.py
├── ports/
│   ├── model_catalog.py
│   ├── credential_source.py
│   ├── gateway_admin.py
│   └── audit_sink.py
└── adapters/
    ├── dify_model_catalog.py
    ├── litellm_admin.py
    └── token_codec.py
```

HTTP transport 与 composition root 放在外层 controller/service，不让领域对象依赖 Flask、ORM 或 LiteLLM schema。

## 核心设计

### 1. RuntimeIdentity

从平台 owner chain 构造，不接受容器自报：

```text
RuntimeIdentity(
  tenant_id,
  app_id,
  agent_id,
  runtime_type,
  runtime_role,
  instance_id,
  generation,
  policy_version,
)
```

所有推理、模型发现、token count 和 Responses 状态操作都必须携带该身份。

### 2. LogicalModel

业务配置保存逻辑模型引用，而不是 LiteLLM deployment 名称：

```text
LogicalModel(
  id,
  tenant_id,
  runtime_types,
  compatibility_level,
  enabled,
  deployment_policy_ref,
)
```

逻辑模型到物理 deployment 的映射由控制面管理，Runtime 无权覆盖 endpoint、provider 或 credential。

### 3. 短期令牌

签发流程：

```text
App/Agent owner chain
→ 读取 preview/published 配置
→ 校验模型与 runtime compatibility
→ 生成 RuntimeIdentity 和允许模型集合
→ 签发短期 token
→ ensure/recreate 注入 Gateway URL、token、逻辑模型
```

要求：

- Token 默认分钟级有效；具体 TTL 由容量和续签模型确定。
- Token 带 `jti`、`exp`、`policy_version`。
- 不携带 credential ID、endpoint 或 Provider key。
- 删除 App、禁用模型、撤销发布或策略升级后可拒绝旧 token。
- 续签通过受信 Node/control channel，不由 Agent 自主扩大权限。

### 4. 推理授权

`AuthorizeInference` 输入仅包含已验证 token claims、请求路径和模型 ID。校验顺序：

1. token 签名、时效和 issuer/audience；
2. runtime instance/generation 是否仍有效；
3. App/Tenant 是否可用；
4. runtime role 是否匹配；
5.逻辑模型是否位于 token ACL；
6.模型是否启用且兼容等级满足环境门禁；
7.预算、并发与速率策略；
8.解析为下游 alias，并生成不可伪造审计上下文。

失败默认 fail-closed。

### 5. Dify Model 配置投影

新增 adapter 从现有 ProviderManager/ProviderConfiguration 获取：

- canonical provider ID；
-模型名和类型；
-当前 Provider 或 Model credential identity；
- endpoint 和受支持能力；
-启停及有效状态。

只允许 `ModelType.LLM` 进入 Agent Model Gateway。投影过程在受信环境解密凭据，并写入 LiteLLM/Secret Manager；不得把明文放入任务 payload、日志或 Agent runtime DTO。

建议维护投影状态：

```text
source_identity
source_version / credential_version
logical_model_id
deployment_id
projection_status
last_error_code
updated_at
```

Dify 是事实源，LiteLLM 配置是可重建投影。

### 6. Runtime 配置注入改造

当前 `build_runtime_env()` 写入 `ANTHROPIC_API_KEY` 或 `ANTHROPIC_AUTH_TOKEN`。目标改为只生成：

```text
AGENT_RUNNER_MODEL=<logical-model-id>
MODEL_GATEWAY_BASE_URL=<gateway inference URL>
MODEL_GATEWAY_TOKEN=<short-lived scoped token>
```

Claude Runner 的外层 adapter 再映射为 SDK 识别的 `ANTHROPIC_BASE_URL` 和 `ANTHROPIC_AUTH_TOKEN`。不得继续调用 `_resolve_credentials()` 把 Provider key 送入 `ensure`。

Node-level Provider env fallback 必须删除或在生产强制为空。Gateway 故障不得触发该 fallback。

### 7. 轮换与失效

触发事件：

- Provider/Model credential 创建、更新、切换、删除；
- Provider/模型启停；
-插件安装、升级、卸载；
-逻辑模型策略或兼容等级变化；
- App 发布/撤销。

处理：更新配置投影和 `policy_version`。新请求按新状态授权；旧 token 通过短 TTL 或版本检查失效。Provider key 轮换不重建 Agent 容器。

### 8. 审计

记录 ID 和指标，不默认记录正文：

```text
tenant_id, app_id, agent_id, runtime_type, role,
session_id, run_id, token_jti_hash,
logical_model, served_provider, served_model, deployment_id,
input/output/cache/reasoning_tokens, cost,
latency, first_token_latency, retry_count, fallback_reason,
status, error_category
```

## Guardrail 扩展端口

本期不调用 Moderation，但在应用层预留由内层拥有的窄接口：

```text
ContentSafetyPort.evaluate(stage, content, context) -> ContentSafetyDecision
```

- `stage`: `input | output | tool_input | tool_output`。
- `decision`: `allow | block | redact | replace`。
- 返回可选 transformed content、reason、rule_id、audit_id。
- Dify Moderation、LiteLLM Guardrails、第三方服务仅能作为 adapter，不能进入 Agent use case。
- P0 可使用 no-op allow adapter，但必须有 contract test，确保未来替换不改调用方。

流式输出 adapter 应保留审核策略 hook，不在核心用例中假定每个上游 chunk 都必须立即发送。具体缓冲策略属于后续 Guardrail 需求。

## 数据变更

P0 优先复用现有模型和凭据表，并新增独立的逻辑模型、兼容结果和投影状态模型。具体 DDL 在实施前经 schema 盘点后冻结，禁止把 LiteLLM 内部主键直接作为 Agent 配置长期契约。

## 错误映射

稳定业务错误至少包括：

- `gateway_token_invalid`
- `gateway_token_expired`
- `runtime_identity_stale`
- `model_not_allowed`
- `model_not_compatible`
- `model_not_configured`
- `model_projection_unavailable`
- `gateway_unavailable`
- `provider_unavailable`
- `budget_exceeded`
- `rate_limit_exceeded`

Provider 原始错误可作为受控 detail 透传，但不得包含凭据或内部 endpoint。

## 修改清单

| 范围 | 变更 |
|---|---|
| Agent config/runtime resolver | 从 Provider credential env 改为 Gateway URL + scoped token |
| Model Provider service | 增加 Runtime 兼容性和逻辑模型投影入口 |
| 发布校验 | 从“仅 Anthropic provider”改为“目标 Runtime 兼容且已投影” |
| Gateway application core | 新增身份、授权、逻辑模型与 token use cases |
| Audit/usage | 新增模型调用归属，不保存密钥和正文 |
| Tests | owner chain、token、ACL、轮换、fallback 授权与脱敏 |

## 验证方式

- 领域用例使用 fake ports 完成快速单测，不连接真实 LiteLLM/DB。
- Adapter contract tests 验证 Dify projection 和 LiteLLM admin payload。
- 多租户负向测试覆盖跨 tenant/app/runtime/model。
- 容器安全测试确认长期 key 不进入 ensure body、env、inspect 和日志。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 双重 ACL 配置漂移 | Gateway 允许但 LiteLLM 拒绝，或反之 | Gateway 为权威，投影幂等并持续对账 |
| token 被容器窃取 | 有效期内被滥用 | 最小模型权限、短 TTL、instance/generation 绑定、限额与撤销 |
| 凭据投影日志泄漏 | 长期 key 外泄 | secret 类型隔离、结构化脱敏、禁止 repr/exception 回显 |
| 静默使用旧配置 | 安全或计费错误 | policy version、投影状态和发布门禁 |
