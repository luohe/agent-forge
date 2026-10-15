# Trigger → Agent Runtime 桥接 PRD

> 状态: 已完成 | 日期: 2026-10-04 | 核对: 2026-10-14

## 关联文档

- 需求来源: [trigger-agent-runtime-bridge](../01-需求池/trigger-agent-runtime-bridge.md)
- 总体路线: [AgentForge 开发路线图](../00-总体规划/roadmap.md)（第二期之后 · 运行分区能力扩展）
- 承接触发源: [schedule-trigger-agent](../01-需求池/schedule-trigger-agent.md)、[webhook-trigger-agent](../01-需求池/webhook-trigger-agent.md)
- 复用基础 PRD: [Agent Service API](./agent-service-api.md)（已落地的 Service API 接入 runtime 链路）
- 复用基础 ADR: [Agent Service API 决策](../10-决策记录/agent-service-api-decisions.md)（`dontAsk` 范式来源 · 决策 4/6）
- 权限与 HITL: [agent-permission-hitl](./agent-permission-hitl.md)
- 关键决策: [Trigger → Agent Runtime 桥接决策](../10-决策记录/trigger-agent-runtime-bridge-decisions.md)
- TRD: [Trigger → Agent Runtime 桥接 — 后端](../03-TRD/trigger-agent-runtime-bridge-backend.md)
- 接口契约: [Trigger → Agent Runtime 桥接接口契约](../05-接口与数据契约/trigger-agent-runtime-bridge.md)
- 任务拆解: [Trigger → Agent Runtime 桥接 — 任务拆解与排期](../07-任务拆解与排期/trigger-agent-runtime-bridge.md)
- 测试验收: [Trigger → Agent Runtime 桥接 — 测试验收](../08-测试验收/trigger-agent-runtime-bridge.md)

---

## 1. 背景

`trigger-agent-runtime-bridge` 补的是 AgentForge 运行分区「会话启动与自动调度」中缺的那块：**非交互、由系统事件启动、无前端用户在场、无 SSE 订阅者、不等待 HITL 的 Agent Session 启动入口**。这是 schedule（定时触发）和 webhook（入站 webhook 触发）两个触发源共同缺失的地基——两边当前都被 stub 掐断：

- 定时侧 [workflow_schedule_tasks.py:13-15](../../../api/tasks/workflow_schedule_tasks.py) `run_schedule_trigger` 直接 `raise NotImplementedError`，退出条件 "AgentForge runtime supports scheduled agent execution"。
- webhook 侧 [webhook_service.py:770-796](../../../api/services/trigger/webhook_service.py) `trigger_workflow_execution` 直接 `raise NotImplementedError`，退出条件 "AgentForge runtime supports webhook-triggered agent execution"。
- plugin 触发的 stub 同源 [trigger_processing_tasks.py:432-444](../../../api/tasks/trigger_processing_tasks.py)（本次不接入）。

两个 stub 退出条件几乎同义，本就指向同一份共享入口。

需求池条目原把这块定位为「入口当前不存在，是本需求的主体」。调研修正了这个判断：**入口骨架已存在**——Service API 接入 AgentForge runtime 的链路已落地并跑通，其形态恰好满足 bridge 的核心需求：

- Facade 组合根 `build_agent_session_runtime_facade()` 与 HTTP/API-Key 鉴权完全解耦，可进程内复用。
- Service API 的 blocking 模式（`_iterate_until`）本身就是「无 SSE 订阅者也能跑完并返回结果」的消费器，正是触发器所需形态。
- Service API blocking 已用 `dontAsk` permission_mode 解决「非交互不等待 HITL 但也不 bypass」——bridge 的 permission_mode 硬阻塞已有范式。

因此本 PRD 把 bridge 的真实工作量界定为：「**从 Service API 链路抽取共享部分、替换四个 Service-API-specific 伴随物，形成可被 webhook/schedule 复用的共享入口**」，而非「从零造入口」。技术路线取舍见 [桥接 ADR](../10-决策记录/trigger-agent-runtime-bridge-decisions.md)。

## 2. 目标

提供一个**可被 schedule 和 webhook 复用的「系统事件 → Agent Session」启动入口**，使一次系统事件触发能够：

