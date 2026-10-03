# Trigger → Agent Runtime 桥接 — 接口与数据契约

> 状态: 已确认 | 日期: 2026-10-03

## 关联文档

- PRD: [trigger-agent-runtime-bridge](../02-PRD/trigger-agent-runtime-bridge.md)
- 后端 TRD: [trigger-agent-runtime-bridge-backend](../03-TRD/trigger-agent-runtime-bridge-backend.md)
- 决策记录: [trigger-agent-runtime-bridge-decisions](../10-决策记录/trigger-agent-runtime-bridge-decisions.md)
- 承接触发源: [schedule-trigger-agent](../01-需求池/schedule-trigger-agent.md)、[webhook-trigger-agent](../01-需求池/webhook-trigger-agent.md)
- 复用基础契约: [agent-service-api](./agent-service-api.md)（blocking 消费器与 `dontAsk` 范式本源）

---

## 1. 协议面与定位

本契约不是 HTTP surface。bridge 暴露给触发源的是**进程内 Python 服务契约**，归属与调用者如下：

| 项 | 值 |
|---|---|
| surface | 无 HTTP —— 进程内服务方法 `SystemTriggeredSessionService.run(...)` |
| owner | bridge（本需求，`api/services/system_triggered_session_service.py`） |
| 调用者 | schedule-trigger-agent（Celery task）、webhook-trigger-agent（webhook handler） |
| 前缀 | 无路由前缀；Celery queue `triggered_workflow_dispatcher`（schedule 侧沿用） |
| 认证主体 | 不涉及外部调用方；系统主体由服务端工厂构造（见 §3） |

对接缝的**联合对齐**要求（PRD §5.1.1）：本契约由 bridge 牵头与 schedule-trigger-agent / webhook-trigger-agent 在 PRD 评审时联合确认；bridge 只定义接缝与 stub 替换的签名要求，**不替触发源编写其内部上下文构造逻辑**。

---

## 2. 当前契约基线

本契约横跨「已实现事实」与「目标设计」两类，需严格区分——多数内容尚未落地，是待实现的目标；少数是可直接复用的现状。

### 已实现事实（可复用，不改）

- `AgentSessionRuntimeFacade`（`api/services/agent_runtime_composition.py:144-153`）由无参工厂 `build_agent_session_runtime_facade()` 构造，与 HTTP/API-Key 鉴权完全解耦，返回 `AgentSessionRuntimeFacade`，进程内可直接调用。
- `create_session(request: RuntimeRequest) -> SessionSummary`、`execute_run(request, session_id, runtime_input) -> RuntimeRunExecution`（`api/core/agent_sdk/application/session_runtime/facade.py:122-126 / 223-239`）。
- `RuntimeRequest` / `RuntimePrincipal` / `RuntimeInput` / `RuntimeRole` 冻结契约（`contracts.py:11-74`），均为 `extra="forbid"`。
- `AgentServiceRunError(code, message, status=500)` 及公开失败码集合 `_PUBLIC_FAILURE_MESSAGES`（`api/services/agent_service_api_service.py:22-40`）。
- `WorkflowTriggerLog` 审计模型（`api/models/trigger.py:222-292`），字段齐全（见 §7）。
- `RunExecutionPolicy.blocking()` 工厂（`api/core/agent_sdk/application/contracts.py:37-57`）：打包 `response_mode="blocking"` + `permission_mode="dontAsk"` + `disallowed_tools`（禁用交互工具）。

### 目标设计（本需求交付，尚未落地）

- `SystemTriggeredSessionService` 共享入口 + `TriggerContext` / `TriggerRunResult` 值对象（§4）。
- `RuntimeInput.permission_mode` 扩展透传（§5，**含冲突需澄清，见 §5.2）。
- `AgentServiceRunError.details` 扩展（§6）。
- `WorkflowTriggerLog` 关联字段（§7，**含冲突需扩展，见 §7.2**）。
- 两个 stub 替换签名（§9）。

