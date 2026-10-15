# Plugin 触发器接入 Agent — 接口与数据契约

> 状态: 已完成 | 日期: 2026-10-14

## 关联文档

- PRD: [plugin-trigger-agent](../02-PRD/plugin-trigger-agent.md)
- 后端 TRD: [plugin-trigger-agent-backend](../03-TRD/plugin-trigger-agent-backend.md)
- 前端 TRD: [plugin-trigger-agent-frontend](../03-TRD/plugin-trigger-agent-frontend.md)
- 决策记录: [复用策略与分叉裁决](../10-决策记录/plugin-trigger-agent-decisions.md)
- 共享底座契约: [trigger-agent-runtime-bridge](./trigger-agent-runtime-bridge.md)（`TriggerContext` 走向的承接载体）
- 前端绑定入口契约: [trigger-frontend-entry](./trigger-frontend-entry.md)（`AppTrigger.trigger_type` 前端字面量）

---

## 1. 协议面与定位

本需求**几乎不新增 HTTP surface**。契约主体是三类：

| 类型 | 表面 | owner |
|---|---|---|
| 数据契约 | PostgreSQL schema + Alembic migration | 后端 TRD §数据契约（本文 §4） |
| 服务契约（进程内） | `TriggerManager.*` / `PluginTriggerProviderController` / `TriggerService.process_endpoint` | 恢复层（本文 §5） |
| 落点接缝 | `dispatch_triggered_workflows` 反查改造 + `TriggerContext` 字面量扩展 | 后端 TRD §落点（本文 §6） |

新增 HTTP surface 仅一条，且归属 schedule/webhook 需求而非本需求：

| surface | 路径 | method | owner | 说明 |
|---|---|---|---|---|
| console | `/console/api/apps/<app_id>/triggers/webhook/<webhook_id>` | PUT | 后端 TRD（webhook 需求） | webhook update 路由，非 plugin 专属 |

plugin 自身**无新增 endpoint**：`/workspaces/current/trigger-provider` 与 `/trigger-provider/<provider>/...` 等端点在当前 controller 层完整存在，只因 `TriggerManager` 是 fail-fast stub 而 500。恢复 stub 后端点自动可用，属**隐性修复**，不改 wire contract。

---

## 2. 当前契约基线

### 已实现事实（可复用，不改）

- `api/controllers/console/workspace/trigger_providers.py`（773 行）完整无损，所有 provider/subscription/oauth 端点的路由、鉴权、响应序列化均在，仅因依赖 stub 的 `TriggerManager` / `PluginTriggerProviderController` 而 500。
- `api/services/trigger/` 目录几乎完整：`trigger_provider_service.py` / `trigger_subscription_builder_service.py` / `trigger_subscription_operator_service.py` / `schedule_service.py` / `webhook_service.py` / `app_trigger_service.py` / `trigger_request_service.py` 全部健在，只缺 `trigger_service.py`（事件入口）。
- `PluginTriggerClient`（`api/core/plugin/impl/trigger.py`，8 RPC）完整，与 plugin daemon 的通信契约冻结。
- 数据表 `TriggerSubscription` / `TriggerOAuthTenantClient` / `TriggerOAuthSystemClient` / `AppTrigger` / `WorkflowTriggerLog` 完整。`AppTrigger` 已含 `source_id`（StringUUID nullable，注释 "Optional owning source row id"）、`provider_name`（String 255）、索引 `app_trigger_tenant_app_idx` 与 `app_trigger_source_idx`（**非 unique**）。
- `api/task/trigger_processing_tasks.py` 的 `dispatch_triggered_workflows` 上游（找 subscription、凭证解密、拿事件变量）逻辑完整，唯一下游落点 `NotImplementedError("Workflow engine removed")`（line 438）。

### 目标设计（本需求交付）

- drop 表 `workflow_plugin_triggers` + 删 `sync_plugin_trigger_relationships`（§4）。
- `AppTriggerType` 新增 `PLUGIN = "plugin"`（§4）。
- 回取 `core/trigger/`（provider / manager / entities / utils）+ `trigger_service.py`（§5）。
- 反查改造 + 派发改造（§6）。
- 订阅→agent 绑定 surface（§6.4）：新增 `PluginTriggerService` + console `POST/PUT/DELETE /apps/<id>/triggers/plugin` 路由，把租户侧 `TriggerSubscription` 绑定到 agent（落 `AppTrigger(trigger_type=PLUGIN, source_id=订阅, provider_name, prompt)`）。

