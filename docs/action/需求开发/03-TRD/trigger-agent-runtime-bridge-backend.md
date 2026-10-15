# Trigger → Agent Runtime 桥接 — 后端 TRD

> 状态: 已完成 | 日期: 2026-10-04 | 核对: 2026-10-14

## 关联文档

- PRD: [trigger-agent-runtime-bridge](../02-PRD/trigger-agent-runtime-bridge.md)
- 决策记录: [trigger-agent-runtime-bridge-decisions](../10-决策记录/trigger-agent-runtime-bridge-decisions.md)
- 复用基础 TRD: [agent-service-api-backend](./agent-service-api-backend.md)
- 复用基础 ADR: [agent-service-api-decisions](../10-决策记录/agent-service-api-decisions.md)（决策 4 共享内核 · 决策 6 `dontAsk` 范式）
- 接口契约: [trigger-agent-runtime-bridge](./trigger-agent-runtime-bridge.md)（`05-接口与数据契约/`）
- 任务拆解: [trigger-agent-runtime-bridge](../07-任务拆解与排期/trigger-agent-runtime-bridge.md)

## 概述

在 `AgentServiceApiService` 之上抽取不含 HTTP 鉴权的纯执行入口 `SystemTriggeredSessionService`，承担系统主体构造、`dontAsk` 语义注入（经 `RunExecutionPolicy.blocking()`）、`WorkflowTriggerLog` 审计写入、`TriggerData` 分层映射、blocking 消费五项职责。Service API blocking 链路改为调用该共享服务，行为不变。schedule/webhook 两个触发源 stub 改为进程内调用同一共享服务。

本 TRD 仅覆盖后端（`api/`），无前端、无独立基础设施。

## 模块结构

新增/修改文件：

| 文件 | 类型 | 职责 |
|---|---|---|
| `api/services/system_triggered_session_service.py` | 新增 | 共享启动服务（系统主体工厂 + blocking 消费 + 审计写入 + 映射） |
| `api/services/agent_service_api_service.py` | 修改 | `run_blocking` / `execute` / `_iterate_until` 抽到共享服务，本类改为调用；`AgentServiceRunError` 增 `details` 字段 |
| `api/models/trigger.py` | 修改 | `WorkflowTriggerLog` 新增 `session_id` + `run_id` 两列（migration，接口契约 §7.2 已裁决） |
| `api/tasks/workflow_schedule_tasks.py` | 修改 | stub 替换为调用 `SystemTriggeredSessionService` |
| `api/services/trigger/webhook_service.py` | 修改 | `trigger_workflow_execution` stub 替换为调用 `SystemTriggeredSessionService` |
| `api/tasks/trigger_processing_tasks.py` | 不动 | plugin stub 本次不接入 |

## 核心设计

### `SystemTriggeredSessionService`

```python
class SystemTriggeredSessionService:
    def __init__(self, *, facade: AgentSessionRuntimeFacade, clock=time.monotonic): ...

    def run(
        self,
        app_model: App,
        account: Account,
        trigger_context: TriggerContext,
        *,
        timeout: float,
        celery_meta: CeleryMeta | None = None,
    ) -> TriggerRunResult:
        """系统事件 → Agent Session 的一次执行。"""
```

五个职责对应五个内部方法：

1. **系统主体构造** `_system_runtime_request(app_model, account) -> RuntimeRequest`
   - `actor_type="account"`，`actor_id=str(account.id)`，`role=RuntimeRole.PUBLISHED`
   - `authenticated_app_id=str(app_model.id)`，`tenant_id=app_model.tenant_id`
   - 校验 `account.status`，禁用/不存在 → raise `principal_unavailable`（PRD §10.4）

2. **`dontAsk` 语义注入**（经 `RunExecutionPolicy.blocking()`，接口契约 §5.2 已裁决）
   - `RuntimeInput` **不扩展** `permission_mode` 字段（原方案已取消，`SessionPermissionMode` 不含 `dontAsk`，塞字面量会在 `_resolve_permission_mode` 抛 `ValueError`）
   - bridge 复用 `RunExecutionPolicy.blocking()`（`application/contracts.py:37-57`）：`response_mode="blocking"` + `permission_mode="dontAsk"` + `disallowed_tools`（禁用交互工具）打包
   - `SessionActor._handle_start_run`（`session_actor.py:452-463`）在 `response_mode=="blocking"` 时原子调用 `session.set_permission_mode("dontAsk")` + `set_disallowed_tools`，**不**走 `RuntimeInput` 透传

