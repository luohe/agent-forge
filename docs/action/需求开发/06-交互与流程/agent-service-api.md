# Agent Service API 交互流程

> 状态: 已完成 | 日期: 2026-09-16

## 关联文档

- PRD: [agent-service-api](../02-PRD/agent-service-api.md)
- 后端 TRD: [agent-service-api-backend](../03-TRD/agent-service-api-backend.md)
- 接口契约: [agent-service-api](../05-接口与数据契约/agent-service-api.md)

## Streaming

```text
调用方 → Service API：API Key + user + query + optional session_id
Service API → Runtime：创建/恢复 Published Session
Runtime → SessionActor：原子 start_run
SessionActor：分配 run_id、注册 Run stream、入队
SessionActor → 调用方：message / tool / interaction / terminal SSE
调用方 → Resolve API：回答 interaction（如有）
terminal → 关闭本 Run HTTP 流，Session 保留
```

断连只关闭该订阅，默认不停止 Run。

## Blocking

```text
调用方 → Service API：response_mode=blocking
SessionActor：取得独占 Service Run lease
SessionActor：应用 dontAsk + 非交互工具策略
SessionActor：原子 start_run
Service API：聚合本 Run text，忽略 heartbeat
成功/失败/超时 → 清理 policy → 释放 lease
Service API → 调用方：完整 JSON 或稳定错误
```

超时按绝对 1200 秒 deadline，定向停止 `session_id + run_id`；权限清理失败则关闭 SDK Client。

## 并发与异常

- 同 Session 第二个 Service Run：`409 session_busy`。
- Stop 错误 run_id：`409 run_not_active`，不得影响当前 Run。
- Blocking 中出现意外交互：立即拒绝并终结，不等待调用方。
- Runtime 丢失：产生唯一错误终态并清理订阅。
- 慢消费者超过有界队列策略：终止该 Run stream，不能静默丢正文。
