# Claude Agent SDK Client 迁移架构决策

> 状态: 已废弃 | 日期: 2026-08-16（已被后续 Session Runtime 决策替代，该方向又被 App 容器运行时取代）

> 替代文档: [Claude Agent SDK Client 迁移 — Session Runtime 架构决策](./claude-agent-sdk-client-migration-session-runtime-decisions.md)。本文件保留初版任务级可靠执行取舍，不可作为当前实现依据。

## 关联文档

- Product Brief: [Claude Agent SDK Client 迁移](../00-总体规划/claude-agent-sdk-client-migration-brief.md)
- PRD: [Claude Agent SDK Client 迁移](../02-PRD/claude-agent-sdk-client-migration/prd.md)
- 架构设计: [Claude Agent SDK Client 迁移架构设计](./claude-agent-sdk-client-migration-architecture.md)
- 被替代决策: [Agent SDK MVP 架构决策](./agent-sdk-mvp-legacy/10-agent-sdk-mvp-architecture-decisions.md)
- 被修订决策: [Agent SDK MVP 凭证管理](./agent-sdk-mvp-legacy/10-agent-sdk-mvp-credential-management.md)
- TRD: 待创建

## 背景

当前实现由业务代码自行启动 Claude CLI subprocess、拼接 CLI 参数、解析 stream-json 并管理进程生命周期。本次迁移改用官方 Python Claude Agent SDK，同时必须满足 Preview 完整链路、多租户隔离、刷新后一致状态和每任务唯一终态。

官方 SDK 仍通过其管理的 Claude Code Runtime 工作，因此“使用 SDK”不等于操作系统中绝对没有 Claude Code 进程。决策边界必须围绕业务代码职责、SDK 适配、状态所有权和可靠执行建立。

## 决策总览

| # | 决策 | 结论 |
|---|---|---|
| D1 | SDK Runtime 边界 | 移除业务侧自管 CLI；官方 SDK 管理其受支持 Claude Code Runtime |
| D2 | 部署与源码边界 | 首期保留独立 asyncio Worker，不拆网络微服务；应用层通过内向 Ports 隔离机制 |
| D3 | 持久执行与可靠投递 | 新增 AgentExecution、Task/Terminal Outbox、lease/fencing 和 Sweeper |
| D4 | Runtime API | 文本 MVP 使用 `query()`；需要主动中断或多轮时改用 `ClaudeSDKClient` |
| D5 | 事件模型 | Adapter 产出文本增量和单一最终 Outcome；DB 终态与 Terminal Outbox 同事务 |
| D6 | 凭证与环境 | 只使用可信租户 Provider 凭证；生产禁用全局 Key fallback；严格裁剪继承环境 |
| D7 | 文本能力隔离 | 显式关闭工具、MCP、Skills、Agents、Plugins 和非受控 Settings |
| D8 | Preview 范围 | Preview 采用独立命令/发布开关；不让共享 Worker 静默迁移 Service API |
| D9 | 状态事实来源 | PostgreSQL 是执行和消息终态事实来源；Redis 只承担低延迟传输 |

## D1 — 移除自管 CLI，而非否认 SDK Runtime 进程

### 决策

AgentForge 业务代码不得：

- 自行调用 `create_subprocess_exec("claude", ...)`；
- 构造 CLI 参数；
- 解析 stream-json 或 CLI stdout/stderr；
- 按 CLI 退出码或 OS signal 驱动业务状态；
- SDK 失败后回退旧 CLI Adapter。

官方 SDK 自带或管理的 Claude Code Runtime 属于 SDK 实现细节。部署需要安装经验证的 SDK 及其受支持 Runtime 整体，但不独立安装、配置或预检系统级 Claude CLI。

### 替代关系

本决策替代旧架构决策 Q2、Q3 和 Q4 中由业务侧直接管理 CLI subprocess 的结论。

## D2 — 保留 Worker 拓扑，建立 Ports

### 决策

首期保留 Flask → Redis → 独立 asyncio Agent Worker → Redis Streams → SSE 的部署拓扑，不新增 HTTP/gRPC Runtime 服务。

源码依赖改为：

```text
Delivery → Application Use Cases → policy-owned Ports ← Infrastructure Adapters
```

`AgentExecutionUseCase` 不得 import SDK、Redis、SQLAlchemy ORM、ProviderManager 或文件系统实现。Worker Entrypoint 是 composition root。

### 理由

- 控制 Preview 文本 MVP 的迁移半径；
- 避免同时设计新服务协议、鉴权和数据所有权；
- 为未来网络服务化留下可替换边界。

### 替代关系

旧 Q8 的独立 Worker结论继续有效；“Worker 直接依赖所有具体基础设施”的实现方式被本决策修订。

## D3 — 持久化 AgentExecution 与可靠投递

### 决策

选择持久化方案，不降低 PRD 的唯一终态保证。

新增 `AgentExecution`，至少包含：

- task、tenant、App、Agent、Snapshot、Conversation、Message 和 Actor 标识；
- `queued | running | completed | failed` 状态；
- attempt、lease owner/token/expiry；
- created/started/finished 时间；
- stable error category、diagnostic code 和 safe error message；
- 可选 usage、runtime session 和结果摘要。