3. **`TriggerData` 分层映射** `_map_trigger_data(trigger_context) -> tuple[str, dict]`
   - 业务内容层 → `text`（webhook body；schedule 由触发源决定）
   - 触发元数据层 → `dict`（schedule_id/cron/timezone/triggered_at；webhook headers/URL/接收时间）
   - `triggered_at` 由 task 用 `naive_utc_now()` 注入

4. **blocking 消费**（从 `AgentServiceApiService._iterate_until` 抽取共享）
   - 复用 Run 级语义：同步 `run_id`、注册订阅、消费到 terminal、单 terminal、超时定向 Stop
   - 不依赖 SSE 订阅者

5. **`WorkflowTriggerLog` 写入** `_write_trigger_log(...)`
   - 状态流转 `PENDING` → `RUNNING` → `SUCCEEDED` / `FAILED`
   - 失败路径：捕获 `AgentServiceRunError`，把 `details`（含原始 terminal payload）+ 成功路径 `stop_reason` 序列化写入 `error` 字段（PRD §10.5）
   - `celery_task_id`/`queue_name`/`retry_count` 由触发源经 `celery_meta` 填入
   - 写入范式参考 `trigger_processing_tasks.py:247-270`

### `AgentServiceRunError.details` 扩展

```python
class AgentServiceRunError(Exception):
    def __init__(self, code, message, status=500, *, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.details = details or {}  # 原始 terminal payload（code/message/stop_reason/subtype/errors）
```

`run_blocking` 在 raise 前把 terminal `event.payload` 传入 `details`；`message_end` 成功路径把 `metadata`（含 `stop_reason`）一并附到返回结构，供 bridge 在 success 也提取留痕。

### `dontAsk` 注入链路（已裁决，接口契约 §5.2）

原「`RuntimeInput.permission_mode` 透传链路」方案已取消：`SessionPermissionMode` 不含 `dontAsk`，无法经 `_resolve_permission_mode` 注入。实际链路为：

```text
RunExecutionPolicy.blocking() 打包 (response_mode="blocking", permission_mode="dontAsk", disallowed_tools)
  → SessionActor._handle_start_run 判定 response_mode=="blocking"
  → session.set_permission_mode("dontAsk") + session.set_disallowed_tools(...)  原子切换，run 作用域
```

`dontAsk` 不进入 `RuntimeInput`、不经过 gateway 透传。Preview/Service API 现有路径不受影响（未被 touch）。

### `TriggerContext` / `TriggerRunResult` 值对象

```python
@dataclass(frozen=True)
class TriggerContext:
    trigger_type: Literal["schedule", "webhook"]
    text: str                          # 业务内容层（已由触发源构造完成）
    metadata: dict[str, Any]           # 触发元数据层（不进 Claude）
    session_id: str | None = None      # None 表示首次创建
    timeout: float = ...               # 由触发源配置

@dataclass(frozen=True)
class TriggerRunResult:
    session_id: str
    run_id: str
    status: str                        # succeeded / failed
    answer: str                        # 聚合文本
    error: str | None = None
    elapsed_time: float = ...
```

### 触发源接线

bridge 只定义**接缝契约**与**stub 替换后的签名要求**;stub 体内的上下文构造(反查 plan/webhook、查 App/owner、拼 `text`/`metadata`)由各触发源 TRD 自行设计,bridge 不替触发源编写。

> 设计依据见 PRD §5.1.1「接口层与触发源一起设计,实现层分开做」。

#### bridge 单方定义的接缝契约

