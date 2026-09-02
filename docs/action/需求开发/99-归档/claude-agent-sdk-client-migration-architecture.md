# Claude Agent SDK Client 迁移架构设计

> 状态: 已废弃 | 日期: 2026-08-16（已被后续 Session Runtime 架构替代，该 Session Runtime 方向又被 App 容器运行时取代）

> 替代文档: [Claude Agent SDK Client 迁移 — Session Runtime 架构设计](./claude-agent-sdk-client-migration-session-runtime-architecture.md)。本文件保留初版单次任务、`AgentExecution`、Redis List 与 Outbox/lease 方案的决策轨迹，不可作为当前实现依据。

## 关联文档

- Product Brief: [Claude Agent SDK Client 迁移](../00-总体规划/claude-agent-sdk-client-migration-brief.md)
- PRD: [Claude Agent SDK Client 迁移](../02-PRD/claude-agent-sdk-client-migration/prd.md)
- PRD 技术输入: [Addendum](../02-PRD/claude-agent-sdk-client-migration/addendum.md)
- 旧代码架构: [Agent SDK MVP 代码架构设计](./agent-sdk-mvp-legacy/04-agent-sdk-mvp-codebase-design.md)
- 旧领域模型: [Agent SDK MVP 领域建模](./agent-sdk-mvp-legacy/04-agent-sdk-mvp-domain-model.md)
- 旧架构决策: [Agent SDK MVP 架构决策](./agent-sdk-mvp-legacy/10-agent-sdk-mvp-architecture-decisions.md)
- 旧异步执行决策: [Agent Worker 异步执行层技术选型](./agent-sdk-mvp-legacy/10-agent-sdk-mvp-async-worker-tech.md)
- 凭证决策: [Agent SDK MVP 凭证管理](./agent-sdk-mvp-legacy/10-agent-sdk-mvp-credential-management.md)
- 架构决策: [Claude Agent SDK Client 迁移架构决策](./claude-agent-sdk-client-migration-architecture-decisions.md)
- 接口契约: 待创建
- TRD: 待创建

## 1. 结论

首个文本 MVP 保留当前 Flask Web 后端、Redis 低延迟任务/事件通道和独立 asyncio Agent Worker 的部署拓扑，但新增持久化 `AgentExecution`、事务 Outbox、数据库 lease/fencing 与 sweeper，确保 Worker 丢失后任务仍能收口为明确终态。同时重构 Worker 内部依赖方向：执行用例只依赖应用层拥有的 Runtime、Repository、Event Publisher、Credential Resolver 和 Workspace Provider 端口，官方 Claude Agent SDK 位于最外层 Adapter。

本次迁移的准确目标是**移除业务代码自管 Claude CLI**，不是保证操作系统中不存在任何 Claude Code 进程。官方 Python Claude Agent SDK 仍通过底层 Claude Code 运行时通信；业务代码不再拼接 CLI 参数、调用 `create_subprocess_exec`、解析 stream-json、读取 CLI 退出码或管理 SIGTERM/SIGKILL。这些机制由官方 SDK 封装。

文本 MVP 使用 SDK 的 `query()` 完成每任务一次的新会话调用；多轮会话阶段再由同一 `AgentRuntime` 端口切换到 `ClaudeSDKClient`。该边界使当前 Preview 文本链路可以小步迁移，同时避免将 SDK 类型、Redis、ORM 或 Claude Code 进程语义扩散到核心执行策略。

## 2. 设计范围

### 2.1 目标

1. 以官方 Python Claude Agent SDK 替换自研 CLI subprocess Adapter。
2. 保持 Agent Console `mode=preview` 的 Web API、文本流、结束和错误产品语义。
3. 明确 Web、Worker、Redis、PostgreSQL、ProviderManager 和 SDK Runtime 的职责与状态所有权。
4. 以持久化 `AgentExecution`、事务 Outbox、lease/fencing 和 sweeper 保证每个执行任务最终且仅有一个终态，并使刷新后的数据库状态与流式展示一致。
5. 从可信资源归属链重建租户上下文，禁止凭证跨租户回退。
6. 为后续多轮、停止/超时、工具、后台恢复和独立扩缩容保留稳定端口。

### 2.2 非目标

- 不在首个 MVP 拆分独立 HTTP/gRPC Runtime 微服务。
- 不改变 Console 正式对话或 Service API。
- 不设计多轮 Session、工具调用、HITL、MCP、Skills 或 Agent Teams。
- 不在首个 MVP 自动重试 Worker crash 前的模型执行；租约过期任务直接收口为 `FAILED(worker_lost)`，由用户修正或重新发送。
- 不把 per-App Workspace 称为安全沙箱。
- 不用本次迁移解决生产级调度、公平性和正式 SLA。

## 3. 技术事实纠偏

### 3.1 官方 SDK 仍有底层 Claude Code 运行时

