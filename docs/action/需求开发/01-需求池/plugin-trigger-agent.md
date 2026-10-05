# Plugin 触发器接入 Agent（第三方事件源 + 订阅 + OAuth → Agent Session）

> 状态: 已确认 | 日期: 2026-10-05

## 关联文档

- 总体规划: [roadmap](../00-总体规划/roadmap.md)（第二期之后 · 运行分区能力扩展）
- 共享底座（强依赖）: [trigger-agent-runtime-bridge](./trigger-agent-runtime-bridge.md)（事件触发 Agent Session 的统一入口）
- 承接触发源（同层参照）: [schedule-trigger-agent](./schedule-trigger-agent.md)、[webhook-trigger-agent](./webhook-trigger-agent.md)
- 债务来源: [post-deletion-debt](./post-deletion-debt.md)（trigger 执行链「管理层 preserve、执行层 stub」的退出条件）
- PRD: [plugin-trigger-agent](../02-PRD/plugin-trigger-agent.md)
- 关键决策: [plugin-trigger-agent-decisions](../10-决策记录/plugin-trigger-agent-decisions.md)

---

## 一句话

把原 Dify 的**插件触发器生态（第三方事件源 + 订阅 + OAuth）**完整对接回 AgentForge agent——用户用插件把 GitHub / Telegram / Slack 等第三方事件源注册成订阅，事件到达后经共享底座唤起一次 Agent Session，替代已随 workflow 引擎抽空的那层「插件 → workflow run」桥接。

## 优先级

**P1（第二期之后）**——依赖 [trigger-agent-runtime-bridge](./trigger-agent-runtime-bridge.md) 已落地（`SystemTriggeredSessionService` 已实现，schedule/webhook 已接入）。本需求是桥接 PRD 预留的第三类触发源（`AppTriggerType.plugin`），非 deleted 链的硬前置，但补齐后三者触发源才语义完整。

## 背景（实证）

### 现状：plugin 事件源「管理面半残、执行层整体抽空」

阶段 B 债务审计对 trigger 执行链的决策是「管理层 preserve、执行层 stub with 退出条件」。plugin 侧的实际破坏面比 schedule/webhook 更彻底：

- `api/core/trigger/trigger_manager.py` 的 `TriggerManager` 是 fail-fast stub（`__getattr__` 抛 NotImplementedError），`provider.py` 的 `PluginTriggerProviderController` 同 stub。
- `api/core/trigger/entities/entities.py` 与 `api_entities.py` 全空：`TriggerProviderEntity` / `Subscription` / `SubscriptionBuilder` 等 13 个实体全 `pass`。
- `api/core/trigger/utils/encryption.py`（凭证加解密/mask）、`utils/locks.py` 是 stub（函数返回空/None）。
- `api/services/trigger/trigger_service.py` 已被**整文件删除**（原版 302 行，承载事件入口 `TriggerService.process_endpoint`）。

### 现状：但插件运行时、订阅/凭证/OAuth 数据表、事件到达入口全部健在

这是「能否复用 dify 触发器插件」的关键事实，盘点得出的结论是**可以完整复用**：

- `api/core/plugin/impl/trigger.py` 的 `PluginTriggerClient` 完整保留，8 个 RPC 全在（`fetch_trigger_providers` / `fetch_trigger_provider` / `subscribe` / `unsubscribe` / `refresh` / `invoke_trigger_event` / `dispatch_event` / `validate_provider_credentials`）——与 plugin daemon（Node.js 插件运行时）通信的客户端没删。
- plugin daemon 侧实体 `PluginTriggerProviderEntity`（`plugin_daemon.py`）、响应实体 `TriggerInvokeEventResponse` / `TriggerSubscriptionResponse` / `TriggerDispatchResponse`（`request.py`）完整。
- 数据表完整：`TriggerSubscription`（订阅/凭证/endpoint）、`TriggerOAuthTenantClient` / `TriggerOAuthSystemClient`（OAuth）、`WorkflowPluginTrigger`（订阅者关系）、`AppTrigger`（`trigger_type` 已含 `TRIGGER_PLUGIN`、`provider_name` 专为 plugin 预留）。
- OAuth 服务完整：`core/plugin/impl/oauth.OAuthHandler`、`api/services/plugin/oauth_service.py` 的 `OAuthProxyService`。
- 事件到达入口完整：`api/controllers/trigger/trigger.py` 的 `trigger_endpoint(endpoint_id)`、`api/controllers/trigger/webhook.py`。
- `core/trigger/utils/endpoint.py`（触发 URL 生成）完整可用。