1. 以正确的**租户身份**（owner/admin account）启动一次 Published Agent Session；
2. 在**无前端用户、无 SSE 订阅者**的情况下跑完整个 Run 并获得结果；
3. **不等待 HITL**，但**不落回 `bypassPermissions`**（走 `dontAsk` 范式）；
4. 每次执行有 `WorkflowTriggerLog` 审计摘要可追溯；
5. `tenant_id` 贯穿整链，会话不被其它租户可见。

本底座不交付具体触发源的接线（定时 poller 注册、webhook 入站鉴权/解析），那些由 schedule-trigger-agent / webhook-trigger-agent 各自承接。本底座交付的是它们都能调的「共享启动服务」。

## 3. 用户故事

由于 bridge 是底座、不直接面向终端用户，用户故事以**触发源接入方**为视角：

- 作为 schedule 触发需求的实现者，我可以调用统一的「系统事件 → Agent Session」入口，传入定时上下文，启动一次无人值守会话，而不必自己实现「怎么以系统身份启动 agent」。
- 作为 webhook 触发需求的实现者，我可以调用同一入口，传入 webhook payload，启动一次无人值守会话，复用与 schedule 相同的身份、权限和审计链路。
- 作为平台管理员，我可以看到每次事件触发的会话执行有审计摘要（谁、何时、何种触发源、关联 session_id、成败、耗时）。
- 作为平台管理员，我可以确认无人值守会话的权限取值未落回 `bypassPermissions`，未授权工具被明确拒绝而非放行。
- 作为后续运维/合规接入方，我可以在 `WorkflowTriggerLog` 上读到足够的事件触发留证，按需独立建审计投影（投影本身不在本需求）。

## 4. 触发模型与边界

### 4.1 触发源共享的入口形态

bridge 暴露给触发源的入口是一个**内部服务**（暂名 `SystemTriggeredSessionService`，名称由 TRD 定），不是 HTTP 端点。触发源（Celery 任务、webhook 处理器）在进程内直接调用。输入为值对象，不接触 flask/request。

调用形态对齐 Service API blocking：

```text
触发源（Celery task / webhook handler）
  → SystemTriggeredSessionService.run(app_model, trigger_context)
  → 构造系统 RuntimePrincipal
  → create_session（首次）/ 复用 session_id（续）
  → execute_run(response_mode="blocking", permission_mode="dontAsk")
  → 消费本 Run 事件直到 terminal
  → 写 WorkflowTriggerLog
  → 返回执行结果摘要
```

### 4.2 RuntimePrincipal 与租户身份

- `actor_type="account"`（契约允许值之一），`actor_id=<租户 owner/admin account_id>`；
- `role=RuntimeRole.PUBLISHED`（触发的是已发布 Agent）；
- `authenticated_app_id=str(app_model.id)`，`tenant_id` 取 `App.tenant_id`；
- 系统主体工厂负责校验 account 状态，禁用的 account 不允许注入（ADR 决策 3 风险项）。

**身份选择策略**（进 PRD 前待澄清，见 §10）：固定租户 owner，还是允许按触发器配置指定 admin？owner 不可用（被禁用）时的降级策略？

### 4.3 触发数据与会话输入

`TriggerData`（schedule 的定时上下文 / webhook 的入站 payload）映射分两层（ADR 决策 6）：

- **业务内容层** → `RuntimeInput.text`：给 Claude 看的初始消息（webhook 的 body；schedule 由触发源决定，可能为空或预配置提示词）。`text` 是注入 Claude 初始消息的唯一纯文本通道。
- **触发元数据层** → `WorkflowTriggerLog.trigger_data`：调度/审计用，**不进 Claude**（schedule 的 `schedule_id`/`cron`/`timezone`/`triggered_at`；webhook 的 headers/URL/接收时间）。

`RuntimeInput` 现状唯一业务字段是 `text: str`，bridge 不改 contracts。各触发源自定 `TriggerData` 内部结构和 `text` 构造方式，bridge 只定义两层映射契约。

序列化格式与映射模板（进 PRD 前待澄清，见 §10）。

### 4.4 审计

- 复用 `WorkflowTriggerLog`（`tenant_id/app_id/trigger_type/trigger_data/inputs/outputs/status/error/elapsed_time/celery_task_id/queue_name/retry_count` 已齐）；
- 状态流转 `PENDING` → `RUNNING` → `SUCCEEDED` / `FAILED`；
- `trigger_data` 落执行摘要：谁、何时、何种 trigger 触发、关联 `session_id`、成败、耗时；
- 保留期用固定 TTL，随会话生命周期清理，不单独建保留策略引擎（对齐需求池 2026-09-01 已定决策）。