官方 Python SDK 文档显示：

- `query()` 和 `ClaudeSDKClient` 与 Claude Code 交互；
- `ClaudeAgentOptions` 包含 `cli_path`、CLI 环境变量和 CLI 参数；
- SDK 定义 `CLINotFoundError`、`CLIConnectionError`、`ProcessError` 和 `CLIJSONDecodeError`；
- `env` 由底层 CLI 读取。

因此，下列说法不准确：

- “使用 Agent SDK 后不存在 CLI 进程”；
- “Runtime 镜像绝不包含 Claude Code 运行时”；
- “官方 SDK 是纯 HTTP Client”。

本设计使用以下统一口径：

> AgentForge 业务代码不安装或调用独立的系统级 Claude CLI 命令，不自行管理 Claude CLI 协议与进程；官方 SDK 所需的 Claude Code 运行时由 SDK 的受支持安装和 Transport 机制统一管理。

Product Brief 与 PRD 中“无 CLI 进程”“CLI 安装次数为 0”的验收表述需要同步改为“无业务侧 CLI 调用、无自管 subprocess、无 CLI fallback”。

### 3.2 旧架构决策的状态

| 旧决策 | 本设计处理 |
|---|---|
| 后台 asyncio Worker | 保留。Web 与长任务执行继续进程隔离。 |
| Redis List 投递、Redis Streams 回传 | MVP 保留为低延迟传输；增加数据库 Execution/Outbox/lease 作为可靠事实与恢复机制。 |
| Worker 直接访问 DB、ProviderManager、Workspace | 部署上暂时保留，源码上改为通过端口和 Adapter 访问。 |
| 每个业务任务自行启动 CLI subprocess | 被替代；业务侧只调用 `AgentRuntime`。 |
| CLI 参数与 stream-json 由 Adapter 管理 | 被替代；官方 SDK Message 类型是唯一外部输入。 |
| 1 Session = 1 自管 CLI subprocess | 对文本 MVP 不再适用；每任务调用 `query()`。后续多轮单独决策。 |
| 租户凭证缺失时回退全局 `ANTHROPIC_API_KEY` | 生产多租户路径废止；凭证缺失即确定性失败。 |
| Per-App Workspace | 暂时保留，但文本 MVP 不启用工具，不宣称形成沙箱隔离。 |

## 4. 当前架构与主要问题

### 4.1 当前链路

```mermaid
graph LR
    UI[Agent Console Preview] --> CTRL[Flask Controller]
    CTRL --> SVC[AgentAppService]
    SVC --> DB[(PostgreSQL)]
    SVC --> TQ[(Redis List)]
    TQ --> W[AgentWorker]
    W --> CRED[ProviderManager]
    W --> WS[Per-App Workspace]
    W --> CLI[自管 Claude CLI subprocess]
    CLI --> W
    W --> DB
    W --> ES[(Redis Streams)]
    ES --> CTRL
    CTRL --> UI
```

### 4.2 架构债

1. `AgentWorker` 同时承担队列消费、可信上下文加载、凭证解析、Workspace、运行时生命周期、事件转换、状态持久化和 Redis 发布，变更原因过多。
2. Worker 直接实例化具体 Adapter，核心编排难以在不 monkey-patch 的情况下测试。
3. SDK/CLI 原始事件、Dify SSE 和持久化提取混在同一事件模型中。
4. Redis List 没有 ack、lease 或 visibility timeout。未消费任务可保留，但 Worker 取走后的运行中任务在进程 crash 后会丢失，因此不能标为 at-least-once。
5. Redis Stream 是短期事件缓存，不能承担刷新后的事实来源。
6. 成功、失败、部分文本和终止事件的提交顺序没有被一个应用用例统一保护。
7. 旧全局凭证 fallback 破坏严格多租户语义。
8. 名为 `agent_sdk` 的模块实际封装 CLI，造成技术事实和产品文档长期漂移。

## 5. 候选方案与决策

### 5.1 方案 A：原地替换 Adapter

只把 `ClaudeAdapter` 的 subprocess 实现改为 SDK 调用，Worker 继续直接访问 Redis、DB、ProviderManager 和 Workspace。

- 优点：代码改动最小，最快跑通。
- 缺点：Worker 继续成为职责中心；SDK 类型和基础设施细节容易向内扩散；多轮和故障恢复阶段仍需二次重构。

### 5.2 方案 B：保留拓扑，提取应用端口（选定）

保留 Flask、Redis、独立 Worker 和数据库部署拓扑；在 Worker 内建立执行用例及 policy-owned ports，外层 Adapter 实现 SDK、Redis、ORM、凭证和文件系统机制。

- 优点：迁移半径受控；依赖方向明确；SDK 可替换；测试无需真实 Redis/DB/SDK；为未来拆服务提供稳定边界。
- 缺点：比原地替换增加少量接口和 composition root；首期仍与 Dify 部署单元共享代码和数据库。

