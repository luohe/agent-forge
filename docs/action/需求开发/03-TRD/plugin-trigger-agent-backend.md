# Plugin 触发器接入 Agent — 后端 TRD

> 状态: 已完成 | 日期: 2026-10-14

## 关联文档

- PRD: [plugin-trigger-agent](../02-PRD/plugin-trigger-agent.md)
- 需求来源: [plugin-trigger-agent](../01-需求池/plugin-trigger-agent.md)
- 决策记录: [复用策略与分叉裁决](../10-决策记录/plugin-trigger-agent-decisions.md)
- 共享底座 PRD: [trigger-agent-runtime-bridge](../02-PRD/trigger-agent-runtime-bridge.md)
- 共享底座 TRD（落点契约）: [trigger-agent-runtime-bridge-backend](./trigger-agent-runtime-bridge-backend.md)
- 接口与数据契约: [plugin-trigger-agent](../05-接口与数据契约/plugin-trigger-agent.md)
- 任务拆解: [plugin-trigger-agent](../07-任务拆解与排期/plugin-trigger-agent.md)
- 可回取原版源码: `/Users/xiazhiqiang14/o2o/dify-main/api/core/trigger/`、`/Users/xiazhiqiang14/o2o/dify-main/api/services/trigger/trigger_service.py`

---

## 概述

把原 Dify 的插件触发器生态（第三方事件源 + 订阅 + OAuth）对接回 AgentForge agent。策略 A「原样移植 + 单点落点改造」：从 `dify-main` 取回被 stub/删除的 `core/trigger/` 领域层 + `trigger_service.py` 事件入口，恢复「事件源列表 / 订阅 / OAuth」管理面；唯一的落点改造是把「事件到达 → 触发 workflow」换成「事件到达 → 组装 `TriggerContext(trigger_type="plugin")` → `SystemTriggeredSessionService.run()`」。

订阅→agent 关系复用 `AppTrigger`（`source_id`→订阅 + `provider_name` + `trigger_type=TRIGGER_PLUGIN`），删 `WorkflowPluginTrigger` 表与 `sync_plugin_trigger_relationships`。事件变量 + 提示词模板组装 `text`。

本 TRD 覆盖后端（`api/`）；前端绑定入口见 `trigger-frontend-entry-frontend.md`（PRD 已锚定访问点页 `TriggerCard` 第三分支）。

## 模块结构

| 文件 | 类型 | 职责 |
|---|---|---|
| `api/core/trigger/provider.py` | 恢复 | `PluginTriggerProviderController` 完整实现（从 dify-main 回取，替代 stub） |
| `api/core/trigger/trigger_manager.py` | 恢复 | `TriggerManager` 完整实现（get/list/invoke/subscribe/unsubscribe/refresh） |
| `api/core/trigger/constants.py` | 恢复 | 三个 `TRIGGER_*_NODE_TYPE` 从空串恢复真实值（`"trigger-plugin"`/`"trigger-schedule"`/`"trigger-webhook"`） |
| `api/core/trigger/entities/entities.py` / `api_entities.py` | 恢复 | 领域实体（`TriggerProviderEntity`/`Subscription`/`SubscriptionBuilder` 等） |
| `api/core/trigger/utils/encryption.py` / `locks.py` | 恢复 | 凭证加解密/mask、锁工具 |
| `api/services/trigger/trigger_service.py` | 恢复+改造 | `process_endpoint` 事件入口；尾部 workflow 分发改为 agent 派发 |
| `api/services/system_triggered_session_service.py` | 修改 | `trigger_type` Literal 加 `"plugin"`；`_TRIGGER_TYPE` map 加 `plugin→AppTriggerType.PLUGIN` |
| `api/tasks/trigger_processing_tasks.py` | 改造 | `dispatch_triggered_workflows` / `invoke_trigger_event`：subscriber 反查从 `WorkflowPluginTrigger` 改为 `AppTrigger`；落点 `dispatch_triggered_workflows_async` → agent 派发 |
| `api/models/trigger.py` | 删表 | drop `WorkflowPluginTrigger`（migration） |
| `api/controllers/console/workspace/trigger_providers.py` | 隐性修复 | 恢复 `TriggerManager` 后 `list_trigger_providers`/`get` 不再 500（不改 controller，删 stub 即好） |
| `migrations/versions/` | 新增 | drop `workflow_plugin_triggers` 表 |

