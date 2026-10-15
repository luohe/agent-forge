# 入站 Webhook 触发 Agent PRD

> 状态: 已完成 | 日期: 2026-10-14 | 口径: 入站改为受理即 202，执行在 worker，不再同步等待 TriggerRunResult

## 关联文档

- 需求来源: [webhook-trigger-agent](../01-需求池/webhook-trigger-agent.md)
- 总体路线: [roadmap](../00-总体规划/roadmap.md)（第二期之后 · 运行分区能力扩展）
- 共享底座（强依赖）: [trigger-agent-runtime-bridge](../02-PRD/trigger-agent-runtime-bridge.md)（底座已交付 run/dontAsk/审计）
- 目标形态: [modules-runtime](../../目标形态/modules-runtime.md)（Trigger Controller = Webhook/Plugin 入口）、[modules-capability](../../目标形态/modules-capability.md)（webhook 归 Hook 的 `http` 处理器）
- 债务来源: [post-deletion-debt](../01-需求池/post-deletion-debt.md)（`trigger_workflow_execution` 替换 + `WebhookTriggerData` 契约确认）
- 关键决策: [webhook-trigger-agent-decisions](../10-决策记录/webhook-trigger-agent-decisions.md)
- 后端 TRD: [webhook-trigger-agent-backend](../03-TRD/webhook-trigger-agent-backend.md)

---

## 1. 背景

`trigger-agent-runtime-bridge` 已完成（阶段 A–E），提供 `SystemTriggeredSessionService.run(app_model, account, context, celery_meta=None)` 作为「系统事件 → Published Agent Session」的统一入口。schedule 触发源已接入（`feat/trigger-agent-runtime-bridge` 分支第一个接入方，纯内部、无入站）。

webhook 是**第二个**、也是**带入站攻击面**的接入方：外部系统通过 HTTP 打入 webhook 唤起 agent 执行。入站路由（`/triggers/webhook/<id>`、`/triggers/webhook-debug/<id>`）、服务层（`WebhookService` 的 5 种 content-type 解析、文件处理、`generate_webhook_response`）、数据模型（`WorkflowWebhookTrigger` / `AppTrigger` / `WorkflowTriggerLog`）均已保留，唯一断点是**执行核心是 stub**：

- `api/controllers/trigger/webhook.py` 两个路由 `handle_webhook` / `handle_webhook_debug` 直接 `raise NotImplementedError`（路由仍注册 → 打到即 500）。
- `api/services/trigger/webhook_service.py::trigger_workflow_execution` 直接 `raise NotImplementedError`（退出条件 "webhook-triggered agent execution"）。

本需求把断点接到共享底座上，替代「webhook 触发跑 workflow」。

## 2. 目标

让**外部系统通过 HTTP 打入 webhook 就能唤起一次 Published Agent Session**，入站 payload 作为会话输入，跑完留存 `WorkflowTriggerLog` 审计摘要，外部调用方拿到同步响应。

1. 入站路由反查 `webhook_id → WorkflowWebhookTrigger → App → 租户 owner` → 提取入站 payload → 构造 `TriggerContext` → 经 `SystemTriggeredSessionService.run(...)` 同步唤起会话。
2. 会话执行采用 `response_mode="blocking"`，跑完（终态或超时）返回同步 HTTP 响应。
3. 以正确租户身份执行、租户隔离，A 租户 webhook 不触到 B 租户 App。
4. 每次入站触发有 `WorkflowTriggerLog`（含 session_id/run_id/trigger_type/status/error/elapsed_time）。
5. 未授权/未启用/超配额/超大请求被正确拒绝，返回合理响应码。

## 3. 用户故事

- 作为外部集成方，我向一个 webhook URL 发 HTTP 请求，便能唤起已配置的 agent 执行，并拿到同步受理/结果响应。
- 作为 agent 使用者，我可以拿到一个 agent 专属的 webhook URL（含 webhook_id），用于对接外部系统。
- 作为平台管理员，我可以确认 webhook 触发的会话以正确租户 owner 身份执行、租户隔离、payload 不污染其他租户。
- 作为平台管理员，我可以查每次入站触发的 `WorkflowTriggerLog` 摘要（谁、何时、session_id/run_id、成败、耗时）。
- 作为 webhook 接入方，我复用 bridge 的 `TriggerContext` / `get_webhook_trigger` / 解析层，不必自己实现「以系统身份启动会话」或鉴权/配额基座。

## 4. 触发模型

### 4.1 入站链路