### 兼容保留项（不改，保护行为不回归）

- `SystemTriggeredSessionService.run()` / `TriggerRunResult` / `_write_trigger_log` / `RuntimeInput` / `dontAsk` 链路**零改动**——plugin 复用 schedule/webhook 已落地的同一底座。
- console 端点的 wire contract（路由、CTM、响应 schema）不动；恢复 stub 只让它们「从 500 变可用」。

---

## 3. 认证与租户边界

- console provider 端点沿用既有 `CloudComplianceProvider` / 租户鉴权，恢复层**不改变**认证主体与租户来源。
- 落点改造（§6）涉及订阅→agent 反查时，`tenant_id` 从 `TriggerSubscription.tenant_id` 贯穿；`AppTrigger` 反查须以 `tenant_id + source_id + trigger_type` 三重限定，不信任前端传入 id（api-tenant-boundary）。
- 事件到达入口 `process_endpoint` 的 `endpoint_id` 从 URL 解析，subscription 回查经 `TriggerSubscription` 重建设归属；事件 payload 属外部输入，凭证解密前不做租户豁免。

---

## 4. 数据契约（Source of Truth：Alembic migration）

### 4.1 删除表：`workflow_plugin_triggers`

- **DROP**：`WorkflowPluginTrigger`（`api/models/trigger.py:396-440`）+ 其唯一约束 `uniq_app_node_subscription`（app_id + node_id）。
- **连带删除**：`TriggerSubscriptionOperatorService.delete_plugin_trigger_by_subscription`（`api/services/trigger/trigger_subscription_operator_service.py:43`）读该表；`sync_plugin_trigger_relationships`（node 遍历关系同步）一并删除。
- migration：`drop_table("workflow_plugin_triggers")`，不 backfill（表已无用，node 关系是旧 workflow 引擎残留）。

### 4.2 枚举字面量：`AppTriggerType.PLUGIN`

`models/enums.py:79-93` 新增：

```python
PLUGIN = "plugin"   # 仿 WEB = "webhook" / SCHEDULE = "schedule"；对齐 TriggerContext.trigger_type
```

- 与既有的 `TRIGGER_PLUGIN = TRIGGER_PLUGIN_NODE_TYPE`（空串，旧 workflow 节点残留）**不合并**：两者语义不同。
- 与 `WorkflowRunTriggeredFrom.PLUGIN = "plugin"`（旧 workflow 触发起因）值相同、语义不同，不合并。

### 4.3 `AppTrigger.source_id` 承载订阅→agent 关系（一订阅多 agent）

- `source_id` 语义从「拥有源行 id」延伸为「订阅 id」，承载一订阅→多 agent 广播（多行 `AppTrigger` 同 `source_id`）。
- 索引核对：`app_trigger_source_idx` 是**非 unique index**，多行同 `source_id` 无约束冲突（已确认 `api/models/trigger.py:466`）。
- `provider_name` 存 provider，`event_name` 运行时从订阅行回取（不落库，PRD 决策二）。
- 无外键回填：`source_id` 保持 StringUUID nullable 松散引用，不新增 FK constraint（避免卡住存量行）。

### 4.4 迁移汇总

| 变更 | 类型 | 影响面 |
|---|---|---|
| drop `workflow_plugin_triggers` | DROP TABLE | `TriggerSubscriptionOperatorService.get_subscriber_triggers` 反查目标改变（§6） |
| `AppTriggerType.PLUGIN = "plugin"` | 枚举成员（无 DDL） | `_TRIGGER_TYPE` map 新增映射 |
| `AppTrigger.prompt` | ADD COLUMN（`Text`, nullable, default `""`） | 每 agent 绑定一份可编辑提示词模板（§6.2 派发时 `{{event.xxx}}` 填充） |

---

## 5. 恢复层签名契约（实现硬约束）

### 5.1 `TriggerManager`（`api/core/trigger/trigger_manager.py`）

从 dify-main 回取 285 行实现。签名由 `api/tests/unit_tests/core/trigger/test_trigger_manager.py` 锁定：

