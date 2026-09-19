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

## 本机真实端到端验收（2026-09-20）

使用本机已启动的 API（`:5001`）、Web（`:3000`）、Agent Node（`:8100`）和 Worker，对已发布 Agent `测试流程4` 执行真实 Claude SDK / 容器链路验收。仅使用用户临时授权的 App API Key 发起 localhost 请求，本文不记录 Key 明文；所有请求使用唯一 `user`。

| 场景 | 结果 | 真实证据 |
|---|---|---|
| 默认 streaming | 通过 | HTTP 200、`text/event-stream`；事件为 `message_accepted → message* → message_committed → message_end`；文本 `STREAM_OK`；唯一 terminal；session `124dea81…ded3`，run `5a8dd71f…7c9c`。 |
| 多轮续聊 | 通过 | 携带同一 session 后回答准确引用上一轮 `STREAM_OK`；session 保持 `124dea81…ded3`，新 run `2eea1888…5749`；唯一 terminal。 |
| blocking JSON | 通过 | HTTP 200，约 2.95 秒返回完整 `message_end` JSON 与 `BLOCK_OK`；session `c278bd44…4b35`，run `3b40689d…ba3c`。 |
| blocking `dontAsk` | 通过 | 请求执行受权限控制的 Bash 场景，约 18.83 秒结束并返回 `message_end`，未出现 `interaction_required` 或挂起；session `ce49a868…d01b`，run `300a4981…4bf`。 |
| 缺失/无效 Key | 通过 | 两者均 HTTP 401、`unauthorized`。 |
| targeted Stop | 通过 | 长 streaming 请求得到 session `816ba8a9…270e`、run `76192fd4…c68e` 后，以二者调用新式 Stop；HTTP 200 且 ACK 回显目标 run，流收到唯一 `error` terminal（`agent_stopped`, 499）。 |
| streaming HITL / resolve | 未自然覆盖 | 已用发布配置请求 Bash 工具；仅产生 `agent_thought` 和正常 `message_end`，未产生 `interaction_required`。按要求未修改发布配置，因此没有伪造 resolve 验收。 |
| Access 页面 / Key 状态 | 通过 | 浏览器真实访问 Agent Access 页：Service API 为“服务中”，端点为 `http://localhost:5001/v1/chat-messages`，API Key 数量为 1，弹窗仅展示脱敏 Key。数据库可信映射确认 App 为 `agent`、`enable_api=true`、状态 `normal`。 |

### 验收中发现并修复

1. `AgentChatRequestPayload` 与已发布接口契约不一致，拒绝 Dify 标准请求中的 `inputs: {}`，导致真实请求 HTTP 400。现已接受可选字典 `inputs`，仍严格拒绝旧 `conversation_id`、`task_id`、`workflow_id`。
2. Control Plane 打开 Node streaming 请求时，非 2xx 响应未预读 body；后续错误翻译调用 `response.json()` 触发 `httpx.ResponseNotRead`，把上游故障二次覆盖为 500。现已在错误状态预读并保留响应体。
3. targeted Stop 的 Node → Runner 请求缺少 Runner 契约必填的 `client_message_id`，真实链路收到 422 后变成 500；同时 Node 未保持 Runner 的 targeted 409 语义。现已生成内部 stop message ID，并将带 `run_id` 的 Runner 409 映射为 `run_not_active`。

### 修复后自动化验证

- Agent Service API / Node transport / Runner proxy / Node HTTP surface 定向测试：100 项通过。
- 受影响 Python 文件 Ruff：通过。
- `git diff --check`：通过。

## 发布门禁

- API Server、Nginx/Ingress、LB 的有效超时不短于 1200 秒加清理缓冲。
- 日志可按 tenant/app/session/run/client_message_id 关联，不记录 API Key 明文。
- streaming HITL / resolve 仍需在具备自然审批触发条件的发布配置上补充真实验证。
- 目标环境仍需验证反向代理/LB 长连接超时、客户端断连资源释放与节点中途不可用；本次 localhost 未经过这些部署层。