```
外部系统 HTTP 请求
  → Flask route /triggers/webhook/<webhook_id>  （handle_webhook）
      → WebhookService.get_webhook_trigger(webhook_id)   （反查 trigger + App，含 enabled / rate_limited 校验）
      → session 内 _resolve_tenant_owner(session, App.tenant_id)   （bridge 提供，固定 owner，禁用即拒）
      → WebhookService.extract_webhook_data(webhook_trigger)      （5 种 content-type 解析入站 payload）
      → 构造 TriggerContext(trigger_type="webhook", text=payload, metadata=webhook 标识)
      → SystemTriggeredSessionService.run(app_model, owner, context, celery_meta=None)   （同步阻塞）
      → 映射 TriggerRunResult → HTTP 响应（200 或失败码）
```

`/triggers/webhook-debug/<webhook_id>`（`handle_webhook_debug`）首期与发布路径同构（无独立 Variable Inspector 调试总线，legacy 已删），只区分 `is_debug` 跳过 enabled 校验（debug 模式下无 `AppTrigger` 也可唤起，供配置期联调）。

### 4.2 身份与 owner

- owner 权威来源：`webhook_trigger.app_id → App → tenant_account_joins.role == OWNER`；`WorkflowWebhookTrigger.created_by` 与 `App.created_by` 均**不**作 owner。
- 复用 bridge `_resolve_tenant_owner(session, tenant_id)`：固定租户 owner，缺失/禁用 → `principal_unavailable`（status 422），不降级 admin。

### 4.3 鉴权与启停

- webhook 本身无 token/签名鉴权（静态 token / HMAC 由需求池列为「待澄清」）；入站攻击面靠「webhook_id 不可猜测 + enabled/rate_limited 校验 + 请求体大小限制 + 租户隔离」兜底（决策 1）。
- `get_webhook_trigger` 在非 debug 路径校验 `AppTrigger`：缺失 → 拒绝；`RATE_LIMITED` → `QuotaExceededError`（429 语义）；非 `ENABLED` → 拒绝。

### 4.4 TriggerData 分层

对齐 bridge PRD §10.6：

| 层 | 去向 | 内容 |
|---|---|---|
| 业务内容层 | `TriggerContext.text` | 入站 payload 摘要（JSON 序列化；见决策 2） |
| 触发元数据层 | `TriggerContext.metadata`（→ `trigger_data`） | `webhook_id` / `method` / `content_type` / `triggered_at` |

- 入站 payload 只进 `text`（Claude 可见业务内容）与 metadata 摘要，**不进 metadata 的触发标识之外**（bridge 契约：metadata 不进 Claude，但入站 body 必须在 text 侧进 Claude 才有意义）。
- 序列化 `json.dumps(ensure_ascii=False)`。

### 4.5 审计

复用 `WorkflowTriggerLog`，状态 `PENDING → RUNNING → SUCCEEDED / FAILED`，bridge 层写。webhook 同步（Flask request-response 内）无 Celery，`celery_meta=None` → 桥接层 `queue_name=""`、`celery_task_id=None`、`retry_count=0`。

## 5. 功能范围

### 5.1 做（本次目标）

- **执行接入**：`trigger_workflow_execution` stub → 反查 app/owner → 提取 payload → 构造 `TriggerContext` → 调 `SystemTriggeredSessionService.run(...)`，同步阻塞，映射 `TriggerRunResult`。
- **入站 parsing**：复用 `WebhookService.extract_webhook_data`（5 种 content-type）+ `_validate_content_length`（请求体大小限制）+ `get_webhook_trigger`（enabled/rate_limited 校验）。
- **controller 重写**：`handle_webhook` / `handle_webhook_debug` 从 stub 改为薄 adapter——反查、执行、响应序列化；不承载业务编排。
- **同步响应**：沿用 `generate_webhook_response` 语义返回合理响应（见 TRD §响应映射；不再依赖已删的 node_config）。
- **URL 生成与展示（本轮补回）**：console 后端补齐 `WorkflowWebhookTrigger` 创建逻辑（生成唯一 `webhook_id` → `webhook_url`/`webhook_debug_url`）+ 启停接口；前端补齐 webhook URL 生成/展示/复制 + 启停开关 UI。`AppTrigger.node_id` 前端映射随 `AppTrigger` 契约重建一并归还（见共享接缝）。

### 5.2 旧 workflow 遗留对齐（随接缝一并）

