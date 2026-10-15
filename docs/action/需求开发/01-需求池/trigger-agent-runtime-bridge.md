# Trigger → Agent Runtime 桥接（事件触发 Agent Session 的统一底座）

> 状态: 已完成 | 日期: 2026-10-04 | 核对: 2026-10-14

## 关联文档

- 总体规划: [roadmap](../00-总体规划/roadmap.md)（第二期之后 · 运行分区能力扩展）
- 目标形态: [modules-runtime](../../目标形态/modules-runtime.md)（运行分区 · 会话启动与自动调度）
- 债务来源: [post-deletion-debt](./post-deletion-debt.md)（trigger 执行链「管理层 preserve、执行层 stub」的退出条件）
- 依赖前置: 完整 Session 管理（列表/删除/TTL 等，待在 app-runtime 下重新立项；最小多轮 + resume 已由迁移主线落地）、[agent-config-injection](./agent-config-injection.md)（容器按 agent 配置运行）
- 承接触发源: [schedule-trigger-agent](./schedule-trigger-agent.md)（定时触发）、[webhook-trigger-agent](./webhook-trigger-agent.md)（入站 webhook 触发）
- PRD: [trigger-agent-runtime-bridge](../02-PRD/trigger-agent-runtime-bridge.md)
- TRD: [trigger-agent-runtime-bridge-backend](../03-TRD/trigger-agent-runtime-bridge-backend.md)
- 任务拆解: [trigger-agent-runtime-bridge](../07-任务拆解与排期/trigger-agent-runtime-bridge.md)（A–E 已落地）
- 测试验收: [trigger-agent-runtime-bridge](../08-测试验收/trigger-agent-runtime-bridge.md)

---

## 一句话

提供一个**非交互式、由系统事件启动 Claude Agent Session** 的统一入口——把「定时任务到期」「外部 webhook 打入」这类**没有前端用户在场**的触发，转成一次受控的、可审计的、租户隔离的 Agent 会话执行；这是 schedule 触发和 webhook 触发共同缺失的那块地基。

## 优先级

**P1（第二期之后）**——不是删旧链的硬前置，但 schedule 与 webhook 两个能力都**只差这一块**才能落地。先抽这层共享底座，再分别挂两个触发源，避免在两个需求里各写一遍「怎么启动一个无人值守的 agent 会话」。

## 背景（实证）

### 现状：管理层与数据模型都在，执行层被统一 stub 掐断

阶段 B 债务审计对 trigger 执行链的决策是「管理层 preserve、执行层 stub with 退出条件」。实证两处 stub 的退出条件几乎是同一句话，指向同一块缺失能力：

- 定时侧 `api/tasks/workflow_schedule_tasks.py:15`：`run_schedule_trigger` 直接 `raise NotImplementedError`，注释退出条件 "AgentForge runtime supports scheduled agent execution"。
- webhook 侧 `api/services/trigger/webhook_service.py:796`：`trigger_workflow_execution` 直接 `raise NotImplementedError`，注释退出条件 "AgentForge runtime supports webhook-triggered agent execution"。

### 现状：两个触发源共享同一套 trigger 数据模型

`api/models/trigger.py` 中 `AppTriggerType` 枚举统一管 `webhook / schedule / plugin` 三类（`AppTrigger.trigger_type` :469、`WorkflowTriggerLog.trigger_type` :273）。`AppTrigger`（触发器开关）、`WorkflowTriggerLog`（执行日志）为两个触发源共用；`WorkflowSchedulePlan`、`WorkflowWebhookTrigger` 分别是各自的专属计划/配置表。也就是说「触发日志、触发器状态、租户归属」本就是共享抽象，不该被拆到两个需求里各自实现。

### 现状：现有会话入口是「前端用户发起」，没有「系统事件发起」

第一期 SDK Client 迁移做的是「用户在前端发起会话」链路（Console / Service API SSE 订阅）。schedule/webhook 需要的是相反方向——**系统在没有前端用户、没有 SSE 订阅者的情况下**启动一次会话并把结果落库/审计。这个入口当前不存在，是本需求的主体。

## 范围（待 PRD 收敛）

**做（本次目标）**：

