# Agent SDK MVP — 领域建模

> 状态: 已废弃 | 日期: 2026-09-02
>
> **本文档属 agent-sdk-mvp 旧方案（Claude session 走数据库 + 全局 Worker + CLI subprocess），已于 2026-09-02 整族废弃归档。** 设计方向已被 app-runtime 容器化方案取代；但对应旧运行时代码（`api/core/agent_sdk/worker.py`、`adapter.py`、`event_translator.py` 等）仍部分存在于仓库且仍是主聊天链路，退役见活跃需求 [remove-legacy-agent-runtime](../../01-需求池/remove-legacy-agent-runtime.md)。取代方案见活跃目录 `04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md`，本族索引见 [README](./README.md)。
>
> （原状态行：状态: 已确认 | 日期: 2026-08-09）

## 关联文档

- PRD: [agent-sdk-mvp](./02-PRD-agent-sdk-mvp.md)
- TRD: [agent-sdk-mvp](./03-TRD-agent-sdk-mvp.md)
- 代码架构设计: [agent-sdk-mvp-codebase-design](./04-agent-sdk-mvp-codebase-design.md)
- 架构决策: [agent-sdk-mvp-architecture-decisions](./10-agent-sdk-mvp-architecture-decisions.md)
- 凭证管理: [agent-sdk-mvp-credential-management](./10-agent-sdk-mvp-credential-management.md)
- 异步执行层: [agent-sdk-mvp-async-worker-tech](./10-agent-sdk-mvp-async-worker-tech.md)

---

## 1. 限界上下文划分

### 1.1 上下文地图

```mermaid
graph TB
    subgraph Authoring["Authoring 上下文 (配置域)"]
        Agent["Agent<br/>agents 表"]
        Snapshot["AgentConfigSnapshot<br/>agent_config_snapshots 表"]
        Draft["AgentConfigDraft<br/>agent_config_drafts 表"]
        Soul["AgentSoulConfig<br/>Pydantic 值对象"]
        Workspace["Workspace<br/>文件系统 /data/workspaces/{app_id}/"]
    end

    subgraph Execution["Execution 上下文 (执行域)"]
        Task["Task<br/>Redis 瞬态"]
        Session["AgentRuntimeSession<br/>agent_runtime_sessions 表"]
        Adapter["ClaudeAdapter<br/>subprocess 封装"]
        EventStream["Event Stream<br/>Redis Stream 瞬态"]
    end

    subgraph Conversation_ctx["Conversation 上下文 (对话域)"]
        Conv["Conversation<br/>conversations 表"]
        Msg["Message<br/>messages 表"]
        Thought["MessageAgentThought<br/>message_agent_thoughts 表"]
    end

    subgraph Platform["Platform 上下文 (平台基座 - 已有)"]
        App["App<br/>apps 表"]
        Tenant["Tenant<br/>tenants 表"]
        Account["Account<br/>accounts 表"]
        EndUser["EndUser<br/>end_users 表"]
        Credential["ProviderCredential<br/>provider_credentials 表"]
        BroadcastChannel["BroadcastChannel<br/>Redis Streams"]
    end

    Authoring -->|"Snapshot ID<br/>(config_snapshot_id)"| Execution
    Execution -->|"message_id,<br/>conversation_id"| Conversation_ctx
    Execution -->|"XADD events"| BroadcastChannel
    BroadcastChannel -->|"SSE stream"| Conv

    Platform -.->|"tenant_id 贯穿"| Authoring
    Platform -.->|"tenant_id 贯穿"| Execution
    Platform -.->|"tenant_id 贯穿"| Conversation_ctx

    Credential -->|"API Key 解密"| Adapter
```

### 1.2 上下文职责与代码边界

| 上下文 | 职责 | 代码边界 | 核心文件 |
|--------|------|---------|---------|
| **Authoring** | Agent 应用的创建、配置、版本管理 | `models/agent.py`, `models/agent_config_entities.py`, `services/agent_app_service.py`(新增) | Agent, AgentConfigSnapshot, AgentSoulConfig |
| **Execution** | 任务调度、subprocess 管理、事件流 | `core/agent_sdk/`(新增), `entrypoints/agent_worker.py`(新增) | Task(Redis), AgentRuntimeSession, ClaudeAdapter |
| **Conversation** | 对话历史的持久化和检索 | `models/model.py`, `services/conversation_service.py`, `services/message_service.py` | Conversation, Message, MessageAgentThought |
| **Platform** | 多租户、认证、凭证、事件通道 | `models/model.py`, `models/account.py`, `models/provider.py`, `libs/broadcast_channel/`, `extensions/` | App, Tenant, Account, ProviderCredential, BroadcastChannel |

### 1.3 上下文间通信机制

| 源 → 目标 | 机制 | 数据载体 | 一致性 |
|-----------|------|---------|--------|
| Authoring → Execution | Redis list `lpush("agent_tasks", payload)` | TaskPayload JSON | 最终一致（异步投递） |
| Execution → Conversation | `asyncio.to_thread()` 包装同步 SQLAlchemy | INSERT Message, MessageAgentThought | 强一致（DB 事务） |
| Execution → Client | Redis Streams `XADD(key, {"data": payload})` | TranslatedEvent JSON | 最终一致（可回放） |
| Client → Execution | Redis key `setex("generate_task_stopped:{task_id}", 600, 1)` | 存在性标志 | 最终一致（≤1s 轮询） |
| Execution → Authoring | `asyncio.to_thread()` 更新 AgentRuntimeSession | session_id, status | 强一致 |

