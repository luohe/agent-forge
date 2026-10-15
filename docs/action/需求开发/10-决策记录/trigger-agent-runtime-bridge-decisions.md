> 状态: 已确认 | 日期: 2026-10-04 | 核对: 2026-10-14

# Trigger → Agent Runtime 桥接 — 架构与接入决策

## 关联文档

- 需求来源: [trigger-agent-runtime-bridge](../01-需求池/trigger-agent-runtime-bridge.md)
- 兄弟触发源: [schedule-trigger-agent](../01-需求池/schedule-trigger-agent.md)、[webhook-trigger-agent](../01-需求池/webhook-trigger-agent.md)
- 复用基础: Service API 接入 runtime 的链路（[PRD](../02-PRD/agent-service-api.md)、[ADR](./agent-service-api-decisions.md)）
- HITL/权限: [agent-permission-hitl-decisions](./agent-permission-hitl-decisions.md)（`dontAsk` 范式来源）
- PRD: [Trigger → Agent Runtime 桥接 PRD](../02-PRD/trigger-agent-runtime-bridge.md)（本 ADR 为其技术路线输入）
- 接口契约: [Trigger → Agent Runtime 桥接接口契约](../05-接口与数据契约/trigger-agent-runtime-bridge.md)

---

## 背景

`trigger-agent-runtime-bridge` 要补的是「非交互、由系统事件启动、无 SSE 订阅者、不等待 HITL 的 Agent Session 启动入口」——schedule 与 webhook 两个触发源共同缺失的那块地基。需求池条目原描述把这块定位为"入口当前不存在,是本需求的主体"。

调研发现:**入口骨架已经存在**。Service API（外部 API Key surface）接入 AgentForge runtime 的链路已经落地并跑通,其结构恰好满足 bridge 的核心形态:

- Facade 组合根 `build_agent_session_runtime_facade()`(`api/services/agent_runtime_composition.py:144-153`)与 HTTP/API-Key 鉴权完全解耦,可在进程内直接拿。
- Service API 的 blocking 模式(`api/services/agent_service_api_service.py:171-235` `_iterate_until`)自身就是"无 SSE 订阅者也能跑完并返回结果"的消费器——正是触发器所需形态。
- Service API blocking 已用 `dontAsk` permission_mode(`agent-service-api-decisions.md` 决策 6)解决"非交互不等待 HITL 但也不 bypass"——bridge 的 permission_mode 硬阻塞已有范式。
- 三个 stub(`webhook_service.py:796`、`workflow_schedule_tasks.py:15`、`trigger_processing_tasks.py:438`)的退出条件注释几乎同义,本就指向同一份共享入口。

因此 bridge 的真实工作量不是"从零造入口",而是"从 Service API 链路抽取共享部分、替换四个 Service-API-specific 伴随物"。本 ADR 沉淀这条技术路线的取舍。

---

## 决策

### 决策 1:复用 Service API facade 调用模式,不从零造入口

bridge 的 Session 启动复用 Service API 已验证的调用模式:`create_session` + `execute_run(response_mode="blocking")`,入参均为值对象(`RuntimeRequest`/`RuntimeInput`),不接触 flask/request。

- 复用对象:`build_agent_session_runtime_facade()` 构造的 `AgentSessionRuntimeFacade`,以及 Service API 的 `run_blocking` / `_iterate_until` 消费范式。
- 不复用:Service API 的 controller 装饰器(`validate_app_token`)、API Key 鉴权链路、`service_end_user` 主体。

**理由**:facade 与 HTTP 鉴权完全解耦(鉴权在 controller 装饰器层 `wraps.py:99-178`),触发器只要自己构造可信 `RuntimePrincipal` 即可进程内复用 facade,无需经 HTTP。从零造入口会重复实现 blocking 消费、takeover 闸门、self-heal 等已在 Service API 链路验证的逻辑。

### 决策 2:抽 `SystemTriggeredSessionService` 作为触发器共享入口

在 facade 之上、`AgentServiceApiService` 之旁,新增一个内部服务 `SystemTriggeredSessionService`（名称暂定,TRD 可定）,承担:

1. 系统主体构造(见决策 3);
2. 显式 permission_mode 注入(见决策 4);
3. `WorkflowTriggerLog` 审计写入(见决策 5);
4. TriggerData → `RuntimeInput` 映射(见决策 6);
5. blocking 消费(从 `agent_service_api_service.py` 的 `_iterate_until` 抽取共享）。

Service API controller 与 webhook/schedule 触发器都调它。Service API 现有 `run_blocking`/`_iterate_until` 抽到该共享服务中,Service API 侧改为调用。

**理由**:避免在 webhook 和 schedule 两个触发源里各写一遍"系统身份启动非交互会话";也为 Service API blocking 路径沉淀一个不含 HTTP 鉴权的纯执行入口。

### 决策 3:系统触发主体用 `account` 类型,而非 `service_end_user`

新增系统主体工厂 `_system_runtime_request(app_model, account)`:

- `actor_type="account"`(契约允许的三个值之一,`contracts.py:21`);
- `actor_id=<租户 owner/admin account_id>`;
- `authenticated_app_id=str(app_model.id)`;
- `role=RuntimeRole.PUBLISHED`;
- `tenant_id` 从 `App.tenant_id` 直接取。

**理由**:bridge 文档要求"以租户 owner/admin 身份执行、tenant_id 贯穿"。Service API 现有主体是 `service_end_user` + `EndUser.id`(`completion.py:99-110`),语义上是"外部调用方",不是"租户管理员",不能直接用于系统触发。published identity 解析(`agent_runtime_resolver.py:89-123`)只依赖 `authenticated_app_id`,不校验 actor 是否为 owner/admin,因此注入 account 主体不会破坏 identity 解析。

**待澄清**(进 PRD 前):系统触发应固定用租户 owner,还是允许按触发器配置指定 admin?owner 不可用(被禁用)时的降级策略?——**推荐方案见 [PRD §10.4](../02-PRD/trigger-agent-runtime-bridge.md#104-系统主体身份选择adr-决策-3)**(首期固定 owner,不降级)。

### 决策 4:permission_mode 走 `dontAsk` 范式,不默认 `bypassPermissions`

bridge 显式注入 `permission_mode="dontAsk"`,复用 Service API blocking 的 `dontAsk` 策略([agent-service-api-decisions.md](./agent-service-api-decisions.md) 决策 6):

- 已预批准工具自动执行;
- 未预批准工具自动拒绝,不等待人工确认;
- `AskUserQuestion`、`EnterPlanMode`、`ExitPlanMode` 等主动交互工具在系统触发 Run 中禁用;
- 总执行超时由触发器配置(schedule/webhook 各自的 timeout)决定,不沿用 `APP_MAX_EXECUTION_TIME`。

**硬阻塞说明**:容器启动层 `_resolve_permission_mode`(`claude_agent_sdk_runtime.py:274-282`)在未显式传 permission_mode 时 fallback 到 `bypassPermissions`。直接复用 Service API 的 `execute_run` 会继承该默认。因此 bridge 必须**随 `execute_run` 显式注入** `dontAsk`,覆盖默认。

**实现路径偏好**:扩展 `RuntimeInput`(`contracts.py:64-74`)新增 `permission_mode` 字段,经 `NodeSessionGateway.execute_run` 透传到容器启动,覆盖默认。不采用 `facade.set_permission_mode(...)` 路径——该方法被 takeover 闸门保护(`facade.py:308`),系统触发路径在 `execute_run` 前尚未建立 takeover,会被闸门拦住。

**理由**:bridge 文档明确"非交互不等待 HITL,但也不能默认 `bypassPermissions`"。`dontAsk` 正是为非交互 blocking 设计的内部策略(`agent-service-api-decisions.md` 决策 6 已纳入平台权限模式契约),语义匹配。

**待澄清**(进 PRD 前):`dontAsk` 下被自动拒绝的工具,失败信息如何进入 `WorkflowTriggerLog.error` 供追溯?——**推荐方案见 [PRD §10.5](../02-PRD/trigger-agent-runtime-bridge.md#105-dontask-失败信息落审计adr-决策-4)**(扩展 `AgentServiceRunError.details` + 成功路径提取 `stop_reason`)。

> **修正记录（已裁决，见 PRD §10.7）**：决策 4 原描述的「扩展 `RuntimeInput.permission_mode` 注入 `dontAsk` 经 gateway 透传覆盖默认 bypass」与代码现状不符——`SessionPermissionMode` 不含 `dontAsk`，`dontAsk` 是 SessionActor blocking-run 内部原子切换。**已裁决**改按 `RunExecutionPolicy.blocking()` 语义，`RuntimeInput.permission_mode` 这一扩展取消。详见 [PRD §10.7](../02-PRD/trigger-agent-runtime-bridge.md#107-dontask-传递链路adr-决策-4-修正)。

### 决策 5:审计走简单方案,`WorkflowTriggerLog` 由 bridge 层写入

- 复用 `WorkflowTriggerLog`(`models/trigger.py:222-292`),已有 `tenant_id/app_id/trigger_type/trigger_data/inputs/outputs/status/error/elapsed_time/celery_task_id/queue_name/retry_count` 字段。
- 写入范式参考 `trigger_processing_tasks.py:247-270`(plugin trigger 失败分支的构造方式)。
- 状态流转:`PENDING` → `RUNNING` → `SUCCEEDED` / `FAILED`。
- `trigger_data` 落执行摘要:谁、何时、何种 trigger 触发、关联 `session_id`、成败、耗时。**不**做完整消息流留存、独立审计投影、脱敏管线、可配置保留期(对齐 bridge 需求池 2026-09-01 已定决策)。
- 保留期用固定 TTL,随会话生命周期清理,不单独建保留策略引擎。TTL 具体值由 PRD 定。

**理由**:Service API 路径不写 `WorkflowTriggerLog`(只写 session transcript),bridge 必须自行写入。但写入范式已有先例可参考,不新增审计设施。

> **修正记录（已裁决，见 PRD §10.8）**：`WorkflowTriggerLog` 模型无 `session_id`/`run_id` 列（只有 `workflow_run_id`），与 PRD §11「至少记录 session_id、run_id」冲突。**已裁决**新增 `session_id` + `run_id` 两列（选项 B），`workflow_run_id` 保留兼容。详见 [PRD §10.8](../02-PRD/trigger-agent-runtime-bridge.md#108-workflowtriggerlog-缺-agent-关联字段adr-决策-5)。

### 决策 6:TriggerData 分层映射,业务内容进 `text`,触发元数据进 `WorkflowTriggerLog.trigger_data`

现状 `RuntimeInput`(`contracts.py:64-74`)唯一承载业务内容的是 `text: str`,装不下结构化 webhook payload(`build_workflow_inputs` 产出的 `{webhook_data, webhook_headers, webhook_query_params, webhook_body}`,`webhook_service.py:770-785`)。

**分层方案**:`TriggerData` 分两层映射,避免调度元数据污染 Claude 输入:

- **业务内容层** → `RuntimeInput.text`(给 Claude 看的初始消息):
  - webhook:业务 `body`(由 webhook-trigger-agent 决定是否需预处理/拼接);
  - schedule:由 schedule-trigger-agent 决定(可能为空,或基于计划配置的预置提示词)。
- **触发元数据层** → `WorkflowTriggerLog.trigger_data`(已有 LongText 字段,调度/审计用,**不进 Claude**):
  - webhook:完整 webhook 上下文(headers/URL/接收时间等);
  - schedule:调度元数据(`schedule_id`/`cron_expression`/`timezone`/`triggered_at`),其中 `triggered_at` 由 task 用 `naive_utc_now()` 注入,不依赖已推进的 `next_run_at`。

不改 contracts,不扩展 `RuntimeInput`。各触发源自定 `TriggerData` 内部结构,bridge 只定义两层映射契约。

**保留扩展空间**:若后续触发器需要结构化输入进 Claude 的能力,在 `RuntimeInput.metadata` 承载,或在 `RuntimeInput` 新增字段。该扩展不在本次 bridge 范围,由 webhook/schedule 各自的 TRD 评估。

**待澄清**(进 PRD 前):
- webhook payload 业务层的序列化格式(JSON 字符串?特定模板?);
- 映射是固定模板还是用户可配置(对应 [webhook-trigger-agent](../01-需求池/webhook-trigger-agent.md) 待澄清问题 2);
- schedule 业务层 `text` 是否为空或预置提示词。

**推荐方案见 [PRD §10.6](../02-PRD/trigger-agent-runtime-bridge.md#106-triggerdata-映射分层adr-决策-6)**(分层映射,业务内容进 text,触发元数据进 trigger_data,json.dumps 序列化)。

### 决策 7:takeover 闸门对系统触发路径的处理

`facade.set_permission_mode` / `resolve_interaction` 被 takeover 闸门保护(`facade.py:287`、`339-351`),系统触发路径若要复用这些控制方法,需要先 `execute_run` 建立 takeover。

**首期取舍**:系统触发 Run 走 `dontAsk`,不期待 HITL 交互,因此**首期不调用** `resolve_interaction`。`set_permission_mode` 通过决策 4 的 `execute_run` 入参注入,绕过 takeover 闸门。

**保留改造空间**:若后续需要"系统触发会话中途被人工接管"的能力,需为系统触发路径放宽 takeover(属 facade 层改造),不在本次范围。

---

## 后果

### 正面影响

- bridge 不从零造入口,工作量从"新建非交互 runtime 路径"降为"抽取 Service API 共享部分 + 替换四个伴随物"。
- Service API blocking 路径的 `dontAsk`、`_iterate_until` 自愈、takeover 等已验证逻辑被触发器复用,降低风险。
- webhook 和 schedule 两个触发源共享同一 `SystemTriggeredSessionService`,避免重复实现。
- permission_mode 走 `dontAsk`,不落回 `bypassPermissions`,满足 bridge 的安全约束。

### 负面影响 / 风险

- **`RuntimeInput` 扩展 `permission_mode` 字段**会触及契约层(`contracts.py`)和 gateway 透传链路(`node_session_gateway.py`),虽是必要扩展但有 contract 改动面,需评估对 Preview/Service API 现有路径的影响。
- **`SystemTriggeredSessionService` 抽取**意味着 Service API 的 `run_blocking`/`_iterate_until` 要重构移动,可能影响已验收的 Service API 链路(`agent-service-api.md` PRD)。需保证抽取后 Service API 行为不变。
- **系统主体用 `account` 类型**:`agent_runtime_resolver.py:89-123` 当前不校验 actor 是否为 owner/admin,语义上没有人阻止一个被禁用的 account_id 被注入。需在系统主体工厂层校验 account 状态。
- **TriggerData 序列化为 `text`** 丢失结构,后续若要做"基于 payload 字段的路由/筛选"会遇到瓶颈。
- **takeover 闸门**首期绕过,但"系统触发会话被人工接管"的能力被推迟。

### 后续动作

1. 本 ADR 进入 PRD 评审前,需先决策"待澄清"项中标记为"进 PRD 前"的三项(系统主体身份选择、`dontAsk` 失败信息落审计、TriggerData 序列化格式)。**已在 PRD §10.4 / §10.5 / §10.6 给出推荐方案,待评审确认**(见 [PRD](../02-PRD/trigger-agent-runtime-bridge.md) §10 评审前决策项)。
2. PRD 阶段需评估决策 4 的 `RuntimeInput.permission_mode` 扩展对 Preview/Service API 现有路径的影响面。
3. TRD 阶段需细化 `SystemTriggeredSessionService` 的抽取边界,确保 Service API 链路行为不变。
4. 与 [agent-permission-hitl-decisions](./agent-permission-hitl-decisions.md) 协调:`dontAsk` 在系统触发场景的语义是否需要在该 ADR 中补充说明。

---

## 关键引用速查（实现时使用）

| 主题 | 位置 |
|---|---|
| Facade 组合根 | `api/services/agent_runtime_composition.py:144-153` |
| Service API 编排层 | `api/services/agent_service_api_service.py:30 / 54-89 / 171-282` |
| Service API 主体工厂 | `api/controllers/service_api/app/completion.py:99-110` |
| 鉴权装饰器(不复用) | `api/controllers/service_api/wraps.py:99-178 / 354-386` |
| Facade 方法 | `api/core/agent_sdk/application/session_runtime/facade.py:122-125 / 223-239 / 252-293 / 295-316 / 339-351` |
| Runtime 契约 | `api/core/agent_sdk/application/session_runtime/contracts.py:11-13 / 16-23 / 25-30 / 64-74` |
| Published identity 解析 | `api/services/agent_runtime_resolver.py:89-123` |
| permission_mode 默认(冲突点) | `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py:274-282` |
| Gateway 透传 | `api/core/agent_sdk/adapters/node_session_gateway.py:158-216` |
| 触发器 stub | `api/services/trigger/webhook_service.py:770-796`、`api/tasks/workflow_schedule_tasks.py:13-15`、`api/tasks/trigger_processing_tasks.py:432-444` |
| 审计模型与写入范式 | `api/models/trigger.py:222-292 / 273 / 469`、`api/tasks/trigger_processing_tasks.py:247-270` |