### 兼容保留项（不改，保护行为不回归）

- Service API blocking 链路在抽取 `SystemTriggeredSessionService` 后**行为不变**，public code/message 等价（PRD §13 验收第 8 条）。
- `RuntimeInput.metadata` / `attachments` 保持 `exclude=True`，bridge 不塞这两字段（§5.1）。
- 默认 permission_mode fallback 行为不变（§5.2）。

---

## 3. 认证与租户边界

### 3.1 系统主体工厂

`_system_runtime_request(app_model, account) -> RuntimeRequest` 构造可信系统主体：

- `actor_type="account"`（`RuntimePrincipal.actor_type` 允许三值 `account`/`end_user`/`service_end_user` 之一，`contracts.py:21`）
- `actor_id=str(account.id)`，`role=RuntimeRole.PUBLISHED`
- `authenticated_app_id=str(app_model.id)`，`tenant_id=app_model.tenant_id`
- account 状态校验：仅 `AccountStatus.ACTIVE` 可注入（`AccountStatus` 五值 `pending/uninitialized/active/banned/closed`，`models/account.py`）；非 ACTIVE → raise `principal_unavailable`，**不降级**（PRD §10.4）

### 3.2 租户身份选择

`_resolve_tenant_owner(session, tenant_id)` 公共辅助：**首期固定租户 owner**，owner 不可用（禁用/不存在）直接返回 `principal_unavailable`，不开放按触发器配置指定 admin（PRD §10.4）。

### 3.3 边界贯穿

`tenant_id` 从 `App.tenant_id` 贯穿到 SessionActor，系统触发会话不被其它租户可见。系统主体的 `authenticated_app_id` / 内部 node / 容器信息由服务端构造，**不接受触发源传入**（PRD §11 安全）。

---

## 4. 核心值对象契约

两个 值对象是 bridge ↔ 触发源的接缝核心，字段名即三方对齐基准。

### 4.1 `TriggerContext`

```python
@dataclass(frozen=True)
class TriggerContext:
    trigger_type: Literal["schedule", "webhook"]
    text: str                          # 业务内容层（已由触发源构造完成，进 Claude）
    metadata: dict[str, Any]           # 触发元数据层（不进 Claude，落 trigger_data）
    session_id: str | None = None      # None = 首次创建；非 None = 复用续跑
    timeout: float                     # 由触发源配置
```

字段语义与责任归属：

| 字段 | 谁构造 | 语义 |
|---|---|---|
| `trigger_type` | 触发源 | `schedule` / `webhook`，映射 `WorkflowTriggerLog.trigger_type` |
| `text` | **触发源** | 业务内容层 → `RuntimeInput.text`；bridge 不替触发源决定其构造 |
| `metadata` | **触发源** | 触发元数据层 → `WorkflowTriggerLog.trigger_data`；不进 Claude |
| `session_id` | 触发源（可选） | `None` 首次创建；非 `None` 复用同一 session 续跑 |
| `timeout` | 触发源 | 总执行超时，不沿用 `APP_MAX_EXECUTION_TIME` |

### 4.2 `TriggerRunResult`

```python
@dataclass(frozen=True)
class TriggerRunResult:
    session_id: str                    # 必填
    run_id: str                        # 必填（同步生成）
    status: str                        # "succeeded" / "failed"
    answer: str                        # 聚合文本
    error: str | None = None           # 失败时写入失败摘要
    elapsed_time: float                # 已执行时长
```

---

## 5. `permission_mode` 契约

### 5.1 `RuntimeInput.permission_mode` 扩展（已取消）

三文档原本计划给 `RuntimeInput`（`contracts.py:64-74`）新增 `permission_mode: str | None = None` 字段。§12 裁决后**此计划取消**——`dontAsk` 不通过 `RuntimeInput.permission_mode` 透传，改由 `RunExecutionPolicy.blocking()` 语义在 SessionActor 内注入（见 §5.2）。