---

## 2. 统一语言词汇表

### 2.1 Authoring 域

**Agent App**:
一个已配置的 Agent 应用实例。用户创建、编辑、发布。代表"这个 Agent 做什么"的蓝图。
_Avoid_: Bot, assistant, chatbot
_Code_: `App(mode=AppMode.AGENT)` + `Agent(source=AgentSource.AGENT_APP)` 1:1 绑定
_File_: `models/model.py:382` (AppMode.AGENT), `models/agent.py:146` (Agent)

**Soul Config**:
Agent 的行为蓝图——system prompt、模型选择、工具权限、SDK 参数。定义"Agent 是谁"。不可变快照存储于 AgentConfigSnapshot。
_Avoid_: Settings, preferences, profile
_Code_: `AgentSoulConfig` (Pydantic, extra="forbid")
_File_: `models/agent_config_entities.py:794`

**Config Snapshot**:
Soul Config 的不可变冻结副本。Session 创建时绑定一个 Snapshot，确保执行期间配置不变。
_Avoid_: Version（用户面向的发布概念）, revision（审计概念）
_Code_: `AgentConfigSnapshot.config_snapshot` (JSONModelColumn)
_File_: `models/agent.py:299`

**SDK Config**:
Soul Config 中 Claude Agent SDK 专属的运行时参数子集。TRD 要求新增。
_Avoid_: Runtime config（太泛）
_Code_: `AgentSoulSdkConfig` (待新增于 `agent_config_entities.py`)
_Fields_: max_turns, max_budget_tokens, effort, permission_mode, allowed_tools, disallowed_tools

**Workspace**:
Agent App 的文件系统沙箱。同一 App 的所有 Session 共享一个 Workspace 目录。生命周期绑定 App。
_Avoid_: Sandbox（安全概念）, environment（太泛）, project directory（IDE 概念）
_Code_: 文件系统路径 `/data/workspaces/{app_id}/`
_Rule_: ADR Q5 决策，App 创建时创建，App 删除时延迟 7 天清理

### 2.2 Execution 域

**Task**:
从 Flask 投递到 Worker 的一个执行单元——"在这个 Session 上下文中执行这条用户消息"。瞬态，完成或失败后即消失。
_Avoid_: Job（Celery 概念）, request（HTTP 概念）, command（CLI 概念）
_Code_: Redis list 中的 JSON payload，无持久模型
_Lifecycle_: Queued → Running → Completed/Terminated

**Session**:
一个运行中的 Agent 实例，由单个 Claude CLI subprocess 支撑。持有对话上下文；可断开后通过 resume 恢复。
_Avoid_: Connection（网络层概念）, process（实现细节）, instance（太泛）
_Code_: `AgentRuntimeSession` (`agent_runtime_sessions` 表)
_File_: `models/agent.py:435`
_Key fields_: `backend_run_id` = SDK session ID, `session_snapshot` = resume token

**Worker**:
消费 Task 的 asyncio 进程。管理 subprocess 生命周期。与 Flask/gevent 完全进程隔离。
_Avoid_: Consumer（太泛）, executor（Java 概念）, runner（测试概念）
_Code_: `core/agent_sdk/worker.py` (待新增)

**Event**:
Agent 执行过程中的单个流式通知。六种类型：message, tool_call, tool_result, thinking, error, message_end。
_Avoid_: Notification（推送概念）, signal（OS 概念）, callback（回调概念）
_Code_: Redis Stream 中的 JSON 消息，field name `b"data"`

**Stop Signal**:
请求终止运行中 Task 的意图表达。通过 Redis key 存在性传递，Worker 每秒轮询检测。
_Avoid_: Cancel（暗示可恢复）, abort（暗示数据丢失）, kill（暗示立即终止）
_Code_: Redis key `generate_task_stopped:{task_id}`, TTL 600s
_File_: `core/app/apps/base_app_queue_manager.py:239`

### 2.3 Conversation 域

**Conversation**:
用户与 Agent App 之间的多轮对话线程。跨越多条 Message 和多个 Session（通过 resume）。
_Avoid_: Chat（口语化）, thread（编程概念）, dialog（UI 概念）
_Code_: `Conversation` (`conversations` 表)
_File_: `models/model.py:1162`

**Message**:
单次交换单元——用户输入（query）或 Agent 回复（answer）。对话历史的原子持久化单位。
_Avoid_: Turn（暗示双向）, exchange（暗示同步）, utterance（NLP 概念）
_Code_: `Message` (`messages` 表)
_File_: `models/model.py:1527`

**Agent Thought**:
Agent 在一条 Message 中的工具调用记录。包含 tool_name、tool_input、observation。
_Avoid_: Step（workflow 概念）, action（UI 概念）
_Code_: `MessageAgentThought` (`message_agent_thoughts` 表)
_File_: `models/model.py:2509`

### 2.4 Platform 域（已有概念）