接缝对齐不仅限于 `WebhookService` 方法，还牵出**整个 legacy WORKFLOW 触发同步事件族**（断点实证）：

- 两个 `app.mode == AppMode.WORKFLOW` 门控的 trigger 同步事件处理器 `sync_webhook_when_app_created` / `update_app_triggers_when_app_published_workflow_updated`，其订阅的信号 `app_draft_workflow_was_synced` / `app_published_workflow_was_updated` **全库零 emit、零 receiver**（发射器随 workflow 引擎删除），最终只有一条死路径调到 `WebhookService.sync_webhook_relationships` stub。

因此本轮一并清理（删除前 grep 实证）：

1. `WebhookService.extract_and_validate_webhook_data`（依赖 node_config 校验规则，`NodeConfigDict` / `WebhookData` node 配置已死）→ 无 agent 消费者，**删除**；入站不做 per-node 参数校验，payload 原样入 text/metadata，运行时自解析。
2. `WebhookService.sync_webhook_relationships`（node-id 同步 stub）→ 连同调用它的死事件处理器 `sync_webhook_when_app_created` **删除**。
3. `events/event_handlers/update_app_triggers_when_app_published_workflow_updated`（同族死 handler，`app.mode == WORKFLOW` 死分支 + `AppTrigger.node_id` 映射）→ 与 `sync_webhook_when_app_created` 一并**删除**，`event_handlers/__init__.py` 移除两处 import / `__all__` 条目。
4. `events/app_event.py` 的两个死信号 `app_published_workflow_was_updated` / `app_draft_workflow_was_synced` → 已无 receiver/emitter，**删除**（其余 4 个信号仍活，不动）。
5. `WebhookService.generate_webhook_response(node_config)` → 重写为无 node_config 版本，基于 `TriggerRunResult`（见决策 3）。
6. `WebhookTriggerData`（`services/workflow/entities.py`，需求池 `post-deletion-debt` 待确认项）→ `grep` 确认全库零引用后**删除**（决策 4）。

**不动**：`core/trigger/constants.py::TRIGGER_NODE_TYPES`（仍被 `controllers/console/app/app.py:545` 使用）仅在 dead handler 删除后少一个 import。

### 5.3 交给 TRD 探索决定

- 入站唤起是「同步等完整 Run 终态」还是「受理即返回 + 异步执行」；与底座 blocking 语义如何对齐。

### 5.4 明确不做（本次）

- webhook 静态 token / HMAC 签名鉴权（待独立安全需求；决策 1）。
- 出站 webhook 通知、plugin 触发源（需求池已排除）。
- 入站频率限制/去重/重放防护、会话并发上限（需求池待澄清，超出「重新接通」范围；决策 1）。
- Variable Inspector debug 事件总线（legacy 已删，无等价 agent-mode 调试系统，debug 路由首期只区分 enabled 校验）。
- 完整消息流留存、独立审计投影、脱敏管线（对齐 bridge 简单方案）。
- 系统触发会话人工接管放宽。

## 6. 超时语义

- 总执行超时走配置 `WEBHOOK_TRIGGER_TIMEOUT`（TRD 定值来源），**不沿用 `APP_MAX_EXECUTION_TIME`**（bridge PRD §8）；填进 `TriggerContext.timeout`。
- 与 schedule 的 `SCHEDULE_TRIGGER_TIMEOUT` 并列独立的配置项（不同触发源不同默认超时，见决策 5）。

## 7. 错误与重试语义

对齐 bridge PRD §10.2 + schedule PRD §7：

- **同步入站不重试**：webhook 在 Flask 同步 request 内跑，**无 Celery 层重试**（`celery_meta=None`）；外部调用方据响应码自行重试（bridge 不承担）。
- owner 不可用（`principal_unavailable`）直接落 `WorkflowTriggerLog` FAILED，返回 401/403 语义响应。
- 会话内业务失败（`permission_denied` / `run_timeout` / `runtime_unavailable`）落 FAILED，返回对应失败响应码。
- 会话超时走 `AgentServiceRunTimeoutError` → 停 run → FAILED → 返回超时响应码。

## 8. 非功能要求

- **租户隔离**：`tenant_id`/`app_id` 从 `WorkflowWebhookTrigger` 反查（不信任 URL 入站商定的 app），贯穿 RuntimePrincipal。
- **安全**：系统主体服务端构造（bridge）；入站 payload 不当作内部配置；`dontAsk` 不落回 `bypassPermissions`。
- **可观测**：每次入站触发有 `WorkflowTriggerLog` 摘要。
- **资源**：blocking 消费终态/异常释放订阅连接（bridge 负责）。