### 5.3 方案 C：立即拆独立 Runtime 微服务

新建独立 HTTP/gRPC 服务，Web 通过网络 API 调用 Runtime。

- 优点：部署和扩缩容边界最清楚。
- 缺点：必须同时设计服务鉴权、协议版本、DB 所有权、幂等、事件传输和故障恢复，远超文本 Preview MVP；可能重复建设现有 Redis/SSE 通道。

### 5.4 决策

采用方案 B。架构先建立源码边界，再在真实负载、独立扩容或跨调用方需求出现时评估进程/网络边界。独立部署不等于现在必须引入第二套 HTTP API。

## 6. 目标架构

### 6.1 Context

```mermaid
graph TB
    Creator[Agent 创建者]
    Admin[工作区管理员]
    Web[AgentForge Web 后端]
    Runtime[Agent Runtime Worker]
    Provider[Dify Provider 配置]
    Claude[Claude Agent SDK / Claude Code Runtime]

    Creator -->|Preview 文本消息| Web
    Admin -->|配置 Anthropic Provider| Provider
    Web -->|任务命令| Runtime
    Runtime -->|可信租户读取| Provider
    Runtime -->|SDK 调用| Claude
    Runtime -->|实时事件与最终状态| Web
    Web -->|SSE 与历史查询| Creator
```

### 6.2 Container

```mermaid
graph LR
    Browser[Browser / Preview]
    API[Flask API]
    Queue[(Redis List)]
    Stream[(Redis Streams)]
    Worker[Asyncio Agent Worker]
    DB[(PostgreSQL)]
    SDK[Claude Agent SDK]
    CC[SDK 管理的 Claude Code Runtime]

    Browser -->|POST /chat-messages| API
    API -->|创建 Conversation/Message| DB
    API -->|Dispatch Command| Queue
    Queue --> Worker
    Worker -->|读可信上下文 / 写终态| DB
    Worker --> SDK
    SDK --> CC
    Worker -->|Execution Events| Stream
    Stream --> API
    API -->|SSE| Browser
    Browser -->|刷新查询| API
    API --> DB
```

### 6.3 Component 与依赖方向

```mermaid
graph TB
    subgraph Delivery[交付层]
        Controller[Preview Controller]
        SSE[SSE Presenter]
        WorkerEntry[Worker Entrypoint]
    end

    subgraph Application[应用层]
        PreviewSvc[PreviewExecutionService]
        Execute[AgentExecutionUseCase]
        Contracts[Commands / Events / Results]
        Ports[Runtime / Repository / Dispatcher / Publisher / Credential / Workspace Ports]
    end

    subgraph Adapters[外层适配器]
        RedisDispatch[RedisTaskDispatcher]
        RedisConsume[RedisTaskConsumer]
        RedisEvents[RedisExecutionEventPublisher]
        OrmRepo[SqlAlchemyExecutionRepository]
        SDKRuntime[ClaudeAgentSdkRuntime]
        DifyCred[DifyCredentialResolver]
        FSWorkspace[FileSystemWorkspaceProvider]
    end

    subgraph Infra[机制]
        Redis[(Redis)]
        DB[(PostgreSQL)]
        SDK[Claude Agent SDK]
        Provider[ProviderManager]
        FS[Filesystem]
    end

    Controller --> PreviewSvc
    WorkerEntry --> RedisConsume
    RedisConsume --> Execute
    PreviewSvc --> Ports
    Execute --> Ports
    PreviewSvc --> Contracts
    Execute --> Contracts
    RedisDispatch -.implements.-> Ports
    RedisEvents -.implements.-> Ports
    OrmRepo -.implements.-> Ports
    SDKRuntime -.implements.-> Ports
    DifyCred -.implements.-> Ports
    FSWorkspace -.implements.-> Ports
    RedisDispatch --> Redis
    RedisConsume --> Redis
    RedisEvents --> Redis
    OrmRepo --> DB
    SDKRuntime --> SDK
    DifyCred --> Provider
    FSWorkspace --> FS
```

源代码依赖必须指向应用层。应用层定义它需要的接口，外层实现接口；`AgentExecutionUseCase` 不得 import `claude_agent_sdk`、Redis Client、SQLAlchemy ORM、ProviderManager 或文件系统实现。

## 7. 组件职责