## 5. 功能范围

### 5.1 做（本次目标）

- **`SystemTriggeredSessionService` 抽取**：从 Service API 的 `run_blocking` / `_iterate_until` 抽出不含 HTTP 鉴权的纯执行入口，Service API 侧改为调用该共享服务（行为不变）。
- **系统主体工厂**：新增 `_system_runtime_request(app_model, account)`，构造 account 类型的可信 RuntimePrincipal，含 account 状态校验。
- **`permission_mode` 显式注入**：扩展 `RuntimeInput` 新增 `permission_mode` 字段，经 gateway 透传到容器启动，覆盖默认 `bypassPermissions`（ADR 决策 4 实现路径）。
- **`WorkflowTriggerLog` 写入**：bridge 层负责审计摘要写入，状态流转与失败分支参考 `trigger_processing_tasks.py:247-270` 的构造方式。
- **`TriggerData` 分层映射**：业务内容层进 `RuntimeInput.text`、触发元数据层进 `WorkflowTriggerLog.trigger_data`，定义映射契约供两个触发源对接。
- **stub 替换**：`run_schedule_trigger` 与 `trigger_workflow_execution`（webhook）两个 stub 改为调用共享入口（plugin stub 本次不动）。

### 5.1.1 接口层与触发源一起设计，实现层分开做

bridge 与 schedule-trigger-agent / webhook-trigger-agent **三者共享一组接缝**，必须协同设计，但各自实现独立交付：

| 一起设计（接缝） | 各自实现（内部） |
|---|---|
| `TriggerContext` / `TriggerRunResult` 字段与语义 | bridge：`SystemTriggeredSessionService` 内部、`dontAsk` 注入、blocking 消费、`WorkflowTriggerLog` 写入 |
| 两个 stub 替换后的调用签名（入参/返回/异常） | schedule：poller 注册、计划管理 UI、定时上下文构造 |
| `TriggerData` 分层映射契约（业务内容层 vs 触发元数据层）；`metadata` 字段约定；`text` 构造责任归属 | webhook：入站鉴权（token/HMAC）、payload 解析、重放去重、URL 生成管理 |
| 旧 workflow 残留清理的共同边界（`node_id` 列、`workflow` 死参数、`sync_webhook_relationships` 链路） | 触发源各自侧的连带重写 |

**操作约束**：

- 接缝层契约由 bridge 牵头与两个触发源需求**联合对齐**，不由 bridge 单方面决定后代入触发源。
- bridge TRD 只定义接缝契约与 stub 替换的签名要求，**不替触发源编写其内部上下文构造逻辑**。
- 触发源需求承接接缝后，按各自 TRD 实现内部功能；bridge 落地后两个触发源再各自开发。

### 5.2 交给 TRD 探索决定

- `SystemTriggeredSessionService` 的精确抽取边界，确保 Service API 链路行为不变；
- `RuntimeInput.permission_mode` 扩展对 Preview/Service API 现有路径的影响面评估；
- 无 SSE 订阅者时 blocking 消费的资源管理与超时控制。

### 5.3 明确不做（本次）

- **触发源内部实现**：定时 poller 注册、计划管理 UI、webhook 入站鉴权/解析、HMAC 验签、重放去重、URL 生成——分别由 schedule-trigger-agent 和 webhook-trigger-agent 承接。注意：与这些功能**共享的接缝契约**不在"不做"之列，见 §5.1.1。
- **plugin 触发类型**（`AppTriggerType.plugin`）：本次不含。
- **出站 webhook 通知**：不属于本底座（webhook-trigger-agent 已声明排除出站方向）。
- **跨节点 Session 自动迁移与故障转移**。
- **完整消息流留存 / 独立审计投影 / 脱敏管线 / 可配置保留期**：对齐需求池已定决策，审计走简单方案。
- **`bypassPermissions` 作为系统触发默认**：明确禁止。
- **系统触发会话中途被人工接管**：takeover 闸门首期不放宽（ADR 决策 7），后续需要再独立评估。

## 6. 整体架构与调用链

