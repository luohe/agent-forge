# 定时触发 Agent（Scheduled Task → Agent Session）

> 状态: 已完成 | 日期: 2026-10-14 | 核对: Beat poller、`run_schedule_trigger`、console 计划 CRUD 与 trigger-card 已接入底座

## 关联文档

- 总体规划: [roadmap](../00-总体规划/roadmap.md)（第二期之后 · 运行分区能力扩展）
- 目标形态: [modules-runtime](../../目标形态/modules-runtime.md)（2. 定时任务调度，:56-165）
- 共享底座（强依赖）: [trigger-agent-runtime-bridge](./trigger-agent-runtime-bridge.md)（事件触发 Agent Session 的统一入口）
- 债务来源: [post-deletion-debt](./post-deletion-debt.md)
- PRD: [schedule-trigger-agent](../02-PRD/schedule-trigger-agent.md)
- TRD: [schedule-trigger-agent-backend](../03-TRD/schedule-trigger-agent-backend.md)

---

## 一句话

让 Agent **按时间规则自动重复执行**——用户配置 cron / 可视化频率，系统到期后经共享底座唤起一次 Claude Agent Session，替代已被 stub 掐断的「定时跑 workflow 节点」。

## 优先级

**P1（第二期之后）**——依赖 [trigger-agent-runtime-bridge](./trigger-agent-runtime-bridge.md) 先落地。建议**作为两个触发源里的第一个**验证底座：链路纯内部、无入站鉴权、无出站，安全面最小。

## 背景（实证）

### 调度基座完整存活，但执行链两处断点

- **Celery Beat 基座在跑**：`api/extensions/ext_celery.py:176-261` 注册了一批定时任务（清理缓存/数据集/消息、`check_upgradable_plugin`、`trigger_provider_refresh` 等），Docker 侧 `worker_beat`（MODE=beat）容器存在。
- **断点一：poller 未注册**。定时轮询实现 `api/schedule/workflow_schedule_task.py` 的 `poll_workflow_schedules`（DB 轮询 `next_run_at` + `SELECT ... FOR UPDATE SKIP LOCKED` + `group().apply_async()` 分批派发）**没有出现在 `ext_celery.py` 的 `beat_schedule` 中**（grep 确认），尽管开关 `ENABLE_WORKFLOW_SCHEDULE_POLLER_TASK`（默认 True，`api/configs/feature/__init__.py:1394`）仍在。
- **断点二：派发目标是 stub**。poller 最终派发的 `run_schedule_trigger`（`api/tasks/workflow_schedule_tasks.py:15`）直接 `raise NotImplementedError`，退出条件 "AgentForge runtime supports scheduled agent execution"。

### 计划/服务/模型层保留

`WorkflowSchedulePlan`（`api/models/trigger.py:487`，cron_expression / timezone / next_run_at）、`ScheduleService`（`api/services/trigger/schedule_service.py`，含目标形态所述 `visual_to_cron()` / `get_tenant_owner()` 定位）均为保留基座。

## 范围（待 PRD 收敛）

**做（本次目标）**：

- **重新接通调度链**：把 `poll_workflow_schedules` 注册进 Beat（受 `ENABLE_WORKFLOW_SCHEDULE_POLLER_TASK` 控制），并把 `run_schedule_trigger` 从 stub 改为**经共享底座唤起 Agent Session**。
- **调度配置能力**：cron 五字段 + 时区；可视化 hourly/daily/weekly/monthly → cron（`visual_to_cron`）。
- **并发与熔断**：沿用 `FOR UPDATE SKIP LOCKED` 防多 worker 重复；`WORKFLOW_SCHEDULE_MAX_DISPATCH_PER_TICK` 熔断阈值；批量取数 `WORKFLOW_SCHEDULE_POLLER_BATCH_SIZE`。
- **CRUD 与开关**：定时计划的创建/更新/删除/启用/禁用，落 `AppTrigger.status`。

**交给 TRD 探索决定**：

- 目标形态提出的「AI 自适应轮询（Agent 自主决定下次间隔）」是否纳入首版，还是仅固定 cron。
- `next_run_at` 推进与时区/夏令时边界的精确语义。

**明确不做（本次）**：

- 事件触发的会话启动入口本身（由共享底座提供）。
- webhook / plugin 触发源。

## 退出条件

- 用户能为一个 agent 配置定时计划（cron 或可视化），到期后系统自动唤起一次 Agent Session 并有 `WorkflowTriggerLog` 记录。
- 审计口径继承底座 [trigger-agent-runtime-bridge](./trigger-agent-runtime-bridge.md) 的**简单方案**：只落执行摘要 + 固定 TTL，不在本需求做完整消息流留存或独立审计投影。
- poller 在 Beat 中按 `WORKFLOW_SCHEDULE_POLLER_INTERVAL` 运行，多 worker 下不重复派发，熔断阈值生效。
- 启用/禁用即时生效（`AppTrigger.status`）。
- 定时唤起的会话以正确租户身份执行、租户隔离。

## 依赖与时序

- **强依赖** [trigger-agent-runtime-bridge](./trigger-agent-runtime-bridge.md)：没有「系统事件 → 会话」入口，本需求的 `run_schedule_trigger` 无处派发。
- 间接依赖第二期 Session 持久化与 config-injection（同底座依赖）。

## 待澄清问题（进入 PRD 前）

1. 单个 App/agent 的定时并发策略：上一次会话未结束时下一个 tick 到期，跳过 / 排队 / 并行？
2. 定时计划的最大数量、最小间隔是否要租户级配额（防滥用）。
3. cron 时区默认取租户设置还是 UTC。