- `TriggerContext` / `TriggerRunResult` 值对象字段与语义(见上节「`TriggerContext` / `TriggerRunResult` 值对象」)
- `build_system_triggered_session_service()` 工厂函数签名
- `_resolve_tenant_owner(session, tenant_id)` 公共辅助:固定租户 owner,禁用即拒(PRD §10.4)。owner 权威来源:`WorkflowSchedulePlan` **无 `created_by`** 字段,需 `plan.app_id → App → tenant_account_joins.role==OWNER` 二次反查(参照 `AccountService.has_roles`/`get_user_role`,`account_service.py:1641-1658`);`App.created_by`(`nullable=True`,语义是应用创建者)**不可当 owner**(接口契约 §9.1 已裁决)
- `_schedule_timeout()` / `_webhook_timeout()` 配置点约定:timeout 由触发源侧决定,bridge 不沿用 `APP_MAX_EXECUTION_TIME`

#### stub 替换的签名要求

两个 stub 替换后**必须**满足以下签名,其内部实现归各触发源:

```python
# schedule 侧
@shared_task(queue="triggered_workflow_dispatcher")
def run_schedule_trigger(schedule_id: str) -> None:
    # 触发源负责:反查 WorkflowSchedulePlan → 查 App → 二次反查 owner(tenant_account_joins.role==OWNER) → 构造 TriggerContext
    # 调用:service.run(app_model, owner, trigger_context, celery_meta=...)
    ...

# webhook 侧
@classmethod
def trigger_workflow_execution(cls, webhook_trigger, webhook_data) -> None:
    # 注意:删去旧签名里的 workflow 死参数
    # 触发源负责:反查 webhook_trigger → 查 App → 查 owner → 构造 TriggerContext
    # 调用:service.run(app_model, owner, trigger_context, celery_meta=...)
    ...
```

**同步 vs 异步选择**(webhook 侧):当前 controller `webhook.py:73` 同步调 `trigger_workflow_execution`。改为 Celery 异步派发(controller 快速返回 202,沿用 `generate_webhook_response` 现有响应;重试由 Celery 承担,对齐 §10.2)还是保持同步,由 **webhook-trigger-agent TRD 决定**;bridge 不强制。这一取舍涉及 webhook 调用方语义,不应由 bridge 单方面定。

#### 接缝对齐机制

- 接缝契约由 bridge 牵头,在 PRD 评审时与 schedule-trigger-agent / webhook-trigger-agent 两个需求**联合对齐**。
- bridge 落地后,两个触发源按对接的 `TriggerContext` 契约各自实现内部功能。
- 旧 workflow 残留清理(见下节)是三者**共同边界**,需协同定方案,不由 bridge 单方推进。


`WorkflowSchedulePlan.node_id`、`WorkflowWebhookTrigger.node_id`、`trigger_workflow_execution(..., workflow)` 三处是旧 workflow 概念残留。调研证实它们在 Agent 模式下已无运行时语义:

- `WorkflowSchedulePlan.node_id`:仅被 `schedule_service.py:51,86,178,195,233,252` 的内部互引用访问,无 controller/event 调用者;`schedule/workflow_schedule_task.py:71` 用它做 join,但链路最终落到 `run_schedule_trigger` 的 `NotImplementedError` 本就要重写。
- `WorkflowWebhookTrigger.node_id`:依赖 `workflow.walk_nodes(TRIGGER_WEBHOOK_NODE_TYPE)` 节点发现,但 `api/core/trigger/constants.py:7-10` 已把 `TRIGGER_WEBHOOK_NODE_TYPE = ""` 置空,`walk_nodes("")` 匹配不到任何节点,`MAX_WEBHOOK_NODES_PER_WORKFLOW` 校验永不触发;`sync_webhook_relationships` 唯一调用者 `sync_webhook_when_app_created.py:22` 首行 `if app.mode != AppMode.WORKFLOW: return` 直接跳过。
- `trigger_workflow_execution` 的 `workflow` 参数:函数体在 `raise NotImplementedError` 之前**一行都没使用 `workflow`**,纯死参数。

策略:**重写两条触发链路时顺带清理**,不单独发"删字段"变更。

删除项:

