# Trigger → Agent Runtime 桥接 — 任务拆解与排期

> 状态: 已完成 | 日期: 2026-10-04 | 阶段: A–E 全部落地并验收

## 关联文档

- PRD: [trigger-agent-runtime-bridge](../02-PRD/trigger-agent-runtime-bridge.md)
- 后端 TRD: [trigger-agent-runtime-bridge-backend](../03-TRD/trigger-agent-runtime-bridge-backend.md)
- 接口契约: [trigger-agent-runtime-bridge](../05-接口与数据契约/trigger-agent-runtime-bridge.md)
- 决策记录: [trigger-agent-runtime-bridge-decisions](../10-决策记录/trigger-agent-runtime-bridge-decisions.md)
- 承接触发源: [schedule-trigger-agent](../01-需求池/schedule-trigger-agent.md)、[webhook-trigger-agent](../01-需求池/webhook-trigger-agent.md)
- 复用基础: [Agent Service API 拆解](../07-任务拆解与排期/agent-service-api.md)（若存在）、[agent-session-management](./agent-session-management.md)

## 1. 执行原则

按「值对象/主体 → blocking 消费抽取 → 审计模型与错误扩展 → 服务组装 → stub 接缝 → 残留清理」实施，严格走 TDD（RED→GREEN）。接缝（`TriggerContext`/`TriggerRunResult`/stub 签名/`_resolve_tenant_owner`）三方责任人同为本人，自审拍板，不「等外部反馈」。

明确不实施：具体触发源的接线（定时 poller 注册、webhook 入站鉴权/解析）、plugin 触发（`AppTriggerType.plugin`）、出站 webhook 通知。

## 2. 阶段与出口

| 阶段 | 内容 | 建议工期 | 出口 |
|---|---:|---:|---|
| A 值对象与身份 | 值对象 + 系统主体工厂 + owner 解析 | 1–2 人日 | `_system_runtime_request` / `_resolve_tenant_owner` 单测通过 |
| B 消费与错误 | blocking 消费抽取 + `AgentServiceRunError.details` | 2–3 人日 | `_iterate_until` 抽取等价 + `details` 保留验证通过 |
| C 审计模型 | `WorkflowTriggerLog` schema 扩展 + 写入 | 1–2 人日 | 成功/失败两路写入 + migration 落地 |
| D 服务组装 | `SystemTriggeredSessionService` 五项职责 | 2–3 人日 | 端到端 `run()` 试通（含 `dontAsk` 实测） |
| E 接缝与清理 | 两个 stub 签名替换 + C 类旧 workflow 残留 | 2–3 人日 | stub `NotImplementedError` 消除 + 残留 drop 完成 |

## 3. 阶段 A — 值对象与身份

### A-01 值对象

- [x] `TriggerContext`（`trigger_type/text/metadata/session_id/timeout`，frozen dataclass）与 `TriggerRunResult`（`session_id/run_id/status/answer/error/elapsed_time`）落地。
- [x] `runtime_request`/`runtime_input` 之间无 web request/框架对象贯穿（对齐接口契约 §4，值对象即接缝核心）。

### A-02 系统主体工厂

- [x] `_system_runtime_request(app_model, account) -> RuntimeRequest`：`actor_type="account"`、`actor_id=str(account.id)`、`role=RuntimeRole.PUBLISHED`、`authenticated_app_id=str(app_model.id)`、`tenant_id=app_model.tenant_id`。
- [x] `account.status` 仅 `ACTIVE` 可注入；非 ACTIVE → raise `principal_unavailable`，不降级（PRD §10.4）。

### A-03 owner 权威来源

- [x] `_resolve_tenant_owner(session, tenant_id)`：固定租户 owner，禁用即拒。
- [x] owner 来源二次反查：`plan.app_id → App → tenant_account_joins.role==OWNER`（`AccountService.has_roles`/`get_user_role`，`account_service.py:1641-1658`）；`App.created_by` 不作 owner（`nullable=True`，语义是创建者）。

## 4. 阶段 B — 消费与错误

### B-01 blocking 消费抽取

- [x] 从 `AgentServiceApiService._iterate_until` 抽取 run 级共享消费器：同步 `run_id`、注册订阅、消费到 terminal、单 terminal、超时定向 Stop；不依赖 SSE 订阅者。
- [x] 复用 `RunExecutionPolicy.blocking()`（`response_mode="blocking"` + `permission_mode="dontAsk"` + `disallowed_tools`），`SessionActor._handle_start_run` 原子切换 `dontAsk`。
- [x] 等价性：抽取后 Service API blocking 行为不变（用既有验收用例回放比对）。

### B-02 `AgentServiceError.details`

- [x] 扩展 `__init__` 增 `details: dict | None = None`；`run_blocking` raise 前把 failure terminal `event.payload` 传入 `details`。
- [x] 成功路径把 `message_end.metadata.stop_reason` 附到返回结构，覆盖 `dontAsk` 下 auto-deny 静默成功留痕。
- [x] 兼容：public `code` 映射不变，Service API blocking code/message 等价（PRD §13 第 8 条）。

## 5. 阶段 C — 审计模型

### C-01 `WorkflowTriggerLog` 扩展

- [x] 新增 `session_id` + `run_id` 两列（接口契约 §7.2 已裁决选项 B），`workflow_run_id` 保留兼容旧数据。
- [x] 新增 migration，`workflow_trigger_logs` 加两列（nullable，历史行为空）。

