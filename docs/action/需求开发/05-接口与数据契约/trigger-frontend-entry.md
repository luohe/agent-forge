# 触发前端入口 — 接口契约

> 状态: 已确认 | 日期: 2026-10-04 | 范围: Console 配置 surface（schedule 计划 + webhook URL + AppTrigger 启停）

## 关联文档

- 决策记录: [trigger-frontend-entry-decisions](../10-决策记录/trigger-frontend-entry-decisions.md)
- PRD: [schedule-trigger-agent](../02-PRD/schedule-trigger-agent.md)、[webhook-trigger-agent](../02-PRD/webhook-trigger-agent.md)
- 后端 TRD: [schedule-trigger-agent-backend](../03-TRD/schedule-trigger-agent-backend.md)、[webhook-trigger-agent-backend](../03-TRD/webhook-trigger-agent-backend.md)
- 前端 TRD: [trigger-frontend-entry-frontend](../03-TRD/trigger-frontend-entry-frontend.md)

---

## 1. 协议面与路径前缀

本契约只覆盖 **Console 配置 surface**（`/console/api`），用于前端 agent 概览页配置/启停触发源。入站 webhook 执行面（`/triggers/webhook/<id>`）与定时执行链路已在前两轮交付，不在此契约内。

| 方法 | 路径 | 用途 | owner |
|---|---|---|---|
| GET | `/console/api/apps/{app_id}/triggers` | 列出 app 触发源（含关联 webhook URL / schedule 计划） | Console 编辑者 |
| POST | `/console/api/apps/{app_id}/trigger-enable` | 启停单个触发源 | Console 编辑者 |
| POST | `/console/api/apps/{app_id}/triggers/schedule` | 创建定时计划 | Console 编辑者 |
| PUT | `/console/api/apps/{app_id}/triggers/schedule/{schedule_id}` | 更新定时计划 | Console 编辑者 |
| DELETE | `/console/api/apps/{app_id}/triggers/schedule/{schedule_id}` | 删除定时计划 | Console 编辑者 |
| POST | `/console/api/apps/{app_id}/triggers/webhook` | 生成 webhook URL（创建 `WorkflowWebhookTrigger`） | Console 编辑者 |

> 路由路径以“一个触发子资源一组 route”为宜；最终 controller 命名与子路径（如 `/schedule`、`/trigger-enable` 单独拆分）在实现阶段对齐 `mcp_server.py` 样板后落定，wire contract 以上表为准。

## 2. 当前契约基线

| 项 | 状态 |
|---|---|
| 触发源运行时执行链路（schedule/webhook 接 bridge） | 已实现（前两轮） |
| `AppTrigger` / `WorkflowSchedulePlan` / `WorkflowWebhookTrigger` 表结构 | 已实现（`AppTrigger.source_id` 承接 source 引用，迁移 `6b0bb9333db6`） |
| `ScheduleService` CRUD（create/update/delete） | 已实现（`schedule_service.py`） |
| `WebhookService.create_webhook_trigger` 创建逻辑 | 已实现（`webhook_service.py`） |
| Console 路由（`/apps/{id}/triggers`、`/trigger-enable`、schedule/webhook 子资源） | 已实现（`controllers/console/app/trigger.py`） |
| `AppTrigger.node_id` 非空约束 | 已移除（`node_id` → `source_id`） |

## 3. 认证与租户边界

- 认证主体 = Console 已登录 account；`tenant_id` 来自会话，`app_id` 来自路径。
- owner chain：`app_id` + `current_tenant_id` 双重限定（复用 `@get_app_model` + `@with_current_tenant_id` + `@rbac_permission_required(RBACResourceScope.APP, ...)`）。列表读用 `APP_VIEW_LAYOUT`，写操作用 `APP_EDIT`。
- 不信任前端传入的 `tenant_id` / `app_id`；所有读写从可信 DB 状态重建归属。
- 资源隐藏：target app 不存在或不属于当前租户 → 与 `@get_app_model` 一致的 404/隐藏语义。

## 4. 请求契约

### GET /apps/{app_id}/triggers

- 无 body；query 无必填项。
- 返回 app 下所有 `AppTrigger` 行，并向后端联查关联 `WorkflowWebhookTrigger`（补 `webhook_url`）与 `WorkflowSchedulePlan`（补 `cron_expression`/`timezone`/`next_run_at`）。

### POST /apps/{app_id}/trigger-enable

```json
{ "trigger_id": "uuid", "enable_trigger": true }
```

- 未知字段忽略（Pydantic 默认）；`enable_trigger` 必填布尔；`trigger_id` 必填。