- `RuntimeInput` 保持现状不变；`metadata` / `attachments` 已被 `exclude=True`，bridge **不塞这两个字段**（`facade.execute_run` 会拒绝非空 `attachments`）。

### 5.2 `dontAsk` 的传递链路（已裁决：改按 `RunExecutionPolicy.blocking()` 语义）

三文档（PRD §8/TRD §核心设计/ADR 决策 4）的原始描述是「扩展 `RuntimeInput.permission_mode` 显式注入 `dontAsk`，经 gateway 透传到容器启动 `_resolve_permission_mode`，覆盖默认 `bypassPermissions`」。**代码现状与此链路不符**：

- `_resolve_permission_mode`（`claude_agent_sdk_runtime.py:277-282`）用 `is_available_permission_mode` 校验，其合法集合来自 `SessionPermissionMode` 字面量（`permission_modes.py:18`），而 **`SessionPermissionMode` 不含 `dontAsk`**（`dontAsk` 仅在 SDK 层 `SdkPermissionMode`，`permission_modes.py:14`）。
- 直接把 `"dontAsk"` 传给 `_resolve_permission_mode` 会 raise `ValueError("unsupported permission mode: dontAsk")`。
- `dontAsk` 的真实应用点是 `SessionActor._handle_start_run`（`session_actor.py:452-463`）：当 `RunExecutionPolicy.response_mode == "blocking"`（原文如此拼写）时，SessionActor **原子地**调用 `session.set_permission_mode("dontAsk")` + `set_disallowed_tools`。这是 **run-scoped blocking policy**，不是 launch-time permission_mode。
- 相应的应用层值对象是 `RunExecutionPolicy`（`application/contracts.py:28-57`），其 `blocking()` 工厂已把 `permission_mode="dontAsk"` + `disallowed_tools`（AskUserQuestion/EnterPlanMode/ExitPlanMode/Agent/Task*/Monitor）一并打包。

**契约安定化结论**（已裁决，见 §12 条目 1）：

- bridge 的权限策略语义对齐 `RunExecutionPolicy.blocking()`（`blocking` 触发 `SessionActor` 原子切换到 `dontAsk`），不往 `RuntimeInput.permission_mode` 塞字面量 `"dontAsk"`。
- `RuntimeInput` 不再为 `dontAsk` 扩展 `permission_mode` 字段（§5.1 该字段计划取消）。
- 三文档 §8/决策 4 的链路措辞据此修订；否则实现时要么 `_resolve_permission_mode` 抛错、要么绕过校验，二者都偏离「not bypassPermissions + dontAsk 不等待」的设计意图。

> 裁决记录见 §12 条目 1。

---

## 6. `AgentServiceRunError.details` 扩展契约

扩展失败异常，保留原始 terminal payload 供审计追溯（PRD §10.5）：

```python
class AgentServiceRunError(Exception):
    def __init__(self, code, message, status=500, *, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.details = details or {}   # 原始 terminal payload（code/message/stop_reason/subtype/errors）
```

- `run_blocking`（原文如此）在 raise 前把 failure terminal 的 `event.payload` 传入 `details`。
- 成功路径：`message_end.metadata.stop_reason` 附到返回结构，供 bridge 在 success 也提取被拒信息留痕（覆盖 `dontAsk` 下 SDK 内部 auto-deny 静默成功的情形）。
- **兼容约束**：public `code` 映射不变，Service API blocking 链路 code/message 等价（PRD §13 第 8 条）。

---

## 7. `WorkflowTriggerLog` 写入契约

### 7.1 状态流转与字段

状态流转 `PENDING → RUNNING → SUCCEEDED / FAILED`（`WorkflowTriggerStatus`，`models/enums.py`）。写入范式参考 `trigger_processing_tasks.py:247-270`。