**Broadcast Channel**:
Redis Streams 事件传递机制。Worker 发布 Event；Flask 消费并中继为 SSE。
_Avoid_: Event bus（暗示解耦总线）, message queue（暗示队列语义）, pub/sub（Redis PubSub 是不同实现）
_Code_: `StreamsBroadcastChannel` / `StreamsTopic`
_File_: `libs/broadcast_channel/redis/streams_channel.py:18`
_Wire format_: `XADD key {b"data": json_bytes}`, `maxlen=5000`, `expire=600s`

---

## 3. 聚合与实体关系

### 3.1 聚合结构图

```mermaid
erDiagram
    %% Authoring Aggregate
    App ||--o| Agent : "1:1 via Agent.app_id"
    Agent ||--o{ AgentConfigSnapshot : "agent_id"
    Agent ||--o| AgentConfigSnapshot : "active_config_snapshot_id"
    AgentConfigSnapshot ||--|| AgentSoulConfig : "config_snapshot JSON"
    App ||--|| Workspace : "path=/data/workspaces/{app_id}/"

    %% Execution Aggregate
    AgentRuntimeSession }o--|| Agent : "agent_id"
    AgentRuntimeSession }o--|| AgentConfigSnapshot : "agent_config_snapshot_id"
    AgentRuntimeSession }o--|| Conversation : "conversation_id"

    %% Conversation Aggregate
    Conversation }o--|| App : "app_id"
    Conversation ||--o{ Message : "conversation_id FK"
    Message ||--o{ MessageAgentThought : "message_id FK"

    %% Platform
    App }o--|| Tenant : "tenant_id"
    Agent }o--|| Tenant : "tenant_id"
    Conversation }o--|| Tenant : "implicit via App"
    AgentRuntimeSession }o--|| Tenant : "tenant_id"
```

### 3.2 聚合根与边界

| 聚合 | 聚合根 | 内部实体 | 值对象 | 表名 |
|------|--------|---------|--------|------|
| **Agent App** | `Agent` | `AgentConfigSnapshot` | `AgentSoulConfig`, `AgentSoulSdkConfig`, `AgentSoulModelConfig`, `WorkspacePath` | `agents`, `agent_config_snapshots` |
| **Task** (瞬态) | Task ID (string) | — | `TaskPayload`, `StopSignal` | 无（Redis list + key） |
| **Session** | `AgentRuntimeSession` | — | `TokenUsage` | `agent_runtime_sessions` |
| **Conversation** | `Conversation` | `Message`, `MessageAgentThought` | `Event`, `TranslatedEvent` | `conversations`, `messages`, `message_agent_thoughts` |

### 3.3 实体字段级映射

#### Agent (聚合根)

| 领域属性 | DB 字段 | 类型 | 说明 |
|---------|---------|------|------|
| 标识 | `id` | StringUUID (PK) | UUIDv7 |
| 租户 | `tenant_id` | StringUUID | 租户隔离键 |
| 名称 | `name` | String(255) | |
| 种类 | `agent_kind` | EnumText | 当前仅 `DIFY_AGENT` |
| 范围 | `scope` | EnumText | `ROSTER` / `WORKFLOW_ONLY` |
| 来源 | `source` | EnumText | `AGENT_APP` / `ROSTER` / `WORKFLOW` / `IMPORTED` / `SYSTEM` |
| 关联 App | `app_id` | StringUUID (nullable) | → `apps.id` |
| 当前快照 | `active_config_snapshot_id` | StringUUID (nullable) | → `agent_config_snapshots.id` |
| 有模型 | `active_config_has_model` | Boolean | 快速判断是否可调用 |
| 生命周期 | `status` | EnumText | `ACTIVE` / `ARCHIVED` |

#### AgentConfigSnapshot (实体)

| 领域属性 | DB 字段 | 类型 | 说明 |
|---------|---------|------|------|
| 标识 | `id` | StringUUID (PK) | UUIDv7 |
| 所属 Agent | `agent_id` | StringUUID | → `agents.id` |
| 版本号 | `version` | Integer | 同一 Agent 唯一 |
| 灵魂配置 | `config_snapshot` | JSONModelColumn(AgentSoulConfig) | 不可变 JSON blob |
| 摘要 | `summary` | LongText (nullable) | |
| 唯一约束 | — | — | `(agent_id, version)` UNIQUE |

#### AgentRuntimeSession (聚合根)

| 领域属性 | DB 字段 | 类型 | 说明 |
|---------|---------|------|------|
| 标识 | `id` | StringUUID (PK) | UUIDv7 |
| 所属者类型 | `owner_type` | EnumText | `CONVERSATION`(MVP 使用) / `WORKFLOW_RUN` |
| SDK Session ID | `backend_run_id` | String(255) (nullable) | Claude SDK session 标识 |
| Resume Token | `session_snapshot` | LongText | SDK 完整状态 JSON |
| 关联对话 | `conversation_id` | StringUUID (nullable) | → `conversations.id` |
| 配置快照 | `agent_config_snapshot_id` | StringUUID (nullable) | → `agent_config_snapshots.id` |
| 生命周期 | `status` | EnumText | `ACTIVE` / `CLEANED` |
| HITL 表单 | `pending_form_id` | StringUUID (nullable) | 未来扩展 |
| HITL 工具调用 | `pending_tool_call_id` | String(255) (nullable) | 未来扩展 |
| 唯一约束 | — | — | `(tenant_id, conversation_id, agent_id, agent_config_snapshot_id)` WHERE conversation_id IS NOT NULL |