| 位置 | 处置 |
|---|---|
| `models/trigger.py` `WorkflowSchedulePlan.node_id` 列 + `uniq_app_node` 约束 | drop |
| `models/trigger.py` `WorkflowWebhookTrigger.node_id` 列 + `uniq_node` 约束 | drop(唯一性改由 `webhook_id` 保证) |
| `models/trigger.py` `WorkflowSchedulePlanDict` / `to_dict` | 移除 `node_id` 字段 |
| `services/trigger/schedule_service.py:51,86,178,195,233,252` | 删 `node_id` 注入/赋值/提取 |
| `schedule/workflow_schedule_task.py:64-86` `_fetch_due_schedules` | join 改为按 `app_id`,不再读 `node_id` |
| `services/trigger/webhook_service.py:127,163,858-865` | 重写 `sync_webhook_relationships` 与 `get_webhook_trigger_and_workflow` 链路为纯 `webhook_id`/`app_id` 路由 |
| `controllers/trigger/webhook.py:38,73,116,121` | `trigger_workflow_execution` 删 `workflow` 参数;debug pool key 改用 `webhook_id` |

**不在本次清理范围**:`AppTrigger.node_id`(另一表,旧 trigger 管理系统,牵扯前端启用/禁用映射)、`WorkflowTriggerLog.root_node_id`(审计字段)、其他表的 `node_id`(knowledge-base `start_node_id` 等)。

**Migration**:新增一个 drop migration,删 `workflow_schedule_plans.node_id` 列 + `uniq_app_node` 约束、`workflow_webhook_triggers.node_id` 列 + `uniq_node` 约束。原建表 migration `2025_10_30_1518-669ffd70119c_introduce_trigger.py` 不回改。



## 修改清单

按 PRD §5.1.1 三方责任划分归类:

### A. bridge 自身实现(本需求交付)

| 文件 | 变更 | 原因 |
|---|---|---|
| `services/system_triggered_session_service.py` | 新增 `SystemTriggeredSessionService`、`TriggerContext`、`TriggerRunResult`、`_system_runtime_request`、`_resolve_tenant_owner`、`build_system_triggered_session_service` | bridge 共享入口(ADR 决策 2/3) |
| `services/agent_service_api_service.py` | `run_blocking`/`execute`/`_iterate_until` 抽到共享服务;`AgentServiceRunError` 增 `details` | 复用避免重复实现;保留失败细节(ADR 决策 2/4 · PRD §10.5) |
| `models/trigger.py` | `WorkflowTriggerLog` 新增 `session_id` + `run_id` 两列 | agent session 关联,接口契约 §7.2 已裁决选项 B,`workflow_run_id` 保留兼容 |
| `migrations/versions/` | 新增 migration,`workflow_trigger_logs` 加 `session_id`/`run_id` 列 | 承载 agent 关联字段 |

### B. 触发源 TRD 承接(不在本需求实现,需对齐接缝)

| 文件 | 变更 | 归属 |
|---|---|---|
| `tasks/workflow_schedule_tasks.py` | `run_schedule_trigger` task 体实现:反查 plan → 查 App/owner → 构造 `TriggerContext` → 调 `service.run` | schedule-trigger-agent |
| `services/trigger/webhook_service.py` | `trigger_workflow_execution` 实现:反查 webhook_trigger → 查 App/owner → 构造 `TriggerContext` → 调 `service.run` | webhook-trigger-agent |
| 同步 vs 异步选择(webhook controller)| 改 Celery 异步派发还是保持同步 | webhook-trigger-agent TRD 定 |

本 TRD 只对这些文件提出**接缝签名要求**(见「触发源接线」节),不实现其内部逻辑。

### C. 三方共同边界(本需求牵头,协同定方案)

旧 workflow 残留清理横跨 bridge 与两个触发源,由 bridge 牵头与两触发源需求协同定方案:

| 文件 | 变更 | 说明 |
|---|---|---|
| `models/trigger.py` | drop `WorkflowSchedulePlan.node_id` 列 + `uniq_app_node` 约束、`WorkflowWebhookTrigger.node_id` 列 + `uniq_node` 约束;`WorkflowSchedulePlanDict`/`to_dict` 移除 `node_id` | 旧 workflow 残留 |
| `services/trigger/schedule_service.py` | 删 `node_id` 注入/赋值/提取 | 与 schedule-trigger-agent 协同 |
| `schedule/workflow_schedule_task.py` | `_fetch_due_schedules` join 改为按 `app_id` | 与 schedule-trigger-agent 协同 |
| `services/trigger/webhook_service.py` | `sync_webhook_relationships` 与 `get_webhook_trigger_and_workflow` 链路按 `webhook_id`/`app_id` 重写 | 与 webhook-trigger-agent 协同 |
| `controllers/trigger/webhook.py` | `trigger_workflow_execution` 删 `workflow` 死参数;debug pool key 改用 `webhook_id` | 与 webhook-trigger-agent 协同 |
| `migrations/versions/` | 新增 drop migration | drop 上述列与约束 |
| `models/trigger.py`(`WorkflowTriggerLog` schema) | 不改 | 复用现有审计模型(ADR 决策 5) |

