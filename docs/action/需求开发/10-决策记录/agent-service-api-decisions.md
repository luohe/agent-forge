> 状态: 已完成 | 日期: 2026-09-16

# Agent Service API 决策记录

## 关联文档

- 需求来源: [agent-service-api](../01-需求池/agent-service-api.md)
- PRD: [agent-service-api](../02-PRD/agent-service-api.md)
- Runtime 架构: [App 容器运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- Session 契约: [Claude Agent Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)
- HITL 决策: [agent-permission-hitl](./agent-permission-hitl-decisions.md)

## 决策 1：复用 Dify Service API 外壳，替换执行内核

复用 App API Key、Bearer 鉴权、App/Tenant 状态校验、EndUser 识别、限流、配额和统一异常边界；Agent 请求直接进入共享 `AgentSessionRuntimeFacade`，不再经过旧 `AppGenerateService`、Workflow 和 Generator。

## 决策 2：API Key 是 App 级完全信任边界

同一 App Key 下的调用方属于同一信任域。请求中的 `user` 继续用于 EndUser 标识、日志、统计或限流，但不作为 Session 授权边界。不新增 Session 归属表，也不使用 Conversation 做 ownership 主表。

## 决策 3：Service API 直接使用新 Runtime 标识

不考虑旧客户端兼容。对外直接使用 `session_id` 和 `run_id`，不再保留旧 Dify 的 `conversation_id`、`task_id` 字段。平台 `session_id` 首次运行用于 SDK create，后续用于 SDK resume，不新增 ID 映射表。

## 决策 4：blocking 与 streaming 共用一套执行内核

两种响应模式均使用同一 `ClaudeSDKClient`、SessionActor 和 Run 事件源，不为 blocking 另开 `query()` 或第二个 SDK reader：

- streaming：逐条编码本 Run 事件为 SSE；
- blocking：消费同一 Run 事件，聚合文本和终态元数据后返回 JSON。

## 决策 5：新增原子化 run-scoped 执行通道

当前“POST ACK + 独立 Session SSE”不直接用于 Service API 单请求双模式。Runner 需同步分配 `run_id`、先注册本 Run 订阅、再入队消息，并在该 Run terminal 后关闭有限事件流。这样避免早期事件丢失和并发 Run 串流。

## 决策 6：blocking 使用 `dontAsk`

`dontAsk` 纳入后端平台权限模式契约，但定位为 Service API blocking 的内部执行策略，不要求加入 Preview/Published 用户菜单：

- 已预批准工具自动执行；
- 未预批准工具自动拒绝，不等待人工确认；
- `AskUserQuestion`、`EnterPlanMode`、`ExitPlanMode` 等主动交互工具在 blocking Run 中禁用；
- blocking Run 总执行超时沿用 `APP_MAX_EXECUTION_TIME`，默认 1200 秒（20 分钟），且部署链路超时不得更短；
- 同一 Session 的 Service API Run 首期串行，避免内部执行策略影响并发 Run；
- `dontAsk` 与非交互工具 gate 由 SessionActor 的原子 run-scoped execution policy 管理，不允许 controller/facade 通过多次 RPC 切换；清理失败时关闭 SDK Client。

本决策仅扩展此前 HITL ADR 中“`dontAsk` 不属于首批产品候选”的范围：它仍不作为通用前端菜单候选，但可作为 blocking Service API 的服务端内部策略。

## 决策 7：streaming 保留 HITL

streaming 使用发布配置的权限模式。发生 HITL 时，通过 SSE 返回 `interaction_required`，调用方使用独立 resolve 端点回答。Stop、超时、容器重建或 Runtime 丢失必须终结 pending interaction。

## 决策 8：不复用 Conversation/Message 作为事实源

Claude transcript 是 Session 列表、历史消息和上下文的事实源；SessionRegistry/SessionActor 管理实时运行状态。Conversation/Message 不参与新 Agent 核心执行。后续日志、监控、计费或反馈如有需要，基于 Runtime 事件建立独立只读投影。

## 决策 9：首期接口与默认响应模式

首期只改造 `/v1/chat-messages` 主链路，并交付多轮续聊、Stop、streaming HITL 与 resolve；不新增完整 Session 管理 API。`response_mode` 未传时默认 `streaming`，保持原 Dify Agent 行为。

## 决策 10：不提供旧 ID 字段兼容

Service API 直接返回并接收 `session_id`、`run_id`。不提供 `conversation_id`、`task_id` 别名，也不建立数据库或缓存映射关系。