#### Conversation (聚合根)

| 领域属性 | DB 字段 | 类型 | 说明 |
|---------|---------|------|------|
| 标识 | `id` | StringUUID (PK) | uuid4 |
| 关联 App | `app_id` | StringUUID | → `apps.id` |
| 模式 | `mode` | EnumText(AppMode) | `agent` |
| 来源 | `from_source` | EnumText | `api` / `console` |
| Console 用户 | `from_account_id` | StringUUID (nullable) | → `accounts.id` |
| API 用户 | `from_end_user_id` | StringUUID (nullable) | → `end_users.id` |
| 软删除 | `is_deleted` | Boolean | default false |
| 注意 | — | — | **无 agent_id 字段**，Agent 通过 App.bound_agent_id 间接关联 |

#### Message (实体)

| 领域属性 | DB 字段 | 类型 | 说明 |
|---------|---------|------|------|
| 标识 | `id` | StringUUID (PK) | uuid4 |
| 关联对话 | `conversation_id` | StringUUID (FK) | → `conversations.id` |
| 用户输入 | `query` | LongText | |
| Agent 回复 | `answer` | LongText | |
| 状态 | `status` | EnumText(MessageStatus) | `NORMAL` / `PAUSED` / `ERROR` |
| 元数据 | `message_metadata` | LongText (nullable) | JSON，存 usage 等 |
| App 模式 | `app_mode` | EnumText(AppMode) (nullable) | 反规范化 |

#### MessageAgentThought (实体)

| 领域属性 | DB 字段 | 类型 | 说明 |
|---------|---------|------|------|
| 标识 | `id` | StringUUID (PK) | uuid4 |
| 关联消息 | `message_id` | StringUUID | → `messages.id` |
| 顺序 | `position` | Integer | 同一 Message 内排序 |
| 工具名 | `tool` | LongText (nullable) | 分号分隔多工具名 |
| 工具输入 | `tool_input` | LongText (nullable) | JSON: tool_name → input dict |
| 工具输出 | `observation` | LongText (nullable) | JSON: tool_name → output dict, **TRD 要求 32KB 截断** |
| 思考 | `thought` | LongText (nullable) | Agent 推理文本 |
| Token 数 | `tokens` | Integer (nullable) | |

---

## 4. 值对象定义

| 值对象 | 字段 | 相等性规则 | 代码位置 |
|--------|------|-----------|---------|
| **AgentSoulConfig** | schema_version, prompt, tools, knowledge, human, env, config_skills, config_files, files, sandbox, memory, model, app_features, app_variables, sdk(待新增) | 所有字段深度相等 | `agent_config_entities.py:794` |
| **AgentSoulSdkConfig** (待新增) | max_turns(int=200), max_budget_tokens(int\|None), effort(Literal), permission_mode(Literal), allowed_tools(list[str]), disallowed_tools(list[str]) | 所有字段相等 | `agent_config_entities.py` 待新增 |
| **AgentSoulModelConfig** | plugin_id, model_provider, model, credential_ref, model_settings | 所有字段相等 | `agent_config_entities.py:777` |
| **WorkspacePath** | app_id → `/data/workspaces/{app_id}/` | app_id 字符串相等 | `core/agent_sdk/workspace.py` 待新增 |
| **TaskPayload** | task_id, app_id, agent_id, config_snapshot_id, conversation_id, message_id, query, resume_session_id, tenant_id, user_id, user_type | task_id 相等 | `core/agent_sdk/types.py` 待新增 |
| **AgentEvent** | type(discriminator), data(dict) | 内容相等（无标识） | `core/agent_sdk/types.py` 待新增 |
| **TranslatedEvent** | event(SSE event name), data(dict) | 内容相等 | `core/agent_sdk/types.py` 待新增 |
| **TokenUsage** | input_tokens, output_tokens, total_tokens | 所有字段相等 | `core/agent_sdk/types.py` 待新增 |
| **StopSignal** | task_id | task_id 相等 | Redis key 抽象 |

---

## 5. 领域事件清单

### 5.1 跨上下文事件

| 事件 | 触发条件 | 载荷 | 传递机制 | 消费者 | 一致性 |
|------|---------|------|---------|--------|--------|
| **TaskDispatched** | Flask 收到 chat-messages POST | TaskPayload (task_id, app_id, agent_id, config_snapshot_id, conversation_id, message_id, query, resume_session_id, tenant_id, user_id, user_type) | Redis list `lpush("agent_tasks")` | Worker `brpop` | 最终一致，At-least-once |
| **TaskStopRequested** | Flask 收到 stop POST | task_id | Redis key `setex("generate_task_stopped:{task_id}", 600, 1)` | Worker 轮询（1s 间隔） | 最终一致，≤1s 延迟 |
| **SessionCompleted** | Worker 完成 Agent 执行 | conversation_id, message_id, session_id, total_tokens | `asyncio.to_thread()` → DB INSERT/UPDATE | AgentRuntimeSession, Message | 强一致 |

### 5.2 Execution 域内部事件（SSE 通道）