复用字段（已存在，不新增）：`tenant_id/app_id/trigger_type/trigger_data/inputs/outputs/status/error/elapsed_time/celery_task_id/queue_name/retry_count`。

celery 侧由触发源经 `celery_meta` 填入：`celery_task_id` / `queue_name` / `retry_count`。`triggered_at` 由 task 用 `naive_utc_now()` 注入，**不读 `next_run_at`**（PRD §10.6）。

### 7.2 agent 关联字段（已裁决：新增 session_id + run_id）

PRD §11 要求「`WorkflowTriggerLog` 至少记录 … session_id、run_id」，但 `WorkflowTriggerLog` 模型（`models/trigger.py:222-292`）**没有 `session_id` / `run_id` 列**，只有 `workflow_run_id`（`StringUUID` nullable，语义是旧 workflow run id）。

**契约安定化选项**（待 PRD 评审裁决，不在本契约单方决定）：

| 选项 | 描述 | breaking 影响 |
|---|---|---|
| A. 复用 `workflow_run_id` 承载 agent run_id | 零 migration，但语义混淆（旧 workflow 概念复用为 agent run_id），且 `session_id` 仍无落点 | 无列变更；审计投影需做语义映射 |
| B. 新增 `session_id` + `run_id` 两列 | migration 新增列，语义清晰 | 新增 migration；历史行两列为空 |
| C. 全部塞 `trigger_data`（LongText JSON） | 零 migration，但 session_id/run_id 退化为 JSON 字段，弱可见性 | 无列变更；查询需 JSON 提取 |

`trigger_metadata`（LongText，nullable=False，现有列）也可承载映射元数据。**已裁决选 B**（新增 `session_id`/`run_id` 两列，与 agent runtime 语义对齐，`workflow_run_id` 保留兼容旧数据）。此项属 `WorkflowTriggerLog` 的 agent-session 关联扩展，与 §11 的旧 workflow 残留清理不同——后者是删 `node_id`，此处是加 agent 关联列。

> 裁决记录见 §12 条目 2。

### 7.3 失败路径 error 写入

- 失败：捕获 `AgentServiceRunError`，把 `details`（含原始 terminal payload）序列化写入 `error` 字段。
- 成功但被拒：`stop_reason` 序列化写入 `error` 字段（均可空洞留痕）。
- `error` 为 LongText（`trigger.py:279`），写入前 `json.dumps`。

---

## 8. `TriggerData` 分层映射契约

分两层，序列化统一 `json.dumps`（对齐 `WorkflowTriggerLog` LongText JSON 约定）：

| 层 | 去向 | 内容 |
|---|---|---|
| 业务内容层 | `RuntimeInput.text` | webhook body（由 webhook-trigger-agent 决定预处理）；schedule 由 trigger-agent 决定（可能空或预置提示词） |
| 触发元数据层 | `WorkflowTriggerLog.trigger_data` | webhook：headers/URL/接收时间；schedule：`schedule_id`/`cron_expression`/`timezone`/`triggered_at` |

- bridge 只定义两层映射契约，**不替触发源决定 `text` 构造**（PRD §10.6）。
- 一致性约束：同一 `WorkflowTriggerLog` 行的 `trigger_data` 与 `inputs` 应反映同一次触发（PRD §10.6 风险项）。
- `metadata` 字段不进 Claude（`RuntimeInput.metadata` 保持 `exclude=True`）。

---

## 9. stub 替换签名契约

bridge 只定义替换后的签名要求，**stub 体内上下文构造归各触发源**。

### 9.1 `run_schedule_trigger`（schedule 侧）

```python
@shared_task(queue="triggered_workflow_dispatcher")
def run_schedule_trigger(schedule_id: str) -> None:
    # 触发源负责: 反查 WorkflowSchedulePlan → 查 App → 查 owner → 构造 TriggerContext
    # 调用: service.run(app_model, owner, trigger_context, celery_meta=...)
    ...
```