| 组件 | 职责 | 不负责 |
|---|---|---|
| `PreviewExecutionService` | 校验 Preview readiness；确保配置已持久化；在同一事务中创建/定位 Conversation、Message、AgentExecution 与任务 Outbox | 执行 SDK、解析 SDK 事件、读取密钥 |
| `AgentTaskDispatcher` | 从 Outbox 幂等投递低延迟唤醒命令；重投未发布 Outbox | 保存业务终态、执行模型重试 |
| `AgentExecutionUseCase` | 通过 lease/fencing 领取任务；驱动单次尝试；加载可信上下文；调用 Runtime；发布中间事件；以 CAS 提交唯一终态与终态 Outbox | 队列消费循环、ORM 查询细节、SDK 类型判断 |
| `AgentExecutionSweeper` | 扫描过期 Queued/Running；将失租任务条件更新为 Failed 并写终态 Outbox | 自动重试模型执行、覆盖合法 Worker 的有效 lease |
| `AgentRuntime` | 接受运行请求，产出规范化 Runtime 事件 | Dify SSE 格式、数据库写入、租户授权决策 |
| `ExecutionRepository` | 加载可信执行上下文；以事务提交成功或失败结果；查询刷新所需状态 | SDK 调用、Redis 发布 |
| `CredentialResolver` | 按可信 tenant + provider + model 解析运行凭证 | 从任务载荷直接接受密钥、全局生产 fallback |
| `ExecutionEventPublisher` | 按任务发布有序实时事件 | 作为最终状态事实来源 |
| `WorkspaceProvider` | 构造并校验 App Workspace | 宣称提供容器或沙箱安全 |
| Worker Entrypoint | 构造具体 Adapter、启动消费循环、协调进程关闭 | 业务状态转换 |

## 8. 应用契约

### 8.1 执行命令与持久输入

Redis 命令只携带定位信息，不复制 query、tenant、App 或配置等数据库事实，也不携带密钥、ORM 实体或 SDK 对象：

```text
PreviewExecutionCommand
- task_id
- contract_version
```

Worker 通过 `task_id` 加载 `AgentExecution`，再沿 App → Agent → Snapshot → Conversation → Message 的 owner chain 重建 `TrustedExecutionContext`。执行输入以 Message.query、AgentExecution.config_snapshot_id 及其关联记录为准。

消费时必须验证 Snapshot 属于可信 tenant 和指定 Agent，且与 AgentExecution/Message 绑定一致；不得要求它仍是 Agent 当前 `active_config_snapshot_id`，否则用户保存下一版配置会使排队中的不可变任务错误失效。

`AgentExecution` 至少包含：

- `task_id`（唯一键）、`tenant_id`、`app_id`、`agent_id`、`config_snapshot_id`、`conversation_id`、`message_id`；
- `actor_id`、`actor_type`；
- `status`：`queued | running | completed | failed`；
- `attempt`、`lease_owner`、`lease_token`、`lease_expires_at`；
- `created_at`、`started_at`、`finished_at`；
- `error_category`、`diagnostic_code`、`safe_error_message`；
- 可选 usage、runtime_session_id 和结果摘要。

`AgentExecution` 负责任务生命周期、attempt、lease 和错误诊断；`Message` 负责用户可读的 query、answer、partial answer 和展示状态；`AgentRuntimeSession` 只保存后端会话，不得复用为单次执行状态。

### 8.2 Runtime 端口

```python
class AgentRuntime(Protocol):
    async def run(self, request: RuntimeRequest) -> AsyncIterator[RuntimeEvent]: ...
```

MVP 规范化事件：

- `TextDelta(sequence, text)`
- `RuntimeCompleted(sequence, usage, runtime_session_id?)`
- `RuntimeFailed(sequence, category, safe_message, diagnostic_code)`

应用层不接收 `AssistantMessage`、`StreamEvent`、`ResultMessage` 或 SDK Exception。

### 8.3 Preview 范围隔离

当前 `AgentAppService` 和 Worker 同时服务 Console 与 Service API。文本 MVP 只验收 Configure Preview，不能因替换共享 Worker 而静默改变 Service API 行为。

TRD 必须选定并验证以下一种方式：

- 为 Preview 创建独立的命令类型和 dispatch 路径，Service API 继续走旧路径直到其独立迁移阶段；或
- 允许两者复用同一新 Runtime，但保持 Service API 的现有输入、事件与持久化契约不变，并明确它不计入本 MVP 发布验收。

推荐第一种，以最小化未验收入口的行为变化；公共应用端口可以复用，交付入口和发布开关必须隔离。

### 8.4 事件发布契约

对 Web/SSE 保持以下产品事件：

- `message`
- `message_end`
- `error`

每个事件至少包含 `contract_version`、`task_id`、`conversation_id`、`message_id` 和单调递增 `sequence`。精确 Schema 由后续接口契约冻结。

## 9. SDK Adapter 设计

### 9.1 为什么文本 MVP 使用 `query()`

官方文档将 `query()` 定位为单次交换、自动连接管理、默认新 Session；`ClaudeSDKClient` 用于连续对话、interrupt 和显式生命周期。文本 MVP 是单轮新会话，且明确不续接历史 CLI Session，因此 `query()` 更符合当前范围。