| SSE 事件 | SDK 事件源 | data 格式 | 终止? |
|---------|-----------|-----------|-------|
| `message` | `assistant_message` | `{"content": "...", "task_id": "..."}` | 否 |
| `tool_call` | `tool_use` | `{"tool_name": "...", "tool_input": {...}, "task_id": "..."}` | 否 |
| `tool_result` | `tool_result` | `{"tool_name": "...", "output": "...", "task_id": "..."}` | 否 |
| `thinking` | `thinking` | `{"content": "...", "task_id": "..."}` | 否 |
| `error` | SDK error / timeout / crash | `{"message": "...", "code": "...", "task_id": "..."}` | **是** |
| `message_end` | session 完成 | `{"task_id": "...", "usage": {...}}` | **是** |

传递机制：Worker → `aioredis.xadd(key, {"data": json_bytes})` → Flask `stream_topic_events()` → SSE → Frontend

---

## 6. 聚合根生命周期状态机

### 6.1 Agent App 生命周期

```mermaid
stateDiagram-v2
    [*] --> Active: create_app(mode=AGENT)
    Active --> Active: edit soul config / publish snapshot
    Active --> Archived: archive (soft-delete)
    Archived --> Active: restore
    Archived --> [*]: delete (延迟7天 + workspace 清理)

    state Active {
        [*] --> NoDraft: 初始
        NoDraft --> HasDraft: 编辑 soul config
        HasDraft --> Published: publish draft
        Published --> HasDraft: 继续编辑
    }
```

对应枚举：`AgentStatus.ACTIVE` / `AgentStatus.ARCHIVED`

### 6.2 AgentRuntimeSession 生命周期

```mermaid
stateDiagram-v2
    [*] --> Active: Worker 创建 (run_agent 开始)
    Active --> Active: 多轮 resume
    Active --> Cleaned: idle timeout (5min) / 正常完成
    Active --> Cleaned: Worker crash → 用户重发时标记
    Cleaned --> [*]: 历史记录保留

    note right of Active
        backend_run_id = SDK session ID
        session_snapshot = resume token
        可通过 resume=session_id 恢复
    end note
```

对应枚举：`AgentRuntimeSessionStatus.ACTIVE` / `AgentRuntimeSessionStatus.CLEANED`

### 6.3 Task 生命周期（瞬态）

```mermaid
stateDiagram-v2
    [*] --> Queued: redis.lpush("agent_tasks")
    Queued --> Running: Worker brpop + create_task
    Running --> Completed: 正常完成 → message_end event
    Running --> Terminated: stop_signal / error / timeout
    Queued --> Queued: Worker 未启动 → 留在队列
```

### 6.4 Message 状态

```mermaid
stateDiagram-v2
    [*] --> Normal: 创建 (status=NORMAL, answer="")
    Normal --> Normal: 流式追加 answer 文本
    Normal --> Error: SDK crash / API key 失效 / timeout
    Normal --> Normal: 完成 (answer 最终值)
```

对应枚举：`MessageStatus.NORMAL` / `MessageStatus.ERROR`（`PAUSED` 用于 workflow，Agent 不使用）

---

## 7. 跨聚合交互规则

### 7.1 交互矩阵

| 交互 | 源聚合 | 目标聚合 | 引用方式 | 一致性 | 失败处理 |
|------|--------|---------|---------|--------|---------|
| 发送消息 | Conversation | Task | conversation_id in TaskPayload | 最终一致 | Flask 返回 500，Message 标记 ERROR |
| 配置绑定 | Agent App | Session | config_snapshot_id in TaskPayload | 强引用 | Snapshot 不可删除（受 Session 引用保护） |
| 结果持久化 | Session | Conversation | message_id in payload | 强一致（DB 事务） | 事务回滚，不影响 SSE 已推送事件 |
| Session Resume | Conversation | Session | conversation_id → 最近 ACTIVE session 的 backend_run_id | 查询时一致 | 找不到则创建新 session |
| 停止执行 | Client | Task | task_id in Redis key | 最终一致 | 最多 1s 延迟 + subprocess SIGTERM |
| 事件推送 | Task | Client | task_id in stream key | 最终一致 | stream TTL 10min 后过期，前端断连重连 |

### 7.2 时序约束

1. **SSE 订阅必须在任务投递之前建立**（或使用 Redis Streams 回放能力）
   - 当前 `_StreamsSubscription` 使用 `last_id="$"`（只收新消息）→ 存在时序窗口
   - 解决：`stream_topic_events` 的 `on_subscribe` 回调在订阅建立后触发任务投递
   - TRD 13.1 声称 `last_id="0"` 回放——**与实际代码不符**，需在 Agent 模式下修正

2. **Config Snapshot 必须在 Task 投递前已持久化**
   - Flask 端创建 TaskPayload 前确保 config_snapshot_id 对应的 Snapshot 存在

3. **Message 必须在 Task 投递前已创建**（status=NORMAL, answer=""）
   - Worker 完成后更新 Message.answer 和 message_metadata

### 7.3 失败场景处理

