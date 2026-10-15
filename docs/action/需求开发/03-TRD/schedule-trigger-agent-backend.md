# 定时触发 Agent — 后端 TRD

> 状态: 已完成 | 日期: 2026-10-14

## 关联文档

- PRD: [schedule-trigger-agent](../02-PRD/schedule-trigger-agent.md)
- 决策记录: [schedule-trigger-agent-decisions](../10-决策记录/schedule-trigger-agent-decisions.md)
- 共享底座契约: [trigger-agent-runtime-bridge](../05-接口与数据契约/trigger-agent-runtime-bridge.md)（§9.1 schedule 侧接缝）
- 复用基础 TRD: [trigger-agent-runtime-bridge-backend](./trigger-agent-runtime-bridge-backend.md)
- 任务拆解: [schedule-trigger-agent](../07-任务拆解与排期/schedule-trigger-agent.md)（待创建）

---

## 概述

重新接通 schedule 触发调度链：把 `poll_workflow_schedules` 注册进 Celery Beat，把 `run_schedule_trigger` stub 替换为经 `SystemTriggeredSessionService.run(...)` 反查 plan → App → owner → 构造 `TriggerContext` 的完整实现，顺带对齐三处旧 workflow 遗留（owner fallback、graph 依赖、poller 注册）。本 TRD 仅覆盖后端（`api/`），无前端、无独立基础设施（前端定时计划管理面板不在本需求，见 PRD §9）。

## 模块结构

| 文件 | 类型 | 职责 |
|---|---|---|
| `api/tasks/workflow_schedule_tasks.py` | 修改 | `run_schedule_trigger` stub → 完整实现：反查 plan/App/owner → 构造 `TriggerContext` → 调 `SystemTriggeredSessionService`（下文字段） |
| `api/extensions/ext_celery.py` | 修改 | `beat_schedule` 注册 `poll_workflow_schedules`，受 `ENABLE_WORKFLOW_SCHEDULE_POLLER_TASK` 控制 |
| `api/schedule/workflow_schedule_task.py` | 核对 | `poll_workflow_schedules` / `_fetch_due_schedules` 已按 `app_id` join（E-02 已改），确认无需再动 `node_id` |
| `api/services/trigger/schedule_service.py` | 修改 | 删 `get_tenant_owner`（改调 `_resolve_tenant_owner`）；删 `extract_schedule_config`；`to_schedule_config` 改为接收纯 `ScheduleConfig` 值对象 |
| `api/core/workflow/nodes/trigger_schedule/entities.py` | 核对 | `ScheduleConfig`（cron_expression/timezone）已无 `node_id`（E-02 已改），确认可视化字段无需变更 |

不新增迁移：`WorkflowSchedulePlan` schema 不变（无 timeout 列，PRD §6 首版用常量 timeout）。`WorkflowTriggerLog.session_id/run_id` 已在 bridge 阶段新增。

## 核心设计

### `run_schedule_trigger` 实现

```python
@shared_task(queue="triggered_workflow_dispatcher", bind=True)
def run_schedule_trigger(self, schedule_id: str) -> None:
    # 1. 反查 WorkflowSchedulePlan
    # 2. plan.app_id → App；缺/未发布 → app_unavailable（写 FAILED log）
    # 3. _resolve_tenant_owner(session, App.tenant_id)（bridge 提供，禁用即拒）
    # 4. 构造 TriggerContext：
    #      trigger_type="schedule", text="", session_id=None,
    #      metadata={schedule_id, cron_expression, timezone, triggered_at=naive_utc_now()},
    #      timeout=_schedule_timeout()
    # 5. celery_meta = CeleryMeta(task_id=self.request.id,
    #      queue_name=self.request.delivery_info["routing_key"],
    #      retry_count=self.request.retries)
    # 6. service = build_system_triggered_session_service()
    #    service.run(app_model, owner, context, celery_meta=celery_meta)
```

- 复用 bridge 的 `_resolve_tenant_owner` / `build_system_triggered_session_service` / `CeleryMeta` / `TriggerContext` / `SystemTriggeredSessionService`。
- `trigger_type` 传给 bridge 后映射 `AppTriggerType.SCHEDULE`，`WorkflowTriggerLog.trigger_type` 落 `schedule`（bridge `_TRIGGER_TYPE` 已含）。
- timeout 走 schedule 侧常量 `_schedule_timeout()`（TRD 落配置文件或模块常量；首版可 `dify_config` 新增 `SCHEDULE_TRIGGER_TIMEOUT`，默认值见配置变更）。

### owner 解析

- `ScheduleService.get_tenant_owner` 删除；调用点改用 bridge `_resolve_tenant_owner(session, tenant_id)`。
- agent 模式唯一触发路径是 `run_schedule_trigger`，其 owner 反查直接走 `_resolve_tenant_owner`，不经 `ScheduleService`。

### `ScheduleService` 遗留清理

- `extract_schedule_config`（graph 依赖，`TRIGGER_SCHEDULE_NODE_TYPE=""` 已死）删除。全库消费者仅剩 `test_schedule_service.py`，同步删除其用例（或改为断言删除后的缺失，见验证方式）。
- `to_schedule_config` 改接收纯值对象：

