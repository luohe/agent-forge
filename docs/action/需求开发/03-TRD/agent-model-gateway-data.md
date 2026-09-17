# Agent 多模型统一网关 — 数据 TRD

> 状态: 草稿 | 日期: 2026-09-17

## 关联文档

- PRD: [Agent 多模型统一网关](../02-PRD/agent-model-gateway.md)
- 架构设计: [Agent 多模型统一网关架构](../04-架构设计/agent-model-gateway-architecture.md)
- 后端 TRD: [模型网关后端](./agent-model-gateway-backend.md)
- 接口契约: [Agent 多模型统一网关 API](../05-接口与数据契约/agent-model-gateway-api.md)

## 概述

本方案以 Dify 现有 Provider、ProviderModel、Credential 和 Agent 配置为业务事实源，仅新增 Agent Runtime 所需的逻辑模型、兼容结果和配置投影状态。LiteLLM 自身数据是运行数据面状态，不成为 AgentForge 产品事实源。

## 1. 复用数据

- Provider/ProviderModel：租户模型配置。
- ProviderCredential/ProviderModelCredential：加密 Provider 凭据。
- ProviderModelSetting：启停与现有负载均衡设置。
- AgentSoulModelConfig：Agent 选择的 Provider/模型和 credential ref，不保存 secret。
- Agent/App/Runtime Instance：可信 owner chain、role、instance 和 generation。

## 2. 建议新增实体

### LogicalModel

```text
id
logical_model_id          unique within tenant or platform scope
tenant_id                  nullable for platform-managed model
display_name
enabled
routing_policy             JSON/versioned reference
created_at / updated_at
```

逻辑模型是 Runtime 的稳定标识，不直接暴露 LiteLLM deployment ID。

### RuntimeModelCompatibility

```text
id
logical_model_id
runtime_type
runtime_version
model_provider
model_name
gateway_version
litellm_version
level                      FULL/STANDARD/BASIC/UNSUPPORTED
capabilities               JSON
verified_at
verification_evidence_ref
```

唯一性应覆盖完整版本组合，避免新版本覆盖旧验证结果。

### ModelDeploymentProjection

```text
id
tenant_id
source_provider
source_model
source_credential_type
source_credential_id
source_version_hash
logical_model_id
litellm_deployment_id
status                     pending/ready/failed/disabled
last_error_code
created_at / updated_at
```

只保存 credential identity 和版本摘要，不保存明文 secret。

### RuntimeModelPolicy

```text
id
tenant_id
app_id
runtime_type
runtime_role
allowed_logical_models
policy_version
status
created_at / updated_at
```

是否单独建表由实现阶段根据现有发布快照和查询性能决定；也可先从发布配置派生，但必须有稳定 `policy_version`。

## 3. LiteLLM 数据

LiteLLM PostgreSQL 可保存：

- virtual/service keys；
- teams/users；
- budgets/spend；
- deployments；
- Responses 状态。

这些对象应通过 AgentForge 内部 ID/metadata 与业务实体关联，但不允许 LiteLLM 主键进入公开 Agent 配置。

## 4. Redis 数据

用于：

- token denylist 或高优先级撤销状态；
- policy/version cache；
-共享限流；
-路由/cooldown；
- response/deployment affinity；
-短期配置投影状态缓存。

所有 key 必须包含 tenant 或不可伪造的 runtime identity 范围，并设置 TTL。

## 5. 一致性

- Dify → LiteLLM 单向投影。
- Projection 使用 source version/hash 幂等更新。
- 只有 LiteLLM deployment ready 后，逻辑模型才可进入发布门禁。
- credential 更新时创建或更新新版本，成功后再排空旧 deployment。
- projection 删除不得反向删除 Dify credential。
- 对账任务可从 Dify 事实源重建 LiteLLM 状态。

## 6. 迁移

1. 为现有 Anthropic Agent 配置创建逻辑模型映射。
2. 从当前 credential identity 建立 deployment projection。
3. 先不改 Agent snapshot 的旧字段，通过 resolver 映射到逻辑模型。
4. 灰度验证后再决定是否在 AgentSoulModelConfig 增加显式 `logical_model_id`/`runtime_protocol`。
5. 不在首期批量重写历史 snapshot，避免破坏已发布配置。

## 7. 安全

- 数据库 schema 不新增明文 Provider key 列。
- version/hash 使用单向摘要，不可恢复 secret。
-兼容测试证据不得含真实 prompt、源码或 credential。
- LiteLLM key 与业务 key 分库存储或至少分表、分权限访问。

## 8. 待决策

- LogicalModel 是 tenant-scoped、platform-scoped，还是两层覆盖。
- RuntimeModelPolicy 独立持久化还是由发布 snapshot 派生。
- LiteLLM deployment 配置采用数据库还是受控配置文件。
- Responses 状态是否由 LiteLLM 持久化，以及保留期和删除策略。