| 失败场景 | 受影响聚合 | 处理方式 | 数据一致性保证 |
|---------|-----------|---------|--------------|
| Redis lpush 失败 | Task 未创建 | Flask 返回 500 | Message 已创建但 answer 为空，需清理 |
| Worker crash | Task 丢失 | 不自动恢复。用户重发 → resume session | 已推送的 SSE 事件不可回退 |
| SDK subprocess 崩溃 | Session 中断 | catch exception → error event → Message status=ERROR | Session 状态由 Anthropic 服务端保留 |
| API Key 失效 | Session 无法启动 | auth error → error event → Message status=ERROR | 确定性失败，不重试 |
| DB 写入失败 | 结果丢失 | 重试 1 次。失败则日志告警，SSE 已推送不受影响 | 消息历史不完整但不影响 Agent 状态 |
| Redis Stream XADD 失败 | 事件丢失 | 重试 + 日志。最终推送 error event | SSE 可能漏事件 |

---

## 8. 不变量规则清单

### 8.1 Authoring 域

| # | 不变量 | 验证位置 | 违反后果 |
|---|--------|---------|---------|
| A1 | Agent App 始终关联一个有效的 AgentConfigSnapshot (`active_config_snapshot_id IS NOT NULL` 且指向存在记录) | `services/agent_app_service.py` 创建/发布时 | 无法投递 Task |
| A2 | AgentConfigSnapshot 一旦创建不可修改 (`config_snapshot` JSON 不变) | DB 层无 UPDATE on config_snapshot 的调用 | 运行中 Session 的配置被篡改 |
| A3 | `permission_mode` 不可设为 `bypassPermissions` | `AgentSoulSdkConfig` 的 Pydantic validator | Agent 获得不受限文件系统访问 |
| A4 | 同一 Agent 的 version 唯一 | DB UNIQUE 约束 `(agent_id, version)` | 配置版本混乱 |
| A5 | AgentSoulConfig 使用 `extra="forbid"` | Pydantic ConfigDict | 未知字段静默存入 JSON |

### 8.2 Execution 域

| # | 不变量 | 验证位置 | 违反后果 |
|---|--------|---------|---------|
| E1 | 1 Session = 1 CLI subprocess，不可跨进程共享 | `core/agent_sdk/adapter.py` 实例级绑定 | 会话上下文混乱 |
| E2 | Worker 并发受 Semaphore(N) 限制，排队不拒绝 | `worker.py` asyncio.Semaphore | OOM / CPU 饱和 |
| E3 | Stop Signal 设置后 ≤1s 内传达到 Worker | Worker 内 asyncio.Event + 1s poll | 用户等待过长 |
| E4 | Task 归属验证：只有创建者可停止 | Redis key `generate_task_belong:{task_id}` 检查 | 跨用户停止他人任务 |
| E5 | API Key 通过 ProviderManager 解密获取，不明文存储在 payload 中 | `services/agent_app_service.py` 不在 TaskPayload 中包含 key | key 泄露到 Redis |

### 8.3 Conversation 域

| # | 不变量 | 验证位置 | 违反后果 |
|---|--------|---------|---------|
| C1 | Conversation 归属单一 Tenant + 单一 App | DB 字段 `app_id` + 查询时 WHERE tenant_id | 跨租户数据泄露 |
| C2 | Message 顺序 append-only（不修改已有 Message 的 query/answer 历史值） | Service 层只 INSERT 或 UPDATE answer | 对话历史篡改 |
| C3 | Agent Thought 的 observation 截断至 32KB | `event_translator.py` 写入前截断 | DB 存储膨胀 |
| C4 | 同一 Conversation 不可有两个并发 in-flight Task | Flask 投递前检查 Redis key `agent_task_running:{conversation_id}` | subprocess 竞争 |

### 8.4 Platform 域

| # | 不变量 | 验证位置 | 违反后果 |
|---|--------|---------|---------|
| P1 | 所有数据访问路径必须经过 tenant_id 过滤 | Controller 装饰器 + Service WHERE 子句 | 跨租户数据泄露 |
| P2 | Worker 内重新验证资源归属（不信任 payload 中的 tenant_id） | Worker run_agent() 开头从 DB 重加载 App.tenant_id 验证 | payload 篡改导致越权 |
| P3 | Workspace 路径不可包含 `..`（防路径穿越） | `workspace.py` 的 `ensure_workspace()` 校验 | 文件系统越权 |

---

## 9. 租户边界模型

### 9.1 数据所有权链

```
Tenant
├── owns: App (apps.tenant_id)
│   ├── 1:1: Agent (agents.app_id → apps.id, agents.tenant_id)
│   │   ├── contains: AgentConfigSnapshot[] (agent_config_snapshots.agent_id)
│   │   └── contains: AgentConfigDraft[] (agent_config_drafts.agent_id)
│   ├── bound to: Workspace (/data/workspaces/{app_id}/)
│   └── contains: Conversation[] (conversations.app_id)
│       ├── contains: Message[] (messages.conversation_id)
│       │   └── contains: MessageAgentThought[] (message_agent_thoughts.message_id)
│       └── ref: AgentRuntimeSession[] (agent_runtime_sessions.conversation_id)
├── owns: ProviderCredential[] (provider_credentials.tenant_id)
│   └── supplies: Anthropic API Key (RSA-encrypted)
└── owns: ApiToken[] (api_tokens.tenant_id)
    └── authenticates: Service API 调用
```

### 9.2 安全验证点

