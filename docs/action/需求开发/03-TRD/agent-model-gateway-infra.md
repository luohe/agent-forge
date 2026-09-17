# Agent 多模型统一网关 — 基础设施 TRD

> 状态: 草稿 | 日期: 2026-09-17

## 关联文档

- PRD: [Agent 多模型统一网关](../02-PRD/agent-model-gateway.md)
- 架构设计: [Agent 多模型统一网关架构](../04-架构设计/agent-model-gateway-architecture.md)
- 后端 TRD: [模型网关后端](./agent-model-gateway-backend.md)
- Integration TRD: [模型协议集成](./agent-model-gateway-integration.md)
- Data TRD: [模型网关数据](./agent-model-gateway-data.md)
- 发布运维: [Agent 多模型统一网关发布运维](../09-发布运维/agent-model-gateway.md)

## 概述

本文定义 AgentForge Model Gateway 与 LiteLLM 的部署、安全、容量和高可用要求。两者均部署在受信服务区，不进入 App 容器。

## 部署拓扑

```text
App Nodes / Agent Containers
  → internal inference endpoint
  → AgentForge Model Gateway replicas
  → LiteLLM proxy replicas
  → provider egress

Control Plane
  → Gateway policy/config API
  → LiteLLM restricted admin API
  → PostgreSQL / Redis / Secret Manager
```

管理入口不得从 Agent 节点或公网直接访问。

## 服务职责

### AgentForge Model Gateway

- 无状态推理代理；
-短期 token 验证；
-模型 ACL 和逻辑模型解析；
-业务审计 metadata；
-转发 Anthropic/Responses 流。

### LiteLLM

-协议转换；
- Provider deployment；
-路由、重试、fallback、cooldown；
-技术用量和成本；
- virtual key/下游服务认证。

## Secret 管理

- Provider key 与 LiteLLM master key 存入 Secret Manager 或等价受控密钥系统。
- 不写入 Git、普通 Compose env 文件、App workspace 或 Agent container env。
- 若 LiteLLM 使用数据库加密凭据，固定并备份其 salt/encryption key；轮换须有独立迁移流程。
- 生产禁止自动读取本地 `.env`。
- 审计、健康检查和错误页面不得回显 secret。

## 网络边界

- App 容器只能访问 Model Gateway 推理入口，不直接访问 LiteLLM 管理面或 Provider endpoint。
- Model Gateway 只能访问 LiteLLM 推理面和必要的策略/审计存储。
- 仅配置同步组件可访问 LiteLLM admin API。
- LiteLLM 对 Provider 的出站纳入统一 egress 规则。
- Runtime token 在管理入口必须被拒绝。
- 内部链路生产环境采用 TLS；跨主机时优先 mTLS 或服务身份认证。

本需求应与 `agent-runtime-network-quota-hardening` 协同：容器 deny-by-default 后明确放行 Model Gateway，不放行任意 Provider endpoint。

## 高可用

- Model Gateway 与 LiteLLM 均至少双副本。
- LiteLLM 多副本共享 PostgreSQL 和 Redis，用于 key、预算、路由、限流和 affinity。
- Serving Pod 不执行重复 schema migration；migration 由独立 Job 完成。
- readiness 必须验证依赖可用性，但不得把单个 Provider 故障等价为整个 Gateway 不健康。
- 配置投影使用幂等 upsert，并可从 Dify 控制面重建。

## 流式连接

- Nginx/Ingress/Service Mesh 关闭响应缓冲。
- read timeout 大于 Agent Run 业务 deadline，并允许长 thinking 期间 ping。
-客户端断开及时关闭下游连接和审计上下文。
- 所有中间层保持 event 顺序与 `Content-Type`。

## 容量与限流

- 分别设置 tenant、app、runtime token、逻辑模型和 deployment 维度的并发/RPM/TPM/预算。
- Gateway 只做业务级门禁；高频 token 计数和 Provider routing 由 LiteLLM/Redis 负责。
- 限流为 fail-closed；Redis/DB 故障时不得在公网或多租户生产环境绕过授权。
- 压测覆盖长流、长 thinking、并行子 Agent、大量短请求和 Provider 429。

## 配置项

建议新增，名称实施时按现有 DifyConfig 规范确认：

```text
AGENT_MODEL_GATEWAY_URL
AGENT_MODEL_GATEWAY_ISSUER
AGENT_MODEL_GATEWAY_AUDIENCE
AGENT_MODEL_GATEWAY_TOKEN_TTL_SECONDS
AGENT_MODEL_GATEWAY_POLICY_VERSION
LITELLM_PROXY_URL
LITELLM_ADMIN_CREDENTIAL_REF
LITELLM_INFERENCE_CREDENTIAL_REF
LITELLM_VERSION
```

App 容器只接收 Gateway URL、短期 token 和逻辑模型。

## 发布要求

- LiteLLM 镜像使用 digest 或精确 tag，禁止 `latest`。
- 固定 Claude Agent SDK/CLI 和 Codex CLI 版本组合。
- 部署前执行配置校验、双协议 smoke test 和 migration dry-run。
- 灰度期间新旧调用链不可共享同一长期 credential 注入 fallback。

## 可观测性

指标：

- 请求量、成功率、TTFT、总耗时；
-活跃流和流中断；
-各 Provider/deployment 429、5xx、timeout；
-retry/fallback/cooldown；
- token 与成本；
-授权拒绝和 token 过期；
-配置投影延迟与失败。

日志只记录 key hash/JTI hash，不记录 token 或 Provider key。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| Gateway 成为公共故障点 | 所有 Runtime 无法调用模型 | 多副本、就近部署、容量和故障演练 |
| LiteLLM 升级破坏协议 | Agent 工具或会话异常 | 精确锁版、影子验证、兼容矩阵、快速回滚 |
| 数据库/Redis 故障 | ACL、路由或限流失效 | 生产 fail-closed、明确降级和告警 |
| 管理面暴露 | 可读取或篡改 Provider 配置 | 网络隔离、独立凭据、最小权限 |
| 双层重试放大流量 | 成本和雪崩 | 统一总 retry budget，避免客户端与网关无界叠加 |