## 9. 非目标

- EndUser 级会话强隔离；消息双写 Conversation/Message。
- 完整日志/监控/费用统计；独立审计投影；脱敏管线。
- 出站 webhook 通知、plugin 触发接入。
- 跨会话自动迁移与故障转移。

## 10. 评审前决策项

已在 [webhook-trigger-agent-decisions](../10-决策记录/webhook-trigger-agent-decisions.md) 落拍：

1. **首期不做 token/签名鉴权**（入站攻击面靠 webhook_id 不可猜测 + enabled/rate-limited + 体积限制 + 租户隔离兜底）。
2. **入站 payload 进 `text`**（JSON 序列化摘要；不额外建脱敏/映射管线）。
3. **`generate_webhook_response` 重写为无 node_config**（基于 `TriggerRunResult` + 固定默认）。
4. **`WebhookTriggerData` / `extract_and_validate_webhook_data` / `sync_webhook_relationships` 处置**（grep 零引用确认后删除，连带死事件处理族 `sync_webhook_when_app_created` / `update_app_triggers_when_app_published_workflow_updated` 与两个死信号）。
5. **timeout 走 `WEBHOOK_TRIGGER_TIMEOUT`**（与 `SCHEDULE_TRIGGER_TIMEOUT` 并列）。

## 11. 验收标准

1. `trigger_workflow_execution` 从 stub 改为反查 app/owner → 提取 payload → 构 `TriggerContext` → 调 `SystemTriggeredSessionService.run(...)`，`NotImplementedError` 消除。
2. `handle_webhook` / `handle_webhook_debug` 从 stub 改为薄适配器，反查、执行、响应序列化，不再 `raise NotImplementedError`。
3. owner 解析走 `_resolve_tenant_owner`（固定 owner、禁用即拒、不 fallback）。
4. `TriggerContext`: `trigger_type="webhook"`、`text`=入站 payload 摘要、`metadata`=`webhook_id/method/content_type/triggered_at`、`session_id=None`、`timeout=WEBHOOK_TRIGGER_TIMEOUT`。
5. 入站响应基于 `TriggerRunResult` 映射（成功 200、失败对应状态码）；不再依赖 node_config。
6. 每次入站触发有 `WorkflowTriggerLog`，含 session_id/run_id；`trigger_type` 落 `webhook`。
7. 未启用/超配额/超大请求被正确拒绝并返回合理响应码；不受 `celery_meta=None` 影响（queue_name 落空串）。
8. `extract_and_validate_webhook_data` / `sync_webhook_relationships` 连同死事件处理族（`sync_webhook_when_app_created` / `update_app_triggers_when_app_published_workflow_updated`）与两个死信号删除后无 ImportError；`WebhookTriggerData` 零引用后一并删除；无生产消费者遗留。
9. console 后端提供 webhook 创建/URL 生成/启停接口，按 `app_id + current_tenant_id` 双重限定 owner chain；返回 `webhook_url`/`webhook_debug_url`。
10. `AppTrigger` 契约重建：`node_id` 去非空约束、前端契约去掉 `node_id`；webhook 创建时落 `AppTrigger` 行（`status=ENABLED`）。
11. 前端补齐 webhook URL 生成/展示/复制 + 启停开关 UI；死代码 `fetchWebhookUrl` 替换为指向新建 console 接口的服务层方法。

## 12. 后续需求

- webhook 静态 token / HMAC 签名鉴权；入站频率限制 / 去重 / 重放防护。
- plugin 触发接入。
- Variable Inspector → agent-mode 调试系统。
- 审计投影（基于 `WorkflowTriggerLog` 独立只读投影）。
- 系统触发会话人工接管放宽。

---

## 相关决策

- [ADR: webhook-trigger-agent-decisions](../10-决策记录/webhook-trigger-agent-decisions.md)（§10 接缝与安全边界裁决）
- [ADR: trigger-frontend-entry-decisions](../10-决策记录/trigger-frontend-entry-decisions.md)（前端入口收窄：AppTrigger 重建、webhook URL 生成/展示归属）
- [ADR: trigger-agent-runtime-bridge-decisions](../10-决策记录/trigger-agent-runtime-bridge-decisions.md)（底座接缝）
- [ADR: schedule-trigger-agent-decisions](../10-决策记录/schedule-trigger-agent-decisions.md)（第一个接入方，owner/text/超时范式参照）