选择 `query()` 不意味着长期绑定：应用层只依赖 `AgentRuntime`。多轮阶段可在 Adapter 内改用 `ClaudeSDKClient`，不改变 Worker 用例、任务命令或 SSE 产品契约。

`query()` 不支持主动 interrupt。lease/sweeper 只能保证业务状态收口，不能证明底层 SDK Runtime 已停止消耗资源。TRD 必须配置并验证 API timeout、重试上限和 stream watchdog；如果文本 MVP 要求主动中断或无法用受控超时回收资源，则即使仍是单轮，也应改用支持 `interrupt()` 的 `ClaudeSDKClient`。

### 9.2 选项边界

MVP Adapter 应显式构造 `ClaudeAgentOptions`：

- `model`：来自已验证的 Anthropic Provider Claude 模型；
- `system_prompt`：来自不可变配置快照；
- `cwd`：来自校验后的 per-App Workspace；
- `env`：只声明本次租户运行需要覆盖/增加的变量；注意 SDK 会将其合并到继承的进程环境，不能把它误认为干净环境白名单；
- `include_partial_messages=True`：支持文本增量；
- `setting_sources=[]`：禁用用户、项目和本地文件设置；托管策略不受此字段控制，必须在目标环境验证；
- `tools=[]`、`mcp_servers={}`、`strict_mcp_config=True`：文本 MVP 不开放默认工具或 MCP；
- `skills=[]`、`agents=None`、`plugins=[]`，且不使用 Claude Code tools preset 或 `allowed_tools`；
- 不配置 `fallback_model`；
- 不使用 `continue_conversation` 或 `resume`。

### 9.3 文本累积与单 Outcome

Adapter 在迭代期间只即时产出 `TextDelta`，最终只产出一次 `RuntimeCompleted` 或 `RuntimeFailed`：

1. 在线文本只取主 Session `StreamEvent` 的 text delta；按 SDK event UUID，并在需要时结合 message/content block index 去重。
2. 应用层为已接受的 delta 分配单调递增 sequence，并使用同一 accumulator 生成 SSE 和最终持久化 answer。
3. 完整 `AssistantMessage` 默认只作一致性检查；整次调用没有 partial text 时，才允许用其 TextBlock 降级生成文本。
4. `ResultMessage.result` 不得再与 accumulator 拼接。
5. 收到 `ResultMessage` 时只记录候选 outcome，让 iterator 自然结束，并捕获尾部可能抛出的普通 Exception。
6. Adapter 结合 Result 与尾部异常统一裁决一次最终 outcome。成功必须同时满足 `subtype="success"`、`is_error=False`，且 `terminal_reason` 不是 aborted/error 类。
7. `AssistantMessage.error`、error subtype、`is_error=True`、尾部异常或缺失合法 Result 均导向失败候选。
8. 未知消息不发布用户事件，只作结构化诊断。

SDK 文档提示不要用 `break` 提前退出消息迭代，否则可能产生 asyncio cleanup 问题。该裁决流程既避免 cleanup 问题，也防止 Result 后异常产生第二终态。

### 9.4 禁止的业务侧行为

- `asyncio.create_subprocess_exec("claude", ...)`
- 构造 `--output-format stream-json` 等 CLI 参数
- 读取和解析 CLI stdout/stderr JSON 行
- 根据 CLI exit code 决定业务状态
- 使用 OS signal 作为 Runtime 端口
- SDK 失败后回退旧 Adapter

## 10. 状态、数据所有权与一致性

### 10.1 事实来源

| 数据 | 事实来源 | Redis 角色 |
|---|---|---|
| Agent 配置及快照 | PostgreSQL | 无 |
| Conversation / Message | PostgreSQL | 无 |
| AgentExecution 状态、attempt、lease 与错误 | PostgreSQL | 无 |
| Message answer 与展示状态 | PostgreSQL | 无 |
| 实时文本与终止通知 | PostgreSQL/Outbox 为刷新与可靠发布事实；Redis Stream 为在线传输 | 短期事件缓存 |
| 任务等待与投递状态 | PostgreSQL AgentExecution + Task Outbox | Redis List 仅为低延迟唤醒通道 |
| 租户凭证 | Dify Provider 配置 | Provider 缓存可使用 Redis |

### 10.2 任务状态机

```mermaid
stateDiagram-v2
    [*] --> Queued: Message + Execution + Task Outbox 同事务创建
    Queued --> Running: Worker 以 CAS 领取 lease
    Queued --> Failed: 上下文/凭证失败或排队超时
    Running --> Running: 当前 lease token 续租
    Running --> Completed: 当前 lease token 提交成功结果
    Running --> Failed: 当前 lease token 提交失败结果
    Running --> Failed: Sweeper 收口过期 lease
    Completed --> [*]
    Failed --> [*]
```

