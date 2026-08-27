# Claude Agent SDK Client 迁移 — Session Runtime 架构设计（已归档）

> 状态: 已归档 | 日期: 2026-08-16
> 本文的「对象存储 SessionStore + Redis Wakeup/Input/Event Streams + 跨 Worker 恢复」方向已于 2026-08-18 被 App 容器运行时方向取代。现行架构见 `../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md`。本文仅作历史追溯。

## 关联文档

- Product Brief: [Claude Agent SDK Client 迁移](../00-总体规划/claude-agent-sdk-client-migration-brief.md)
- PRD: [Claude Agent SDK Client 迁移](../02-PRD/claude-agent-sdk-client-migration/prd.md)
- Session 路线: [Agent Session 持久化路线](../00-总体规划/agent-session-persistence-roadmap.md)
- 前序架构: [初版迁移架构设计](./claude-agent-sdk-client-migration-architecture.md)
- 当前决策: [Session Runtime 架构决策](../10-决策记录/claude-agent-sdk-client-migration-session-runtime-decisions.md)
- TRD: [Claude Agent SDK Client 迁移分端 TRD](../03-TRD/)
- 接口契约: [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)

## 1. 结论

初版“单次任务 + AgentExecution + Redis List + Outbox/lease/sweeper”架构已被本设计替代。当前设计以长期 Claude Session 为执行单元：一个活跃 Session 由一个 asyncio Session Runner 独占 `ClaudeSDKClient`；完整交互由 SDK `SessionStore` 写入 Dify Storage；PostgreSQL 每 Session 仅保存权限、生命周期与有限诊断元数据；Redis Streams 负责输入唤醒、Session 内有序命令和短期输出事件。

平台不为每条用户输入建立 PostgreSQL 执行记录，也不复制完整对话正文、工具结果或文件内容。用户在 Claude 执行中新增的输入通过 v0.2.139 Streaming Input 交给 SDK 进行内部调度。Stop 是同一输入流中的有序控制命令，调用 `interrupt()` 并在服务端静默排空旧输出。

## 2. 设计目标与非目标

### 目标

1. 复用 Dify 的 Flask/gevent、Celery/gevent、Redis、PostgreSQL 和 Storage。
2. 使用官方 `claude-agent-sdk==0.2.139` 及 `ClaudeSDKClient`，移除业务侧自管 CLI 协议。
3. 支持同一 Session 的持续输入、mid-turn 补充、Stop、刷新恢复、空闲断连和跨 Worker 恢复。
4. 使完整 Transcript、Resume 上下文和工具记录不进入 PostgreSQL 正文表。
5. 在不引入 Temporal、Taskiq、新数据库或常驻补偿服务的前提下支持多 Worker Session 路由。

### 非目标

- Build/Debug、Service API、旧 CLI 会话和旧 Dify Workflow Runtime；
- 工具、MCP、Skills、Agents、Plugins 的用户能力；
- Session 列表、标题编辑、删除 UI、TTL 管理、分享和分支；
- 严格 per-message exactly-once；文本阶段接受 Redis 重投造成的偶发重复；
- 将 Session Store 当作 Workspace、文件系统或长期企业审计系统。

## 3. 容器与数据流

```mermaid
graph LR
    UI[Agent Console Preview] --> API[Flask/gevent API]
    API --> PG[(PostgreSQL AgentSession)]
    API --> IN[Redis Session Input Stream]
    API --> WK[Redis Wakeup Stream]
    WK --> AW[asyncio Agent Worker]
    AW --> SR[Session Runner]
    SR --> SDK[ClaudeSDKClient]
    SDK --> STORE[Dify Storage / Shared Session Store]
    SR --> EV[Redis Session Event Stream]
    EV --> API
    API --> UI
    CEL[Celery/Beat Maintenance] --> PG
    CEL --> WK
    CEL --> IN
```

### 3.1 分层职责

| 层 | 职责 |
|---|---|
| Flask/gevent | HTTP、登录态、tenant/owner/Agent 校验、Input+Wakeup 原子写、SSE 中继、Session Reader API。 |
| asyncio Agent Worker | 消费 Wakeup、Session owner 接管、Runner 生命周期、SDK 双向 I/O。 |
| ClaudeSDKClient | Session 内持续输入、Claude 输出、interrupt、SDK Runtime 和 Transcript 写入。 |
| Redis Streams | Wakeup、Session 内有序命令、短期输出事件与 Consumer Group Pending。 |
| PostgreSQL | 每 Session 元数据、权限索引、owner generation、状态、标题、最近诊断；不存完整对话。 |
| Dify Storage | SDK SessionStore 完整 Transcript 与文件对象。 |
| Celery/Beat | 失联 owner 补偿、Wakeup reclaim、Stream/孤儿文件/后续 TTL 清理；不运行 Claude。 |

## 4. Session Runner

### 4.1 单 owner 原则

一个 Agent Session 在任意时刻只能被一个有效 `owner_generation` 持有。Runner 接管时通过 PostgreSQL 条件更新：

```text
owner 为空 / idle / heartbeat 过期
  → runtime_owner = worker_id
  → owner_generation += 1
  → owner_heartbeat_at = now
  → status = active
```

所有 Session 状态与输出发布必须携带当前 generation。旧 Runner 在 Worker 恢复、竞争接管或空闲关闭后，generation 不匹配即停止写入和转发。

### 4.2 Runner 内部协程

