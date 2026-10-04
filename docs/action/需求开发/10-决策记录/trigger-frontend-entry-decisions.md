# 触发前端入口放开 — 决策记录

> 状态: 已确认 | 日期: 2026-10-04

## 关联文档

- 需求: [schedule-trigger-agent](../02-PRD/schedule-trigger-agent.md)、[webhook-trigger-agent](../02-PRD/webhook-trigger-agent.md)
- 共享底座: [trigger-agent-runtime-bridge](../02-PRD/trigger-agent-runtime-bridge.md)
- 后端 TRD: [schedule-trigger-agent-backend](../03-TRD/schedule-trigger-agent-backend.md)、[webhook-trigger-agent-backend](../03-TRD/webhook-trigger-agent-backend.md)
- 前端 TRD: [trigger-frontend-entry-frontend](../03-TRD/trigger-frontend-entry-frontend.md)
- 接口契约: [trigger-frontend-entry](../05-接口与数据契约/trigger-frontend-entry.md)

---

## 背景

前两轮已完成 schedule / webhook 两个触发源的**运行时执行链路**接入共享底座
`SystemTriggeredSessionService`，但「配置/启停的前端入口」未放开：console 后端无 trigger
CRUD 路由、`AppTrigger` 行从未写入、前端开关打到 404、webhook URL 无法生成展示。这是两个
需求里本应包含却被排除（schedule PRD §5.2 原「node_id 前端映射不在本轮」、webhook PRD §3
有「拿到 webhook URL」但 §5.1 只做执行）的部分。本文档把该缺口收敛的决策落拍。

## 范围决策

### 决策 1：启停状态承载 = 重建 `AppTrigger`（`node_id` → `source_id`）

- **结论**：重建 `AppTrigger` 作为 schedule/webhook 触发源的启停状态唯一承载；`node_id`
  去掉，改为 `source_id`（`StringUUID`，nullable，带 `app_trigger_source_idx` 索引）指向具体
  source 行（`WorkflowSchedulePlan.id` / `WorkflowWebhookTrigger.id`，plugin 下轮
  `WorkflowPluginTrigger.id`）；前端契约去掉 `node_id`。
- **Why**：`AppTrigger.node_id` 用 `nullable=False` 却在 bridge 阶段已失去写入来源，
  且 Agent 模式无 workflow graph，`node_id` 已无业务语义。但纯删 `node_id` 会让 `AppTrigger`
  失去与具体 source 的关联——一个 app 多个 schedule 时，`tenant_id + app_id + trigger_type`
  无法区分彼此，启停会交叉。故用 `source_id` 承接原 `node_id` 的「source 引用」职责，
  使每个 source 一行 AppTrigger、启停/删除一一对应。
- **How to apply**：
  - `AppTrigger.source_id` nullable；schedule/webhook 创建时同步落 AppTrigger 行
    （`status=ENABLED`，`source_id=对应 source id`），启停只改该行状态。
  - 前端 `use-tools.ts` 的 `AppTrigger` 类型去掉 `node_id`；`trigger-card.tsx` 改用
    `trigger.id` 作为 Zustand status map 的 key（`source_id` 不需要前端感知）。
  - 迁移 `6b0bb9333db6` drop `node_id` + add `source_id`（含 `app_trigger_source_idx` 索引）。

### 决策 2：前端范围 = 完整（列表 + 创建 + 启停 + URL 展示）

- **结论**：前端补齐 schedule 计划列表/创建（可视化/手动 cron）/编辑/启停开关；webhook URL
  生成/展示/复制 + 启停开关。不是只做启停开关的表面接线。
- **Why**：`trigger-card.tsx` 目前只做「列表 + 启停」，无任何创建/删除 UI；`fetchWebhookUrl`
  （`web/service/apps.ts:269`）是死代码（无调用者）。仅补启停开关不足以让用户「配置」触发源。
- **How to apply**：新建 console 路由 + 前端表单/modal，范围固定为 schedule/webhook 两个
  触发源的创建与启停；plugin 触发源 UI 不在本轮。

### 决策 3：schedule 侧复用 `ScheduleService` 仅补路由

- **结论**：`ScheduleService` 已有完整 CRUD（create/update/delete/update_next_run_at），
  本轮**只新增 console controller** 调用这些 service，不改 service 逻辑。
- **Why**：`WorkflowSchedulePlan` 后段 overlay 已齐、`ScheduleService` CRUD 已实现，唯一
  断点是「无 console 路由」——补路由而非重建 service，避免重复造。
- **How to apply**：`api/controllers/console/app/trigger.py` 的 schedule 路由直接调
  `ScheduleService.create_schedule/update_schedule/delete_schedule`。

### 决策 4：webhook 侧新增 URL 创建逻辑

- **结论**：`WorkflowWebhookTrigger` 此前**无任何创建入口**（仅测试构造），本轮新增
  `WebhookService.create_webhook_trigger(app_id, tenant_id, created_by)`，生成唯一
  `webhook_id`，落库并回现 `webhook_url`/`webhook_debug_url`。
- **Why**：运行时链路只读不写（`get_webhook_trigger` 只 select），URL 从未产生，前端无从展示。
  需新建创建路径才能支撑「拿到 webhook URL」的用户故事。
- **How to apply**：创建后同步落 `AppTrigger` 行（`status=ENABLED`）；列表接口把 webhook 的
  URL 拼进返回给前端。