可靠执行规则：

1. Message、AgentExecution、Task Outbox 同事务创建；
2. Relay 将 task ID 幂等投递 Redis；
3. Worker 通过数据库 CAS 获取 lease；
4. 续租、增量和终态提交均携带 fencing token；
5. Execution 终态、Message 结果和 Terminal Outbox 同事务提交；
6. Relay 幂等发布终止事件；
7. Sweeper 将过期 Running 收口为 `failed(worker_lost)`；
8. 迟到 Worker 不得覆盖终态；
9. MVP 不自动重试模型执行。

### 理由

纯 Redis List 在 `BRPOP` 后发生 Worker crash 时无法保证任务收口，和 PRD NFR-4 冲突。该设计也是后台任务、横向扩容、审计和并发治理的长期基础。

### 替代关系

旧领域文档将 LPUSH/BRPOP 描述为 at-least-once 的结论被替代。Redis List 只作低延迟唤醒通道。

## D4 — 文本 MVP 使用 `query()`

### 决策

单轮文本 MVP 使用 SDK `query()`，因为默认新 Session、连接自动管理且符合一次性任务。应用层只依赖 `AgentRuntime`，不依赖 `query()` 本身。

`query()` 不支持 interrupt。TRD 必须配置并验证 API timeout、重试上限和 stream watchdog。如果 MVP 要求主动中断，或无法靠受控超时回收资源，则改用 `ClaudeSDKClient`。多轮阶段使用 `ClaudeSDKClient`。

## D5 — 文本增量与单 Outcome

### 决策

- 在线文本以主 Session `StreamEvent` delta 为主；
- 按 SDK UUID 和内容位置去重；
- SSE 与最终持久化使用同一 accumulator；
- 完整 AssistantMessage 只作校验或无 partial 时降级；
- ResultMessage 只记录候选 Outcome；
- iterator 自然结束并捕获尾部异常后，Adapter 只产出一次 Completed 或 Failed；
- 成功要求 subtype 为 success、`is_error=False` 且 terminal reason 非 aborted/error；
- 终态与 Terminal Outbox 同事务提交。

## D6 — 租户凭证和进程环境

### 决策

- Worker 根据数据库 owner chain 重建可信 tenant；
- 只读取该 tenant 的 Dify Anthropic Provider 凭证；
- 缺少租户凭证即失败；
- 生产禁用并移除全局 `ANTHROPIC_API_KEY` fallback；
- Task、Event、Message 和普通日志不携带凭证；
- `ClaudeAgentOptions.env` 只会叠加到继承环境，不能视为干净白名单；
- 优先验证 SDK/Transport 的干净环境能力，否则必须严格裁剪 Worker 容器环境，并进行真实进程级 secret 不可见测试。

### 替代关系

本决策替代旧凭证 ADR 的生产全局环境变量 fallback。复用 ProviderCredential/ProviderManager 的主体决策继续有效。

## D7 — 文本模式关闭扩展能力

### 决策

文本 MVP 固定：

- `tools=[]`
- `mcp_servers={}`
- `strict_mcp_config=True`
- `setting_sources=[]`
- `skills=[]`
- `agents=None`
- `plugins=[]`
- 不使用 tools preset、allowed tools 或 fallback model

锁定晚于 0.1.59 且经验证的具体 SDK 版本。通过真实 SDK init/system message contract test 验证工具清单为空。托管策略不受 `setting_sources` 完全控制，必须记录为环境限制。

## D8 — Preview 入口隔离

### 决策

推荐为 Preview 建立独立命令类型和发布开关。公共应用端口可以复用，但 Service API 继续旧路径，直到其独立迁移和验收阶段。

如果 TRD 证明无法隔离且必须共享新 Runtime，则必须保持 Service API 的输入、事件和持久化契约不变，并明确不计入本 MVP 验收。

## D9 — PostgreSQL 是状态事实来源

### 决策

- PostgreSQL 保存 AgentExecution、Message、错误和最终结果；
- Task/Terminal Outbox 保存可靠投递意图；
- Redis List 只提供任务低延迟唤醒；
- Redis Streams 只提供在线事件；
- 刷新行为只读取 PostgreSQL；
- Redis 故障不能改变已提交业务终态。

## 后果

### 正面

- 保留当前部署资产，同时建立清晰依赖方向；
- 满足 PRD 的唯一终态、刷新一致性和 Worker 丢失收口；
- 为多轮、后台恢复、扩缩容和审计提供稳定基础；
- SDK 与业务事件、凭证和数据库模型隔离。

### 代价

- MVP 增加 AgentExecution、Outbox、Relay、lease renewer 和 Sweeper；
- 需要数据库 migration、条件更新和故障注入测试；
- 需验证官方 SDK 的打包、环境继承和工具关闭行为；
- 比简单替换 Adapter 的实现量更大。

## TRD 前置检查

进入 TRD 时必须以本 ADR 为准，并确认旧文档冲突已被标注为 superseded。TRD 不得重新退回纯 Redis List + 进程内闩锁方案，也不得恢复全局凭证 fallback 或业务侧 CLI Adapter。
