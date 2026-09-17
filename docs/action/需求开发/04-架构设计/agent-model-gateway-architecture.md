# Agent 多模型统一网关架构设计

> 状态: 草稿 | 日期: 2026-09-17

## 关联文档

- 需求来源: [Agent 多模型统一网关](../01-需求池/agent-model-gateway.md)
- PRD: [Agent 多模型统一网关](../02-PRD/agent-model-gateway.md)
- 决策记录: [Agent 多模型统一网关决策](../10-决策记录/agent-model-gateway-decisions.md)
- App Runtime 基线: [App 容器运行时架构](./claude-agent-sdk-client-migration-app-runtime-architecture.md)
- 接口契约: [Agent 多模型统一网关 API](../05-接口与数据契约/agent-model-gateway-api.md)

## 1. 架构结论

```text
┌──────────────────────────────────────────────────┐
│ AgentForge Control Plane                         │
│ App/Agent/Tenant、发布、Dify Model、凭据、策略    │
│ Runtime Token Issuer、配置投影、兼容性目录         │
└──────────────────────┬───────────────────────────┘
                       │ trusted management channel
┌──────────────────────▼───────────────────────────┐
│ AgentForge Model Gateway                         │
│ token validation、owner binding、model ACL、audit│
│ logical model resolution                         │
└───────────────┬───────────────────┬──────────────┘
                │ Anthropic         │ OpenAI Responses
┌───────────────▼──────┐   ┌────────▼──────────────┐
│ Claude Agent Runtime │   │ Codex Runtime          │
│ App containers       │   │ App containers         │
└───────────────┬──────┘   └────────┬──────────────┘
                └──────────┬─────────┘
                           │ inference only
                    ┌──────▼──────┐
                    │ LiteLLM     │
                    │ data plane  │
                    └──────┬──────┘
                           ▼
             Anthropic/OpenAI/Gemini/DeepSeek/...
```

图中请求方向应理解为 Runtime 调用 Gateway，再由 Gateway 转发 LiteLLM。控制面只配置和授权，不承载长流正文。

## 2. 边界与职责

### 2.1 Dify Model 控制面

负责：

- Provider 插件安装、声明和生命周期；
- 租户 Provider/Model 凭据；
-模型目录、启停和默认值；
- RBAC 与 credential visibility；
-逻辑模型候选来源。

不负责：

- Claude/Codex Agent loop；
- Runtime 协议事件状态机；
- 将任意 LLM Provider 自动认定为 Agent 兼容。

### 2.2 Runtime Token Issuer

控制面根据可信 owner chain 签发短期 token。它读取 App、Tenant、已发布配置和模型授权，不接受容器自报 tenant、credential 或 endpoint。

建议 token claims：

```text
sub        runtime instance identity
jti        unique token id
tenant_id
app_id
agent_id
runtime    claude | codex
role       preview | published
models     allowed logical model ids
instance_id / generation
policy_version
exp / iat / nbf
```

token 只能调用推理面。撤销可通过短 TTL、策略版本和可选 denylist 完成。

### 2.3 AgentForge Model Gateway

内层 use case：

```text
AuthorizeInference
ResolveLogicalModel
RecordInferenceUsage
RevokeRuntimeCredential
```

外层 adapters：

```text
Anthropic Messages transport
OpenAI Responses transport
LiteLLM transport
Dify model catalog adapter
Audit/metrics adapter
```

Gateway 不应把 Flask request、LiteLLM schema 或 ORM row 泄漏进授权策略。协议 body 由 transport adapter 透明流转，业务核心只处理身份、模型和策略 metadata。

### 2.4 LiteLLM

承担：

- 协议到 Provider 的转换；
- deployment routing；
- retry、cooldown、fallback；
-流式事件；
- Provider token/cost；
- virtual key 或下游服务认证。

AgentForge 不依赖 LiteLLM 数据库作为 Tenant/App 主事实源。LiteLLM 中的 key/team/deployment 是控制面投影，可重建。

### 2.5 Agent Runtime

Runtime 环境仅包含：

```text
MODEL_GATEWAY_BASE_URL
MODEL_GATEWAY_TOKEN
AGENT_RUNNER_MODEL
```

Claude adapter 映射到 `ANTHROPIC_BASE_URL` 和 `ANTHROPIC_AUTH_TOKEN`；Codex adapter 映射到其自定义 Provider base URL 与环境密钥。不得存在 Provider 长期 key。

## 3. 数据与控制流

### 3.1 配置发布

```text
编辑者选择 Provider/Model
→ 控制面校验 Runtime 兼容等级
→ 保存逻辑模型引用
→ 发布时再次校验 Provider、凭据、ACL 和兼容性
→ 生成/刷新 Runtime policy
→ 创建或刷新短期 token
→ ensure/recreate 只注入 Gateway 地址、token 和逻辑模型
```

### 3.2 Claude 调用

```text
Claude SDK POST /v1/messages
→ Gateway 验证 token
→ 校验 role/app/model/policy
→ 将逻辑模型解析为 LiteLLM alias
→ 透明转发 Anthropic body/header
→ LiteLLM 选择 deployment 并调用 Provider
→ SSE 原路透传
→ Gateway 记录不含正文的使用与审计 metadata
```