| 访问路径 | 验证点 | 实现 |
|---------|--------|------|
| Console → Agent App | `@login_required` → JWT 验证 → `current_account_with_tenant()` → `get_app_model` WHERE tenant_id | `controllers/console/wraps.py` |
| Service API → Agent App | `@validate_app_token` → Bearer token → `ApiToken.app_id` → `App.tenant_id` | `controllers/service_api/wraps.py` |
| Flask → Worker (Redis) | TaskPayload 包含 tenant_id | lpush 时写入 |
| Worker → DB | Worker 内从 DB 重加载 `App.tenant_id`，与 payload 比较 | `worker.py` run_agent() 开头 |
| Worker → Credential | `ProviderManager().get_configurations(tenant_id)` — 只返回该 tenant 的凭证 | `core/provider_manager.py` |
| Worker → Workspace | 路径 `/data/workspaces/{app_id}/` 由 app_id 决定，不接受用户输入路径 | `workspace.py` |

---

## 10. 边界场景分析

### 场景 1：首次对话（Happy Path）

```mermaid
sequenceDiagram
    participant User
    participant Flask
    participant Redis
    participant Worker
    participant Claude as Claude CLI
    participant DB

    User->>Flask: POST /agent-apps/{id}/chat-messages {query}
    Flask->>DB: 验证 App 归属 (tenant_id)
    Flask->>DB: 查找/创建 Conversation
    Flask->>DB: 创建 Message (status=NORMAL, answer="")
    Flask->>Redis: lpush("agent_tasks", TaskPayload)
    Flask->>Redis: setex("generate_task_belong:{task_id}", 1800)
    Flask-->>User: SSE stream (stream_topic_events)

    Redis->>Worker: brpop("agent_tasks")
    Worker->>DB: 加载 AgentConfigSnapshot
    Worker->>Worker: ensure_workspace(app_id)
    Worker->>Claude: create_subprocess_exec("claude", ...)
    Worker->>Claude: stdin: query
    Claude-->>Worker: stdout: assistant_message event
    Worker->>Redis: XADD agent:stream:{task_id} {"data": translated_event}
    Redis-->>Flask: stream_topic_events 消费
    Flask-->>User: SSE event: message

    Claude-->>Worker: stdout: tool_use event
    Worker->>Redis: XADD tool_call event
    Flask-->>User: SSE event: tool_call

    Claude-->>Worker: stdout: tool_result event
    Worker->>Redis: XADD tool_result event
    Flask-->>User: SSE event: tool_result

    Claude-->>Worker: stdout: session_end
    Worker->>DB: UPDATE Message (answer, message_metadata)
    Worker->>DB: INSERT MessageAgentThought[] (tool records)
    Worker->>DB: INSERT/UPDATE AgentRuntimeSession (backend_run_id, status=ACTIVE)
    Worker->>Redis: XADD message_end event
    Flask-->>User: SSE event: message_end (stream 结束)
```

### 场景 2：多轮对话（Session Resume）

```mermaid
sequenceDiagram
    participant User
    participant Flask
    participant DB
    participant Redis
    participant Worker
    participant Claude

    User->>Flask: POST /chat-messages {query, conversation_id}
    Flask->>DB: 查找 Conversation (验证 tenant_id)
    Flask->>DB: 查找最近 ACTIVE AgentRuntimeSession (conversation_id)
    Note over Flask: resume_session_id = session.backend_run_id
    Flask->>DB: 创建新 Message
    Flask->>Redis: lpush(TaskPayload with resume_session_id)
    Flask-->>User: SSE stream

    Worker->>Claude: create_subprocess_exec("claude", "--resume", session_id)
    Note over Worker,Claude: SDK 恢复上下文继续对话
    Claude-->>Worker: events...
    Worker->>Redis: XADD events...
    Worker->>DB: UPDATE AgentRuntimeSession (新 backend_run_id)
```

### 场景 3：用户停止执行

```mermaid
sequenceDiagram
    participant User
    participant Flask
    participant Redis
    participant Worker
    participant Claude

    User->>Flask: POST /chat-messages/{task_id}/stop
    Flask->>Redis: GET generate_task_belong:{task_id}
    Note over Flask: 验证 user_id 匹配
    Flask->>Redis: SETEX generate_task_stopped:{task_id} 600 1
    Flask-->>User: 200 OK

    Note over Worker: 并行轮询 asyncio.Event (1s 间隔)
    Worker->>Redis: GET generate_task_stopped:{task_id}
    Note over Worker: 检测到停止信号
    Worker->>Claude: SIGTERM
    Note over Worker: wait 5s
    Worker->>Claude: SIGKILL (if still alive)
    Worker->>Redis: XADD error event ("Task stopped by user")
    Worker->>DB: UPDATE Message (status=ERROR)
```

### 场景 4：SDK subprocess 崩溃

```mermaid
sequenceDiagram
    participant Worker
    participant Claude
    participant Redis
    participant DB

    Claude-->>Worker: process exit (returncode != 0)
    Worker->>Worker: catch ProcessError
    Worker->>Redis: XADD error event ("Agent process crashed")
    Worker->>DB: UPDATE Message (status=ERROR, error=traceback)
    Worker->>DB: UPDATE AgentRuntimeSession (status=CLEANED)
    Note over Worker: 不自动恢复，用户重发触发 resume
```

### 场景 5：API Key 失效

