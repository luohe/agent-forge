# Agent Service API — 后端 TRD

> 状态: 已完成 | 日期: 2026-09-16

## 关联文档

- PRD: [agent-service-api](../02-PRD/agent-service-api.md)
- 决策记录: [agent-service-api-decisions](../10-决策记录/agent-service-api-decisions.md)
- 接口契约: [agent-service-api](../05-接口与数据契约/agent-service-api.md)
- 流程: [agent-service-api](../06-交互与流程/agent-service-api.md)
- 基础设施 TRD: [agent-service-api-infra](./agent-service-api-infra.md)

## 概述

在不改变 Preview/Published Web 既有“消息 ACK + Session SSE”语义的前提下，为 Service API 增加原子、有限、Run 级执行通道。`AppMode.AGENT` 直接进入 Published `AgentSessionRuntimeFacade`，blocking 与 streaming 共用同一个 `SessionActor` 和 `ClaudeSDKClient`。

## 模块结构

- Runner：`SessionActor.start_run()`、Run 订阅、Run lease、定向 Stop。
- Node/Runner 传输：新增 POST SSE Run 通道并透传 `run_id`。
- Application boundary：新增 `RunExecution` 与 `execute_run()`。
- Service：新增 Agent Service API orchestration 与中立 App invocation guardrail。
- Controller：`/v1/chat-messages` 仅在 `AppMode.AGENT` 分流到新 Service。

## 核心设计

### 原子 Run

Runner 在同一事件循环临界段中完成：检查 busy、分配 `run_id`、注册有界订阅、取得 Service Run lease、入队。事件同时广播到现有 Session SSE，并按 `run_id` 定向投递给有限 Run stream；terminal 后关闭 Run stream。

### Blocking 权限

`dontAsk` 只进入 SDK 内部权限类型，不进入用户可选 `SessionPermissionMode`。Blocking policy 由 Actor 持有独占 lease，覆盖权限与交互工具策略；所有 terminal/timeout/error 路径清理。清理或权限恢复失败时关闭 SDK Client，禁止带未知权限状态继续复用。

### 响应模式

- streaming：逐条编码目标 Run 事件，terminal 后 EOF。
- blocking：消费相同事件源，拼接 text 并聚合 terminal metadata，绝对 deadline 为 `APP_MAX_EXECUTION_TIME`。

### 并发

同 Session 同时只允许一个 Service API Run；冲突返回 `session_busy`。普通 Preview/Web 行为不全局改为串行，但 Blocking lease 存在时拒绝可能受临时权限影响的 send/control。

## 修改清单

| 范围 | 变更 |
|---|---|
| runner contracts/actor/http | 原子 Run、有限订阅、busy、定向 Stop |
| node proxy/client/transport | POST SSE、run-id、资源关闭 |
| session runtime ports/facade | `execute_run` 应用边界 |
| permission modes/SDK adapter | 内部支持 `dontAsk`，产品候选不暴露 |
| service_api controller/service | Agent 分流、双响应、HITL、Stop、错误映射 |
| guardrails | 提取并发/配额 lease，独立于旧生成器 |

## 验证方式

按 Actor → Runner HTTP → Node → Gateway/Facade → Service API 分层 TDD；最后执行真实 SDK `dontAsk` probe 和容器链路验收。

## 风险与缓解

| 风险 | 缓解 |
|---|---|
| 先发后订阅丢事件 | Runner 原子注册后入队 |
| 同 Session 串流 | Run 级订阅严格匹配 `run_id` |
| timeout 误停后续 Run | Stop 全链路校验目标 `run_id` |
| 权限状态污染 | Actor 独占 policy；清理失败关闭 Client |
| 慢消费者内存增长 | 有界 Run queue，明确溢出终态 |
