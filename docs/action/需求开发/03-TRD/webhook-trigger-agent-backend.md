# 入站 Webhook 触发 Agent — 后端 TRD

> 状态: 已确认 | 日期: 2026-10-04

## 关联文档

- PRD: [webhook-trigger-agent](../02-PRD/webhook-trigger-agent.md)
- 决策记录: [webhook-trigger-agent-decisions](../10-决策记录/webhook-trigger-agent-decisions.md)
- 共享底座契约: [trigger-agent-runtime-bridge](../05-接口与数据契约/trigger-agent-runtime-bridge.md)
- 复用基础 TRD: [trigger-agent-runtime-bridge-backend](./trigger-agent-runtime-bridge-backend.md)、[schedule-trigger-agent-backend](./schedule-trigger-agent-backend.md)（owner/text/超时范式）

---

## 概述

接通入站 webhook → Agent Session 的同步执行链路：把 `WebhookService.trigger_workflow_execution` stub 与 `controllers/trigger/webhook.py` 两个路由 stub 替换为经 `SystemTriggeredSessionService.run(...)` 的完整实现，顺带对齐三处旧 workflow 遗留（`extract_and_validate_webhook_data` / `sync_webhook_relationships` / `generate_webhook_response` 的 node_config 依赖）。本 TRD 仅覆盖后端（`api/`），无前端、无独立基础设施。

## 模块结构

| 文件 | 类型 | 职责 |
|---|---|---|
| `api/controllers/trigger/webhook.py` | 修改 | `handle_webhook` / `handle_webhook_debug` stub → 薄适配器：反查、执行、响应序列化 |
| `api/services/trigger/webhook_service.py` | 修改 | `trigger_workflow_execution` stub → 完整实现；删 `extract_and_validate_webhook_data` / `sync_webhook_relationships`；重写 `generate_webhook_response` |
| `api/configs/feature/__init__.py` | 修改 | `CeleryScheduleTasksConfig` 新增 `WEBHOOK_TRIGGER_TIMEOUT` |
| `api/events/event_handlers/sync_webhook_when_app_created.py` | 删除 | 死 handler（信号零 emit，WORKFLOW 门控死） |
| `api/events/event_handlers/update_app_triggers_when_app_published_workflow_updated.py` | 删除 | 同族死 handler |
| `api/events/event_handlers/__init__.py` | 修改 | 移除两处死 handler import / `__all__` 条目 |
| `api/events/app_event.py` | 修改 | 删两个死信号 `app_published_workflow_was_updated` / `app_draft_workflow_was_synced` |
| `api/services/workflow/entities.py` | 修改 | 删零引用 `WebhookTriggerData` |

不新增迁移：`WorkflowWebhookTrigger` / `AppTrigger` / `WorkflowTriggerLog` schema 不变；`WorkflowTriggerLog.session_id/run_id` 已在 bridge 阶段新增。

## 核心设计

### `trigger_workflow_execution` 实现（service）

```python
@classmethod
def trigger_workflow_execution(cls, webhook_trigger, webhook_data) -> TriggerRunResult:
    # 1. session 内：app = session.get(App, webhook_trigger.app_id)
    #    owner = _resolve_tenant_owner(session, app.tenant_id)
    #    （owner 反查需要 Session；session 工厂从 session_factory 取）
    # 2. metadata = {webhook_id, method, content_type, triggered_at=naive_utc_now()}
    # 3. context = TriggerContext(trigger_type="webhook",
    #        text=摘要(webhook_data), metadata=metadata, session_id=None,
    #        timeout=dify_config.WEBHOOK_TRIGGER_TIMEOUT)
    # 4. return build_system_triggered_session_service().run(app, owner, context, celery_meta=None)
```

- 复用 `get_webhook_trigger`（已有，反查 `WorkflowWebhookTrigger` + 校验 `AppTrigger` enabled / rate_limited）、`_resolve_tenant_owner` / `build_system_triggered_session_service` / `CeleryMeta` / `TriggerContext`。
- 同步入站：`celery_meta=None` → `WorkflowTriggerLog.queue_name=""`、`celery_task_id=None`、`retry_count=0`。
- 入站 payload 用 `extract_webhook_data(webhook_trigger)`（复用 `extract_webhook_data` 不动 method/headers/query/body 原样提取，不要求 `request` 在前处理器里）——注意 `extract_webhook_data` 依赖 Flask `request`，必须运行在请求上下文内。

### controller 薄适配器

```python
@bp.route("/webhook/<string:webhook_id>", methods=[...])
def handle_webhook(webhook_id):
    webhook_trigger, app = WebhookService.get_webhook_trigger(webhook_id)
    webhook_data = WebhookService.extract_webhook_data(webhook_trigger)
    result = WebhookService.trigger_workflow_execution(webhook_trigger, webhook_data)
    return _webhook_response(result, webhook_id)
```

- `handle_webhook_debug` 同构，只以 `is_debug=True` 调 `get_webhook_trigger`（跳过 `AppTrigger` enabled 校验；rate_limited 不在 debug 路径）。
- controller 不承载 owner 反查（owner 反查在 service 内 session 生命周期里），只做反查 → 执行 → 响应序列化，无业务分支。

### 响应映射

`generate_webhook_response` 重写为无 node_config，基于 `TriggerRunResult`：