```text
schedule Celery task ──┐
                       ├──→ SystemTriggeredSessionService.run(app, trigger_context)
webhook handler ───────┘            │
                                   ├── 构造系统 RuntimePrincipal（account / PUBLISHED）
                                   ├── create_session 或复用 session_id
                                   ├── execute_run(blocking, permission_mode=dontAsk)
                                   │       → AgentSessionRuntimeFacade
                                   │       → NodeSessionGateway
                                   │       → 容器 / ClaudeSDKClient / SessionActor
                                   │       → Claude transcript
                                   ├── 消费本 Run 事件（_iterate_until 共享）
                                   ├── 写 WorkflowTriggerLog（PENDING → RUNNING → 终态）
                                   └── 返回执行结果摘要
```

与 Service API 的关系：

```text
Service API controller（HTTP + API Key 鉴权）
  → SystemTriggeredSessionService.run(...)        ← 共享入口，bridge 抽出后 Service API 改调用
       → AgentSessionRuntimeFacade（不变）
```

旧链路替换关系：

```text
workflow_schedule_tasks.run_schedule_trigger (stub) → SystemTriggeredSessionService
webhook_service.trigger_workflow_execution (stub)    → SystemTriggeredSessionService
```

## 7. Run 级执行要求

系统触发 Run 复用 Service API blocking 的 Run 级语义，但去掉 HTTP 订阅维度：

- 同步生成 `run_id`，注册本 Run 事件订阅，入队触发消息，消费到 terminal；
- 不遗漏首个文本段；
- 不混入同 Session 其他 Run 的事件；
- 每个 Run 只有一个 terminal；
- 超时、异常路径均关闭订阅并释放资源；
- 订阅队列具备有界背压策略。

**并发与去重**（进 PRD 前待澄清，见 §10）：一个 App 同时被定时和 webhook 触发时，会话/日志在来源区分以外是否需要额外隔离（并发上限、去重）？同 Session 系统触发 Run 首期是否串行（对齐 Service API「同 Session 首期串行」决策）？

## 8. `dontAsk` 接入要求

bridge 复用 Service API 的 `dontAsk` 范式（[agent-service-api-decisions.md](../10-决策记录/agent-service-api-decisions.md) 决策 6），并把它扩展到系统触发路径：

- 已预批准工具自动执行；
- 未预批准工具自动拒绝，不等待人工确认；
- `AskUserQuestion`、`EnterPlanMode`、`ExitPlanMode` 等主动交互工具在系统触发 Run 中禁用；
- 总执行超时由触发器配置（schedule / webhook 各自的 timeout）决定，**不**沿用 `APP_MAX_EXECUTION_TIME`——系统触发场景下 schedule 和 webhook 的超时语义不同，应在触发源侧配置；
- `dontAsk` 由 SessionActor 内部原子 execution policy 应用，不由触发器/facade 多次 RPC 切换；
- 禁止以 `bypassPermissions` 替代 `dontAsk`。

**硬阻塞说明**：容器启动层 `_resolve_permission_mode` 在未显式传 permission_mode 时 fallback 到 `bypassPermissions`。bridge 必须随 `execute_run` 显式注入 `dontAsk` 覆盖默认（ADR 决策 4）。

**失败信息落审计**（进 PRD 前待澄清，见 §10）：`dontAsk` 下被自动拒绝的工具，失败信息如何进入 `WorkflowTriggerLog.error` 供追溯？

## 9. 错误与状态

bridge 是内部服务而非 HTTP surface，错误以**稳定语义**而非 HTTP 状态码表述（具体错误类型契约在 §接口契约 定）：

| 场景 | 语义 |
|---|---|
| 系统主体 account 不可用（被禁用/不存在） | unauthorized / principal_unavailable |
| App 未发布或不处于可触发状态 | not_published / app_unavailable |
| 租户状态异常 | tenant_unavailable |
| Runtime 初始化中、维护或不可用 | runtime_unavailable |
| `dontAsk` 下工具未授权 | permission_denied，不等待 |
| 总执行超时 | run_timeout，定向停止该 Run |
| 同 Session 已有活跃系统触发 Run | session_busy（首期串行语义下） |
| Runtime/容器中途丢失 | error terminal，记录到 trigger_log |
| 触发源自身重试 | 重试由谁承担见 §10 待澄清 |

所有错误均需落 `WorkflowTriggerLog`：`status=FAILED`、`error` 写入失败摘要、`elapsed_time` 记录已执行时长、`celery_task_id`/`queue_name`/`retry_count` 由触发源填入。