- queue 名沿用 `triggered_workflow_dispatcher`（当前 stub `workflow_schedule_tasks.py:10-15`）。
- 入参仅 `schedule_id: str`。**owner 权威来源**：`WorkflowSchedulePlan` **没有 `created_by`/owner 字段**（仅 `id/app_id/node_id/tenant_id/cron_expression/timezone/next_run_at/created_at/updated_at`），必须二次反查——`plan.app_id → App → tenant_account_joins.role==OWNER` 取 account_id（参照 `AccountService.has_roles` / `get_user_role`，`account_service.py:1641-1658`）。`App.created_by` **不可当 owner**（`nullable=True`，语义是应用创建者）。
- **task 绑定形式**：当前 stub 是非绑定 `def run_schedule_trigger(schedule_id: str)`，拿不到 `self.request`。要填 `celery_meta`（task_id/queue/retries），需改绑定 `def run_schedule_trigger(self, schedule_id: str)`，从 `self.request.id` / `self.request.retries` / `self.request.delivery_info["routing_key"]` 取值。

### 9.2 `trigger_workflow_execution`（webhook 侧）

```python
@classmethod
def trigger_workflow_execution(cls, webhook_trigger, webhook_data) -> None:
    # 注意: 删去旧签名里的 workflow 死参数
    # 触发源负责: 反查 webhook_trigger → 查 App → 查 owner → 构造 TriggerContext
    # 调用: service.run(app_model, owner, trigger_context, celery_meta=...)
    ...
```

- 删去旧签名 `workflow: Workflow` 死参数（当前 stub `webhook_service.py:787-796`）。
- `webhook_data` 是 `RawWebhookDataDict`（`method/headers/query_params/body/files`，`webhook_service.py:48-53`）已校验。
- `workflow_trigger.created_by` 即 account id，`app_id` 即目标 agent 的 app；可直接构造系统主体（§3.1）。

### 9.3 同步 vs 异步（webhook 侧，触发源定）

当前 controller `webhook.py:73` 同步调 `trigger_workflow_execution`。改为 Celery 异步派发（202 + 重试）还是保持同步，由 **webhook-trigger-agent TRD 决定**，bridge 不强制（PRD §5.1.1 / TRD §触发源接线）。

---

## 10. 错误契约

bridge 是内部服务，错误以**稳定语义**表述，不映射 HTTP 状态码（PRD §9）。统一抛 `AgentServiceRunError(code, message, *, details)`，`code` 复用既有公开失败码集合（`agent_service_api_service.py:35-40`）：

| 场景 | code / 语义 |
|---|---|
| 系统主体 account 不可用（禁用/不存在） | `principal_unavailable`（PRD §10.4） |
| App 未发布或不处于可触发状态 | `app_unavailable` |
| 租户状态异常 | `tenant_unavailable` |
| Runtime 初始化中/维护/不可用 | `runtime_unavailable` |
| `dontAsk` 下工具未授权 | `permission_denied`（不等待） |
| 总执行超时 | `run_timeout`（504，定向停止该 Run，`AgentServiceRunTimeoutError` 现有） |
| 同 Session 已有活跃系统触发 Run | `session_busy`（首期串行，PRD §10.1） |
| Runtime/容器中途丢失 | `error terminal`（记 trigger_log） |

**重试语义**：会话层异常（Runtime/容器丢失）转化为 Celery 可重试错误；会话内业务失败（`permission_denied`/`run_timeout`）**不触发重试**（PRD §10.2）。

---

## 11. 数据契约：旧 workflow 残留清理（C 类共同边界）

### 11.1 删除项