```text
SessionRunner
├─ Input Reader: XREADGROUP Session Input Stream
├─ SDK Input Producer: 长期 AsyncIterable
├─ SDK Output Reader: 唯一 receive_messages() consumer
├─ Owner Heartbeat / Idle Timer
└─ Stop Controller: interrupt + old-result drain
```

SDK v0.2.139 允许 Streaming Input 和 Output 并行。普通 mid-turn 输入被 SDK 注入当前运行，不要求每条输入产生独立 Result。若锁定版本的 Contract Probe 发现双向行为不稳定，Runner 可内部在 Result 边界串行提交消息，但 HTTP、Redis 和前端语义不变。

### 4.3 生命周期

```mermaid
stateDiagram-v2
    [*] --> idle: Session 创建
    idle --> active: Wakeup 后 owner claim
    active --> interrupting: Stop 命令
    interrupting --> active: 旧 Result 静默 drain，继续输入
    active --> idle: 5 分钟无输入且无 SDK 运行
    active --> unavailable: Store/SDK/权限不可恢复失败
    idle --> unavailable: Store/权限不可恢复失败
    unavailable --> idle: 运维/后续输入成功恢复
    idle --> closed: 后续用户删除/TTL
```

`message_end` 结束当前 Claude Run，不结束 Session。idle disconnect 释放 Client/Runtime，不删除 Store Transcript 或 PostgreSQL 索引；下次 Wakeup 可由任意 Worker恢复。

## 5. Redis Streams 设计

### 5.1 Wakeup

```text
agent:session:wakeup:v1
```

全局 Consumer Group 只接收 `session_id`。重复 Wakeup 合法：已有健康 Runner 时 XACK；没有健康 owner 时接管并启动 Runner。

### 5.2 Input

```text
agent:session:input:{session_id}
```

普通短文本、文件引用和 Stop 共用一个 Stream，以 `sequence` 保持顺序。Input+Wakeup 必须通过 Redis Lua/事务原子写入。Input 成功交给 SDK 输入流后 XACK；XACK 前崩溃造成的偶发重复在文本 MVP 中允许。

### 5.3 Event

```text
stream:agent:session:{session_id}
```

SSE 输出只保留短期在线窗口。正文文本增量、当前 Run 完成、错误和 Stop 使用现有 `message`、`message_end`、`error` 事件。完整内容刷新从 Shared Session Store 读取，不依赖 Event Stream。

## 6. SessionStore 与数据所有权

```text
Dify Storage 分为两个命名空间：

1. Workspace（工作目录 = cwd）
   workspaces/{app_id}/
   ├─ CLAUDE.md
   ├─ .claude/skills/rules/agents/commands/
   ├─ 项目文件
   └─ 用户上传文件
   跨 Session 共享；生命周期绑定 App。

2. SessionStore（SDK Transcript 镜像）
   agent-sessions/v1/{tenant}/{owner}/{agent}/sdk-project-{key}/
   ├─ session-{sdk_session_id}/ main entries
   └─ session-{sdk_session_id}/ subkeys/{subagent-path} entries
   每 Session 独立；由 SDK SessionStore 接口管理。
```

SDK SessionStore 是完整互动事实来源。PostgreSQL `AgentSession` 保存：tenant/owner/agent/app、title、storage prefix、SDK session ID、状态、owner generation/heartbeat、最近序列、模型、可用 snapshot ID 与有限诊断。

Session 不冻结 config snapshot；每次运行读取 Agent 当前 active config 和当前安全策略。模型与 snapshot ID 的记录只用于最近一次运行诊断。

## 7. 安全边界

- 所有 HTTP、Storage、Runner 与 Reader 操作均重新验证 tenant + owner + Agent + App；
- Session ID、SDK session ID、Storage key 和 Redis key 均不是授权凭据；
- Worker 使用受控 HOME、最小容器环境和当前 tenant Provider 凭证；
- 不继承个人 Claude 配置、全局 Key、默认模型或本地代理变量；
- 本期关闭 tools、MCP、Skills、Agents、Plugins；
- `cwd` 不等同于安全沙箱；
- 文本最大 64KiB，文件先入 Dify Storage、Stream 仅传受控引用；
- 用户删除/TTL 与完整生命周期后续实现；当前预留字段和清理边界。

## 8. 与初版架构的替代关系

本设计替代初版架构文件和 ADR 中以下决策：

| 初版概念 | 当前替代 |
|---|---|
| `AgentExecution` 一条 per-task PostgreSQL 记录 | 一条 `AgentSession` 元数据，无 per-turn 记录 |
| Redis List `agent_tasks` | Wakeup Stream + per-Session Input Stream |
| Outbox/lease/sweeper | Input+Wakeup 原子写、owner generation、Consumer Group Pending、Celery maintenance |
| 单轮 `query()` | 长期 `ClaudeSDKClient` Streaming Input |
| 刷新读取 Message.answer | Session Reader 读取 Shared Session Store |
| config snapshot 固定 Session | 每次读取当前 active config |
| `409 session_busy` | 允许 mid-turn 输入，由 SDK 内部调度 |
| Stop 后暂停/取消队列 | Stop interrupt 当前运行，之后继续同一 Session |

## 9. 演进触发条件

下列条件出现时重新评估严格幂等、持久执行或 Temporal：

- 开启 Write/Edit/Bash、MCP、外部 API 或其他副作用工具；
- 需要保证每条消息 exactly-once 或完整审计；
- Session 运行时常超过 1 小时；
- 出现跨天等待、人工审批或多服务持久编排；
- Celery/Redis 补偿代码复杂到难以验证；
- 需要 Session 列表、删除、TTL、分享、分支或复杂权限管理。
