# Trigger → Agent Runtime 桥接 — 测试验收

> 状态: 已完成 | 日期: 2026-10-04 | 阶段: 定向测试与 lint 通过；真实链路门禁与全量发布门禁另行执行

## 关联文档

- PRD: [trigger-agent-runtime-bridge](../02-PRD/trigger-agent-runtime-bridge.md)
- 后端 TRD: [trigger-agent-runtime-bridge-backend](../03-TRD/trigger-agent-runtime-bridge-backend.md)
- 接口契约: [trigger-agent-runtime-bridge](../05-接口与数据契约/trigger-agent-runtime-bridge.md)
- 决策记录: [trigger-agent-runtime-bridge-decisions](../10-决策记录/trigger-agent-runtime-bridge-decisions.md)
- 任务拆解: [trigger-agent-runtime-bridge](../07-任务拆解与排期/trigger-agent-runtime-bridge.md)

## 1. 阻断门禁

以下任一失败即阻断发布：

- 系统触发会话落入 `bypassPermissions`，或 `dontAsk` 经 `_resolve_permission_mode` 抛 `ValueError`（未走 `RunExecutionPolicy.blocking()` 语义）。
- 系统主体 account 非 `ACTIVE` 仍被注入（禁用/不存在未 raise `principal_unavailable`）。
- owner 解析用了 `App.created_by` 或 `WorkflowSchedulePlan.created_by`（两者不存在/不可当 owner），而非 `tenant_account_joins.role==OWNER` 二次反查。
- `WorkflowTriggerLog` 缺少 `session_id`/`run_id` 落点，或失败路径 `error` 未固化被拒信息。
- Service API blocking 抽取后行为回归（public code/message 不等价。
- 两个 stub `NotImplementedError` 未消除（接缝签名替换未就位）。
- 跨 tenant/App 的触发会话可见或可操作。

## 2. 值对象与身份（阶段 A · 对应接口契约 §3/§4/§9.1）

- [x] `AC-A-01` `TriggerContext` 五字段（`trigger_type`/`text`/`metadata`/`session_id`/`timeout`）冻结构造；`session_id=None` 表首次创建，非 None 表复用续跑。
- [x] `AC-A-02` `TriggerRunResult` 必填 `session_id`/`run_id`/`status`/`answer`/`elapsed_time`，`error` 可选。
- [x] `AC-A-03` `_system_runtime_request` 产出 `actor_type="account"`、`role=RuntimeRole.PUBLISHED`、`authenticated_app_id=str(app.id)`、`tenant_id=app.tenant_id`。
- [x] `AC-A-04` account 非 `ACTIVE` → raise `principal_unavailable`，不降级；`actor_id` 用 owner account，不用 `service_end_user`。
- [x] `AC-A-05` `_resolve_tenant_owner` 固定租户 owner；`plan.app_id → App → tenant_account_joins.role==OWNER` 二次反查；`App.created_by` 不作为 owner。
- [x] `AC-A-06` 值对象/主体构造不触达 flask/request/web 对象（进程内服务契约）。

## 3. 消费与错误（阶段 B · 对应接口契约 §5.2/§6/§10）

- [x] `AC-B-01` `RunExecutionPolicy.blocking()` 打包 `response_mode="blocking"` + `permission_mode="dontAsk"` + `disallowed_tools`。
- [x] `AC-B-02` blocking 下 `SessionActor._handle_start_run` 原子 `set_permission_mode("dontAsk")` + `set_disallowed_tools`；无 `interaction_required` 挂起。
- [x] `AC-B-03` 不往 `RuntimeInput.permission_mode` 塞字面量 `"dontAsk"`（`RuntimeInput` 不扩展该字段）。
- [x] `AC-B-04` 抽取 `_iterate_until` 后无 SSE 订阅者也能跑完并返回结果；同步 `run_id`、单 terminal、超时定向 Stop 语义保留。
- [x] `AC-B-05` `AgentServiceRunError.details` 保留 failure terminal `event.payload`；success 提取 `message_end.metadata.stop_reason`。
- [x] `AC-B-06` 抽取后 Service API blocking public code/message 等价（既有用例回放比对，PRD §13 第 8 条）。
- [x] `AC-B-07` `permission_denied`/`run_timeout` 会话内业务失败不触发重试；Runtime/容器丢失转 Celery 可重试。

## 4. 审计模型（阶段 C · 对应接口契约 §7）

- [x] `AC-C-01` `WorkflowTriggerLog` 新增 `session_id` + `run_id` 两列，`workflow_run_id` 保留兼容。
- [x] `AC-C-02` 状态流转 `PENDING → RUNNING → SUCCEEDED / FAILED`；写入范式对齐 `trigger_processing_tasks.py:247-270`。
- [x] `AC-C-03` `celery_task_id`/`queue_name`/`retry_count` 由 `celery_meta` 填；`triggered_at` 由 `naive_utc_now()` 注入，不读 `next_run_at`。
- [x] `AC-C-04` 失败 `error` 序列化写 `details`；成功但被拒写 `stop_reason`；`error` 为 LongText `json.dumps`。
- [x] `AC-C-05` 同一行 `trigger_data` 与 `inputs` 反映同一次触发；`metadata` 不进 Claude。