## 10. 评审前决策项（推荐收敛）

本节是需求池遗留待澄清项 + ADR 标记「进 PRD 前」待澄清项的合并收敛。每项给出**推荐方案、依据、风险**，供利益相关方在 PRD 评审中确认或否决；通过后转为 §5.1 正式功能项 / §11 非功能约束 / §13 验收标准条款。

### 10.1 并发与去重

- **推荐**：同 Session 系统触发 Run **首期串行**（对齐 Service API「同 Session 首期串行」决策）；同 App 同时被 schedule 和 webhook 触发时，仅按 `trigger_type` 在 `WorkflowTriggerLog` 区分来源，**不引入跨来源去重或全局并发上限**。
- **依据**：bridge 复用 Service API blocking 的 Run 级语义，同 Session 串行是既有约束（[agent-service-api-decisions.md](../10-决策记录/agent-service-api-decisions.md) 决策 6）。跨来源去重需额外建模，不属于底座。
- **风险与边界**：同 App 短时高密度触发会产生多 Session 并发，资源压力由触发源侧限流承担（schedule/webhook 各自的限流策略）。

### 10.2 重试语义

- **推荐**：**Celery 层承担重试**（`retry_count` 已在 `WorkflowTriggerLog` 模型），会话层不重试。一次 Celery 重试对应一次新的 Run。
- **依据**：`WorkflowTriggerLog.retry_count` 字段语义就是 Celery 计数（[trigger.py](../../../api/models/trigger.py) 字段定义）；bridge 的 Run 级语义一次只消费一个 terminal，不可中途重试。
- **边界**：会话层异常（如 Runtime/容器丢失）转化为 Celery 可重试错误；会话内业务失败（`permission_denied`、`run_timeout`）**不触发重试**，由触发源侧策略决定是否人工处理。

### 10.3 审计 TTL 取值

- **推荐**：**随会话生命周期清理**，不独立设天数。
- **依据**：对齐需求池 2026-09-01 已定决策——审计走简单方案，不建独立保留策略引擎。`WorkflowTriggerLog` 随 Session transcript 一同清理。
- **后续**：若审计合规要求保留期独立于会话，走「TTL/保留策略引擎」独立需求（见 §14）。

### 10.4 系统主体身份选择（ADR 决策 3）

- **推荐**：**首期固定租户 owner**，不开放按触发器配置指定 admin。owner 不可用（被禁用/不存在）时直接返回 `principal_unavailable`，**不降级到其他 admin**。
- **依据**：语义最稳定，与 Service API 主体（`service_end_user`）形成清晰边界。admin 列表获取、状态查询、多 admin 选择需额外建模，超出底座范围。
- **风险与边界**：owner 被禁用会导致该租户全部系统触发停摆。owner 禁用前的预警/接管流程属运维侧职责，不在本需求。
- **后续**：若需多 admin 支持，走独立需求扩展身份选择策略。

### 10.5 `dontAsk` 失败信息落审计（ADR 决策 4）

- **推荐**：扩展 `AgentServiceRunError` 新增 `details` 字段，保留原始 terminal payload（`code`/`message`/`stop_reason`/`subtype`/`errors`）；bridge 在**失败路径**捕获异常后把 `details` 序列化写入 `WorkflowTriggerLog.error`。同时在**成功路径**提取 `message_end.metadata.stop_reason`，覆盖 `dontAsk` 下 SDK 内部 auto-deny（工具回调不触发、result 仍是 success）但被拒信息仅留在 `stop_reason` 的情形。
- **依据**：调研证实 `_iterate_until`（[agent_service_api_service.py:198-212](../../../api/services/agent_service_api_service.py)）当前在 failure terminal 丢弃原始 payload，对外只保留 `_public_failure_message` 映射过的粗粒度 code/message。bridge 一并修复此公共可改进点。`WorkflowTriggerLog.error` 为 LongText（[trigger.py:279](../../../api/models/trigger.py)），写入范式参考 [trigger_processing_tasks.py:247-270](../../../api/tasks/trigger_processing_tasks.py)。
- **风险与边界**：`_iterate_until` 与 `AgentServiceRunError` 改动影响已验收的 Service API blocking 链路，需保证 public code/message 等价性不回归（错误更详细，但 code 映射不变）。
- **可选增量**：若需 `tool_name` 级别留痕，叠加 `_DynamicToolGate` deny reason（[claude_agent_sdk_runtime.py:296-312](../../../api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py)）或 `_permission_handler` deny 事件（[session_actor.py:572-587](../../../api/core/agent_sdk/application/runner/session_actor.py)）作为补充数据源。