Worker 以数据库条件更新从 `queued` 领取为 `running`，写入 `lease_owner`、`lease_token` 和 `lease_expires_at`。所有续租、增量提交和终态提交都携带 fencing token；状态或 token 不匹配时，迟到 Worker 不得写 answer 或终态事件。Sweeper 扫描过期 `running` 并直接收口为 `failed(worker_lost)`，不自动重试模型执行；同时扫描陈旧 `queued` 与未发布 Task Outbox，保证任务不会因 Redis 投递窗口永久遗漏。

### 10.3 终态提交顺序

创建与投递：

1. 在一个数据库事务中创建 Message、`AgentExecution(status=queued)` 和 Task Outbox；
2. Outbox Relay 将版本化 `task_id` 命令幂等投递 Redis List；
3. Worker 以数据库 CAS + lease token 领取任务。

正常完成：

1. 接收并累积 Runtime 文本事件；
2. 以当前 lease token 在一个事务中条件更新 AgentExecution、Message.answer/状态，并插入 `message_end` Terminal Outbox；
3. Terminal Outbox Relay 幂等发布 `message_end`；
4. 事务提交使 lease 失效，迟到 Worker 无权再写。

失败或 Sweeper 收口：

1. 保留已接收部分文本（Sweeper 只能使用已持久化的 checkpoint）；
2. 以当前 lease token 或 Sweeper 的过期条件，在一个事务中更新 AgentExecution、Message 失败状态，并插入 `error` Terminal Outbox；
3. Relay 幂等发布唯一 `error`。

数据库不可用时不能宣告持久业务终态。在线连接可收到明确标记为传输/服务不可用的临时诊断，但不得冒充已持久化的 Execution Failed；Outbox 和 Sweeper 在数据库恢复后完成业务终态收口。

### 10.4 单终止不变量

数据库状态机、lease fencing 和终态 Outbox 共同保证：

- `completed` 与 `failed` 是互斥终态，只有匹配当前 lease token 的非终态记录可被 CAS 更新；
- 每种终止事件使用 `task_id + event_type + contract_version` 唯一幂等键；
- Sweeper 收口后，旧 Worker 即使返回也不能覆盖终态或发布另一终态；
- 发布失败由 Outbox Relay 重试，不反向修改已提交数据库终态；
- SSE 断开不取消 Worker，Worker继续提交最终状态。

## 11. 租户、安全与凭证边界

1. Controller 根据登录态解析 Agent，但 Worker 仍必须重新验证完整 owner chain。
2. `tenant_hint` 不可用于直接读取 Provider 凭证。
3. 只有 `TrustedExecutionContext.tenant_id` 可传给 `CredentialResolver`。
4. 凭证不进入 Task Command、领域事件、SSE、Message、普通日志或诊断码。
5. 生产多租户路径不允许回退全局 `ANTHROPIC_API_KEY`；缺少租户凭证即失败，并从 Agent Worker 容器环境移除全局 Key。
6. `ClaudeAgentOptions.env` 会叠加到继承环境，不能提供干净环境。TRD 必须验证 SDK/Transport 是否支持显式干净 subprocess 环境；若不支持，Worker 进程和容器本身必须使用严格裁剪的环境，不能放置可被所有租户 Runtime 继承的敏感变量。
7. 文本 MVP 使用 `tools=[]`、`mcp_servers={}`、`strict_mcp_config=True`、`setting_sources=[]`、`skills=[]`、`agents=None`、`plugins=[]`；通过真实 SDK init/system message contract test 验证工具清单为空。托管策略仍可能加载，必须纳入环境限制说明。
8. 锁定经验证且晚于 0.1.59 的具体 `claude-agent-sdk` 版本，避免 `setting_sources=[]` 的已知旧版本语义问题。
9. `cwd` 只限定工作目录，不构成对恶意代码的沙箱。Workspace 路径继续由服务端根据已验证的 App ID 构造，并执行 UUID 与路径穿越校验。

## 12. 正常与失败时序

### 12.1 正常流程

```mermaid
sequenceDiagram
    participant UI as Preview
    participant API as Flask API
    participant DB as PostgreSQL
    participant Q as Redis Queue
    participant W as AgentExecutionUseCase
    participant R as ClaudeAgentSdkRuntime
    participant E as Redis Event Stream

    UI->>API: POST chat-messages
    API->>DB: transaction: Message + AgentExecution + Task Outbox
    API-->>UI: SSE subscription
    DB->>Q: Outbox relay dispatch task_id
    Q->>W: consume task_id
    W->>DB: CAS claim lease + load TrustedExecutionContext
    W->>R: run(RuntimeRequest)
    loop partial text
        R-->>W: TextDelta(sequence, text)
        W->>E: publish message
        E-->>API: stream event
        API-->>UI: SSE message
    end
    R-->>W: RuntimeCompleted
    W->>DB: CAS transaction: answer + completed + terminal outbox
    DB->>E: Outbox relay publishes message_end
    E-->>API: terminal event
    API-->>UI: SSE message_end
```