| 方法 | 签名 |
|---|---|
| `get_trigger_plugin_icon(tenant_id, provider_id)` | `str`（console plugin icon URL） |
| `list_plugin_trigger_providers(tenant_id)` | `list[PluginTriggerProviderController]` |
| `list_all_trigger_providers(tenant_id)` | 委托 `list_plugin_trigger_providers` |
| `get_trigger_provider(tenant_id, provider_id)` | 双层锁缓存 + `PluginTriggerClient.fetch_trigger_provider`；None → `ValueError`；PluginNotFound → `ValueError`；PluginDaemonError 透传 |
| `list_triggers_by_provider(tenant_id, provider_id)` | `provider.get_events()` |
| `invoke_trigger_event(tenant_id, user_id, provider_id, event_name, parameters, credentials, credential_type, subscription, request, payload)` | `TriggerInvokeEventResponse`；EventIgnoreError → `cancelled=True, variables={}`；其他异常透传 |
| `subscribe_trigger(tenant_id, user_id, provider_id, endpoint, parameters, credentials, credential_type)` | `Subscription`（委托 provider controller） |
| `unsubscribe_trigger(tenant_id, user_id, provider_id, subscription, credentials, credential_type)` | 委托 provider controller |
| `refresh_trigger(tenant_id, provider_id, subscription, credentials, credential_type)` | `Subscription`（委托 provider controller） |

### 5.2 `PluginTriggerProviderController`（`api/core/trigger/provider.py`）

从 dify-main 回取 421 行。构造签名由 `tests/unit_tests/core/trigger/conftest.py` 锁定：

```python
PluginTriggerProviderController(
    entity: TriggerProviderEntity,
    plugin_id: str,
    plugin_unique_identifier: str,
    provider_id: TriggerProviderID,
    tenant_id: str,
)
```

### 5.3 领域实体 + 工具（回取）

| 文件 | 当前 | dify-main | 处置 |
|---|---|---|---|
| `entities/entities.py` | 39（stub） | 287 | 回取：`EventEntity`/`EventIdentity`/`EventParameter`/`OAuthSchema`/`Subscription`/`SubscriptionConstructor`/`TriggerProviderEntity`/`TriggerProviderIdentity` |
| `entities/api_entities.py` | 23（stub） | 76 | 回取 |
| `utils/encryption.py` | 25（stub） | 152 | 回取凭证加解密/mask |
| `utils/locks.py` | 17（stub） | 12 | 回取 |
| `constants.py` | 15（空串） | 17 | 回取 3 个 `TRIGGER_*_NODE_TYPE` 真实值 |
| `errors.py` / `utils/endpoint.py` | 29 / 27（未 stub） | 19 / — | 已活，不动 |

### 5.4 `TriggerService`（`api/services/trigger/trigger_service.py`）

从 dify-main 回取 302 行，`process_endpoint(endpoint_id, request)`（line 77）是事件入口，尾部 `dispatch_triggered_workflows_async.delay(dispatch_data)`（line 142）签名不变。

---

## 6. 落点改造接缝（唯一两处分叉）

### 6.1 subscriber 反查

当前 `api/tasks/trigger_processing_tasks.py:290`：

```python
subscribers = TriggerSubscriptionOperatorService.get_subscriber_triggers(...)  # 返回 WorkflowPluginTrigger
```

改造点不在 task，而在 `TriggerSubscriptionOperatorService.get_subscriber_triggers`（`api/services/trigger/trigger_subscription_operator_service.py:11`）：其查询当前 join `WorkflowPluginTrigger` + `AppTrigger.node_id`；改为**直接 select `AppTrigger`**：

```python
select(AppTrigger).where(
    AppTrigger.tenant_id == tenant_id,
    AppTrigger.trigger_type == AppTriggerType.PLUGIN,
    AppTrigger.source_id == subscription_id,
    AppTrigger.status == AppTriggerStatus.ENABLED,
)
```

每行 `AppTrigger` = 一个 agent 的一次订阅绑定（一订阅→多 agent 广播）。`event_name` 不在反查条件中，运行时从订阅行回取。

### 6.2 派发落点

`api/tasks/trigger_processing_tasks.py:438`：

```python
raise NotImplementedError("Workflow engine removed")
```

改为：读该 agent 提示词模板（`AppTrigger` 侧）→ `{{event.xxx}}` 填充 `invoke_response.variables` → 组装 `TriggerContext(trigger_type="plugin", text=..., metadata=PluginTriggerMetadata, ...)` → `SystemTriggeredSessionService.run(app_model, account, trigger_context)`。

### 6.3 `TriggerContext` 字面量扩展

`api/services/system_triggered_session_service.py:58`：