- 成功（`status == "succeeded"`）→ 200 + `{"status": "success", "answer": result.answer, "session_id": ..., "run_id": ...}`。
- 失败（`status == "failed"` / 异常）→ 500 + `{"status": "failed", "error": result.error}`。
- 现有 node_config 版 `generate_webhook_response(node_config)` 删除。

### 遗留清理

- `extract_and_validate_webhook_data`（依赖 node_config 校验 `WebhookData` / `NodeConfigDict`）→ 删除（无 agent 消费者）。
- `sync_webhook_relationships` stub（node-id 同步）→ 删除；连带调用它的死 handler `sync_webhook_when_app_created` + 同族死 handler `update_app_triggers_when_app_published_workflow_updated` 删除。
- 两个死信号 `app_published_workflow_was_updated` / `app_draft_workflow_was_synced`（`events/app_event.py`）→ 删除（全库零 emit/零 receive，接收者就是上述死 handler）。
- `generate_webhook_response` node_config 版 → 重写为 `TriggerRunResult` 版。
- `WebhookTriggerData`（`services/workflow/entities.py`）→ 全库零引用，删除。

## 修改清单

| 文件 | 变更 | 原因 |
|---|---|---|
| `controllers/trigger/webhook.py` | `handle_webhook` / `handle_webhook_debug` 实现 body | 接入执行（PRD §5.1） |
| `services/trigger/webhook_service.py` | `trigger_workflow_execution` 实现；删 `extract_and_validate_webhook_data` / `sync_webhook_relationships`；重写 `generate_webhook_response` | PRD §5.1/§5.2 |
| `configs/feature/__init__.py` | 新增 `WEBHOOK_TRIGGER_TIMEOUT` | PRD §6 |
| `events/event_handlers/sync_webhook_when_app_created.py`（删）/ `update_app_triggers_when_app_published_workflow_updated.py`（删）/ `__init__.py`（改） | 死 trigger 同步事件族清理 | PRD §5.2 决策 4 |
| `events/app_event.py` | 删两死信号 | PRD §5.2 决策 4 |
| `services/workflow/entities.py` | 删 `WebhookTriggerData` | PRD §5.2 决策 4 |

## 配置变更

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `WEBHOOK_TRIGGER_TIMEOUT` | 600（s） | 入站 webhook 单次 Run 总超时，`TriggerContext.timeout`；与 `SCHEDULE_TRIGGER_TIMEOUT` 并列，不沿用 `APP_MAX_EXECUTION_TIME` |

## 影响面

- `trigger_workflow_execution`：唯一调用者是 controller（`handle_webhook` / `handle_webhook_debug`），实现后链路闭合。
- `extract_and_validate_webhook_data`：无 agent 消费者，删除安全。
- `sync_webhook_relationships`：唯一调用者是死 handler `sync_webhook_when_app_created`（其信号 `app_draft_workflow_was_synced` 全库零 emit），连带死 handler 一并删除安全。
- `update_app_triggers_when_app_published_workflow_updated`：信号 `app_published_workflow_was_updated` 全库零 emit/接收，删除安全。
- 两死信号 `app_published_workflow_was_updated` / `app_draft_workflow_was_synced`：零 `send` 零 `connect`（接收者就是删除的 handler），删除安全；其余 4 个信号全活，不动。
- `generate_webhook_response` node_config 版：无消费者，签名变更安全。
- `WebhookTriggerData`（`services/workflow/entities.py`）：`grep` 全库零引用，删除安全。
- `core/trigger/constants.py::TRIGGER_NODE_TYPES`：仍被 `controllers/console/app/app.py:545` 使用，保留。

## 验证方式

分层 TDD（RED→GREEN）：

1. `trigger_workflow_execution` 单测：app 缺失 → 拒绝；owner 禁用 → `principal_unavailable`；正常路径调用 `service.run` 一次并传正确 `TriggerContext`（`trigger_type="webhook"`、`celery_meta=None`）；`NotImplementedError` 消除。
2. controller 单测：`handle_webhook` / `handle_webhook_debug` 反查 → 执行 → 响应序列化；debug 路径跳过 enabled。
3. `get_webhook_trigger` 复用：enabled / rate_limited 校验行为保留；owner 解析走 `_resolve_tenant_owner`。
4. 遗留清理：`extract_and_validate_webhook_data` / `sync_webhook_relationships` / 死 handler 删除后无 ImportError；`events/app_event.py` 两死信号删除；`WebhookTriggerData` 零引用删除。
5. 回归：Service API blocking 全绿；plugin stub 未误改；ruff/AST 全绿。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 入站 payload 无鉴权 | 攻击面 | 首期靠 webhook_id 不可猜测 + enabled/rate-limited + 体积限制 + 租户隔离兜底；鉴权独立安全需求（决策 1） |
| 删 `extract_and_validate_webhook_data` / `sync_webhook_relationships` 及死事件处理族破坏引用 | ImportError / 回归 | 影响面扫描确认信号零 emit、无 agent 消费者；同步删死 handler |
| `generate_webhook_response` 签名变更 | 现有调用回归 | 影响面扫描确认无消费者；仅测试更新 |
| 同步入站无 Celery 重试 | 失败无自动重试 | 外部调用方据响应码自行重试（PRD §7）；非基建缺失 |
| timeout 常量未落配置 | 硬编码漂移 | 用 `WEBHOOK_TRIGGER_TIMEOUT` 配置项承载 |