### 10.6 TriggerData 映射分层（ADR 决策 6）

- **推荐**：`TriggerData` 分两层映射，避免调度元数据污染 Claude 输入：
  - **业务内容层** → `RuntimeInput.text`（给 Claude 看的初始消息）：
    - webhook：业务 `body`（由 webhook-trigger-agent 决定是否需预处理/拼接）。
    - schedule：由 schedule-trigger-agent 决定（可能为空，或基于计划配置的预置提示词）。
  - **触发元数据层** → `WorkflowTriggerLog.trigger_data`（已有 LongText 字段，调度/审计用，**不进 Claude**）：
    - webhook：完整 webhook 上下文（headers/URL/接收时间等）。
    - schedule：调度元数据（`schedule_id`/`cron_expression`/`timezone`/`triggered_at`），其中 `triggered_at` 由 task 用 `naive_utc_now()` 注入，**不依赖已推进的 `next_run_at`**。
  - 序列化格式统一用 `json.dumps`（对齐仓库既有约定 `WorkflowTriggerLog.trigger_data` 列存 LongText JSON）。
  - 各触发源自定 `TriggerData` 内部结构，bridge 只定义两层映射契约，**不替触发源决定 `text` 构造**。
- **依据**：`RuntimeInput.text` 是注入 Claude 初始消息的唯一纯文本通道（[contracts.py:64-74](../../../api/core/agent_sdk/application/session_runtime/contracts.py)，`metadata`/`attachments` 被 `exclude=True` 且 gateway 不引用）。把 schedule 的 `schedule_id`/`cron`/`timezone` 塞进 `text` 会污染 Claude 输入语义——这些是调度元数据，Claude 不该依赖。`WorkflowTriggerLog.trigger_data` 本就是审计字段，天然适合承载触发元数据层。旧 webhook 模板引擎已随 workflow 引擎删除（`build_workflow_inputs` 四字段扁平 dict 无消费者，`trigger_workflow_execution` 已 NotImplemented），无可复用映射系统。
- **风险与边界**：分层后 bridge 需保证两层写入的对应关系（同一 `WorkflowTriggerLog` 行的 `trigger_data` 与 `inputs` 应反映同一次触发）。
- **后续**：若需用户可配置映射或结构化输入进 Claude，走「结构化触发输入」独立需求（届时需扩展 `RuntimeInput` 承载结构化字段）。

### 10.7 `dontAsk` 传递链路（ADR 决策 4 修正）

- **冲突**：§8/ADR 决策 4/TRD 原描述「扩展 `RuntimeInput.permission_mode` 显式注入 `dontAsk`，经 gateway 透传到容器启动 `_resolve_permission_mode` 覆盖默认 `bypassPermissions`」与代码现状不符：
  - `_resolve_permission_mode`（[claude_agent_sdk_runtime.py:277-282](../../../api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py)）用 `is_available_permission_mode` 校验，其合法集合来自 `SessionPermissionMode` 字面量（[permission_modes.py:18](../../../api/core/agent_sdk/permission_modes.py)），**不含 `dontAsk`**（`dontAsk` 仅在 SDK 层 `SdkPermissionMode`，第 14 行）。
  - 直接把 `"dontAsk"` 传给 `_resolve_permission_mode` 会 `raise ValueError("unsupported permission mode: dontAsk")`。
  - `dontAsk` 的真实应用点是 `SessionActor._handle_start_run`（[session_actor.py:452-463](../../../api/core/agent_sdk/application/runner/session_actor.py)）：当 `RunExecutionPolicy.response_mode == "blocking"` 时，SessionActor 原子调用 `session.set_permission_mode("dontAsk")` + `set_disallowed_tools`——这是 **run-scoped blocking policy**，不是 launch-time permission_mode。
  - 对应应用层值对象 `RunExecutionPolicy`（[application/contracts.py:28-57](../../../api/core/agent_sdk/application/contracts.py)）的 `blocking()` 工厂已把 `permission_mode="dontAsk"` + `disallowed_tools`（AskUserQuestion/EnterPlanMode/ExitPlanMode/Agent/Task*/Monitor）打包。