```python
trigger_type: Literal["schedule", "webhook", "plugin"]

_TRIGGER_TYPE = {
    "schedule": AppTriggerType.SCHEDULE,
    "webhook": AppTriggerType.WEBHOOK,
    "plugin":   AppTriggerType.PLUGIN,
}
```

### 6.4 订阅→agent 绑定 surface（console）

plugin 触发源没有独立 source 行——`TriggerSubscription` 租户侧已存在（工作区 trigger-provider surface 创建）。绑定只是写一条 `AppTrigger(trigger_type=PLUGIN)` 行，把订阅「接到」某个 agent。§6.1 反查的正是这张绑定表，未绑定则反查恒空、事件永不派发。

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/console/api/apps/{app_id}/triggers/plugin` | 绑定订阅→agent（`subscription_id` + `prompt` 必填） |
| PUT | `/console/api/apps/{app_id}/triggers/plugin/{trigger_id}` | 更新绑定 `prompt`/`title`（部分更新） |
| DELETE | `/console/api/apps/{app_id}/triggers/plugin/{trigger_id}` | 解绑（删 `AppTrigger` 行，订阅保留） |

- **归属校验**：`subscription_id` 以 `TriggerSubscription.tenant_id == current_tenant_id` 回查重建归属（不信任前端 id）；`trigger_id` 以 `AppTrigger.tenant_id + app_id + trigger_type==PLUGIN` 三重限定。
- **serialize**：plugin 绑定的 `prompt` 直接读 `AppTrigger.prompt`（无独立 source 行 join）；`provider_name` 从 `AppTrigger.provider_name`（绑定写入 `subscription.provider_id`）。
- **wire literal**：`_WIRE_TRIGGER_TYPE` 新增 `AppTriggerType.PLUGIN.value → "trigger-plugin"`，前端契约沿用 `trigger_type: 'trigger-plugin'`。
- **prompt 时机**：绑定一次写入、后续可 `PUT` 更新（用户已确认该策略）。

新增 `PluginTriggerService`（`api/services/trigger/plugin_trigger_service.py`）：`bind_subscription` / `update_binding` / `unbind_subscription`，均接受 caller 会话、flush 不 commit。

---

## 7. OpenAPI 与客户端影响

无新增 openapi/v1 surface，无生成 contract 变更。console 端点的响应 schema 不变。

前端 `AppTrigger` 类型复用 `trigger-frontend-entry` 契约（`trigger_type: 'trigger-plugin'`），不新增字段（`provider_name` / `source_id` 已存在）。

---

## 8. 验证矩阵

| 层 | 验证 |
|---|---|
| 恢复层 | `test_trigger_manager.py` 5 组签名单测全绿；`GET /workspaces/current/trigger-provider` 不再 500 |
| 落点改造 | `dispatch_triggered_workflows` 反查 `AppTrigger`（非 `WorkflowPluginTrigger`）；一订阅→多 agent 各 run 一次 |
| 底座接缝 | `_TRIGGER_TYPE` 含 plugin；`TriggerContext(trigger_type="plugin")` 走通 `run()` |
| 模板填充 | `{{event.xxx}}` 从 `invoke_response.variables` 填充，`text` 非裸 JSON |
| 绑定 surface | `PluginTriggerService` bind/update/unbind 单测全绿；console 三路由租户归属校验 + 序列化 `prompt`/`provider_name` |
| 删表 | drop `workflow_plugin_triggers` 后 `sync_plugin_trigger_relationships` 无引用残留 |
| 回归 | schedule/webhook 底座不回归；`PluginTriggerClient` integration 不受影响 |

---

## 9. 风险与边界

| 风险 | 缓解 |
|---|---|
| 回取源码带入旧 workflow 依赖（`sync_*` / node 遍历） | §4.1 连带删除，不回填 |
| 恢复的 `TriggerManager` 与当前 `PluginTriggerClient` RPC 契约漂移 | 回取时按 `core/plugin/impl/trigger.py` 8 RPC 校准签名 |
| `source_id` 多行触碰唯一约束 | `app_trigger_source_idx` 非 unique（已确认），无外键回填 |
| `AppTriggerType.PLUGIN` 与 `WorkflowRunTriggeredFrom.PLUGIN` 值同语义异 | §4.2 各自保留，不合并 |

## 相关契约

- [trigger-agent-runtime-bridge](./trigger-agent-runtime-bridge.md)：`TriggerContext` 走向的承接载体
- [trigger-frontend-entry](./trigger-frontend-entry.md)：前端 `AppTrigger.trigger_type` 字面量来源