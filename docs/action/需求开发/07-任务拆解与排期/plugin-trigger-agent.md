# Plugin 触发器接入 Agent — 任务拆解与排期

> 状态: 已完成 | 日期: 2026-10-14

## 关联文档

- PRD: [plugin-trigger-agent](../02-PRD/plugin-trigger-agent.md)
- 后端 TRD: [plugin-trigger-agent-backend](../03-TRD/plugin-trigger-agent-backend.md)
- 前端 TRD: [plugin-trigger-agent-frontend](../03-TRD/plugin-trigger-agent-frontend.md)
- 接口契约: [plugin-trigger-agent](../05-接口与数据契约/plugin-trigger-agent.md)
- 决策记录: [复用策略与分叉裁决](../10-决策记录/plugin-trigger-agent-decisions.md)
- 共享底座: [trigger-agent-runtime-bridge](./trigger-agent-runtime-bridge.md)（依赖其 `SystemTriggeredSessionService.run` 落地）

---

## 1. 执行原则

按「恢复层 → 数据契约 → 反查改造 → 派发改造 → 前端入口」实施，严格 TDD（RED→GREEN）。三处接缝（`TriggerManager.*` 签名、subscriber 反查、`TriggerContext` 落点）三方责任人同为本人，自审拍板，不「等外部反馈」。

**核心策略 = 原样移植恢复 + 两处落点改造**：上游（事件解析、找 subscription、凭证解密、`invoke_trigger_event`）从 `dify-main` 原样回取；下游（subscriber 反查 + 最终派发）是仅有的两处分叉。回取按 conftest 与 `test_trigger_manager.py` 锁定的签名校准，不盲目整文件覆盖。

---

## 2. 阶段与出口

| 阶段 | 内容 | 建议工期 | 出口 |
|---|---:|---:|---|
| A 恢复领域层 | `core/trigger/` 实体/工具/manager/provider 回取 | 2–3 人日 | `test_trigger_manager.py` 5 组签名单测全绿；`/trigger-provider` 不再 500 |
| B 事件入口恢复 | `trigger_service.py` 回取 `process_endpoint` | 1 人日 | 事件到达能入队 `dispatch_triggered_workflows` |
| C 数据契约 | drop 表 + `AppTriggerType.PLUGIN` + 迁移 | 1–2 人日 | migration 落地 + `_TRIGGER_TYPE` 含 plugin |
| D 反查改造 | `get_subscriber_triggers` 从 `WorkflowPluginTrigger`→`AppTrigger` | 1–2 人日 | 一订阅→多 agent 反查为多行 `AppTrigger` |
| E 派发改造 | 模板填充 + `TriggerContext(trigger_type="plugin")` + `run()` | 2–3 人日 | 端到端事件到达唤起一次 Agent Session |
| F 前端入口 | `trigger-card` 第三分支 + provider 列表解锁 | 2–3 人日 | 访问点页能选 provider 绑定订阅触发到 agent |

---

## 3. 阶段 A — 恢复领域层

### A-01 实体与工具

- [ ] `entities/entities.py`（39→287）、`entities/api_entities.py`（23→76）、`utils/encryption.py`（25→152）、`utils/locks.py`（17→12）从 `dify-main` 回取。
- [ ] `constants.py` 3 个 `TRIGGER_*_NODE_TYPE` 从空串回填真实值（`trigger-plugin`/`trigger-schedule`/`trigger-webhook`）。
- [ ] `errors.py` / `utils/endpoint.py` 已活，不动。

### A-02 `PluginTriggerProviderController`

- [ ] `provider.py` stub → 421 行实现，构造签名对齐 conftest：`(entity, plugin_id, plugin_unique_identifier, provider_id, tenant_id)`。

### A-03 `TriggerManager`

- [ ] `trigger_manager.py` stub → 285 行实现，9 个方法签名对齐 `test_trigger_manager.py`（`get_trigger_plugin_icon` / `list_plugin_trigger_providers` / `list_all_trigger_providers` / `get_trigger_provider` / `list_triggers_by_provider` / `invoke_trigger_event` / `subscribe_trigger` / `unsubscribe_trigger` / `refresh_trigger`）。
- [ ] `get_trigger_provider` 双层锁缓存 + 错误翻译（None/PluginNotFound→`ValueError`，PluginDaemonError 透传）。
- [ ] 校准：回取时按当前 `core/plugin/impl/trigger.py` 8 RPC 接口对齐，处理与 `dify-main` 的潜在漂移。

### A-04 验证

- [ ] `pytest api/tests/unit_tests/core/trigger/test_trigger_manager.py` 全绿。
- [ ] `service_path` 相关既有用例（`test_trigger_provider_apis.py`）不再因 stub 而失败。

---

## 4. 阶段 B — 事件入口恢复

### B-01 `TriggerService`

- [ ] `services/trigger/trigger_service.py` 从 `dify-main` 回取 302 行，`process_endpoint(endpoint_id, request)` 恢复。
- [ ] 尾部 `dispatch_triggered_workflows_async.delay(dispatch_data)` 签名不变（当前 task 侧已存在该函数，见 D/E 阶段改造其内部）。

### B-02 验证

- [ ] `process_endpoint` 能解析 `endpoint_id`、找 subscription、凭证解密、入队；单测 mock 覆盖。

---

## 5. 阶段 C — 数据契约

### C-01 删表

- [ ] migration：`drop_table("workflow_plugin_triggers")`。
- [ ] 删 `api/models/trigger.py` 的 `WorkflowPluginTrigger` 模型。
- [ ] 删 `sync_plugin_trigger_relationships` + `delete_plugin_trigger_by_subscription` 中读该表的逻辑。

### C-02 枚举字面量