| 位置 | 处置 |
|---|---|
| `models/trigger.py` `WorkflowSchedulePlan.node_id` + `uniq_app_node` | drop |
| `models/trigger.py` `WorkflowWebhookTrigger.node_id` + `uniq_node` | drop（唯一性改由 `uniq_webhook_id` 保证） |
| `WorkflowSchedulePlanDict` / `to_dict` | 移除 `node_id` |
| `schedule_service.py:51,86,178,195,233,252` | 删 `node_id` 注入/赋值/提取 |
| `workflow_schedule_task.py:64-86` `_fetch_due_schedules` | join 改为按 `app_id` |
| `webhook_service.py:127,163,858-865` | `sync_webhook_relationships` 纯 `webhook_id`/`app_id` 路由 |
| `controllers/trigger/webhook.py:38,73,116,121` | `trigger_workflow_execution` 删 `workflow`；debug pool key 改用 `webhook_id` |

### 11.2 Migration

新增 drop migration：删 `workflow_schedule_plans.node_id` + `uniq_app_node`、`workflow_webhook_triggers.node_id` + `uniq_node`。原建表 migration 不回改。

### 11.3 不在清理范围

`AppTrigger.node_id`（另一表，前端启用/禁用映射在用）、`WorkflowTriggerLog.root_node_id`（审计字段）、其他表 `node_id`（knowledge-base `start_node_id` 等）。

> C 类清理属三方共同边界，PRD 评审时与两触发源联合对齐后推进（PRD §5.1.1）。

---

## 12. 开放问题 → 已裁决

三方责任人归位（bridge/schedule/webhook 同为本人），三条开放问题已落拍：

1. **`dontAsk` 传递链路**（§5.2）— **已裁决**：改按 `RunExecutionPolicy.blocking()` 语义。`dontAsk` 由 SessionActor blocking-run 原子切换（`_handle_start_run` → `session.set_permission_mode("dontAsk")`），**不**往 `RuntimeInput.permission_mode` 塞字面量 `"dontAsk"`（`SessionPermissionMode` 不含它，塞了会在 `_resolve_permission_mode` 抛 `ValueError`）。bridge 复用 `RunExecutionPolicy.blocking()` 现有语义；`RuntimeInput` 不再为了 `dontAsk` 而扩展（取消 §5.1 的 `permission_mode` 字段计划）。

2. **`WorkflowTriggerLog` 关联字段**（§7.2）— **已裁决**：**新增 `session_id` + `run_id` 两列**（选项 B），`workflow_run_id` 保留兼容旧数据（旧 workflow 概念，属 §11.3 清理边界，不承载 agent run id）。新 migration 落地。

3. **接缝对齐**（PRD §5.1.1 / §13 第 11 条）— **已裁决**：责任人同为本人，按自审执行，进实现时不必等外部反馈。`TriggerContext`/`TriggerRunResult` 字段、stub 签名、`_resolve_tenant_owner`、timeout 配置点倾向已给；`schedule` 侧 owner 权威来源确认为 `tenant_account_joins.role==OWNER`（plan 无 `created_by`，二次反查，见 §9.1 修订）。

> 三者责任归属已沉淀到项目 memory：[[project-trigger-bridge-ownership]]。

---

## 13. 验证矩阵

按依赖方向分层验证（对齐 TRD §验证方式）：

1. 值对象构造与校验：`_system_runtime_request` account 禁用 → `principal_unavailable`。
2. `permission_mode` 透传（视 §5.2 裁定）：`None` 时 fallback 行为不变（回归保护）；确认 `dontAsk` 注入路径按裁定实现。
3. `AgentServiceRunError.details`：failure terminal payload 完整保留；success `stop_reason` 提取。
4. blocking 消费抽取等价（Service API 既有用例回放）。
5. `WorkflowTriggerLog` 写入：成功/失败两路，状态流转与字段完整性；关联字段按 §7.2 裁定。
6. stub 替换：`run_schedule_trigger` / `trigger_workflow_execution` 调用共享服务，`NotImplementedError` 消除。
7. 回归：Service API blocking 全绿；plugin stub 未误改。
8. `dontAsk` 实测：系统触发 Run 危险工具被拒，`WorkflowTriggerLog.error` 含被拒信息，无 `bypassPermissions`。