- **事件触发的会话启动入口**：一个不依赖前端交互、不等待 HITL、由系统身份发起的 Agent Session 启动路径（对应目标形态「非交互模式」）。
- **触发执行的记录与审计（简单方案）**：复用 `WorkflowTriggerLog`（trigger_type / trigger_data / inputs / outputs / status / error / elapsed_time / celery_task_id / retry_count）记录每次事件触发的会话执行。**审计按简单做**（2026-09-01 决策）——只落一条**执行摘要**：谁在何时被何种 trigger 触发、关联会话 id、成功/失败/错误、耗时；**不**做完整消息流留存、独立审计投影表、脱敏管线、可配置保留期等重活。粒度对齐 persistence 路线「审计摘要允许有损」的定调。保留期先用一个**固定 TTL**（具体值 PRD 定），到期随会话生命周期清理，不单独建保留策略引擎。
- **租户身份与边界**：以租户 owner/admin 身份执行（目标形态 `ScheduleService.get_tenant_owner()` 的定位），会话归属 `tenant_id` 贯穿；无前端用户时的凭证解析与 permission 上限取值规则。
- **触发数据 → 会话输入的契约**：定义 `TriggerData`（schedule 的定时上下文 / webhook 的入站 payload）如何映射为一次会话的输入，供两个触发源复用。

**交给 TRD 探索决定**：

- 会话启动如何接入 app-runtime（Console API → Node Agent → 容器 Runner）：新增系统触发专用非交互入口，还是复用 preview 会话链路；与第二期 Session 持久化（容器内本地文件 Session + 同节点 resume）如何衔接。
- 无 SSE 订阅者时，流式事件的落库与（可选）回放策略。
- 事件触发会话的 permission_mode 取值——非交互不等待 HITL，但也不能默认 `bypassPermissions`（参见 config-injection 已确认的安全洞）。

**明确不做（本次）**：

- 具体触发源的接线（定时 poller 注册、webhook 入站鉴权/解析）——分别由 [schedule-trigger-agent](./schedule-trigger-agent.md) 和 [webhook-trigger-agent](./webhook-trigger-agent.md) 承接。
- plugin 触发类型（`AppTriggerType.plugin`）——本次不含。
- 出站 webhook 通知——不属于本底座。

## 退出条件

- 存在一个可被 schedule 和 webhook 复用的「系统事件 → Agent Session」启动入口，会话以正确租户身份执行、归属 `tenant_id`、不被其它租户可见。
- 每次事件触发的会话执行有 `WorkflowTriggerLog` 记录（成功/失败/错误/耗时可查）。
- `TriggerData → 会话输入` 契约有定义，两个触发源据此对接。
- 非交互会话的 permission 取值与凭证解析规则有 ADR，未落回 `bypassPermissions`。

## 依赖与时序（重要）

- **持久化地基已具备**：最小多轮 Session + 同节点容器重建后 resume 已在第一期 SDK Client 迁移（app-runtime 容器化方案）中落地并核心链路 E2E 验证——session 走容器内本地文件、App 绑定节点。本底座**不**再等它——它需要的"会话能持久化 + 能 resume"已经有了。
- **真正待补的是无人值守会话的留证**：普通会话有用户在场，事件触发是无人值守，跑完必须能追溯。这块走**简单审计方案**（见范围），不阻塞底座落地。
- **依赖 config-injection**：无人值守会话同样要求「容器按 agent 配置运行」，否则触发的是裸运行时。
- 时序上排在**第二期主线之后**，不与当前主线抢占。

## 已定决策

- **审计走简单方案**（2026-09-01）：只落 `WorkflowTriggerLog` 执行摘要 + 固定 TTL，不做完整消息流留存、独立审计投影、脱敏管线、可配置保留期。理由：事件触发虽无人值守需留证，但当前阶段"能追溯是谁在何时触发、成败与耗时"已足够；重活等有真实审计/合规诉求再单独立需求。

## 待澄清问题（进入 PRD 前）

1. 一个 App 同时被定时和 webhook 触发时，会话/日志是否需要区分来源以外的隔离（并发上限、去重）？
2. 触发执行失败的重试语义由谁承担——Celery 层（`retry_count` 已在日志模型）还是会话层？
3. 简单审计的固定 TTL 具体取值（随会话生命周期，还是独立一个天数）。