## 核心设计

### 复用策略：原样移植 vs 落点改造的分界

分界点恰在「订阅者反查 + 最终派发」两处。上游（事件解析、找 subscription、凭证解密、`invoke_trigger_event` 拿事件变量）**原样复用**；下游（`dispatch_triggered_workflows_async.delay()`）是唯一要改的落点。

```
TriggerService.process_endpoint（恢复）
  → 解析 endpoint_id + 事件 → 找 TriggerSubscription → 凭证解密 → 组装 event
  → 入队 dispatch_triggered_workflows（恢复的可复用部分）
       │
       ▼   （唯一落点改造处）
  dispatch_triggered_workflows（改造）
    subscriber 反查：WorkflowPluginTrigger → AppTrigger（trigger_type=TRIGGER_PLUGIN，source_id→订阅）
       │   每个 AppTrigger 一行 = 一个 agent 的一次订阅（一订阅→多 agent 广播）
       ▼
    invoke_trigger_event → 拿事件变量表（provider subscription schema）
       ▼
    读该 agent 的提示词模板（AppTrigger 侧），{{event.xxx}} 填充 → text
       ▼
    SystemTriggeredSessionService.run(app, owner, TriggerContext(trigger_type="plugin", text=...))
```

### `TriggerContext` 承接（底座接缝，最小改动）

