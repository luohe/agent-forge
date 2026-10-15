# 入站 Webhook 触发 Agent（Inbound Webhook → Agent Session）

> 状态: 已完成 | 日期: 2026-10-14 | 核对: 入站路由受理后返回 202，Agent 执行在 worker 经底座完成；console URL 与 trigger-card 已接入

## 关联文档

- 总体规划: [roadmap](../00-总体规划/roadmap.md)（第二期之后 · 运行分区能力扩展）
- 目标形态: [modules-runtime](../../目标形态/modules-runtime.md)（Trigger Controller = Webhook/Plugin 入口，:150）、[modules-capability](../../目标形态/modules-capability.md)（webhook/trigger 归为 Hook 的 `http` 处理器，:151-156）
- 共享底座（强依赖）: [trigger-agent-runtime-bridge](./trigger-agent-runtime-bridge.md)（事件触发 Agent Session 的统一入口）
- 债务来源: [post-deletion-debt](./post-deletion-debt.md)（:24-25 明确要求把 `trigger_workflow_execution` 替换为 AgentForge runtime 调用，并确认 `WebhookTriggerData` 是否需重定义）
- PRD: [webhook-trigger-agent](../02-PRD/webhook-trigger-agent.md)（已确认）
- TRD: [webhook-trigger-agent-backend](../03-TRD/webhook-trigger-agent-backend.md)（已确认）
- 决策记录: [webhook-trigger-agent-decisions](../10-决策记录/webhook-trigger-agent-decisions.md)（已确认）

---

## 一句话

让**外部系统通过 HTTP 打入一个 webhook 就能唤起 Agent 执行**——入站路由与解析层已保留，本需求把它接到共享底座上，替代已被 stub 掐断的「webhook 触发跑 workflow」。

## 优先级

**P1（第二期之后）**——依赖 [trigger-agent-runtime-bridge](./trigger-agent-runtime-bridge.md) 先落地。相比定时触发，本需求额外背负**入站攻击面**（鉴权、体积/配额、重放），安全审查更重；若业务上外部集成价值更急可优先，否则建议排在定时触发之后。

## 背景（实证）

### 入站链路：路由 + 服务 + 模型都在，仅执行层 stub

- **路由注册并运行**：`/triggers/webhook/<id>`、`/triggers/webhook-debug/<id>`（`api/controllers/trigger/webhook.py`）、`/triggers/plugin/<endpoint_id>`（`controllers/trigger/trigger.py`）。
- **服务层完整保留**：`WebhookService`（`api/services/trigger/webhook_service.py`）含 5 种 content-type 解析、参数/配额校验、debug 事件总线、`generate_webhook_response`。
- **断点：执行核心是 stub**。`trigger_workflow_execution`（`webhook_service.py:796`）直接 `raise NotImplementedError`，退出条件 "webhook-triggered agent execution"；`api/core/trigger/trigger_manager.py`、`api/core/workflow/nodes/trigger_webhook/entities.py` 均为 fail-fast/shell stub。
- **数据模型保留**：`WorkflowWebhookTrigger`、`AppTrigger`、`WorkflowTriggerLog`（`api/models/trigger.py`）。App 创建时的 trigger 同步事件 `api/events/event_handlers/sync_webhook_when_app_created.py` 存在。

### 出站方向：完全缺失（不在本需求）

全库无系统主动向外发 webhook 的机制（`api/app_factory.py:63` 那句 "Webhook senders retry on 5xx" 只是描述外部调用方如何解读返回码的注释）。出站通知若需要，另立需求。

## 范围（待 PRD 收敛）

**做（本次目标）**：

- **接通入站执行**：把 `trigger_workflow_execution` 从 stub 改为**经共享底座唤起 Agent Session**，透传解析后的入站 payload 作为会话输入。
- **触发数据契约**：确认/重定义 `WebhookTriggerData`（[post-deletion-debt:24-25](./post-deletion-debt.md) 已列此待确认项）以适配底座的 `TriggerData` 契约。
- **入站安全**：webhook 鉴权（token/签名）、请求体大小与频率限制、租户/App 归属校验；复用 `WebhookService` 已有的配额校验。
- **同步响应**：沿用 `generate_webhook_response`——外部调用方能拿到合理的即时响应（受理/拒绝），而非等待整个会话完成。
- **debug 通道**：保留 `/webhook-debug/<id>` 的调试事件总线，便于配置期联调。

**交给 TRD 探索决定**：

- 入站唤起是「同步等首段结果」还是「受理即返回 + 异步执行」；与底座会话生命周期如何对齐。
- webhook/trigger 是否按 [modules-capability](../../目标形态/modules-capability.md) 的方向统一到 Hook 的 `http` 处理器抽象，还是保持独立 Trigger Controller。

**明确不做（本次）**：

- 事件触发的会话启动入口本身（由共享底座提供）。
- 出站 webhook 通知、plugin 触发源、schedule 触发源。

## 退出条件

- 外部 HTTP 请求打到 `/triggers/webhook/<id>` 能经鉴权/配额校验后唤起一次 Agent Session，payload 作为会话输入，有 `WorkflowTriggerLog` 记录。
- 审计口径继承底座 [trigger-agent-runtime-bridge](./trigger-agent-runtime-bridge.md) 的**简单方案**：只落执行摘要 + 固定 TTL，不在本需求做完整消息流留存或独立审计投影；入站 payload 是否入 `trigger_data` 摘要须遵守简单方案，不额外建脱敏管线。
- 未授权/超配额/超大请求被正确拒绝，`generate_webhook_response` 返回合理响应码。
- 唤起的会话以正确租户身份执行、租户隔离，A 租户的 webhook 不能触到 B 租户的 App。
- `WebhookTriggerData → 底座 TriggerData` 契约有定义并落地；`/webhook-debug` 联调可用。

## 依赖与时序

- **强依赖** [trigger-agent-runtime-bridge](./trigger-agent-runtime-bridge.md)：没有「系统事件 → 会话」入口，`trigger_workflow_execution` 无处路由。
- 间接依赖第二期 Session 持久化与 config-injection（同底座依赖）。
- 安全边界须走项目安全审查（涉及入站、租户、凭证）。

## 待澄清问题（进入 PRD 前）

1. webhook 鉴权方式：静态 token / HMAC 签名 / 两者可选？
2. 入站 payload 到会话输入的映射是固定模板还是用户可配置。
3. 同一 webhook 短时间被高频打入的去重/限流与会话并发上限。
