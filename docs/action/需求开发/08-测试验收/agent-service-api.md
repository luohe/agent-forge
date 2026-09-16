# Agent Service API 测试验收

> 状态: 已完成 | 日期: 2026-09-16

## 关联文档

- PRD: [agent-service-api](../02-PRD/agent-service-api.md)
- 后端 TRD: [agent-service-api-backend](../03-TRD/agent-service-api-backend.md)
- 接口契约: [agent-service-api](../05-接口与数据契约/agent-service-api.md)

## 自动化验收

- Actor：原子首事件、Run 过滤、唯一 terminal、session_busy、定向 Stop、timeout、队列上限、policy 清理。
- Runner/Node：POST SSE 状态预检、run-id 保真、首帧不丢、断连关闭、容器丢失映射。
- Facade/Gateway：Published identity、execute_run、targeted Stop、fault translation。
- Service API：API Key、Agent mode 分流、默认 streaming、blocking 聚合、HITL resolve、504 timeout、旧 ID 字段拒绝。
- Guardrail：并发槽和配额在正常、异常、断连、timeout 路径均只释放一次。
- 权限：SDK 内部接受 `dontAsk`，用户可选模式不暴露；blocking 不产生待处理 HITL。

## 真实链路验收

1. 新 Session blocking 返回完整 JSON，可用 `session_id` 继续多轮。
2. Streaming 实时输出文本与工具事件，terminal 后 EOF。
3. Streaming HITL 可经 API Key resolve 后继续执行。
4. Blocking 未授权工具快速拒绝，不挂起。
5. 同 Session 并发请求稳定返回 `session_busy`。
6. 超时只停止目标 Run；后续 Run 不受影响。
7. 撤销 API Key、禁用 API、未发布 Agent 均按契约失败。
8. Preview/Published Web 既有消息、SSE、mid-turn、附件和历史能力不回归。

## 最终集成验证（2026-09-16）

- 后端定向单测覆盖 Runner → Node → Gateway → Facade → Service API、`dontAsk`、HITL、API Key controller、Node control-plane auth、Redis Lua 限流与动态 timeout：451 项中 450 通过；唯一失败为既有 `test_dify_config` 对已不存在 `AGENT_SHELL_ENABLED` 的断言，与本需求无关。单独执行本次新增 Node token 配置用例通过。
- Agent API Key controller 增量测试：23 项通过。
- Agent Access 前端卡：13 项通过，3 项按测试设计跳过。
- 受影响 Python 文件 Ruff：通过。
- 受影响后端生产代码 Pyrefly：本次新增 `RunExecution.events` 可关闭异步流类型问题已修复；余项均可在本阶段前基线复现，集中于 aiohttp `AppKey(..., object)` 和既有可选值收窄。
- 受影响前端 `vp check`（格式、lint、类型）：通过；`pnpm --dir web lint:tss`：4401 项通过。
- `git diff --check`：通过；收尾前工作区无跨任务遗留。
- 未运行依赖真实部署的端到端链路；目标环境的代理/LB 超时及真实 SDK、容器、Redis 行为仍属于发布门禁。

## 发布门禁

- API Server、Nginx/Ingress、LB 的有效超时不短于 1200 秒加清理缓冲。
- 日志可按 tenant/app/session/run/client_message_id 关联，不记录 API Key 明文。
- 目标环境仍需完成 blocking、streaming、HITL、Stop、断连、节点不可用验证。
