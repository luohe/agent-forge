# Agent Service API PRD

> 状态: 已完成 | 日期: 2026-09-16

## 关联文档

- 需求来源: [agent-service-api](../01-需求池/agent-service-api.md)
- 总体路线: [AgentForge 开发路线图](../00-总体规划/roadmap.md)
- Runtime 架构: [App 容器运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- Session 契约基线: [Claude Agent Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)
- 权限与 HITL: [agent-permission-hitl](./agent-permission-hitl.md)
- 后端 TRD: [Agent Service API 后端](../03-TRD/agent-service-api-backend.md)
- 基础设施 TRD: [Agent Service API 基础设施](../03-TRD/agent-service-api-infra.md)
- 接口契约: [Agent Service API 接口契约](../05-接口与数据契约/agent-service-api.md)
- 交互流程: [Agent Service API 交互流程](../06-交互与流程/agent-service-api.md)
- 测试验收: [Agent Service API 测试验收](../08-测试验收/agent-service-api.md)
- 关键决策: [Agent Service API 决策](../10-决策记录/agent-service-api-decisions.md)
- 后续观测能力: [agent-detail-observability](../01-需求池/agent-detail-observability.md)

## 1. 背景

Dify 原有 Service API 提供“发布应用、生成 API Key、外部系统通过统一接口调用”的产品体验。当前旧 Workflow/Agent 执行系统已删除，现存 `/v1/chat-messages` 虽仍保留 API Key 鉴权、App/Tenant/EndUser 解析和请求协议，但实际生成链路无法执行新 Claude Agent。

当前新 Agent 已具备 Published Runtime、长期 Session、Claude transcript、多轮恢复、工具事件、Stop 和 HITL 能力，但尚未接入 App API Key Service API。

本需求要恢复的不是旧执行引擎，而是“发布后可被外部系统调用”的产品能力。

## 2. 目标

外部系统能够使用已发布 Agent 的 App API Key，通过 `/v1/chat-messages` 发起多轮 Agent 对话，并按需要选择：

- `blocking`：等待本次 Run 结束后一次性获得 JSON；
- `streaming`：实时接收文本、工具、交互和终态 SSE 事件。

内部统一使用 Published Claude Agent Session Runtime，不维护第二套执行引擎。

## 3. 用户故事

- 作为 Agent 发布者，我可以生成并管理 App API Key，让业务系统调用已发布 Agent。
- 作为普通后端接入方，我可以使用 blocking 模式获得完整 JSON，而不必实现 SSE 或 HITL。
- 作为实时应用接入方，我可以使用 streaming 模式展示增量回答、工具执行和运行状态。
- 作为需要人工确认的接入方，我可以在 streaming 模式收到交互请求并通过独立接口回答。
- 作为多轮调用方，我可以携带上次返回的 `session_id` 继续同一 Claude Session。
- 作为平台管理员，我可以沿用 App 维度的启停、限流和配额治理。

## 4. 产品与权限模型

### 4.1 API Key 与 EndUser

- API Key 绑定 App，并由此确定 Tenant 和 Published Agent Runtime。
- 请求继续携带 `user`；服务端沿用 Dify 机制查找或创建 App-scoped EndUser。
- `user` 用于调用来源识别、日志、统计或限流，不用于 Session 强隔离。
- 同一 App Key 下的调用方被视为同一信任域，可访问该 App Published Runtime 下已知 `session_id` 对应的 Session。

### 4.2 Session

- 无 `session_id` 时创建新 Session，并在响应中返回其 ID。
- 有 `session_id` 时恢复同一 Claude Session。
- 平台 `session_id` 直接用于 Claude SDK create/resume；不提供旧 `conversation_id` 字段兼容。
- Session 列表和历史来自 App Published Runtime 下的 Claude transcript。
- 不新增 Session 主表，不写旧 Conversation/Message。

## 5. 功能范围

### 5.1 API Key 管理

继续复用现有 App API Key 能力：

- 创建 API Key；
- 查看 Key 列表及必要的脱敏信息；
- 删除或撤销 Key；
- 校验 App `enable_api`、App 状态和 Tenant 状态；
- 使用 Bearer Token 调用 Service API。

Access 页面恢复 Service API 卡片时，展示的端点必须指向新 Claude Agent Runtime，而不是旧 Dify 执行引擎。

### 5.2 发送消息

请求保留 Dify 主要字段：

```json
{
  "inputs": {},
  "query": "分析这个问题",
  "user": "customer-123",
  "session_id": "可选",
  "response_mode": "blocking"
}
```

规则：

- 仅已发布、已启用 API 的 Agent App 可调用；
- `response_mode` 支持 `blocking` 和 `streaming`；未传时默认 `streaming`，保持原 Dify Agent 调用行为；
- 同一 Session 首期只允许一个 Service API Run 处于活跃状态；并发请求返回明确冲突错误；
- 请求进入 Runtime 后生成唯一 `run_id`，用于事件关联、终态和 Stop。

### 5.3 Blocking

Blocking 使用同一个 Claude Session Runtime 执行，但由 Service API 聚合本 Run 的事件：

- 文本事件拼接为最终答案；
- 成功终态返回完整 JSON；
- 失败、拒绝和超时返回稳定错误；
- 使用 `dontAsk` 非交互权限模式；
- 未预批准工具自动拒绝，不等待人工确认；
- 禁用 `AskUserQuestion`、`EnterPlanMode`、`ExitPlanMode` 等主动交互工具；
- Run 总执行超时沿用原 Dify `APP_MAX_EXECUTION_TIME`，默认 1200 秒（20 分钟），不能被 SSE 心跳无限延长；部署时须同步保证 API Server、反向代理和负载均衡超时不短于该值。

### 5.4 Streaming

Streaming 返回 `text/event-stream`：

- 仅输出当前 Run 的事件；
- 至少支持 `message`、`agent_thought`、`interaction_required`、`interaction_resolved`、`message_end` 和 `error`；
- `message_end` 或 `error` 后关闭本次 Run 的 HTTP 事件流，但保留 Session 可继续对话；
- 发生 HITL 时，调用方可通过独立 resolve 接口回答；
- 调用方断开连接时必须释放订阅资源，是否停止 Run 由明确策略控制，首期默认断连不自动停止 Agent Run。

### 5.5 Stop

- Stop 必须精确关联 `session_id + run_id`；
- 不允许一个请求的超时或取消误停同 Session 中其他 Run；
- Stop 后产生唯一终态，Session 保留并可继续对话。

### 5.6 首期接口范围

首期只交付：

- `/v1/chat-messages` 的新 Agent 执行链路；
- 通过 `session_id` 继续多轮对话；
- Stop；
- streaming HITL 事件与 resolve 接口。

完整 Session 列表、历史、删除和重命名等管理接口不在首期范围；现有 Web/Preview Runtime 查询能力保持不变。

## 6. 整体架构与调用链

```text
外部调用方
  → /v1/chat-messages
  → App API Key Bearer 鉴权
  → App / Tenant / EndUser 解析
  → App 限流与租户配额
  → Agent Service API Adapter
  → Published AgentSessionRuntimeFacade
  → AppInstance / Node Agent / Agent Runner
  → SessionActor
  → ClaudeSDKClient
  → Claude transcript
```

旧链路替换关系：

```text
AppGenerateService  → AgentSessionRuntimeFacade
Workflow/Generator  → SessionActor + ClaudeSDKClient
Conversation        → Claude Session / transcript
Message             → transcript 中的消息与工具事件
```

API Key、鉴权、App/Tenant、EndUser、限流、配额和统一异常继续复用；旧执行分派与旧数据表不再参与 Agent 请求。

## 7. Run 级执行要求

Service API 不直接拼接当前“先 send、后订阅 Session SSE”的链路，而需提供原子化 Run：

```text
同步生成 run_id
→ 注册本 Run 的有限事件订阅
→ 入队用户消息
→ 消费该 run_id 的事件
├── streaming：逐条输出 SSE
└── blocking：聚合后输出 JSON
→ terminal 后关闭订阅并释放资源
```

必须保证：

- 不遗漏 `message_accepted` 或首段文本；
- 不混入同 Session 其他 Run 的事件；
- 每个 Run 只有一个 terminal；
- 超时、异常、客户端断开均关闭订阅并释放限流槽；
- 订阅队列具备有界背压策略，慢消费者不能无限占用内存。

## 8. `dontAsk` 接入要求

`dontAsk` 纳入后端权限模式契约和 SDK Runtime 透传，但作为 blocking Service API 的内部策略：

- 后端类型、校验、配置构建和测试均识别 `dontAsk`；
- 无需在 Preview/Published 前端权限菜单中展示；
- blocking Run 由 SessionActor 内部原子 execution policy 应用 `dontAsk` 和非交互工具 gate，不由 controller/facade 通过多次 RPC 临时切换；
- policy 在 terminal、timeout 和 error 路径执行受保护的清理；清理失败时关闭并重建 SDK Client，不继续复用状态不明的 Session；
- 同 Session Run 串行，避免内部执行策略影响并发执行；
- 禁止以 `bypassPermissions` 替代 `dontAsk`。

## 9. 错误与状态

至少定义以下稳定错误：

| 场景 | 建议语义 |
|---|---|
| API Key 无效或已撤销 | 401 unauthorized |
| App 未启用 API、未发布或不可访问 | 404/403，按现有防枚举规则统一 |
| Runtime 初始化中、维护或不可用 | 409 |
| 同 Session 已有活跃 Service API Run | 409 session_busy |
| Blocking 工具未授权 | 明确的 permission_denied，不等待 |
| Blocking 总超时 | 504 run_timeout，并定向停止该 Run |
| HITL 请求无效、重复或过期 | 稳定的 404/409 domain error |
| Runtime/容器中途丢失 | 明确 error terminal 或 HTTP 错误 |

## 10. 非功能要求

- **安全**：所有请求必须从 API Key 解析可信 App/Tenant，不能接受客户端指定内部 App、Node 或容器信息。
- **隔离**：Preview 与 Published Runtime role 必须隔离；Service API 固定使用 Published。
- **超时**：Blocking 使用总 deadline；Node/Runner HTTP 保持连接、写入、读取超时。
- **资源**：订阅、HTTP stream、限流槽在终态和异常路径均可靠释放。
- **接口**：保留 Dify 的 `response_mode` 和 `user` 调用方式，但直接使用新 Runtime 的 `session_id`、`run_id`，不兼容旧 ID 字段。
- **可观测**：日志至少包含 tenant_id、app_id、session_id、run_id、client_message_id 和响应模式，不记录 API Key 明文。

## 11. 非目标

- EndUser 级 Session 强隔离和 Session ownership 数据库。
- 将新 Agent 消息双写到 Conversation/Message。
- 完整日志、监控、Token/费用统计和反馈系统。
- SSE 断线重放和 exactly-once。
- 跨节点 Session 自动迁移与故障转移。
- 在本需求中新增附件上传；文件能力由独立需求提供。
- Blocking 中支持异步人工审批；需要 HITL 的调用方使用 streaming。

## 12. 验收标准

1. 已发布 Agent 可生成/使用 App API Key 调用 `/v1/chat-messages`，请求执行的是 Claude Agent Runtime。
2. 无 `session_id` 时返回新 ID；携带该 ID 可继续同一 Claude Session。
3. `blocking` 返回完整 JSON，未授权工具自动拒绝，任何场景不会无限等待 HITL。
4. `streaming` 实时返回当前 Run 的文本、工具和终态事件；支持 HITL resolve。
5. 同一执行内核支撑两种响应模式，不存在 blocking 专属 SDK Client 或 `query()` 旁路。
6. 并发 Run 不串事件；同 Session 并发 Service API 请求按首期规则稳定拒绝。
7. Blocking 超时只停止自己的 Run，并返回稳定超时错误。
8. Stop、错误、超时和断连后订阅、连接和限流资源均释放。
9. 现有 Runtime 的 Session 列表与历史读取能力不回归，数据仍来自 Claude SDK transcript，不依赖 Conversation/Message。
10. Preview 与 Published 隔离，Service API 不能访问 Preview Runtime。
11. API Key 撤销、App 禁用 API 或 Tenant 状态异常后调用立即失败。
12. 自动化测试覆盖 blocking、streaming、`dontAsk`、run 过滤、定向 Stop、超时和资源清理。

## 13. 后续需求

- 基于 Runtime 事件建设 Agent logs、monitoring、Token/费用和反馈投影；
- 恢复详情页 Service API/API Keys 卡并展示新端点；
- SSE replay、可靠事件和断线续传；
- 文件附件接入 Service API；
- 如信任模型变化，再引入 EndUser 级 Session ownership。
