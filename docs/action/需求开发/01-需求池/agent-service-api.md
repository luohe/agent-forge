# Agent Service API

> 状态: 已完成 | 日期: 2026-09-16 | 用途: 需求入口

## 关联文档

- 路线图: [AgentForge 开发路线图](../00-总体规划/roadmap.md)
- PRD: [Agent Service API](../02-PRD/agent-service-api.md)
- 架构基线: [App 容器运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- Session 契约基线: [Claude Agent Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)
- 后端 TRD: [Agent Service API 后端](../03-TRD/agent-service-api-backend.md)
- 基础设施 TRD: [Agent Service API 基础设施](../03-TRD/agent-service-api-infra.md)
- 接口契约: [Agent Service API 接口契约](../05-接口与数据契约/agent-service-api.md)
- 交互流程: [Agent Service API 交互流程](../06-交互与流程/agent-service-api.md)
- 测试验收: [Agent Service API 测试验收](../08-测试验收/agent-service-api.md)
- 决策记录: [Agent Service API 决策](../10-决策记录/agent-service-api-decisions.md)
- 相关需求: [Agent 详情页可观测面板](./agent-detail-observability.md)

## 一句话需求

保留 Dify“发布应用即可通过 API Key 调用”的产品体验，将 `/v1/chat-messages` 的 Agent 执行内核替换为 Published Claude Agent Session Runtime，并同时支持 blocking JSON 与 streaming SSE 两种响应模式。

**优先级**：P0（新 Agent 对外服务入口）。

## 已确认范围

- 复用 Dify App API Key 的生成、管理、Bearer 鉴权、App/Tenant 校验与 `user → EndUser` 识别链路。
- API Key 是 App 级完全权限；同一 App Key 下的调用方属于同一信任域，不做 EndUser 级 Session 强隔离。
- 对外直接使用 `session_id` 和 `run_id`，不兼容旧 `conversation_id`、`task_id` 字段；`session_id` 同时作为 Claude SDK create/resume 标识。
- 新 Agent 请求不再进入旧 `AppGenerateService`、Workflow、Conversation/Message 执行链路。
- 同一套 `ClaudeSDKClient`、SessionActor 和 Run 事件流同时支撑 blocking 与 streaming；默认 `streaming`。
- 首期只改造 `/v1/chat-messages` 主链路，并提供多轮续聊、Stop、streaming HITL 与 resolve，不扩展完整 Session 管理接口。
- streaming 使用发布配置的权限模式，可通过现有 interaction 通道处理 HITL。
- blocking 使用 `dontAsk`，未预批准操作自动拒绝；禁用主动交互工具并设置总执行超时。
- 增加原子化、run-scoped 执行通道，解决当前 Session SSE 可能漏事件、混入其他 Run 的问题。

## 非目标

- 不新增 Agent Session/Conversation 主表，不把旧 Conversation 改造成新 Session 主表。
- 不恢复旧 Workflow、Generator、Conversation/Message 执行体系。
- 不承诺同一 App 内按 `user` 隔离 Session。
- 不在本需求内建设日志、监控、反馈、费用统计等运营数据投影。
- 不在本需求内新增文件上传能力；附件沿用独立需求范围。
- 不在首期提供 SSE replay、`Last-Event-ID` 或跨节点 Session 迁移。
