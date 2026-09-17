# Agent 密钥库（env.secret_refs 存储与运行时注入）

> 状态: 草稿 | 优先级: 待定（第一刀后续工程） | 日期: 2026-09-01

## 关联文档

- 需求来源: [agent-config-injection](./agent-config-injection.md)（第一刀「独立后续工程」之一）
- 决策记录: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)（决策 16 — env.secret_refs）
- 相关需求: [agent-tool-bridge](./agent-tool-bridge.md)（同批规划）、[agent-permission-hitl](./agent-permission-hitl.md)（凭证与权限边界）、[agent-model-gateway](./agent-model-gateway.md)（模型 Provider 长期凭据隔离）

---

## 一句话

为 agent 设计**密钥库**：让编辑者能声明 agent 运行所需的密钥（`env.secret_refs`），并在容器运行时安全注入，不把明文密钥落进配置存储。

## 优先级

**待做（后续工程）**——ADR 决策 16 明确「先不做，独立后续项」，存储方式（明文/加密引用/加密 value）留待独立设计时定。

## 背景（实证，路径相对 `api/`）

- `AgentSoulConfig` 的 `env.secret_refs` 当前是**纯空壳 schema**——无 service / resolver / 运行时注入，无人填写（ADR 决策 16）。
- **存储风险（ADR 已记录，非约束）**：`AgentSoulConfig` 当前明文 JSON 存储不加密（`JSONModelColumn`）。若 secret_refs 用 `value` 字段存明文密钥，会明文落进 `AgentConfigDraft`/`AgentConfigSnapshot`。用户明确决定：**不现在钉死「只存加密引用、禁明文 value」纪律**，留待本需求独立设计。
- 关联安全洞：config-injection 已记录「node 级共享 Anthropic key」问题（`AgentSoulSdkConfig.api_key` 运行时解析，`types.py:41` + `:68` 注释防泄漏）。密钥库设计需与之对齐——agent 自有密钥 vs 平台 key 的边界。

## 范围（待 PRD 收敛）

- **做**：密钥的声明（配置期）、存储（加密方案）、运行时注入（容器 env / resolver）、多租户隔离。
- **待定**：存储形态——明文 value / 加密 value / 只存对外部密钥服务的加密引用。

## 与模型网关的边界

- 本需求管理 Agent 工具和脚本使用的 `env.secret_refs`。
- [agent-model-gateway](./agent-model-gateway.md) 管理模型 Provider 长期凭据的消费边界，要求该凭据不进入 Agent 容器。
- 两者可以共享 KMS、Secret Manager 或短期令牌设施，但不能把“加密存储”误当成“运行时不泄露”，也不能默认复用明文容器 env 注入。

## 待澄清问题（启动时）

1. 存储形态三选一：明文 / 加密 value / 加密引用（指向外部 secret manager）？
2. 与「node 级共享 key」洞的关系：密钥库是否同时承接 per-agent/per-tenant Anthropic key 的隔离？
3. 密钥作用域：agent 级、租户级默认 + agent 覆盖？
4. `AgentSoulConfig` 明文 JSON 存储的加密改造是否是本需求前置。