```mermaid
sequenceDiagram
    participant Worker
    participant ProviderManager
    participant Claude
    participant Redis
    participant DB

    Worker->>ProviderManager: get_configurations(tenant_id)
    ProviderManager-->>Worker: credentials (Anthropic key)
    Worker->>Claude: create_subprocess_exec (env: ANTHROPIC_API_KEY=key)
    Claude-->>Worker: auth error event
    Worker->>Redis: XADD error event ("Authentication failed")
    Worker->>DB: UPDATE Message (status=ERROR)
    Note over Worker: 确定性失败，不重试
```

### 场景 6：Worker 进程 crash（OOM / SIGKILL）

```
1. Redis queue 中未消费的 Task → Worker 重启后继续消费
2. 正在执行的 Task → 丢失当前轮
3. 对话历史 → 已持久化的 Message 不受影响
4. Session 状态 → Anthropic 服务端保留
5. 用户重发 → resume=session_id 接续上下文
6. 清理: Worker 启动时扫描 AgentRuntimeSession(status=ACTIVE)，标记为 CLEANED
```

### 场景 7：同一 Conversation 并发发送两条消息

```
1. Flask 收到第一条 → 设置 Redis key agent_task_running:{conversation_id}
2. Flask 收到第二条 → 检测到 key 存在 → 返回 409 Conflict
3. 第一条完成 → Worker 删除 key
4. 用户重试第二条 → 正常投递
```

### 场景 8：SSE 连接断开（网络中断）

```
1. Flask stream_topic_events generator 被 GC 回收
2. Worker 不知道连接断开 → 继续执行完成
3. 结果正常持久化到 DB (Message.answer + MessageAgentThought)
4. 用户刷新页面 → GET /conversations/{id}/messages 获取完整历史
5. Redis Stream 事件 10 分钟后过期 → 无累积
```

---

## 11. 与现有代码的精确映射表

| 领域概念 | ORM 模型 | 表名 | 关键字段 | 文件路径 | 行号 |
|---------|---------|------|---------|---------|------|
| Agent App (应用) | `App` | `apps` | mode=`AppMode.AGENT` | `models/model.py` | L406 |
| Agent App (mode 枚举) | `AppMode.AGENT` | — | `"agent"` | `models/model.py` | L382 |
| Agent (灵魂) | `Agent` | `agents` | app_id, scope, source | `models/agent.py` | L146 |
| Soul Config | `AgentSoulConfig` | — (JSON) | prompt, model, tools, sdk | `models/agent_config_entities.py` | L794 |
| Config Snapshot | `AgentConfigSnapshot` | `agent_config_snapshots` | config_snapshot, version | `models/agent.py` | L299 |
| Session | `AgentRuntimeSession` | `agent_runtime_sessions` | backend_run_id, conversation_id | `models/agent.py` | L435 |
| Session 状态 | `AgentRuntimeSessionStatus` | — | ACTIVE, CLEANED | `models/agent.py` | L119 |
| Session Owner | `AgentRuntimeSessionOwnerType` | — | CONVERSATION | `models/agent.py` | L132 |
| Conversation | `Conversation` | `conversations` | app_id, mode, from_source | `models/model.py` | L1162 |
| Message | `Message` | `messages` | query, answer, status | `models/model.py` | L1527 |
| Message 状态 | `MessageStatus` | — | NORMAL, ERROR | `models/enums.py` | L41 |
| Agent Thought | `MessageAgentThought` | `message_agent_thoughts` | tool, tool_input, observation | `models/model.py` | L2509 |
| 停止信号 | — (Redis key) | — | `generate_task_stopped:{task_id}` | `core/app/apps/base_app_queue_manager.py` | L239 |
| 归属验证 | — (Redis key) | — | `generate_task_belong:{task_id}` | `core/app/apps/base_app_queue_manager.py` | L224 |
| 事件通道 | `StreamsBroadcastChannel` | — (Redis Stream) | `XADD key {b"data": payload}` | `libs/broadcast_channel/redis/streams_channel.py` | L62 |
| SSE 消费 | `stream_topic_events()` | — | terminal_events 参数 | `core/app/apps/streaming_utils.py` | L13 |
| 凭证存储 | `ProviderCredential` | `provider_credentials` | encrypted_config (RSA+AES) | `models/provider.py` | L307 |
| 凭证读取 | `ProviderManager` | — | `.get_configurations(tenant_id)` | `core/provider_manager.py` | L602 |
| 限流 | `RateLimit` | — (Redis HASH) | `dify:rate_limit:{app_id}:active_requests` | `core/app/features/rate_limiting/rate_limit.py` | L15 |
| App 创建 | `AppService.create_app()` | — | mode 分支 | `services/app_service.py` | L480 |
| 生成入口 (已 stub) | `AppGenerateService._dispatch_generate()` | — | `raise NotImplementedError` | `services/app_generate_service.py` | L144 |
| Console 认证 | `@login_required` | — | JWT + CSRF | `libs/login.py` | L109 |
| Service API 认证 | `@validate_app_token` | — | Bearer token | `controllers/service_api/wraps.py` | L99 |
| Docker 入口 | `entrypoint.sh` | — | MODE 分支 | `docker/entrypoint.sh` | — |
| gevent patch | `monkey.patch_all()` | — | 仅 `__main__` 分支 | `app.py` | L14 |
| 扩展初始化 | `initialize_extensions()` | — | 37 个扩展按序加载 | `app_factory.py` | L202 |