**不在本次清理范围**:`AppTrigger.node_id`、`WorkflowTriggerLog.root_node_id`、其他表 `node_id`。

> C 类清理在 PRD 评审时与两触发源需求**联合对齐**后推进,不由 bridge 单方落地。


## 配置变更

无新增环境变量。超时由触发源配置：

- schedule: `WorkflowSchedulePlan` 上的 timeout 字段（由 schedule-trigger-agent 需求定义）
- webhook: webhook 配置上的 timeout（由 webhook-trigger-agent 需求定义）

bridge 自身不引入全局 timeout 环境变量——不沿用 `APP_MAX_EXECUTION_TIME`（PRD §8）。

## 验证方式

按依赖方向分层 TDD：

1. **值对象**：`TriggerContext` / `TriggerRunResult` / `_system_runtime_request` 构造与校验（account 禁用 → `principal_unavailable`）。
2. **`dontAsk` 注入**：确认 `RunExecutionPolicy.blocking()` 在系统触发 Run 下触发 SessionActor 原子切换 `dontAsk`，危险工具被拒；Preview/Service API 现有路径不回归。
3. **`AgentServiceRunError.details`**：failure terminal payload 完整保留；success `stop_reason` 提取。
4. **blocking 消费抽取**：`SystemTriggeredSessionService.run` 行为等价于原 `AgentServiceApiService.run_blocking`（用 Service API 既有验收用例回放）。
5. **`WorkflowTriggerLog` 写入**：成功/失败两条路径，状态流转与字段完整性。
6. **stub 替换**：`run_schedule_trigger` 与 `trigger_workflow_execution` 调用共享服务，`NotImplementedError` 消除。
7. **回归**：Service API blocking 用例全绿；plugin stub 未误改。
8. **`dontAsk` 实测**：系统触发 Run 下危险工具被拒，`WorkflowTriggerLog.error` 含被拒信息，无 `bypassPermissions`。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| `_iterate_until` 抽取改变 Service API blocking 行为 | 已验收链路回归 | 用 Service API 既有用例回放比对；保持 public code/message 等价 |
| `dontAsk` 注入方式（`RunExecutionPolicy.blocking()` 语义） | 系统触发 Run 的权限边界依赖该语义 | 复用已验证的 blocking policy，不引入 contract 改动；增加系统触发 `dontAsk` 实测用例 |
| 系统主体 account 被禁用仍被注入 | 不可信主体启动会话 | `_system_runtime_request` 校验 `account.status`，禁用即拒 |
| `dontAsk` 下 SDK 内 auto-deny 静默成功 | 被拒工具无审计记录 | 成功路径提取 `stop_reason`，写 `WorkflowTriggerLog.error` |
| blocking 消费无 SSE 订阅者时资源占用 | 长跑会话内存累积 | 有界 Run queue；终态/异常路径释放订阅与限流槽 |
| schedule/webhook 高密度触发 | 多 Session 并发压力 | 同 Session 串行；跨来源限流由触发源侧承担（PRD §10.1） |
| `triggered_at` 误用 `next_run_at` | 审计时间偏差 | task 运行时用 `naive_utc_now()` 注入，不读 `next_run_at` |
| drop `node_id` 列影响既有数据/前端枚举 | 历史 schedule/webhook 记录失效、前端映射报错 | 仅删 `WorkflowSchedulePlan`/`WorkflowWebhookTrigger` 两表字段；不动 `AppTrigger.node_id`（另一表，前端在用）；migration 提供回滚；前端 trigger-card 读写不依赖这两个字段 |