- [ ] `models/enums.py` `AppTriggerType` 新增 `PLUGIN = "plugin"`（仿 `WEBHOOK`/`SCHEDULE`，不合并旧 `TRIGGER_PLUGIN` 空串）。
- [ ] `system_triggered_session_service.py` `_TRIGGER_TYPE` 加 `"plugin": AppTriggerType.PLUGIN`，`TriggerContext.trigger_type` Literal 加 `"plugin"`。

### C-03 验证

- [ ] migration up/down 通过；`AppTriggerType.PLUGIN` 存在；`_TRIGGER_TYPE["plugin"]` 落库。

---

## 6. 阶段 D — 反查改造

### D-01 subscriber 反查

- [ ] `TriggerSubscriptionOperatorService.get_subscriber_triggers`：从 `select(WorkflowPluginTrigger) join AppTrigger.node_id` 改为 `select(AppTrigger) where tenant_id + trigger_type==PLUGIN + source_id==subscription_id + status==ENABLED`。
- [ ] 返回类型 `list[WorkflowPluginTrigger]` → `list[AppTrigger]`；`dispatch_triggered_workflows` 调用点同步。

### D-02 验证

- [ ] 单测：一订阅多 agent → 反查返回多行 `AppTrigger`；`event_name` 运行时从订阅回取，不进反查条件。

---

## 7. 阶段 E — 派发改造（核心落点）

### E-01 替换旧 workflow 依赖块

- [ ] `trigger_processing_tasks.py` 删除 line 308-335 的旧块：`_get_published_workflows_by_app_ids`、`workflow.walk_nodes(TRIGGER_PLUGIN_NODE_TYPE)`、`event_node` 参数解析。
- [ ] 改为：遍历反查到的 `AppTrigger` 行，每行读该 agent 提示词模板 + `trigger_type` 标识。

### E-02 模板填充 + 派发

- [ ] 读 `AppTrigger` 侧模板 → `{{event.xxx}}` 填充 `invoke_response.variables` → `text`。
- [ ] line 438 `raise NotImplementedError("Workflow engine removed")` 改为组装 `TriggerContext(trigger_type="plugin", text=..., metadata=PluginTriggerMetadata(...))` → `SystemTriggeredSessionService.run(app, account, trigger_context)`。
- [ ] `PluginTriggerMetadata` / `PluginTriggerData` / `PluginTriggerDispatchData` 保留 stub 作序列化容器（不回取 workflow 真实 entity）。

### E-03 验证

- [ ] 单测：模板填充正确；`TriggerContext(trigger_type="plugin")` 走通 `run()`；`_TRIGGER_TYPE` 落库为 `AppTriggerType.PLUGIN`；审计 `workflow_trigger_logs` 有摘要。

---

## 8. 阶段 F — 前端入口

### F-01 分支骨架

- [ ] `trigger-card.tsx` 已含 `case 'trigger-plugin'`，补订阅绑定 + provider 列表查询解锁（去掉 `trigger-card.tsx:557-559` 的 dead-stub 规避）。

### F-02 数据流

- [ ] `use-tools.ts` 补 `useListTriggerProviders` + 订阅 hooks。
- [ ] 订阅绑定：选 provider → 授权 OAuth → 生成 `AppTrigger(source_id=订阅, trigger_type='trigger-plugin')`。

### F-03 验证

- [ ] typecheck + vitest（`trigger-card` 渲染 plugin 分支、provider 列表、OAuth 正常路径）；手测访问点页。

---

## 9. 依赖与时序

依赖方向：**A → B → C → D → E → F**。

- A 必须先落地：B/C/D/E 全部依赖 `TriggerManager` / `PluginTriggerProviderController` 可用（反查、invoke 都走它）。
- D/E 依赖 C（`AppTriggerType.PLUGIN` + `AppTrigger.source_id` 语义确立后反查才成立）。
- F 依赖 A/E（provider 恢复后前端才不 500；派发跑通后绑定才有意义）。

**「依赖 trigger 桥接」标注的分辨**：本需求强依赖 `SystemTriggeredSessionService.run()`（schedule/webhook 已用它落地）。E 阶段假设桥接已完成；若未完成，E-02 的 `run()` 调用替换为签名占位，待桥接就位后接线。

---

## 10. MVP 完成定义

1. `/workspaces/current/trigger-provider` 与 `/trigger-provider/<provider>/...` 不再 500，能列出第三方事件源插件。
2. 事件到达 → 反查 `AppTrigger`（非 `WorkflowPluginTrigger`）→ 一订阅多 agent 广播。
3. 模板填充后 `text` 喂给 Agent，非裸 JSON。
4. `WorkflowPluginTrigger` 表 + 同步逻辑清理完毕。
5. 前端访问点页 `TriggerCard` 出现 `trigger-plugin` 分支，能选 provider、绑定订阅、触发到 agent。
6. 单元测试覆盖 `process_endpoint` / subscription 匹配 / 模板填充 / `TriggerContext(trigger_type="plugin")` 组装。

每阶段验收后独立提交（`git commit -n`，不 push），除非用户另行要求。

---

## 11. 风险与缓解

| 风险 | 缓解 |
|---|---|
| 恢复源码带入旧 workflow 依赖（`walk_nodes` / `_get_published_workflows_by_app_ids`） | E-01 显式删除旧块，不沿用 |
| 回取 `TriggerManager` 与当前 `PluginTriggerClient` RPC 漂移 | A-03 按 8 RPC 校准 |
| `source_id` 多行触唯一约束 | `app_trigger_source_idx` 非 unique（契约 §4.3 已确认） |
| 前端 `/integrations/trigger` 依赖后端恢复才不 500 | F 阶段在后端 A/E 落地后启用 |