### 现状：当前 `/integrations/trigger` 入口直接 500

`api/controllers/console/workspace/trigger_providers.py` 的 `TriggerProviderInfoApi.get`（`/workspaces/current/trigger-provider/<provider>/info`）与 `list_trigger_providers` 调用已删的 `TriggerManager.get_trigger_provider` / `list_all_trigger_providers`，触发 `AttributeError: type object 'TriggerManager' has no attribute 'get_trigger_provider'` → 500。前端 `web/app/components/plugins/plugin-routes.ts` 把 `/integrations/trigger` 路由到 category 'trigger' 的插件列表页，一打开即 500。

### 完整源码可复用

用户已下载原始 Dify 完整源码到 `/Users/xiazhiqiang14/o2o/dify-main`。被删的 `core/trigger/` 整层 + `services/trigger/trigger_service.py` 原版实现完整可回取（`provider.py` 421 行 / `trigger_manager.py` 285 行 / `entities/entities.py` 287 行 / `encryption.py` 152 行 / `locks.py` 12 行 / `trigger_service.py` 302 行）。

## 范围（待 PRD 收敛）

**做（本次目标）**：

- **恢复 plugin trigger 领域层**：从 `dify-main` 取回 `core/trigger/` 被删实现（provider/manager/entities/utils）+ `services/trigger/trigger_service.py`，恢复「第三方事件源列表 + 订阅 + OAuth」管理面。
- **落点改造**：把「事件到达 → 触发 workflow run」换成「事件到达 → 组装 `TriggerContext(trigger_type="plugin")` → `SystemTriggeredSessionService.run(...)`」。
- **订阅者模型**：一订阅绑定多 agent（对齐用户决策），复用 `AppTrigger` 承载，砍掉 `WorkflowPluginTrigger` + `sync_plugin_trigger_relationships`。
- **前端管理面**：恢复 `/integrations/trigger` 插件列表、订阅、OAuth 配置 UI（去 workflow 绑定语义）。

**交给 TRD 探索决定**：

- 事件变量到 `text` 的模板拼装精确契约（用户已选「事件变量 + 提示词模板」）。
- 「一订阅→多 agent」用 `AppTrigger.source_id` 关联订阅的精确落库形态。

**明确不做（本次）**：

- schedule / webhook 触发源（已各自落地）。
- 重建旧 workflow 引擎、旧 workflow 节点、`graphon` 分发语义（`agentforge-target.md` 明令不重建）。
- 完整消息流留存、独立审计投影、脱敏管线、可配置保留期（对齐 bridge 简单方案）。

## 退出条件

- 第三方事件源（至少一个 OAuth 型 provider，如 GitHub）可被订阅、配置 OAuth，事件到达后经共享底座唤起一次 Agent Session，有 `WorkflowTriggerLog` 审计摘要。
- `/integrations/trigger` 不再 500，能列出插件、管理订阅。
- 「一订阅→多 agent」绑定可用 `AppTrigger` 表达，`WorkflowPluginTrigger`/`sync_plugin_trigger_relationships` 清理完毕。
- 被删的 `core/trigger/` 领域实体 + 加密工具恢复，导入链路不报 `AttributeError`。

## 依赖与时序

- **强依赖** [trigger-agent-runtime-bridge](./trigger-agent-runtime-bridge.md)：没有 `SystemTriggeredSessionService` 落点，第三方事件无处派发。
- **可回取来源** `/Users/xiazhiqiang14/o2o/dify-main`：被删实现的原版源码。
- 间接依赖 config-injection / Session 持久化（同底座依赖）。

## 已澄清问题（PRD 评审已定）

1. **「一订阅→多 agent」落库**：只复用 `AppTrigger.source_id` 关联订阅（一行 = 一个 agent 的一次订阅；`source_id`→`TriggerSubscription.id`，`trigger_type=TRIGGER_PLUGIN`，`provider_name` 存 provider）；event_name 不单独落库，运行时从订阅行回取。表结构零改动。
2. **事件变量 + 提示词模板**：模板存 `AppTrigger`（每 agent 一份，可各自不同），事件字段用 `{{event.xxx}}` 占位符引用，运行时从订阅声明的事件变量 schema 提取填充。
3. **旧表处置**：`WorkflowPluginTrigger` 表 + `sync_plugin_trigger_relationships` 出 migration 删除，订阅→agent 关系仅由 `AppTrigger` 承载。