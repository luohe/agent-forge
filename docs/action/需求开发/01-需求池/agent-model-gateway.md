# Agent 多模型统一网关

> 状态: 草稿 | 优先级: P0（对外开放前必做） | 日期: 2026-09-17

## 关联文档

- 总体规划: [AgentForge 开发路线图](../00-总体规划/roadmap.md)
- 配置运行时路线: [Agent 完整配置接入运行时](../00-总体规划/agent-config-runtime-roadmap.md)
- 前置需求: [Agent 配置注入](./agent-config-injection.md)
- 相邻需求: [Agent 密钥库](./agent-secret-store.md)、[Agent Runtime 网络出口隔离](./agent-runtime-network-quota-hardening.md)、[Agent 发布数据层](./agent-publish-data-layer.md)
- 已知缺陷: [模型凭据环境变量泄漏](../11-系统缺陷/agent-runtime-model-credential-env-leak.md)
- PRD: [Agent 多模型统一网关](../02-PRD/agent-model-gateway.md)
- 架构设计: [Agent 多模型统一网关架构](../04-架构设计/agent-model-gateway-architecture.md)
- 决策记录: [Agent 多模型统一网关决策](../10-决策记录/agent-model-gateway-decisions.md)

## 一句话

在所有 Agent Runtime 与模型 Provider 之间建设共享模型数据面：Agent 容器只持有短期、最小权限的平台令牌，通过各自原生协议访问 AgentForge Model Gateway；长期 Provider 凭据留在受信服务端，并由 LiteLLM 完成多 Provider 协议适配与路由。

## 背景

当前 Claude Agent 容器会收到 `ANTHROPIC_API_KEY` 或 `ANTHROPIC_AUTH_TOKEN`。容器同时开放 Bash、MCP 和插件能力，因而 Agent 或提示词注入可以读取并外带长期 Provider 凭据。这是已确认的高严重度运行时边界缺陷。

同时，平台后续需要接入 Codex 等其他 Agent Runtime。若继续为每个 Runtime 单独注入 Provider 凭据并实现 Provider 适配，将重复建设认证、协议转换、路由、限流、成本和审计能力。

## 目标

- Provider 长期凭据不进入 Agent 容器环境、命令行、文件系统或工具上下文。
- Claude Agent SDK 使用 Anthropic Messages API，Codex 使用 OpenAI Responses API。
- 多种 Runtime 共享统一的逻辑模型、模型授权、路由、预算、限流和审计数据面。
- 复用 Dify Model 的 Provider 目录、凭据管理、租户隔离和模型配置能力。
- 通过兼容等级和回归矩阵管理非原生模型，不把“协议可转换”宣传为“能力完全等价”。

## 范围

### P0

- 独立部署 LiteLLM 模型数据面。
- 建立 AgentForge Model Gateway 业务边界。
- Claude `/v1/messages` 与 Codex `/v1/responses` 双原生协议入口。
- Runtime 短期令牌和 tenant/app/runtime/model ACL。
- Provider 长期凭据服务端托管，不再注入 Agent 容器。
- 流式响应、工具调用、错误透传、基础用量与审计。
- 精确版本锁定和双协议回归门禁。

### P1

- `/v1/messages/count_tokens` 和授权范围内的 `/v1/models`。
- 同模型多部署、重试、冷却和 fallback。
- 预算、RPM、TPM、并发限制。
- Provider/模型兼容矩阵自动化。
- Codex Responses 状态与部署亲和性。

## 非目标

- 首期不承诺所有非 Claude 模型完整驱动 Claude Agent SDK。
- 不在 AgentForge 自研全部 Provider 协议转换器。
- 不让 LiteLLM接管 AgentForge 的租户、App、发布和 RBAC 规则。
- 不在本需求中把 Embedding、Rerank、STT、TTS 强制迁入 LiteLLM。
- 本期不接入 Moderation/内容安全执行逻辑，但必须保留独立 Guardrail 扩展边界：输入进入 Agent 前、输出返回调用方前，以及可选的工具调用前后均可挂接中性 `ContentSafetyPort`；不得把“模型流必须无条件直接返回”固化为不可扩展契约。
- 不与 `env.secret_refs` 密钥库合并；二者只可复用基础安全设施。

## 退出条件

- Agent 容器中无法通过 `env`、`/proc/self/environ`、Bash、MCP、插件、workspace、日志或容器 inspect 获取长期 Provider 凭据。
- Claude Agent SDK 和 Codex 分别通过原生协议完成真实流式工具任务。
- Runtime token 只能访问绑定的 tenant/app/runtime/model，过期、撤销和越权均拒绝。
- Provider 凭据轮换无需重建容器或重新注入明文长期凭据。
- fallback 不得越过模型 ACL。
- 未通过兼容矩阵的 Runtime/Provider/Model 组合不能进入默认生产路由。