### 12.2 Runtime 失败

```mermaid
sequenceDiagram
    participant UI as Preview
    participant W as AgentExecutionUseCase
    participant R as ClaudeAgentSdkRuntime
    participant DB as PostgreSQL
    participant E as Redis Event Stream

    R-->>W: TextDelta(some partial text)
    W->>E: publish message
    R-->>W: RuntimeFailed / exception
    W->>DB: CAS transaction: partial answer + failed + terminal outbox
    DB->>E: Outbox relay publishes unique error
    E-->>UI: SSE error
    Note over UI,DB: 刷新后仍显示 partial answer + failed
```

## 13. 部署拓扑与 Composition Root

首期继续使用独立 `agent_worker` 进程/容器。Worker EntryPoint 是唯一 composition root，负责：

- 创建 Redis Task Consumer 和 Event Publisher；
- 创建 SQLAlchemy Repository Adapter；
- 创建 Dify Credential Resolver；
- 创建 Workspace Provider；
- 创建 Claude Agent SDK Runtime Adapter；
- 将上述实现注入 `AgentExecutionUseCase`；
- 管理消费循环、lease renewer、Outbox relay、Sweeper 和 Worker 进程优雅关闭。

Entrypoint 可以进行 Redis、DB、Workspace 和 SDK 可加载性预检，但不得直接调用系统 `claude --version`。SDK 运行时依赖的打包方式由 TRD 按官方受支持安装方式验证。

## 14. 演进路径

| 阶段 | 架构变化 | 稳定边界 |
|---|---|---|
| 文本 MVP | `query()` 单轮、AgentExecution、Outbox、lease/fencing、Sweeper、三类产品事件 | Commands、Runtime Events、Ports |
| 新 SDK 多轮 | Adapter 内改用 `ClaudeSDKClient`；引入 SDK Session 持久化 | 执行用例与 SSE 契约不变 |
| 停止与超时 | Runtime Port 增加受控 cancel/interrupt；完善状态机 | 不暴露 OS signal |
| 工具能力 | 扩展规范化 Tool Events、权限策略与持久化 | SDK Tool 类型不越界 |
| 后台恢复 | 在已有持久执行与 lease 基础上增加可控自动重试、断线事件续传和更强队列调度 | Task Command 保持版本化 |
| 生产治理 | 租户预算、公平调度、审计、指标、水平扩容 | Ports 与事实来源不变 |
| 网络服务化 | 将 Ports 暴露为版本化服务协议 | Web/Runtime 数据所有权先明确 |

多轮阶段的 Session 持久化必须采用 `session_store → PostgreSQL` 降级策略，避免只依赖 Anthropic 或单机本地 transcript；具体契约另行设计。

## 15. 架构不变量

1. 应用层不得 import Claude Agent SDK、Redis Client、SQLAlchemy ORM 或 ProviderManager。
2. 业务代码不得自行启动 Claude CLI subprocess。
3. Message、AgentExecution 和 Task Outbox 必须在同一事务中创建。
4. 每个任务必须通过数据库 CAS、lease fencing、Sweeper 与 Terminal Outbox 最终且只能进入一个终态。
5. 成功/失败终止事件只能由对应数据库终态事务中的 Outbox 幂等发布。
6. Redis 不作为最终业务状态事实来源。
7. Worker 只从 `task_id` 加载事实，不信任 Redis 载荷中的 tenant/query/config。
8. 凭证不得进入任务载荷、事件、消息或普通日志。
9. 生产不允许跨租户全局凭证 fallback。
10. SDK 原始类型不得越过 Runtime Adapter。
11. 未知 SDK 事件不得破坏文本流或生成第二终态。
12. 文本 MVP 不启用工具、MCP 或历史 Session resume。
13. 迟到 Worker 的 lease token 不匹配时不得写答案或终态。

建议用依赖规则测试、类型边界测试、Runtime contract tests、双租户测试和真实 Preview 联调共同执行这些不变量。

## 16. 风险与限制