- **推荐**：bridge 的权限策略语义对齐 `RunExecutionPolicy.blocking()`——由 **blocking 响应模式**触发 SessionActor 原子切换到 `dontAsk`；**不**往 `RuntimeInput.permission_mode` 塞字面量 `"dontAsk"`。`RuntimeInput.permission_mode`（若仍扩展）取值应落在 `SessionPermissionMode` 合法域，「不落回 bypass」的可观测保证由回归测试断言（§13 第 5 条）。
- **依据**：`dontAsk` 按设计就是 run-scoped 的非持久策略，「blocking → 原子 dontAsk」已是 Service API blocking 现有路径，bridge 复用同一语义即可，不必引入一个会被 `_resolve_permission_mode` 拒绝的透传值。
- **风险与边界**：若评审坚持「显式透传 `dontAsk`」，需先扩展 `SessionPermissionMode` 合法域（把 `dontAsk` 纳入 runtime 可提供集合），并连带评估 `is_available_permission_mode` 对 Preview/HITL 路径的影响——改动面更大。
- **后续**：`RuntimeInput.permission_mode` 字段是否仍需新增，取决于本项裁决；若「blocking 即 dontAsk」成立，该字段可暂不扩展，§5.1 相应收敛。

### 10.8 `WorkflowTriggerLog` 缺 agent 关联字段（ADR 决策 5）

- **冲突**：§11 要求「`WorkflowTriggerLog` 至少记录 … session_id、run_id」，但模型（[trigger.py:222-292](../../../api/models/trigger.py)）**没有 `session_id` / `run_id` 列**，只有 `workflow_run_id`（`StringUUID` nullable，旧 workflow run id 语义）。
- **推荐**：**新增 `session_id` + `run_id` 两列**（选项 B），语义对齐 agent runtime；`workflow_run_id` 保留兼容旧数据。通过一个新 migration 落地。
- **依据**：`workflow_run_id`/`root_node_id` 是旧 workflow 概念（本需求 §5.1.1/TRD §C 类正清理 `node_id`），复用其承载 agent run id 会造成语义混淆；新增列 + 保留旧列，审计投影可清晰区分「旧 workflow 日志」与「agent 触发日志」。
- **风险与边界**：新增两列需 migration，历史行两列为空（可接受，审计投影对历史行做空值兜底）。
- **后续**：若评审选「复用 `workflow_run_id`」（选项 A）或「塞 `trigger_data` JSON」（选项 C），则新列落地时相应收敛；§7.2 同步更新。

> 评审通过后，本节各项转为正式条款，本节随之归并。

## 11. 非功能要求

- **租户隔离**：`tenant_id` 从 `App.tenant_id` 贯穿到 SessionActor，系统触发会话不被其它租户可见。
- **安全**：系统主体由服务端构造，不接受触发源传入内部 App/Node/容器信息；account 状态由工厂校验。
- **权限安全**：permission_mode 显式注入 `dontAsk`，禁止落回 `bypassPermissions`。
- **隔离**：固定使用 PUBLISHED role，不与 Preview Runtime 混用。
- **可观测**：`WorkflowTriggerLog` 至少记录 tenant_id、app_id、trigger_type、session_id、run_id、status、error、elapsed_time；不记录敏感 payload 明文（脱敏粒度由触发源侧负责）。
- **资源**：同 Service API blocking——订阅、连接、限流槽在终态和异常路径均可靠释放。
- **可审计**：无人值守会话跑完必须有 `WorkflowTriggerLog` 记录，成败/耗时/错误可查。

## 12. 非目标

- EndUser 级 Session 强隔离和 Session ownership 数据库（不引入）。
- 将系统触发 Agent 消息双写到 Conversation/Message。
- 完整日志、监控、Token/费用统计和反馈系统（独立需求）。
- 跨节点 Session 自动迁移与故障转移。
- 完整消息流留存、独立审计投影表、脱敏管线、可配置保留期。
- 系统触发会话被人工接管的 takeover 放宽。
- 出站 webhook 通知。
- plugin 触发类型接入。

## 13. 验收标准