```python
@staticmethod
def to_schedule_config(config: ScheduleConfig) -> ScheduleConfig:
    # 原 graph 版（node_config: NodeConfigDict）删除；新签名仅做校验/归一化后透传
    ...
```

  - 可视化 → cron 的转换 `visual_to_cron` 本体保留（CRUD 仍用），`to_schedule_config` 不再依赖 `TriggerScheduleNodeData`/`NodeConfigDict`。
  - 对应 `core/workflow/nodes/trigger_schedule/entities.py` 里的 `TriggerScheduleNodeData` 若仅被 `to_schedule_config`/`extract_schedule_config` 引用，随删除一并评估是否可清（见「影响面」）。

### `beat_schedule` 注册

`ext_celery.py` 注册 `poll_workflow_schedules`：

- 受 `ENABLE_WORKFLOW_SCHEDULE_POLLER_TASK`（默认 True）控制；
- 间隔 `WORKFLOW_SCHEDULE_POLLER_INTERVAL`（默认 60s）；
- 命名 keys 与既有 beat entries 对齐（`poll_workflow_schedules`）。

## 修改清单

| 文件 | 变更 | 原因 |
|---|---|---|
| `tasks/workflow_schedule_tasks.py` | `run_schedule_trigger` 实现 body | 接入 bridge（PRD §5.1） |
| `extensions/ext_celery.py` | 注册 `poll_workflow_schedules` | 断点一修复（PRD §5.1） |
| `services/trigger/schedule_service.py` | 删 `get_tenant_owner`/`extract_schedule_config`；`to_schedule_config` 改纯值对象 | 决策 1/6（旧遗留对齐） |
| `tests/unit_tests/services/test_schedule_service.py` | 删/改 `extract_schedule_config`、`to_schedule_config`、`get_tenant_owner` 用例 | 与删除/签名变更同步 |
| `tests/test_containers_integration_tests/services/test_schedule_service.py` | 删/改 `get_tenant_owner` 用例（含 fallback 用例） | 决策 1 移除 fallback |

`schedule/workflow_schedule_task.py` 的 `_fetch_due_schedules` 已按 `app_id` join（E-02 已改），本 TRD 不重改。

## 配置变更

新增（首版 timeout）：

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `SCHEDULE_TRIGGER_TIMEOUT` | 600（s） | 定时触发单次 Run 总超时，`TriggerContext.timeout` 填此值；不沿用 `APP_MAX_EXECUTION_TIME` |

其余沿用现有 `ENABLE_WORKFLOW_SCHEDULE_POLLER_TASK` / `WORKFLOW_SCHEDULE_POLLER_INTERVAL` / `WORKFLOW_SCHEDULE_POLLER_BATCH_SIZE` / `WORKFLOW_SCHEDULE_MAX_DISPATCH_PER_TICK`（`configs/feature/__init__.py:1395-1408`）。

## 影响面

- `get_tenant_owner`：生产无消费者（仅测试），删除安全。
- `extract_schedule_config`：生产无消费者（仅测试），删除安全。
- `to_schedule_config`：生产无消费者（仅测试），签变更安全；删除后其依赖的 `TriggerScheduleNodeData`/`NodeConfigDict` 需复查是否仍有其他引用（`grep` 确认）。
- `run_schedule_trigger`：唯一调用者是 `workflow_schedule_task.py` 的 `_process_schedules`（`group().apply_async`），实现后链路闭合。

## 验证方式

分层 TDD（RED→GREEN）：

1. `run_schedule_trigger` 单测：反查 plan 缺失 → `app_unavailable` FAILED log；owner 禁用 → `principal_unavailable`；正常路径调用 `service.run` 一次并传入正确 `TriggerContext`/`CeleryMeta`（mock facade）。
2. beat 注册：`ext_celery.BEAT_SCHEDULE`（或等价产物）含 `poll_workflow_schedules`，且受开关控制时行为正确。
3. `_resolve_tenant_owner` 复用：schedule 侧不再持有 admin fallback（`get_tenant_owner` 删除后测试更新）。
4. `to_schedule_config` 新签名：纯 `ScheduleConfig` 透传；`visual_to_cron` 保留、现有 failed 用例（`on_minute` 空指针）在脱离 `extract_schedule_config` 后按新边界改写。
5. 回归：Service API blocking 全绿；plugin stub 未误改；ruff/AST 全绿。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 删 `extract_schedule_config` 破坏引用 | ImportError / 回归 | 影响面扫描已确认生产无消费者；同步删测试 |
| 删 `get_tenant_owner` fallback 改变语义 | 旧 controller 回归 | 影响面扫描确认无生产消费者；仅测试需更新 |
| `to_schedule_config` 签名变更 | 前端 cron/visual 配置入口回归 | 前端计划管理面板不在本需求；签名变更仅限 backend，扫引用 |
| timeout 常量未落配置 | 硬编码漂移 | 用 `SCHEDULE_TRIGGER_TIMEOUT` 配置项承载 |