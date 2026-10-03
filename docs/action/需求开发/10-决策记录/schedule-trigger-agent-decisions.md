> 状态: 已确认 | 日期: 2026-10-04

# schedule-trigger-agent — 接缝与范围决策

## 关联文档

- 需求来源: [schedule-trigger-agent](../01-需求池/schedule-trigger-agent.md)
- PRD: [schedule-trigger-agent](../02-PRD/schedule-trigger-agent.md)（§10 评审前决策项）
- 共享底座: [trigger-agent-runtime-bridge-decisions](./trigger-agent-runtime-bridge-decisions.md)（owner / `dontAsk` / TriggerData 分层）
- 后端 TRD: [schedule-trigger-agent-backend](../03-TRD/schedule-trigger-agent-backend.md)

---

## 背景

schedule 是 bridge 完成后第一个接入的触发源。需求池三条「待澄清」+ 两条「TRD 探索」，以及三处旧 workflow 遗留（`get_tenant_owner` 的 admin fallback、`to_schedule_config`/`extract_schedule_config` 的 graph 依赖、poller 未注册），都需要在进入编码前落拍，避免接缝实现时与 bridge 契约偏离。

## 决策

### 决策 1：owner 解析复用 `_resolve_tenant_owner`，弃 admin fallback

schedule 侧不再用 `ScheduleService.get_tenant_owner`（其含 `role == "owner"` + **fallback 到 admin** 的分支），改调 bridge 的 `_resolve_tenant_owner(session, tenant_id)`（`system_triggered_session_service.py`）：固定租户 owner，缺失/禁用 → `principal_unavailable`，**不降级**。

- **理由**：bridge PRD §10.4 已裁决「首期固定 owner、不降级」，fallback 到 admin 会破坏「固定 owner」语义，并使「禁用 owner 导致全租户系统触发停摆」这一边界在两处样本里不一致。owner 权威来源是 `tenant_account_joins.role == OWNER`，`App.created_by` 与 plan 无 `created_by` 均不作 owner（bridge 契约 §3.2 / §9.1 已裁决）。
- **边界**：`get_tenant_owner` 在旧 workflow controller 无 Agent 消费者后，连带其 fallback 一并删除；若另有调用者需在本轮影响面扫描中确认。

### 决策 2：`text` 走空字符串，不注入预置提示词

首版 `TriggerContext.text = ""`。schedule 是时间规则自动执行，无入站业务 content；空串不破坏 `execute_run`（`RuntimeInput.text` 可空）。

- **理由**：与 webhook 不同，schedule 没有「业务内容层」的现实来源；把 `schedule_id`/cron 塞进 `text` 会污染 Claude 输入（bridge 契约 §10.6 已明确元数据不进 Claude）。
- **后续**：若需「每日预置指令」，计划级增加 `text` 字段，走独立需求。

### 决策 3：租户级定时配额不进本次

不加最大计划数 / 最小间隔限制。沿用 `WORKFLOW_SCHEDULE_MAX_DISPATCH_PER_TICK` 熔断 + `WORKFLOW_SCHEDULE_POLLER_BATCH_SIZE` 批量兜底。

- **理由**：配额建模需枚举资源与风控，超出「重新接通调度链」范围；需求池把配额列为待澄清而非必做。

### 决策 4：cron 时区默认 UTC

`ScheduleConfig.timezone` 首版缺省 `"UTC"`；创建未显式给时区即 fallback UTC。

- **理由**：`WorkflowSchedulePlan.timezone` 为 non-null；现有 `ScheduleConfig.timezone` 缺省已是 `"UTC"`（`core/workflow/nodes/trigger_schedule/entities.py`），与需求池「默认 UTC」倾向一致。不读取租户设置当默认（租户级时区偏好未落地）。

### 决策 5：AI 自适应轮询不进首版

首版仅固定 cron；「Agent 自主决定下次间隔」（目标形态 §2.4）不纳入。

- **理由**：自适应轮询涉及 `next_run_at` 由 agent 回填的闭环，与 audit/熔断/时区语义交互大；首版目标是重新接通固定 cron 链路。
- **后续**：走独立需求评估。

### 决策 6：`extract_schedule_config` 删除，`to_schedule_config` 脱离 graph

`extract_schedule_config`（依赖 workflow-graph + 已清空的 `TRIGGER_SCHEDULE_NODE_TYPE=""`）在 Agent 模式下无消费者，本轮删除；`to_schedule_config` 改为接收纯 `ScheduleConfig`（cron_expression / timezone）值对象，脱离 `NodeConfigDict` / `TriggerScheduleNodeData`。

- **理由**：这二者是 3 个 `test_schedule_service.py` failed 测试的根因（`TRIGGER_SCHEDULE_NODE_TYPE=""` → `extract_schedule_config` 永远返回 None；`visual_to_cron` hourly 对 `on_minute` 的空指针）。Agent 无 workflow-graph，graph 语义已死。
- **约束**：删除前须扫描 `extract_schedule_config` 全库消费者（TRD 验证矩阵项）；`visual_to_cron` 本体保留（CRUD 仍用）。

## 后果

### 正面影响

- schedule 侧 owner 语义与 bridge 一致，避免「固定 owner」在两处实现里漂移。
- `to_schedule_config` 脱离 graph 后，ScheduleService 不再依赖已清空的 trigger node type，前述 3 failed 测试的根因被清除。
- 范围收敛聚焦「重新接通调度链」，不扩到配额/自适应轮询。

### 负面影响 / 风险

- 删除 `extract_schedule_config` 若存在未知消费者，会引入 ImportError / 行为回归；需在 TRD 影响面扫描先行。
- `get_tenant_owner` 删除 admin fallback 可能改变既有 controller 行为（若仍有消费者）；需扫描确认后再动。

### 后续动作

1. TRD 阶段细化 `run_schedule_trigger` 的 body 构造与 `celery_meta` 填充，并扫描 `get_tenant_owner` / `extract_schedule_config` 全库消费者。
2. 实现按 RED→GREEN TDD，阶段出口见 PRD §11。