### POST /apps/{app_id}/triggers/schedule

```json
{ "cron_expression": "0 9 * * *", "timezone": "Asia/Shanghai" }
```

- `cron_expression` 五字段 cron 字符串；`timezone` 缺省 `"UTC"`（对齐 schedule PRD §10 决策 4）。
- 可视化字段（frequency/visual_config）由前端转 cron 后下发；后端只收 cron + timezone。

### PUT /apps/{app_id}/triggers/schedule/{schedule_id}

```json
{ "cron_expression": "0 9 * * 1-5", "timezone": "UTC" }
```

- 同 create 字段；更新 time 字段时同步重算 `next_run_at`（复用 `ScheduleService.update_schedule`）。

### DELETE /apps/{app_id}/triggers/schedule/{schedule_id}

- 无 body；`schedule_id` 来自路径。

### POST /apps/{app_id}/triggers/webhook

- 无 body；服务端生成唯一 `webhook_id`（24 字符）落 `WorkflowWebhookTrigger`，同步落 `AppTrigger`（`status=ENABLED`）。

## 5. 成功响应契约

统一 JSON 信封：

```json
{ "id": "uuid", "trigger_type": "trigger-schedule|trigger-webhook", "title": "...",
  "status": "enabled|disabled", "provider_name": "", "created_at": "...", "updated_at": "..." }
```

- 列表返回 `{ "data": [AppTrigger...] }`（对齐前端 `useAppTriggers` 期望 `{ data }`）。
- webhook 触发源响应附带 `webhook_url` / `webhook_debug_url` 字段；schedule 触发源响应附带 `cron_expression` / `timezone` / `next_run_at`。
- 创建/更新返回 200 或 201（对齐 `mcp_server.py` 用 201 表示 create）。
- 字段不再有 `node_id`（`AppTrigger` 契约重建）。

## 6. 错误契约

| HTTP | code | 场景 |
|---:|---|---|
| 404 | 既有资源隐藏语义 | app_id + tenant 不匹配 / trigger 不存在 |
| 403 | 权限不足 | 非编辑权限写操作 |
| 400 | `schedule_invalid_config` | cron/timezone 非法（`ScheduleConfigError` 映射） |
| 404 | `schedule_not_found` | 更新/删除的 schedule 不存在 |
| 409 | `uniq_webhook_id` 冲突（重试安全） | webhook_id 生成冲突重试 |

错误体沿用 Console 既有错误封装（`code` + `message`）。

## 7. 特殊传输

无（无分页、无 SSE、无 multipart、无上传下载）。触发源列表规模小，暂不做分页；若后续触发源数量增长再评估。

## 8. 兼容性与版本策略

- 前端契约 `AppTrigger` 去 `node_id` 是 breaking change：同步改 `web/service/use-tools.ts` 类型 + `trigger-card.tsx` 的 status key（`node_id` → `id`）。无第三方消费者。
- 死代码 `fetchWebhookUrl`（`web/service/apps.ts:269` 调已不存在的 `/apps/{appId}/workflows/triggers/webhook`）替换为指向本契约新建的 `POST /apps/{app_id}/triggers/webhook`。
- `rate_limited` 状态：后端保留，前端契约不新增第三态，非 `enabled` 归 `disabled`。

## 9. OpenAPI 与客户端影响

- Console 路由为手写 flask-restx `@console_ns.route` + `register_schema_models`（对齐
  `mcp_server.py` 样板），不套用 OAuth/`ErrorBody`/分页 envelope，也不走 ORPC
  generated contract 生成链路。
- 前端对应沿用 `use-tools.ts` 已有的手写 `get`/`post`/`put`/`del` helper（`useAppTriggers` /
  `useUpdateTriggerStatus` 同源），不脱离该 surface 新引 generated `consoleClient`——
  后者只覆盖走 ORPC contract 的 surface（如 `use-triggers.ts` 的 trigger-provider 订阅）。

## 10. 验证矩阵

- controller 单测：列表正常、启停正常、schedule create/update/delete 正常 + 404/403/400 异常路径。
- service 单测：`AppTriggerService` CRUD + `WebhookService.create_webhook_trigger` 落 `AppTrigger`、`webhook_url` 生成。
- 前端 typecheck + vitest：`AppTrigger` 无 `node_id`、status key 改 `id`、启停命中 `/trigger-enable`。
- 已知限制：`generate_webhook_trigger_endpoint` 当前为 stub（返回空串，待 Agent Engine 端点对接）；`webhook_url` 存储/读取链路本轮打通，但绝对 URL 值依赖后续端点 owner，不为空串则回退 `webhook_id` 展示。