### 3.3 Codex 调用

```text
Codex POST /v1/responses
→ 同一授权核心
→ Responses adapter
→ LiteLLM Responses endpoint
→ Provider
→ Responses SSE 原路透传
```

### 3.4 凭据轮换

```text
Workspace 更新 Provider credential
→ Dify credential store 保存新密文
→ 配置投影更新 LiteLLM deployment 或受信 credential resolver
→ 旧 deployment 排空/禁用
→ 新请求使用新凭据
→ Agent 容器 token 不变或按策略刷新
```

## 4. Provider 配置投影

候选方案：

1. **同步投影**：控制面将 Dify Provider 配置同步为 LiteLLM deployment。
2. **请求期动态解析**：Gateway 每次或按短缓存解析 Dify credential，再传给 LiteLLM。

推荐 P0 采用同步投影：LiteLLM 使用其标准路由、凭据和高可用能力；投影记录持有 Dify credential identity 和版本，不把明文写入业务日志。动态解析保留为后续 adapter，不让每个请求穿透 Dify Plugin 管理链。

同步必须是单向：Dify → LiteLLM。禁止在 LiteLLM 管理面直接修改后再反写 Dify。

## 5. 信任边界

| 边界 | 可持有长期 Provider key | 可决定租户授权 |
|---|---:|---:|
| Agent 容器 | 否 | 否 |
| Node Agent | 否 | 否 |
| AgentForge Model Gateway | 原则上否；只持有到 LiteLLM 的服务凭证 | 是 |
| LiteLLM/Secret Manager | 是 | 否，只执行投影后的 ACL |
| Dify Control Plane credential resolver | 可短暂解密 | 是 |

Gateway 与 LiteLLM 管理面应位于受信网络。推理入口和管理入口分离；Runtime token 访问管理端点必须失败。

## 6. 多租户隔离

- 可信身份来自控制面签发 token，不来自请求 body/header 中任意自定义 tenant 值。
- 逻辑模型解析必须同时限定 tenant、app、runtime、role 和配置版本。
- LiteLLM virtual key/deployment ACL 作为第二道防线，不能取代 Gateway 授权。
- fallback、模型发现、token count、response retrieval 均执行同一 ACL。
- 日志中的 key 只允许不可逆 hash 或内部 ID。

## 7. 高可用与失败域

- Gateway 无状态横向扩展；token 验证密钥和策略版本可共享。
- LiteLLM 多副本共享 PostgreSQL/Redis；路由、限流和 affinity 不依赖 Pod 内存。
- Provider 故障只影响相应 deployment；Gateway 故障不得回退到容器原始凭据。
- 长流所有中间代理关闭缓冲并配置大于业务 deadline 的 read timeout。
- 配置投影失败时保留最后一个已验证版本并告警，不发布半配置状态。

## 8. 兼容性边界

### Claude

Gateway/LiteLLM 必须保持 Anthropic header/body 开放式透传、SSE ping、thinking signature、tool block、prompt caching 和错误体。非 Claude 模型是否可用由兼容矩阵决定。

### Codex

必须验证 Responses SSE、function call、reasoning item 和状态连续性。Chat Completions 成功不能替代 Responses 验收。

## 9. 辅助模型与 Guardrail 边界

Embedding、Rerank、STT、TTS 当前继续走独立 capability ports 和 PluginModelRuntime。原因：

- 它们不参与 Claude/Codex Agent loop；
- 现有 Dify 插件协议已覆盖；
- 当前真正缺口是旧 `ModelManager` 已删除，消费者需要迁移到窄端口。

Moderation 不作为主模型或普通辅助模型塞入 Gateway use case，而是在请求/响应边界预留独立 Guardrail：

```text
调用方
  → Input Guardrail (ContentSafetyPort)
  → Agent Runtime → Model Gateway
  → Output Guardrail (ContentSafetyPort)
  → 调用方

可选：Tool Input/Output Guardrail
```

`ContentSafetyPort` 由内层策略拥有，中性返回 `allow/block/redact/replace + reason/rule_id/audit_id`；Dify Moderation 插件、LiteLLM Guardrails、第三方服务和企业规则均为外层 adapter。本期不实现这些 adapter 和策略执行。

流式 transport 必须允许未来插入逐块、句段缓冲或完整响应审核，不得将“收到上游 chunk 即永久不可拦截地发送”定义为领域不变量。

后续辅助能力是否迁入 LiteLLM，应按覆盖、迁移成本和供应商支持单独决策。

## 10. 架构守护规则

- Agent Runtime 不得 import Dify ORM、credential resolver 或 LiteLLM admin client。
- Gateway use case 不得依赖 Flask、Docker、Provider SDK schema。
- Provider key 不得进入 Runtime DTO。
- 所有协议入口复用同一授权和逻辑模型解析 use case。
- 新 Runtime 通过新增 transport adapter 接入，不复制凭据和授权逻辑。
- Agent use case 不直接依赖具体 Moderation/Guardrail 产品；内容安全通过策略拥有的 `ContentSafetyPort` 接入。