1. `SystemTriggeredSessionService` 存在且可被 schedule/webhook 触发源在进程内调用，入参为值对象，不接触 flask/request。
2. 系统触发会话以 account 类型 RuntimePrincipal 执行，`tenant_id` 贯穿，会话不被其它租户可见。
3. 系统触发 Run 走 `dontAsk` permission_mode，未授权工具被明确拒绝，任何场景不落回 `bypassPermissions`。
4. `RuntimeInput.permission_mode` 字段经 gateway 透传到容器启动，覆盖默认 bypass；现有 Preview/Service API 路径行为不回归。
5. `runtime_permission_mode` 默认 fallback 行为在系统触发路径下被实测覆盖（具备回归保护）。
6. 每次 schedule/webhook 事件触发有 `WorkflowTriggerLog` 记录，状态流转 PENDING → RUNNING → SUCCEEDED/FAILED 可查，错误与耗时齐全。
7. bridge 侧：`build_system_triggered_session_service()` 工厂与 `TriggerContext`/`TriggerRunResult` 接缝契约就绪，`run_schedule_trigger` 与 `trigger_workflow_execution` 两个 stub 改为按 §5.1.1 接缝签名调用共享入口的骨架可成立（stub 体内上下文构造由各触发源需求验收，不在本条）。
8. Service API blocking 链路在 `SystemTriggeredSessionService` 抽取后行为不变（已有 Service API 验收用例全绿）。
9. plugin 触发 stub 保持不动，未误改。
10. `TriggerData` 分层映射契约有定义：业务内容层进 `RuntimeInput.text`、触发元数据层进 `WorkflowTriggerLog.trigger_data`，schedule 与 webhook 据此可对接。
11. 接缝契约（`TriggerContext`/`TriggerRunResult` 字段、stub 替换签名、`_resolve_tenant_owner`/timeout 配置点）由 bridge 与 schedule-trigger-agent / webhook-trigger-agent 在 PRD 评审时联合对齐，三方确认。
12. 系统触发路径不做 takeover 放宽，`resolve_interaction` 不被调用（首期）。
13. 自动化测试覆盖：系统主体构造、`dontAsk` 注入、blocking 消费、`WorkflowTriggerLog` 写入、接缝签名就绪、Service API 行为不回归。

## 14. 后续需求

- **schedule-trigger-agent**：定时 poller 注册、计划管理 UI、定时上下文注入。
- **webhook-trigger-agent**：入站 webhook 鉴权（token/HMAC）、payload 解析、重放去重、URL 生成与管理。
- **plugin 触发接入**：替换 `trigger_processing_tasks.py` plugin stub。
- **审计投影**：基于 `WorkflowTriggerLog` 建独立只读审计投影，支持按触发源、时间段、租户的查询与统计。
- **系统触发会话人工接管**：为系统触发路径放宽 takeover，允许跑期被人工接手。
- **结构化触发输入**：扩展 `RuntimeInput` 承载结构化 webhook payload，支持基于字段的路由/筛选。
- **TTL/保留策略引擎**：从固定 TTL 升级为可配置保留策略。

## 15. 评审前决策项（§10 精简清单）

以下为 §10 评审前决策项的精简清单，供评审快速收敛：

1. [§10.1](#101-并发与去重) 同 Session 串行；不引入跨来源去重。
2. [§10.2](#102-重试语义) 会话层不重试；Celery 层承担重试。
3. [§10.3](#103-审计-ttl) 保留期随会话生命周期清理。
4. [§10.4](#104-系统主体身份选择) 固定租户 owner，不按触发器指定 admin。
5. [§10.5](#105-agentservicerunerror-details-扩展契约) 扩展 `details`，失败信息落审计。
6. [§10.6](#106-triggerdata-映射分层) 分两层映射，业务内容进 text、触发元数据进 trigger_data。
7. **[§10.7](#107-dontask-传递链路)** 三文档链路与代码现状冲突；推荐 `RunExecutionPolicy.blocking()` 语义。
8. **[§10.8](#108-workflowtriggerlog-缺-agent-关联字段)** 模型缺 `session_id`/`run_id`；推荐新增两列（选项 B）。

---

## 相关决策

- [ADR: 桥接技术路线](../10-决策记录/trigger-agent-runtime-bridge-decisions.md)（决策 1-7，涵盖 facade 复用、`SystemTriggeredSessionService` 抽取、系统主体、`dontAsk` 注入、简单审计、TriggerData 映射、takeover 闸门）
- [ADR: Service API 决策](../10-决策记录/agent-service-api-decisions.md)（决策 4 blocking/streaming 共享内核 · 决策 6 `dontAsk` 范式本源）