| 风险 | 影响 | 应对 |
|---|---|---|
| 官方 SDK 版本仍暴露底层 CLI/进程差异 | 文档和部署认知再次漂移 | 锁定 SDK 版本；以 SDK API 为业务边界；验证官方安装产物 |
| SDK partial event 与完整 AssistantMessage 重复 | 文本重复 | Adapter 以 StreamEvent 为主，建立 message/sequence 去重策略 |
| ResultMessage 可先 yield 后再抛普通 Exception | 产生双终态 | 终态闩锁；自然完成迭代；以最终状态机统一收口 |
| Worker crash、卡死或迟到结果 | 任务永久 Running 或旧 Worker 覆盖终态 | AgentExecution lease/fencing + Sweeper；失租任务失败收口，迟到写入被 CAS 拒绝 |
| DB 状态与 Redis 投递/终止事件双写 | 孤儿任务或终态事件丢失 | Task/Terminal Outbox 与业务状态同事务，Relay 幂等发布 |
| `query()` 无 interrupt | 业务状态已失败但底层仍消耗资源 | 受控 timeout/retry/watchdog；若需主动回收改用 ClaudeSDKClient |
| SDK 子进程继承 Worker 环境 | 跨租户或平台 secret 暴露 | 移除全局 Key；验证干净 Transport，或严格裁剪 Worker 容器环境并做进程级测试 |
| Worker 仍直连 Dify DB 和 ProviderManager | 独立服务化受限 | 通过 Ports 隔离；网络拆分时替换 Adapter |
| per-App Workspace 被不同用户共享 | 文件数据隔离风险 | 文本 MVP 禁用工具；沙箱与 Workspace 粒度另行决策 |
| 旧文档与新口径冲突 | 实现按旧 ADR 回退 | 新增 ADR 显式 supersede；同步 Brief/PRD 用词 |

## 17. ADR 清单

### P0：进入 TRD 前必须确认

1. **SDK Runtime 边界**：移除自管 CLI、官方 SDK 仍管理 Claude Code Runtime；替代旧 Q2-Q4。
2. **Runtime 服务边界与数据所有权**：首期独立 Worker、非网络微服务；Worker 对 DB/Provider 的访问仅经 Ports。
3. **SDK 环境与文本隔离**：锁定版本；明确继承环境、工具/MCP/settings/skills/plugins 关闭策略及真实 contract test。
4. **持久执行与可靠投递**：AgentExecution、Task/Terminal Outbox、lease/fencing、Sweeper 和迟到 Worker 规则。
5. **内部事件契约**：单 Outcome、文本去重、version、sequence、未知事件和唯一终止规则。
6. **凭证解析**：只允许可信 tenant 的 Provider 凭证，生产禁用全局 fallback。
7. **Preview 范围边界**：隔离 Preview 入口，避免共享 Worker 使 Service API 被隐式迁移；或明确共享 Runtime 但保持 Service API 契约不变且不计入验收。
8. **单轮 Runtime 入口**：文本 MVP 使用 `query()`，并明确 timeout/watchdog 与无 interrupt 限制；多轮阶段在 Runtime Adapter 内迁移到 `ClaudeSDKClient`。

### P1：对应能力阶段再确认

- SDK Session 与 `session_store → PostgreSQL` 降级策略；
- 自动重试策略、断线事件续传和高级队列调度；
- Sandbox backend、Workspace 粒度和权限/网络策略；
- 原生 asyncio Worker 与 Celery/其他执行框架的重新评估条件；
- 独立 HTTP/gRPC Runtime 的拆分触发条件。

## 18. TRD 输入

TRD 必须在本架构边界内进一步定义：

1. 具体目录、类、Protocol 和 composition root；
2. 官方 SDK 版本、安装方式及 `query()` 精确调用；
3. Worker/SDK 子进程环境隔离机制，以及工具/MCP/settings/skills/plugins 的受控默认值；
4. SDK Message 到 Runtime Event 的单 Outcome 与文本去重字段级算法；
5. SSE `message`、`message_end`、`error` 的版本化 Schema；
6. AgentExecution、Outbox、Message 完成/失败状态的数据模型、约束、索引与 migration；
7. 刷新后 Conversation 定位和失败状态展示；
8. Task/Terminal Outbox relay、Redis key/Stream、lease/renew/sweeper、fencing token、幂等键和清理策略；
9. 稳定错误分类（至少覆盖 invalid_config、credential_missing、authentication_failed、model_unsupported、runtime_unavailable、runtime_start_failed、runtime_call_failed、stream_interrupted、timeout、worker_lost、persistence_failed、internal_error）、用户文案和诊断码；
10. CLI 自管实现、配置、Docker 依赖和测试的删除清单；
11. 单元、contract、租户、浏览器 E2E 和真实完整链路测试；
12. 发布、回滚及禁止旧 Adapter 回退的验证方式。

## 19. 上游同步状态

已同步修订 Product Brief、PRD 与 Addendum 中“完全无 CLI 进程”的不准确表述，统一为“无业务侧自管 CLI，官方 SDK 管理其受支持 Claude Code Runtime”。产品意图不变：用户和 AgentForge 业务代码不再安装、配置或直接控制独立 Claude CLI。

进入 TRD 前仍需新增 ADR 显式 supersede：

- 旧 `agent-sdk-mvp-architecture-decisions.md` 的 Q2-Q4、Q8；
- 旧凭证 ADR 的全局 `ANTHROPIC_API_KEY` fallback；
- 旧领域文档中 Redis List 的 at-least-once 结论。
