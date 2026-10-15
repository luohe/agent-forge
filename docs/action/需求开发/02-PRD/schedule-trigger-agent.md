# 定时触发 Agent PRD

> 状态: 已完成 | 日期: 2026-10-14

## 关联文档

- 需求来源: [schedule-trigger-agent](../01-需求池/schedule-trigger-agent.md)
- 总体路线: [roadmap](../00-总体规划/roadmap.md)（第二期之后 · 运行分区能力扩展）
- 共享底座（强依赖）: [trigger-agent-runtime-bridge](../02-PRD/trigger-agent-runtime-bridge.md)（§10 已给出 schedule 侧接缝裁决）
- 目标形态: [modules-runtime](../../目标形态/modules-runtime.md#56-定时任务调度scheduled-tasks)
- 债务来源: [post-deletion-debt](../01-需求池/post-deletion-debt.md)
- 关键决策: [schedule-trigger-agent-decisions](../10-决策记录/schedule-trigger-agent-decisions.md)（本文档 §10 的接缝裁决）
- 后端 TRD: [schedule-trigger-agent-backend](../03-TRD/schedule-trigger-agent-backend.md)

---

## 1. 背景

`trigger-agent-runtime-bridge` 已完成（阶段 A–E），提供了两个触发源共用的「系统事件 → Agent Session」启动入口 `SystemTriggeredSessionService.run(...)`。schedule 是两触发源里**第一个**接入方：链路纯内部、无入站鉴权、无出站，安全面最小（需求池已定）。

定时侧的「调度基座」两断点此前已在需求池定位：

- **断点一：poller 未注册。** `api/schedule/workflow_schedule_task.py` 的 `poll_workflow_schedules`（DB 轮询 `next_run_at` + `SELECT ... FOR UPDATE SKIP LOCKED` + `group().apply_async()` 分批派发）未出现在 `ext_celery.py` 的 `beat_schedule` 中，尽管 `ENABLE_WORKFLOW_SCHEDULE_POLLER_TASK`（默认 True）开关仍在。
- **断点二：派发目标是 stub。** poller 派发的 `run_schedule_trigger`（`api/tasks/workflow_schedule_tasks.py:17`）直接 `raise NotImplementedError`，签名已绑定 `self`（E-01 已把 body 上下文构造归本需求），尚未接 `SystemTriggeredSessionService`。

计划/服务/模型层保留：`WorkflowSchedulePlan`（`api/models/trigger.py`，字段 `id/app_id/tenant_id/cron_expression/timezone/next_run_at/created_at/updated_at`）、`ScheduleService`（`api/services/trigger/schedule_service.py`）。两者是既有基座，本需求在其上重新接通调度链，并顺带对齐三处旧 workflow 遗留（§5.2）。

## 2. 目标

让用户能为一个 agent 配置定时计划（cron 或可视化），到期后系统**经共享底座唤起一次 Published Agent Session**，跑完并留存 `WorkflowTriggerLog` 审计摘要。

1. 定时到期 → `run_schedule_trigger` 反查 `WorkflowSchedulePlan` → 查 `App` → 解析租户 owner → 构造 `TriggerContext` → 调 `SystemTriggeredSessionService.run(...)`。
2. poller 注册进 Celery Beat，受 `ENABLE_WORKFLOW_SCHEDULE_POLLER_TASK` 控制、按 `WORKFLOW_SCHEDULE_POLLER_INTERVAL` 轮询。
3. 无前端用户、无 SSE 订阅者跑完整个 Run；`dontAsk` 不落回 `bypassPermissions`。
4. 每次执行有 `WorkflowTriggerLog`（含 `session_id`/`run_id`/`trigger_type`/`status`/`error`/`elapsed_time`）。
5. 以正确租户身份执行、租户隔离。

## 3. 用户故事

- 作为 agent 使用者，我可以创建一个定时计划（可视化频率或 cron），指定时区，使 agent 按计划自动重复执行。
- 作为 agent 使用者，我可以更新、删除、启用/禁用定时计划，开关即时生效。
- 作为平台管理员，我可以确认定时触发的会话以租户 owner 身份执行，不被其他租户可见。
- 作为平台管理员，我可以查每次定时触发的 `WorkflowTriggerLog` 摘要（谁、何时、session_id/run_id、成败、耗时）。
- 作为 schedule 接入方，我复用 bridge 的 `TriggerContext` / `SystemTriggeredSessionService` 接缝，不必自己实现「以系统身份启动会话」。

## 4. 触发模型

### 4.1 调度链路

```
worker_beat (MODE=beat)
  → poll_workflow_schedules (按 WORKFLOW_SCHEDULE_POLLER_INTERVAL)
      → SELECT ... WHERE next_run_at <= now FOR UPDATE SKIP LOCKED
      → 推进 next_run_at
      → group(run_schedule_trigger.s(schedule_id)).apply_async()
worker (MODE=worker)
  → run_schedule_trigger(self, schedule_id)
      → 反查 WorkflowSchedulePlan → App → _resolve_tenant_owner
      → 构造 TriggerContext(schedule)
      → SystemTriggeredSessionService.run(app_model, account, context, celery_meta=...)
      → WorkflowTriggerLog
```

### 4.2 身份与 owner

- owner 权威来源：`plan.app_id → App → tenant_account_joins.role == OWNER` 二次反查；`App.created_by` **不**作 owner；`WorkflowSchedulePlan` 无 `created_by`。
- 复用 bridge 的 `_resolve_tenant_owner(session, tenant_id)`（`system_triggered_session_service.py`）：固定租户 owner，缺失/禁用 → `principal_unavailable`，**不降级到 admin**。
- 本轮顺带清理 `ScheduleService.get_tenant_owner` 的 admin fallback（§5.2），避免两处 owner 语义不一致。

### 4.3 TriggerData 分层

对齐 bridge PRD §10.6：

| 层 | 去向 | 内容 |
|---|---|---|
| 业务内容层 | `TriggerContext.text` | 首期**空字符串 / 或预置提示词**（见 §10 决策 1） |
| 触发元数据层 | `TriggerContext.metadata`（→ `trigger_data`） | `schedule_id` / `cron_expression` / `timezone` / `triggered_at` |

- `triggered_at` 由 `run_schedule_trigger` 用 `naive_utc_now()` 注入，**不读已推进的 `next_run_at`**。
- 序列化 `json.dumps(ensure_ascii=False)`。

### 4.4 审计

复用 `WorkflowTriggerLog`，状态 `PENDING → RUNNING → SUCCEEDED / FAILED`。bridge 层负责写入；schedule 侧只负责把 `celery_meta`（`task_id`/`queue_name`/`retry_count`）与 `trigger_context.metadata` 传入。

## 5. 功能范围

### 5.1 做（本次目标）

- **poller 注册**：`poll_workflow_schedules` 注册进 `ext_celery.py` `beat_schedule`，受 `ENABLE_WORKFLOW_SCHEDULE_POLLER_TASK` 控制，按 `WORKFLOW_SCHEDULE_POLLER_INTERVAL`。
- **`run_schedule_trigger` 替换**：从 stub 改为反查 plan → App → owner → 构造 `TriggerContext` → 调 `SystemTriggeredSessionService.run(...)`，填 `celery_meta`（从 `self.request` 取 task_id/retries/routing_key）。
- **调度配置能力**：cron 五字段 + 时区；可视化 hourly/daily/weekly/monthly → cron（复用 `visual_to_cron`）。
- **并发与熔断**：沿用 `FOR UPDATE SKIP LOCKED` 防多 worker 重复；`WORKFLOW_SCHEDULE_MAX_DISPATCH_PER_TICK` 熔断；`WORKFLOW_SCHEDULE_POLLER_BATCH_SIZE` 批量取数。
- **CRUD 与开关**：定时计划创建/更新/删除落 `WorkflowSchedulePlan`；启用/禁用落 `AppTrigger.status`。
- **前端配置入口（本轮补回）**：console 后端补齐定时计划 CRUD + 启停接口；前端补齐 schedule 计划列表、创建（可视化/手动 cron）、编辑、启停开关 UI。`AppTrigger.node_id` 前端映射随 `AppTrigger` 契约重建一并归还（见共享接缝）。

### 5.2 旧 workflow 遗留对齐（随接缝一并）

三处遗留随本需求一并清理，不与 bridge C 类边界冲突：

1. `ScheduleService.get_tenant_owner` 的 **admin fallback** → 改为固定 owner、禁用即拒（对齐 bridge 契约 §3.2）。deep：schedule 侧不再单独持有 owner 解析，改用 `_resolve_tenant_owner`。
2. `ScheduleService.to_schedule_config` / `extract_schedule_config` 的 **graph 依赖**（`NodeConfigDict` / `TriggerScheduleNodeData` / 已清空的 `TRIGGER_SCHEDULE_NODE_TYPE = ""`）→ 脱离 workflow-graph 语义，改为接收纯 `ScheduleConfig`（cron_expression / timezone）值对象；`extract_schedule_config` 在 Agent 模式下无消费者，标记废弃（删除或保留 stub）。这一项是前述 3 failed 测试的根因。
3. `AppTrigger.node_id` 前端映射：原「不在本轮」排除项**取消**，本轮随 `AppTrigger` 契约重建一并处理——`node_id` 去非空约束、前端契约去掉 `node_id`、改用 `trigger.id` 作为启停状态键（见 `trigger-frontend-entry-decisions` 与共享接缝）。

### 5.3 交给 TRD 探索决定

- 目标形态 §2.4「AI 自适应轮询（Agent 自主决定下次间隔）」是否纳入首版，还是仅固定 cron。
- `next_run_at` 推进与夏令时/时区边界精确语义。
- 前端 schedule 创建/编辑的交互形态（独立 modal 还是卡片内联面板），由 frontend TRD 结合 `how-to-write-component` 落地。

### 5.4 明确不做（本次）

- 事件触发的会话启动入口本身（由 bridge 提供）。
- webhook / plugin 触发源。
- 完整消息流留存、独立审计投影、脱敏管线、可配置保留期（对齐 bridge 简单方案）。
- 系统触发会话人工接管放宽。
- 租户级定时计划配额（§10 决策 3 明确不进本次）。
- plugin 触发源的创建 UI（`WorkflowPluginTrigger` 创建入口不在本轮，下轮单独做）。

## 6. 超时语义

- 总执行超时由 schedule 侧配置，**不沿用 `APP_MAX_EXECUTION_TIME`**（bridge PRD §8）。
- 首版在 `TriggerContext.timeout` 填一个 schedule 侧常量（TRD 定具体值来源，可为配置文件或计划级字段）；不在首版扩展 `WorkflowSchedulePlan` 增加 timeout 列。

## 7. 错误与重试语义

对齐 bridge PRD §10.2：

- **Celery 层承担重试**（`retry_count` 已落 `WorkflowTriggerLog`），会话层不重试。
- 会话层异常（Runtime/容器丢失）转化为 Celery 可重试错误；会话内业务失败（`permission_denied` / `run_timeout`）**不触发重试**。
- owner 不可用（`principal_unavailable`）不重试，直接落 `WorkflowTriggerLog` FAILED。

## 8. 非功能要求

- **租户隔离**：`tenant_id` 贯穿到 SessionActor，定时会话不被其他租户可见。
- **安全**：系统主体由服务端构造（bridge 负责），不接受触发源传入内部 App/容器信息。
- **权限安全**：`dontAsk` 不落回 `bypassPermissions`（bridge 负责）。
- **可观测**：每次触发有 `WorkflowTriggerLog` 摘要，含 session_id/run_id。
- **资源**：同 bridge blocking——订阅、连接在终态与异常路径释放。

## 9. 非目标

- EndUser 级会话强隔离；消息双写 Conversation/Message。
- 完整日志/监控/费用统计/反馈系统。
- 跨会话自动迁移与故障转移。
- 插件触发接入；出站 webhook 通知。

## 10. 评审前决策项（推荐收敛）

需求池三处「待澄清」+ 两处「TRD 探索」在本节收敛：

1. **schedule 业务内容层 `text`（推荐：空字符串）**
   - 推荐：首版 `TriggerContext.text = ""`，不注入预置提示词；agent 由计划配置本身驱动，无额外初始消息。
   - 依据：schedule 是「按时间规则自动重复执行」，没有像 webhook 那样的入站业务 content；runtime 侧 `text` 为可选纯文本通道，空串不破坏 `execute_run`。
   - 边界：若后续需要「每日给 agent 一个预置指令」，在计划级新增 `text` 字段，走独立需求。

2. **同 App 定时并发策略（推荐：首期串行）**
   - 推荐：同一 Session 系统触发 Run 首期串行（对齐 bridge PRD §10.1 / Service API「同 Session 首期串行」）；不同 session 之间不引入全局并发上限。
   - 依据：schedule 到期处理按 `FOR UPDATE SKIP LOCKED` + `next_run_at` 推进，同一 plan 上一个 tick 到期时下一个 tick 不应重复派发；串行语义由 bridge blocking 消费天然满足。
   - 边界：跨 plan 催生多 Session 并发压力由熔断（`WORKFLOW_SCHEDULE_MAX_DISPATCH_PER_TICK`）与 batch size 限制。

3. **租户级定时计划配额（推荐：不进本次）**
   - 推荐：不在本次加配额上限 / 最小间隔限制，沿用现有 batch size + 熔断兜底。
   - 依据：需求池把配额列为「待澄清」，但配额建模需枚举资源与风控，超出「重新接通调度链」范围；等 timer 功能面宽化后再独立做。

4. **cron 时区默认（推荐：UTC）**
   - 推荐：`ScheduleConfig.timezone` 首版默认 `"UTC"`，创建时若未显式给时区则 fallback UTC。
   - 依据：`WorkflowSchedulePlan.timezone` 为 non-null；现有 `ScheduleConfig.timezone` 缺省已是 `"UTC"`（`core/workflow/nodes/trigger_schedule/entities.py`），与需求池「默认 UTC」倾向一致。
   - 边界：不读取租户设置当默认（租户级时区偏好尚未落地）。

5. **AI 自适应轮询（推荐：不进首版）**
   - 推荐：首版仅固定 cron；「Agent 自主决定下次间隔」不进本次。
   - 依据：目标形态 §2.4 把它列为演进方向，但首版目标是「重新接通固定 cron 调度链」，自适应轮询涉及 `next_run_at` 由 agent 回填的闭环，复杂度高、与 audit/熔断语义交互大。
   - 后续：走独立需求评估。

6. **`extract_schedule_config` 处置（推荐：删除）**
   - 推荐：`extract_schedule_config`（依赖 workflow-graph）在 Agent 模式下已无消费者，本轮**删除**；`to_schedule_config` 改为接收纯 `ScheduleConfig` 值对象（脱离 `NodeConfigDict`）。
   - 依据：`TRIGGER_SCHEDULE_NODE_TYPE = ""` 导致 `extract_schedule_config` 永远返回 None（前述 3 failed 测试根因）；Agent 无 workflow-graph，此法语义已死。
   - 边界：删除前须扫描 `extract_schedule_config` 全库消费者（TRD 验证）。

## 11. 验收标准

1. poller `poll_workflow_schedules` 注册进 `beat_schedule`，受 `ENABLE_WORKFLOW_SCHEDULE_POLLER_TASK` 控制，多 worker 下不重复派发，熔断阈值生效。
2. `run_schedule_trigger` 从 stub 改为反查 plan → App → owner → 构造 `TriggerContext` → 调 `SystemTriggeredSessionService.run(...)`，`NotImplementedError` 消除。
3. owner 解析走 `_resolve_tenant_owner`（固定 owner、禁用即拒、不 fallback）；`ScheduleService.get_tenant_owner` 的 admin fallback 移除。
4. `TriggerContext.metadata` = `schedule_id/cron_expression/timezone/triggered_at`，`text` 按 §10 决策 1；`triggered_at` 用 `naive_utc_now()` 注入，不读 `next_run_at`。
5. `celery_meta`（task_id/queue_name/retry_count）由 `run_schedule_trigger` 从 `self.request` 填入并传入 bridge。
6. 每次定时触发有 `WorkflowTriggerLog`，状态 PENDING → RUNNING → SUCCEEDED/FAILED，含 session_id/run_id。
7. Service API blocking 行为不回归（bridge 交付，本需求不受影响）；plugin stub 未误改。
8. `to_schedule_config` 脱离 graph 依赖；`extract_schedule_config` 全库消费者扫描后删除或保留 stub；3 个既有 failed 测试的处理路径明确。
9. console 后端提供定时计划 CRUD + 启停接口（列表/创建/更新/删除/启停），按 `app_id + current_tenant_id` 双重限定 owner chain。
10. `AppTrigger` 契约重建：`node_id` 去非空约束、前端契约去掉 `node_id`；schedule 计划创建/启停时落 `AppTrigger` 行（`status=ENABLED`）。
11. 前端补齐 schedule 计划列表、创建/编辑、启停开关 UI；开关打到后端 `/apps/{id}/trigger-enable` 不再 404。

## 12. 后续需求

- webhook-trigger-agent（入站鉴权、payload 解析、重放去重、URL 管理）。
- plugin 触发接入。
- AI 自适应轮询。
- 租户级定时计划配额。
- 审计投影（基于 `WorkflowTriggerLog` 独立只读投影）。
- 系统触发会话人工接管放宽。

---

## 相关决策

- [ADR: schedule-trigger-agent-decisions](../10-决策记录/schedule-trigger-agent-decisions.md)（§10 接缝裁决）
- [ADR: trigger-frontend-entry-decisions](../10-决策记录/trigger-frontend-entry-decisions.md)（前端入口收窄：AppTrigger 重建、schedule 计划 UI 归属）
- [ADR: trigger-agent-runtime-bridge-decisions](../10-决策记录/trigger-agent-runtime-bridge-decisions.md)（底座接缝）
- [ADR: agent-service-api-decisions](../10-决策记录/agent-service-api-decisions.md)（blocking / `dontAsk` 范式本源）