> 状态: 已确认 | 日期: 2026-10-04

# webhook-trigger-agent — 接缝与安全边界决策

## 关联文档

- 需求来源: [webhook-trigger-agent](../01-需求池/webhook-trigger-agent.md)
- PRD: [webhook-trigger-agent](../02-PRD/webhook-trigger-agent.md)（§10 评审前决策项）
- 共享底座: [trigger-agent-runtime-bridge-decisions](./trigger-agent-runtime-bridge-decisions.md)（owner / `dontAsk` / TriggerData 分层）
- 参考: [schedule-trigger-agent-decisions](./schedule-trigger-agent-decisions.md)（第一个接入方的 owner/text/超时范式）
- 后端 TRD: [webhook-trigger-agent-backend](../03-TRD/webhook-trigger-agent-backend.md)

---

## 背景

webhook 是 bridge 完成后第二个接入的触发源，也是**带入站攻击面**的。需求池列出三条「待澄清」（鉴权方式、payload 映射、去重/限流），以及三处旧 workflow 遗留（`extract_and_validate_webhook_data` / `sync_webhook_relationships` / `generate_webhook_response` 的 node_config 依赖），需要在编码前落拍，避免接缝实现偏离 bridge 契约。

## 决策

### 决策 1：首期不做 webhook token / HMAC 签名鉴权

首版不新增静态 token / HMAC 签名鉴权；入站攻击面靠「`webhook_id` 不可猜测（24 字符 base64url）+ `AppTrigger.enabled` / `RATE_LIMITED` 校验 + `WEBHOOK_REQUEST_BODY_MAX_SIZE` 请求体限制 + 租户隔离」兜底。

- **理由**：需求池把鉴权列为「待澄清」而非必做；鉴权建模需引入凭证管理/密钥轮转，超出「重新接通入站执行链路」范围。入站是第二期之后的能力，安全加固宜走独立需求。
- **后果**：`get_webhook_trigger` 保留现有 enabled / rate_limited 校验作为首期唯一门禁；不新增 token 校验列。

### 决策 2：入站 payload 进 `text`，不建映射/脱敏管线

入站 payload（`extract_webhook_data` 提取的 method/headers/query/body）进 `TriggerContext.text`（JSON 序列化摘要）；`metadata` 只留触发标识（`webhook_id` / `method` / `content_type` / `triggered_at`）。

- **理由**：webhook 与 schedule 不同，有现实入站业务 content；进 `text` 才有业务意义（Claude 可见）。bridge 契约 §10.6 已明确「metadata 不进 Claude、text 才进」，所以 body 必须落在 text 而非 metadata。
- **后果**：不额外建 per-node 参数校验或脱敏管线；payload 原样进会话，运行时自行解析。

### 决策 3：`generate_webhook_response` 重写为无 node_config，基于 `TriggerRunResult`

原 `generate_webhook_response(node_config: NodeConfigDict)` 依赖已删的 node 配置（status_code / response_body）→ 重写为接收 `TriggerRunResult`，返回固定默认成功/失败结构。首期不保留 Variable Inspector debug 事件总线。

- **理由**：AgentForge 无 workflow graph / node 配置；`WebhookData` node 配置语义已死。同步响应由 `TriggerRunResult` 驱动（成功 200、失败对应状态码），外层调用方据此判断受理/结果。

### 决策 4：三处 dead 方法 + node `data` 类型 + 死事件处理族处置

`extract_and_validate_webhook_data`（依赖 `NodeConfigDict` / `WebhookData` node 校验）确认 Agent 模式下无消费者后删除；`sync_webhook_relationships` stub 连同调用它的死事件处理器 `sync_webhook_when_app_created`，以及同族死处理器 `update_app_triggers_when_app_published_workflow_updated`、`events/app_event.py` 的两个死信号 **一并删除**；`WebhookTriggerData`（`services/workflow/entities.py`）全库零引用后一并删除。

- **理由**：这两个死 handler 都 `app.mode == AppMode.WORKFLOW` 门控，而 workstation 模式随 workflow 引擎删除已无任何信号发射器/接收器（`app_draft_workflow_was_synced` / `app_published_workflow_was_updated` 全库零 `send` / 零 `connect`）。`WebhookTriggerData` 是旧 workflow 引擎的 node data 契约残留，零引用。删除前 `grep` 扫描确认。
- **约束**：`extract_webhook_data`（纯入站提取，不依赖 node 校验）保留；`generate_webhook_id` 保留；`core/trigger/constants.py::TRIGGER_NODE_TYPES` 保留（`controllers/console/app/app.py:545` 仍用）。

### 决策 5：入站 timeout 走 `WEBHOOK_TRIGGER_TIMEOUT`

新增 `WEBHOOK_TRIGGER_TIMEOUT`（默认 600s）承载入站 Run 超时；与 `SCHEDULE_TRIGGER_TIMEOUT` 并列独立，不沿用 `APP_MAX_EXECUTION_TIME`。

- **理由**：不同触发源对超时的需求不同（同步 webhook 可能需要更长）；对 bridge `TriggerContext.timeout` 的语义（bridge PRD §8）保持配置化。

## 后果

### 正面影响

- webhook 入站执行链路闭合，`trigger_workflow_execution` 的两个 stub 消除。
- 拆除 node 配置语义（三处 method + node data 类型），`WebhookService` 与触发源隔离回归。
- 首期安全边界明确：鉴权/限流独立后续，不扩入本次。

### 负面影响 / 风险

- 入站无鉴权 → 攻击面；靠 webhook_id 不可猜测 + enabled/rate-limited + 体积 + 租户隔离兜底，鉴权需后续独立需求。
- 同步入站无 Celery 重试 → 失败无自动重试，由外部调用方据响应码自行重试。
- 删除三处 method 若存在未知消费者会引入 ImportError / 回归；需 TRD 影响面扫描先行。

### 后续动作

1. TRD 阶段细化 `trigger_workflow_execution` 的 session 内 owner 反查 + `celery_meta=None`，并扫描被删方法全库消费者。
2. 实现按 RED→GREEN TDD，阶段出口见 PRD §11。