### C-02 写入

- [x] 状态流转 `PENDING → RUNNING → SUCCEEDED / FAILED`；写入范式参考 `trigger_processing_tasks.py:247-270`。
- [x] `celery_task_id`/`queue_name`/`retry_count` 由触发源经 `celery_meta` 填入；`triggered_at` 由 task 用 `naive_utc_now()` 注入，不读 `next_run_at`。
- [x] 失败路径 `error` 序列化写 `details`；成功但被拒写 `stop_reason`（`error` 为 LongText，`json.dumps`）。

## 6. 阶段 D — 服务组装

### D-01 `SystemTriggeredSessionService`

- [x] `run(app_model, account, trigger_context, *, timeout, celery_meta=None) -> TriggerRunResult`，五职责对应五方法：`_system_runtime_request` / blocking 注入（复用 `RunExecutionPolicy.blocking()`）/ `_map_trigger_data` / 消费 / `_write_trigger_log`。
- [x] `TriggerData` 分层映射：业务内容层 → `RuntimeInput.text`，触发元数据层 → `trigger_data`（不进 Claude）；bridge 不替触发源决定 `text` 构造。
- [x] `build_system_triggered_session_service()` 组合根工厂。
- [x] `dontAsk` 实测：危险工具被拒，`WorkflowTriggerLog.error` 含被拒信息，无 `bypassPermissions`（接口契约 §13 第 8 条）。

## 7. 阶段 E — 接缝与清理

### E-01 stub 签名替换（接缝）

- [x] `run_schedule_trigger(schedule_id: str)` 改绑定 `self`（取 `self.request` 填 `celery_meta`），保留 `NotImplementedError` 前的签名要求；body 上下文构造归 schedule-trigger-agent。
- [x] `trigger_workflow_execution(cls, webhook_trigger, webhook_data)` 删 `workflow` 死参数；body 归 webhook-trigger-agent。
- [x] 接缝只定义签名要求，不实现 stub 内部逻辑。

### E-02 C 类旧 workflow 残留清理（三方共同边界）

- [x] drop `WorkflowSchedulePlan.node_id` + `uniq_app_node`、`WorkflowWebhookTrigger.node_id` + `uniq_node`；`WorkflowSchedulePlanDict`/`to_dict` 移除 `node_id`。
- [x] `schedule_service.py:51,86,178,195,233,252` 删 `node_id` 注入/赋值/提取；`workflow_schedule_task.py:64-86` `_fetch_due_schedules` join 改按 `app_id`。
- [x] `webhook_service.py:127,163,858-865` `sync_webhook_relationships` 纯 `webhook_id`/`app_id` 路由；`webhook.py:38,73,116,121` `trigger_workflow_execution` 删 `workflow`，debug pool key 改用 `webhook_id`。
- [x] drop migration 落地；原建表 migration `2025_10_30_1518-669ffd70119c_introduce_trigger.py` 不回改。
- [x] 明确不在清理范围：`AppTrigger.node_id`、`WorkflowTriggerLog.root_node_id`、knowledge-base `start_node_id` 等。

## 8. 依赖与时序

依赖方向：A → B → C → D → E。

**「依赖 Session 持久化」标注的分辨**：roadmap 把 bridge 标为「依赖 Session 持久化」，但需求池 self-correction（`01-需求池/trigger-agent-runtime-bridge.md` 依赖与时序节）判定「最小多轮 + resume」已在迁移主线落地，bridge 不再等完整 Session 管理（列表/删除/TTL）；真正缺口是无人值守留证（简单审计）。本次拆解按此判定：A–D 阶段不阻塞于完整 Session 管理，E 阶段接缝与残留清理同样不依赖它。若完整 Session 管理（agent-session-management）在 bridge 实施期内先落地，则与之并行、互不抢占。

**触发源依赖**：schedule/webhook 两需求强依赖 bridge 落地；bridge 完成后，建议 schedule 作为两触发源里第一个验证底座（纯内部、无入站鉴权、安全面最小）。

## 9. 验证方式

- 每阶段 RED→GREEN，阶段出口见 §2。
- 接口契约 §13 验证矩阵逐条覆盖：值对象构造 / `dontAsk` 注入 / `details` 保留 / blocking 等价 / 写入 / stub 替换 / 回归 / `dontAsk` 实测。
- Service API blocking 既有用例全绿；plugin stub 未误改。

## 10. MVP 完成定义

1. `SystemTriggeredSessionService.run()` 可由 schedule/webhook 复用，以租户 owner 身份启动 Published Session；
2. 无前端用户、无 SSE 订阅者跑完并返回结果，`dontAsk` 不落回 `bypassPermissions`；
3. 每次执行有 `WorkflowTriggerLog` 摘要，含 `session_id`/`run_id`；
4. `TriggerContext`/`TriggerRunResult` 值对象 + stub 签名 + `_resolve_tenant_owner` 定义完备，两触发源可据此对接；
5. blocking 消费抽取等价、Service API 行为不变；
6. 两个 stub 的 `NotImplementedError` 消除（接缝替换签名就位，内部实现归触发源）；
7. C 类旧 workflow 残留清理完成。

每阶段验收后独立提交（`git commit -n`），不 push，除非用户另行要求。