当前 [system_triggered_session_service.py:58](../../../api/services/system_triggered_session_service.py#L58)：

```python
trigger_type: Literal["schedule", "webhook"]
```

改两处，语义对齐 schedule/webhook：

```python
trigger_type: Literal["schedule", "webhook", "plugin"]

_TRIGGER_TYPE = {
    "schedule": AppTriggerType.SCHEDULE,
    "webhook": AppTriggerType.WEBHOOK,
    "plugin": AppTriggerType.PLUGIN,   # 需新增字面量，见下
}
```

**关键**：`AppTriggerType` 当前（[api/models/enums.py:79-93](../../../api/models/enums.py#L79-L93)）**没有 `PLUGIN = "plugin"`** 成员——只有空串的 `TRIGGER_PLUGIN = TRIGGER_PLUGIN_NODE_TYPE`（旧 workflow 节点残留），以及 agent-mode 审计字面量 `WEBHOOK="webhook"` / `SCHEDULE="schedule"`（注释明确「aligned to `TriggerContext.trigger_type`」）。因此须在 `AppTriggerType` 仿照 `WEBHOOK/SCHEDULE` **新增 `PLUGIN = "plugin"`**，供 `_TRIGGER_TYPE` map 落库存 `"plugin"` 审计字面量。

`text` 承载「模板填充结果」，`metadata` 承载 `PluginTriggerMetadata`（provider/endpoint/event_name/icon/`invoke_response.variables` 等，供审计）。`timeout` 由订阅配置决定（对齐底座：超时须触发源侧配置，不沿用 `APP_MAX_EXECUTION_TIME`）。其余 `TriggerRunResult`/`_write_trigger_log`/`dontAsk` 链路**零改动**——plugin 复用 schedule/webhook 已落地的同一底座。

### 字面量分层（两套 `plugin` 值各司其职，不互相覆盖）

plugin 触发源有两个不同层的 `trigger_type` 字面量，需明确各自来源，避免恢复后互相污染：

| 层 | 字面量 | 来源 | 用途 |
|---|---|---|---|
| 前端 `AppTrigger.trigger_type` | `"trigger-plugin"` | `TRIGGER_PLUGIN_NODE_TYPE`（恢复后 = `"trigger-plugin"`）→ console 序列化 | 前端图标分支 `case 'trigger-plugin'`、`getTriggerIcon` 匹配 |
| 后端 agent 审计字面量 | `"plugin"` | `AppTriggerType.PLUGIN`（新增，仿 `WEBHOOK/SCHEDULE`） | `_TRIGGER_TYPE` map、`WorkflowTriggerLog.trigger_type` 落库 |

- 恢复 `constants.py`：`TRIGGER_PLUGIN_NODE_TYPE` 从 `""` 回到 `"trigger-plugin"`（与 `dify-main` 一致），`TRIGGER_WEBHOOK/SCHEDULE_NODE_TYPE` 同恢复。
- `WorkflowRunTriggeredFrom.PLUGIN = "plugin"` 已存在（[api/models/enums.py:31](../../../api/models/enums.py#L31)，旧 workflow 触发起因），与新增的 `AppTriggerType.PLUGIN` 值一致但语义不同（前者旧 workflow 遗留，后者 agent 审计），不合并。

### 订阅→agent 关系承载（砍 node 关系）

- 反查订阅者从 `TriggerSubscriptionOperatorService.get_subscriber_triggers`（读 `WorkflowPluginTrigger`）改为：查 `AppTrigger` 中 `trigger_type=TRIGGER_PLUGIN` 且 `source_id=subscription.id` 的行。每行是独立 agent 绑定。
- `provider_name` 存 provider、`event_name` 运行时从订阅行回取（PRD 已定「event_name 不单独落库」）。
- 删 `WorkflowPluginTrigger` 表 + 唯一约束，`sync_plugin_trigger_relationships` 一并删除。

### 事件变量 + 提示词模板

- 模板存 `AppTrigger` 侧（每 agent 一份）；事件字段用 `{{event.xxx}}` 占位符引用，运行时从 `invoke_response.variables`（provider subscription schema 声明的事件变量）提取填充。
- `text = 模板填充结果`，经 `TriggerContext.text` 喂给 `RuntimeInput.text`。

### 恢复清单 vs 改造清单

| 项 | 处置 | 来源 |
|---|---|---|
| `provider.py` / `trigger_manager.py` / `entities/*` / `utils/encryption.py` / `utils/locks.py` / **`constants.py` | **原样回取**（完整实现） | dify-main |
| `trigger_service.py` `process_endpoint` 事件入口 | **回取**，尾部 `dispatch_triggered_workflows_async.delay()` 签名不变 | dify-main |
| `trigger_processing_tasks.py` `invoke_trigger_event` / `dispatch_triggered_workflows` | **改造**：subscriber 反查 + 最终派发两处 | 当前 repo（本文件部分逻辑尚在） |

## 修改清单

### A. 本需求交付

| 文件 | 变更 | 原因 |
|---|---|---|
| `core/trigger/provider.py` | stub → 完整实现（421 行） | 恢复 provider controller（PRD 决策一） |
| `core/trigger/trigger_manager.py` | stub → 完整实现（285 行） | 恢复 manager（PRD 决策一） |
| `core/trigger/constants.py` | 3 个 `TRIGGER_*_NODE_TYPE` 空串 → 真实值 | 恢复节点常量定位 |
| `core/trigger/entities/entities.py` / `api_entities.py` | `pass` → 完整实体 | 恢复领域模型 |
| `core/trigger/utils/encryption.py` / `locks.py` | stub → 完整实现 | 凭证加解密/mask/锁 |
| `models/enums.py` `AppTriggerType` | 新增 `PLUGIN = "plugin"`（仿 `WEBHOOK/SCHEDULE`） | `_TRIGGER_TYPE` map 落库存审计字面量 |
| `services/trigger/trigger_service.py` | 新增（回取），`process_endpoint` 尾部接 agent 派发 | 事件入口 |
| `services/system_triggered_session_service.py` | `trigger_type` + `_TRIGGER_TYPE` 加 `"plugin"` | 底座接缝 |
| `tasks/trigger_processing_tasks.py` | subscriber 反查 `WorkflowPluginTrigger`→`AppTrigger`；`dispatch_triggered_workflows_async`→agent 派发；三个 stub 处置见下 | 落点改造 |
| `models/trigger.py` | drop `WorkflowPluginTrigger` | 砍 node 关系 |
| `migrations/versions/` | drop `workflow_plugin_triggers` 表 | 落库清理 |

`PluginTriggerMetadata` / `PluginTriggerData` / `PluginTriggerDispatchData`（[tasks/trigger_processing_tasks.py:54-93](../../../api/tasks/trigger_processing_tasks.py#L54-L93)）：当前是手写 stub（替代已删的 `services.workflow.entities`）。策略为**保留 stub 仅作 `metadata` 序列化容器**，不回取真实 entity——三者仅服务于 `trigger_metadata` 落库形状，真实 entity 属已删的 workflow 引擎（`agentforge-target.md` 不重建）；即便 `dify-main` 的 `services/workflow/entities` 仍完整，也仅回取这三个类型的纯数据承载字段，不连带其 workflow 编排语义。

### B. 无需改动（复用底座，PRD 决策）

- `SystemTriggeredSessionService.run` / `TriggerRunResult` / `_write_trigger_log` / `RuntimeInput` 结构 / `dontAsk` 链路——**零改动**。
- `PluginTriggerClient`（`core/plugin/impl/trigger.py` 8 RPC）、OAuth（`oauth_service.py`）、`endpoint.py`、数据表 `TriggerSubscription`/`TriggerOAuthTenantClient`/`TriggerOAuthSystemClient`/`AppTrigger`——**原样复用**。

### C. 待 TRD 后续（PRD 已列）

- `AppTrigger.source_id` 外键回填迁移细节（同 source_id 多行是否触碰现有 unique 约束）。
- 事件变量 schema 由 provider subscription 统一声明。

## 配置变更

无新增环境变量。plugin 触发超时由订阅配置决定（对齐底座：触发源侧配置，不沿用 `APP_MAX_EXECUTION_TIME`）。

## 验证方式

1. **恢复层**：`trigger_providers.py` 的 `list_trigger_providers`/`get` 返回正常（不再 `AttributeError`→500），`/integrations/trigger` 能列出插件。
2. **落点改造**：`dispatch_triggered_workflows` 反查 `AppTrigger` 而非 `WorkflowPluginTrigger`，一订阅→多 agent 广播为多行 `AppTrigger` 各自 `run()`。
3. **底座接缝**：`TriggerContext(trigger_type="plugin")` 能走 `SystemTriggeredSessionService.run()`，`_TRIGGER_TYPE["plugin"]` 落库为 `AppTriggerType.PLUGIN`。
4. **模板填充**：`{{event.xxx}}` 从 `invoke_response.variables` 提取填充，`text` 为模板拼装结果而非裸 JSON。
5. **审计**：事件触发后 `workflow_trigger_logs` 有 `trigger_type=trigger-plugin` 摘要。
6. **删表**：`workflow_plugin_triggers` drop 后，`sync_plugin_trigger_relationships` 无引用残留。
7. **回归**：schedule/webhook 底座链路不回归（`Literal` 仅加一项）；`PluginTriggerClient` integration 不受影响。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 回取源码带入旧 workflow 依赖（`sync_plugin_trigger_relationships` 依赖 node 遍历） | 旧 node 关系渗回 agent 侧 | 按决策三砍掉，`WorkflowPluginTrigger`+`sync_*` 删除，不回填 |
| `AppTrigger.source_id` 承载订阅但 provider 关系字段语义不同 | provider 关联脱节 | `provider_name` 已为 plugin 预留；`event_name` 运行时从订阅行回取 |
| provider subscription schema 字段名与模板 `{{event.xxx}}` 脱节 | 填充变量错位 | 变量名清单由 provider subscription schema 声明（TRD C 类后续统一） |
| 恢复的 `TriggerManager` 与当前 `PluginTriggerClient` RPC 契约漂移 | 调用失败 | 回取时按当前 `core/plugin/impl/trigger.py` 的 8 RPC 校准签名 |
| 同 source_id 多行触碰 `AppTrigger` 索引/约束 | 一订阅→多 agent 落库失败 | migration 阶段核对 `app_trigger_source_idx` 非唯一约束（index 非 unique） |
| plugin 触发复用底座但身份/超时语义不同 | 权限/超时偏差 | 超时由订阅配置决定；身份固定租户 owner（对齐底座 §10.4） |