### 决策 5：console 路由照 `mcp_server.py` 样板 + owner chain 复用

- **结论**：新增 `api/controllers/console/app/trigger.py`，采用 flask-restx `@console_ns.route`
  + `Resource` + `register_schema_models`（Pydantic v2 response model）范式；owner chain
  复用 `@get_app_model` + `@with_current_tenant_id` + `@rbac_permission_required`。
- **Why**：`mcp_server.py` 是 app 子资源的完整 list/create/update/refresh 样板，且与前端
  `use-tools.ts` hook 一一对应；owner chain 必须按 `app_id + current_tenant_id` 双重限定，
  不能信任前端传参。
- **How to apply**：
  - `GET /apps/<app_id>/triggers`（列表）
  - `POST /apps/<app_id>/trigger-enable`（启停，body `{trigger_id, enable_trigger}`）
  - schedule 创建/更新/删除 + webhook URL 生成路由。

### 决策 6：`rate_limited` 前端枚举缺失，非 enabled 归 disabled 兜底

- **结论**：前端 `AppTrigger` status 类型不新增 `rate_limited` UI 状态；把非 `enabled`
  一律归为 `disabled` 兜底展示；后端仍保留 `rate_limited` 枚举行。
- **Why**：`AppTriggerStatus` 后端枚举含 `rate_limited`，前端 `AppTrigger` 类型只列
  `enabled/disabled/unauthorized`，两者不全；启停 UI 只有开/关二态，无需新增第三态。
- **How to apply**：前端 `status === 'enabled' ? enabled : disabled` 的判断扩展为
  `enabled` 之外一律 disabled，不改后端枚举。

### 决策 7：`trigger_type` 字面量 = DB/审计无前缀 + API 层映射给前端

- **结论**：`AppTrigger.trigger_type` 存 **无前缀** 字面量 `"webhook"` / `"schedule"`，
  与 bridge 审计日志 `_TRIGGER_TYPE` 已用的 `AppTriggerType.WEBHOOK="webhook"` /
  `SCHEDULE="schedule"` 完全一致；只在 console controller 序列化层把 response 的
  `trigger_type` 映射成前端期望的 `"trigger-webhook"` / `"trigger-schedule"`。
- **Why**：
  - `TRIGGER_WEBHOOK_NODE_TYPE` / `TRIGGER_SCHEDULE_NODE_TYPE` / `TRIGGER_PLUGIN_NODE_TYPE`
    三者都因「待 Agent Engine 对接」被清空成空串 `""`，导致 `AppTriggerType.TRIGGER_*`
    三成员全是 `""`，无法区分来源，且三处 runtime 过滤点（`get_webhook_trigger`、schedule
    poller join、plugin 日志写）交叉匹配成潜在 bug。
  - `AppTriggerType.WEBHOOK` / `SCHEDULE` 已经是非空、自洽、且 bridge 审计已在用，
    直接复用即可，不必恢复 workflow 语义的 `TRIGGER_*_NODE_TYPE` 常量。
  - `trigger-` 前缀是旧 workflow 引擎 UI 枚举残留，不应反哺存储层；presentation 差异由
    controller 边界单向翻译。
- **How to apply**：
  - 恢复 `AppTriggerType.TRIGGER_WEBHOOK` 不可作为身份（仍为空串），改用
    `AppTriggerType.WEBHOOK` / `SCHEDULE` 作为 `AppTrigger.trigger_type` 的写入与比较值。
  - 本轮改两处 runtime 过滤点：`get_webhook_trigger` 的
    `trigger_type == AppTriggerType.TRIGGER_WEBHOOK` → `WEBHOOK`、schedule poller join 的
    `TRIGGER_SCHEDULE` → `SCHEDULE`。
  - plugin 审计日志写入点（`trigger_processing_tasks.py::_write_plugin_trigger_error_log` 的
    `trigger_type=AppTriggerType.TRIGGER_PLUGIN`）本轮**不动**——plugin 触发源无创建入口、
    无 runtime 链路，`TRIGGER_PLUGIN` 空串归下轮 plugin 触发源一并处理。
  - controller list 返回时做 `webhook → "trigger-webhook"`、`schedule → "trigger-schedule"`
    的单向映射；前端类型 `'trigger-webhook' | 'trigger-schedule' | 'trigger-plugin'` 不变。
  - `AppTriggerType.TRIGGER_WEBHOOK/SCHEDULE/PLUGIN` 空串常量本身保持 stub 定位（俟 Agent
    Engine 对接后再定是否给值），本轮不恢复。

## 边界（不在本轮）

- `WorkflowPluginTrigger` 无创建入口，plugin 触发 UI 下轮单独做。
- webhook 静态 token / HMAC 签名鉴权、入站频率限制 / 去重 / 重放防护（独立安全需求）。
- 租户级定时计划配额。

---

## 相关决策

- [ADR: trigger-agent-runtime-bridge-decisions](../10-决策记录/trigger-agent-runtime-bridge-decisions.md)（底座接缝）
- [ADR: schedule-trigger-agent-decisions](../10-决策记录/schedule-trigger-agent-decisions.md)（第一个接入方）
- [ADR: webhook-trigger-agent-decisions](../10-决策记录/webhook-trigger-agent-decisions.md)（入站接缝）