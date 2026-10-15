# Plugin 触发器接入 Agent —— PRD

> 状态: 已完成 | 日期: 2026-10-14

## 关联文档

- 需求来源: [plugin-trigger-agent](../01-需求池/plugin-trigger-agent.md)
- 共享底座（强依赖）: [trigger-agent-runtime-bridge](./trigger-agent-runtime-bridge.md)
- 同层触发源（参照）: [schedule-trigger-agent](./schedule-trigger-agent.md)、[webhook-trigger-agent](./webhook-trigger-agent.md)
- 决策记录: [复用策略与分叉裁决](../10-决策记录/plugin-trigger-agent-decisions.md)
- 接口与数据契约: [plugin-trigger-agent](../05-接口与数据契约/plugin-trigger-agent.md)
- 任务拆解: [plugin-trigger-agent](../07-任务拆解与排期/plugin-trigger-agent.md)
- 总体规划: [roadmap](../00-总体规划/roadmap.md)

---

## 背景

原 Dify 的插件触发器生态（GitHub / Telegram / Slack 等第三方事件源 + 订阅 + OAuth）当前在 AgentForge 侧是「管理面半残、执行层整体抽空」：`TriggerManager` / `PluginTriggerProviderController` 是 fail-fast stub，13 个领域实体全 `pass`，`TriggerService.process_endpoint`（事件入口）整文件删除，`/integrations/trigger` 前端入口一打开即 500。

但插件运行时、订阅/OAuth 数据表、事件到达端点全部**健在可复用**，且被删实现有完整源码可回取（`/Users/xiazhiqiang14/o2o/dify-main`）。本需求把这条生态完整对接回 Agent Forge agent：第三方事件源注册成订阅后，事件到达经共享底座唤起一次 Agent Session。

## 目标

1. 恢复 plugin trigger 领域层（第三方事件源列表 + 订阅 + OAuth 管理面），`/integrations/trigger` 不再 500。
2. 事件到达落点从「触发 workflow run」改为「组装 `TriggerContext(trigger_type="plugin")` → `SystemTriggeredSessionService.run()`」。
3. 一订阅可绑定多个 agent，复用 `AppTrigger` 承载，砍掉 `WorkflowPluginTrigger` node 关系。
4. 用户可编辑默认提示词模板，事件变量填充后喂给 Agent（非裸 JSON 拼串）。

## 用户故事

- 作为用户，我在 plugin marketplace 装一个 GitHub 触发插件，授权 OAuth，订阅某个仓库的 issue/webhook 事件，绑定到一个 agent——事件到达时 agent 自动被唤起并处理该事件。
- 作为用户，我一个订阅可以绑定多个 agent（同一事件广播到多 agent），每个 agent 各自持有配置。
- 作为用户，我编辑一条提示词模板（用事件变量占位），触发时 Agent 收到的是一段我用模板拼好的人话，而不是一段 JSON。

## 触发模型

```
第三方事件源（GitHub/Telegram/Slack…）
   │  (provider 插件注册 subscription，事件到达端点 /triggers/plugin/<endpoint_id>)
   ▼
TriggerService.process_endpoint（回取恢复）  事件解析 + 找 subscription + 凭证解密 + 组装 event 变量（事件字段 schema）
   │
   ▼
task 层：从 AppTrigger 读提示词模板（每 agent 一份），用事件变量 {{event.xxx}} 填充 → TriggerContext(text, trigger_type="plugin")
   │
   ▼
SystemTriggeredSessionService.run(app_model, account, trigger_context)   ← 共享底座，唯一落点
   │
   ▼
Agent Session（Claude Agent SDK runtime）  +  WorkflowTriggerLog 审计摘要
```

## 功能范围

**做**：

- 回取恢复 `core/trigger/`（provider/manager/entities/utils）+ `services/trigger/trigger_service.py`，恢复事件源列表/订阅/OAuth 管理面；导入链路不再 `AttributeError`。
- `TriggerContext.trigger_type` 扩展 `"plugin"` 字面量（对齐 schedule/webhook 底座入口）。
- 事件变量 + 提示词模板组装 `text`。
- 订阅→agent 关系由 `AppTrigger`（`source_id`→订阅 + `provider_name` + `trigger_type` 标识为 plugin）承载；删 `WorkflowPluginTrigger` + `sync_plugin_trigger_relationships`。`trigger_type` 的两层字面量（前端 `"trigger-plugin"` / 后端审计落库 `"plugin"`）的精确来源与分层见后端 TRD「字面量分层」。
- `WorkflowTriggerLog` 审计摘要。
- **前端绑定入口 = 访问点页 `TriggerCard` 第三分支 `trigger-plugin`**：绑定交互与订阅/OAuth 配置 UI 落在 [access/page.tsx](../../../web/features/agent-v2/agent-detail/access/page.tsx) 渲染的 `TriggerCard`（schedule/webhook 之后补 plugin 分支），与 `AppTrigger` 一行 = 一个 agent 绑定对齐。当前前端已知 provider endpoint 是 dead stub 并在 [trigger-card.tsx:557-559](../../../web/app/components/app/overview/trigger-card.tsx#L557-L559) 绕开查询，需在恢复 provider 层后一并解锁。

**交给 TRD 定**：

- 事件变量到模板的填充契约（字段引用语法、模板存储、兜底文案）。
- `AppTrigger.source_id` 外键回填 + 同 source_id 多行的迁移策略。

**不做**：

- 重建旧 workflow 引擎/节点/graphon 分发。
- 恢复除 plugin 外的 trigger 源（schedule/webhook 已各自落地）。

## 评审前决策项（已与用户对齐，见决策记录）

1. 复用策略 = 原样移植 + 单点落点改造。
2. 一订阅 → 多 agent，复用 `AppTrigger.source_id` 关联订阅；event_name 不单独落库，运行时从订阅行回取。
3. 事件变量 + 可编辑提示词模板；模板存 `AppTrigger`（每 agent 一份），事件字段用 `{{event.xxx}}` 占位符引用。
4. `WorkflowPluginTrigger` 表 + `sync_plugin_trigger_relationships` 出 migration 删除。

## 验收标准

- [ ] `GET /workspaces/current/trigger-provider/*` 与 `list_trigger_providers` 返回正常（不再 200 报 `AttributeError`），`/integrations/trigger` 能列出插件。
- [ ] 至少一个 OAuth 型 provider（如 GitHub）能完成：订阅 + OAuth 授权 + 绑定 agent；事件到达后经底座唤起一次 Agent Session，`workflow_trigger_logs.outputs` 有审计摘要。
- [ ] 一订阅绑定多 agent 可表达（多行 `AppTrigger` 同 `source_id`），`WorkflowPluginTrigger` 表 + `sync_plugin_trigger_relationships` 清理完毕。
- [ ] 提示词模板可用事件变量填充，Agent 收到 `text` 为模板拼装结果而非裸 JSON。
- [ ] 单元测试覆盖：`process_endpoint` 事件解析、subscription 匹配、模板填充、`TriggerContext(trigger_type="plugin")` 组装。

## 后续需求

（本次不展开，作为 roadmap 后续）

- 事件变量 schema 由 provider 订阅声明统一（避免各 provider 字段引用脱节）。
- 触发运行详情页接入新 Claude SDK runtime 数据源（对齐 `agent-observability-architecture-gap`）。

## 相关决策

- [复用策略与分叉裁决](../10-决策记录/plugin-trigger-agent-decisions.md)