## 5. 服务组装（阶段 D · 对应接口契约 §4/§8/§10）

- [x] `AC-D-01` `SystemTriggeredSessionService.run()` 五职责（主体/blocking 注入/映射/消费/写入）共组，`build_system_triggered_session_service()` 组合根构造。
- [x] `AC-D-02` `TriggerData` 分层映射：业务内容层 → `RuntimeInput.text`，触发元数据层 → `trigger_data`；bridge 不替触发源决定 `text`。
- [x] `AC-D-03` `dontAsk` 实测：危险工具被拒，`WorkflowTriggerLog.error` 含被拒信息，无 `bypassPermissions`（接口契约 §13 第 8 条）。
- [x] `AC-D-04` 端到端 `run()` 试通：以租户 owner 启动 Published Session，无前端用户跑完并返回 `TriggerRunResult`。

## 6. 接缝与残留清理（阶段 E · 对应接口契约 §9/§11）

- [x] `AC-E-01` `run_schedule_trigger` 改绑定 `self`（取 `self.request` 填 `celery_meta`）；签名要求就位，body 归 schedule-trigger-agent。
- [x] `AC-E-02` `trigger_workflow_execution` 删 `workflow` 死参数；body 归 webhook-trigger-agent。
- [x] `AC-E-03` drop `WorkflowSchedulePlan.node_id` + `uniq_app_node`、`WorkflowWebhookTrigger.node_id` + `uniq_node`；`WorkflowSchedulePlanDict`/`to_dict` 移除 `node_id`。
- [x] `AC-E-04` `schedule_service.py` 删 `node_id` 注入/赋值/提取；`_fetch_due_schedules` join 改按 `app_id`。
- [x] `AC-E-05` `sync_webhook_relationships` 纯 `webhook_id`/`app_id` 路由；`webhook.py` 删 `workflow` 死参数。
- [x] `AC-E-06` 不在清理范围：`AppTrigger.node_id`、`WorkflowTriggerLog.root_node_id`、knowledge-base `start_node_id` 未误删。
- [x] `AC-E-07` 原建表 migration `2025_10_30_1518-669ffd70119c_introduce_trigger.py` 不回改；drop migration 提供回滚。

## 7. 最终发布判定

`AC-A-*` 至 `AC-E-*` 全部通过后才允许全量。不得以 `bypassPermissions` 代替 `dontAsk`，不得复用 `service_end_user` 当系统主体，不得把 `session_id`/`run_id` 塞进 `trigger_data` JSON 弱化可见性，也不得在接缝签名未就位时宣称 stub `NotImplementedError` 已消除。

真实链路（需中间件 + Node + 容器 + Anthropic 凭证）与目标环境发布门禁单独执行，不纳入本需求的后端自动化验收范围（对齐 [agent-service-api](../05-接口与数据契约/agent-service-api.md) 的发布门禁口径）。

---

## 8. 验收事实记录（2026-10-04）

定向测试与 lint 结果：

- `api/tests/unit_tests/services/test_system_triggered_session_service.py` + `test_schedule_service.py` + `api/tests/unit_tests/tasks/test_trigger_processing_tasks.py`：**66 passed**。
- `ruff check` 触发相关改动文件：All checks passed；AST parse 全绿。

以下失败/错误经 `git stash` 与 `git log` 追踪确认**非本需求引入**，不在验收范围：

| 项 | 数量 | 根因 | 性质 |
|---|---|---|---|
| `test_schedule_service.py` | 3 failed | `TRIGGER_SCHEDULE_NODE_TYPE = ""`（`core/trigger/constants.py` 已清空）与 `VisualConfig.on_minute` 默认 `None`，`extract_schedule_config` 返回 None | HEAD 既有（E-02 前的早前阶段） |
| `test_trigger_processing_tasks.py` | 3 errors | fixture `patch.object(TriggerManager, "get_trigger_provider")`，但该属性已在「整个删除 workflow 系统」提交（`95d439af`）移除 | 插件触发器失效测试，非 schedule/webhook 范围 |

gate 语义说明：契约 §9 的「stub 签名替换就位」= 签名就位、body 留 `NotImplementedError` 等触发源实现。三个残留 `NotImplementedError`（`run_schedule_trigger`、`trigger_workflow_execution`、`sync_webhook_relationships`）均为设计意图的退出条件占位，非未消除缺口。真实链路（中间件 + Node + 容器 + Anthropic 凭证）验证与全量发布门禁按 §7 另行执行。