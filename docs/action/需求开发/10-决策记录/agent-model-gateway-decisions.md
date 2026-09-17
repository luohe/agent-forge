# Agent 多模型统一网关决策

> 状态: 草稿 | 日期: 2026-09-17

## 关联文档

- 需求来源: [Agent 多模型统一网关](../01-需求池/agent-model-gateway.md)
- PRD: [Agent 多模型统一网关](../02-PRD/agent-model-gateway.md)
- 架构设计: [Agent 多模型统一网关架构](../04-架构设计/agent-model-gateway-architecture.md)
- 前序决策: [Agent 配置注入决策](./agent-config-injection-decisions.md)、[App 容器运行时决策](./claude-agent-sdk-client-migration-app-runtime-decisions.md)

## 背景

现有实现将 Provider 长期凭据注入可执行 Bash/MCP/插件的 Agent 容器。与此同时，未来 Claude Agent SDK、Codex 等 Runtime 需要共享多 Provider 模型能力。本 ADR 选择新的模型访问边界。

## ADR-1：采用共享 LiteLLM 数据面

### 决策

LiteLLM 作为独立共享服务部署在所有 Agent Runtime 之下、模型 Provider 之上。不得嵌入每个 Agent 容器，也不得绑定到单一 Runtime adapter。

### 原因

- 已提供 Anthropic Messages、OpenAI Responses 和多 Provider adapter。
- 避免平台重复实现协议转换、路由、fallback 和成本统计。
- 独立服务便于版本锁定、容量治理和多 Runtime 复用。

### 后果

新增关键基础设施依赖，需配置高可用、版本回归和故障隔离。LiteLLM 文档中的“支持”不替代 AgentForge 的真实兼容验证。

## ADR-2：AgentForge 保留独立业务 Gateway

### 决策

Runtime 不直接持有 LiteLLM master key，也不直接访问管理面。AgentForge Model Gateway 位于 Runtime 与 LiteLLM 之间，负责短期令牌、tenant/app/runtime/model 授权、逻辑模型映射和审计归属。

### 原因

LiteLLM 的 team/key 模型不能替代 AgentForge 的 App owner chain、发布状态、runtime role 和产品权限。把业务规则写进 LiteLLM 配置会造成领域边界倒置和供应商锁定。

### 后果

Gateway 必须保持轻量，不自行重写复杂模型协议；协议 body 和 stream 原则上透明转发给 LiteLLM。

## ADR-3：不同 Agent Runtime 保持原生 wire protocol

### 决策

- Claude Agent SDK 使用 Anthropic Messages。
- Codex 使用 OpenAI Responses。
- 后续 Runtime 优先使用其正式原生协议。

### 原因

Agent Runtime 对 thinking、tool event、cache、session 和 streaming 语义有不同依赖。强制统一成 Anthropic 或 Chat Completions 会损失能力并扩大平台翻译责任。

### 后果

Gateway 对外存在多个协议入口，但共享统一鉴权、逻辑模型、路由和审计核心。

## ADR-4：长期 Provider 凭据不进入 Agent 执行环境

### 决策

Agent 容器仅持有短期 scoped token 和 Gateway 地址。Provider 长期 key 只存在于 Dify 凭据库、Secret Manager 或受信 Gateway/LiteLLM 侧。

此决策显式取代 App Runtime ADR-6 中“第一期接受 API Key 注入容器”的临时安全例外；App 绑定 Node、每 App 容器和 AppRuntime 抽象继续有效。

### 禁止

长期 key 不得进入：

- 容器环境变量；
- 命令行；
- workspace 或 Claude 配置目录；
- Agent prompt/tool context；
- Runtime 请求 payload；
- 日志、trace、异常、容器 label 或 fingerprint。

### 后果

凭据轮换不再要求重建 Agent 容器；Gateway 不可用时必须 fail-closed，禁止回退旧 key 注入路径。

## ADR-5：Dify Model 是控制面，不是 Agent 主推理循环

### 决策

复用 Dify Model 的 Provider 目录、凭据、模型配置、Tenant/RBAC 和插件生命周期。Claude/Codex 的主模型请求进入 Model Gateway/LiteLLM，不再由 Dify `ModelManager` 或 Plugin LLM invocation 驱动 Agent loop。

Embedding、Rerank、STT、TTS 暂时保留独立 PluginModelRuntime 路径，后续按能力端口迁移。Moderation 本期不接入执行链，但保留独立 Guardrail/`ContentSafetyPort` 边界，不归入 Agent 主模型协议。

### 后果

需要建立 Dify Model 配置到逻辑模型和 LiteLLM deployment 的受控投影，不能让 LiteLLM 反向成为产品事实源。

## ADR-6：兼容性按组合分级，而非按 Provider 类型推断

### 决策

兼容记录的最小键为：

```text
runtime type/version + gateway version + provider + model
```

等级为 `FULL / STANDARD / BASIC / UNSUPPORTED`。未验证组合默认不支持生产发布。

### 原因

协议可转换不代表模型能正确支持 Claude/Codex 的工具、reasoning、缓存和上下文行为；网关和 Runtime 升级也会改变兼容性。

## ADR-7：Fallback 优先保持模型语义

### 决策

优先同模型跨渠道或跨 deployment fallback。跨模型家族 fallback 默认关闭，仅在目标模型达到相应兼容等级且产品策略显式允许时启用。

所有 fallback 都必须重新执行模型 ACL，并启用 LiteLLM 的 fallback access enforcement。

## ADR-8：内容安全作为独立 Guardrail 扩展

### 决策

本期不实现 Moderation 调用和内容安全策略，但在输入、输出及可选工具调用边界保留中性 `ContentSafetyPort`。Agent use case 不依赖 Dify Moderation、LiteLLM Guardrails 或第三方安全 SDK；这些只作为外层 adapter。

中性审核结果至少支持 `allow / block / redact / replace`，并携带原因、规则 ID 和审计 ID。流式契约不得写死为永久无条件透传，以允许后续逐块、句段缓冲或完整响应审核。

### 后果

本期模型网关不因 Moderation 增加延迟或范围，但后续接入无需重构 Agent Runtime、Gateway 授权核心或客户端终态模型。

## ADR-9：与 Agent Secret Store 分离

### 决策

本需求只治理模型 Provider 凭据的消费边界；`agent-secret-store` 继续治理 Agent 工具和脚本使用的 `env.secret_refs`。

两者可共享 KMS、Secret Manager 或 token 基础设施，但不共享“把明文 secret 注入 Agent 容器”的默认行为。

## 待验证而非已确认事项

- LiteLLM 具体版本及许可证、Enterprise 功能边界。
- Codex Responses 状态端点和 `previous_response_id` 是否纳入首期。
- Provider 凭据采用同步到 LiteLLM，还是 Gateway 请求期动态解析。
- Gateway 独立进程还是 API 内部独立部署单元。
- 非 Claude 模型驱动 Claude Agent SDK 的首批白名单。
