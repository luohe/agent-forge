# Claude Agent SDK Client 迁移 — 数据与存储 TRD

> 状态: 草稿 | 日期: 2026-08-16

## 关联文档

- PRD: [Claude Agent SDK Client 迁移](../02-PRD/claude-agent-sdk-client-migration/prd.md)
- 架构设计: [Claude Agent SDK Client 迁移架构设计](../04-架构设计/claude-agent-sdk-client-migration-session-runtime-architecture.md)
- 架构决策: [Claude Agent SDK Client 迁移架构决策](../10-决策记录/claude-agent-sdk-client-migration-session-runtime-decisions.md)
- 术语: [CONTEXT](./CONTEXT.md)
- 后端 TRD: [后端](./claude-agent-sdk-client-migration-backend.md)
- 集成 TRD: [SDK 与外部集成](./claude-agent-sdk-client-migration-integration.md)
- 基础设施 TRD: [基础设施](./claude-agent-sdk-client-migration-infra.md)
- 接口与数据契约: [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)

## 概述

本文件定义 Agent Session 的持久元数据、Shared Session Store、Redis Streams 和数据生命周期。完整 Claude 对话、工具内容和 Resume 上下文由 SDK SessionStore 保存至 Dify Storage；PostgreSQL 只保存每个 Session 一条轻量权限/运行索引，不保存完整输入输出、内容哈希、工具结果、文件内容或 per-turn 记录。

## 数据模型

### AgentSession

新增 `agent_sessions`（名称以实现时项目既有模型命名规范为准）。一条记录对应一个 AgentForge Session，而不是一条用户输入或一次 ResultMessage。

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID PK | AgentForge Session ID |
| `sdk_session_id` | varchar nullable | Claude SDK Session ID，创建后回填 |
| `tenant_id` | UUID | 强制租户边界 |
| `owner_type` | enum | account / end_user |
| `owner_id` | UUID/string | 用户归属 |
| `agent_id` | UUID | Agent 归属 |
| `app_id` | UUID | App 归属与 Workspace 定位 |
| `title` | varchar(200) | 用户可控短标题；默认首条输入前 100 Unicode 字符归一化 |
| `storage_prefix` | varchar | 服务端生成的 Shared Session Store 前缀 |
| `status` | enum/string | idle / active / interrupting / unavailable / closed |
| `runtime_owner` | varchar nullable | 活跃 Runner 的 Worker ID |
| `owner_generation` | bigint | 每次接管递增，作为 fencing token |
| `owner_heartbeat_at` | datetime nullable | Runner 心跳 |
| `last_input_sequence` | bigint | 已接受输入水位 |
| `last_output_sequence` | bigint | 已发布输出水位 |
| `current_model` | varchar nullable | 最近一次实际使用模型 |
| `last_config_snapshot_id` | UUID nullable | 可用时记录，仅诊断 |
| `last_error_category` | varchar nullable | 最近安全错误分类 |
| `diagnostic_code` | varchar nullable | 最近非敏感诊断标识 |
| `created_at` / `updated_at` | datetime | 默认字段 |
| `last_active_at` | datetime nullable | 最近消息/输出活动 |
| `expires_at` | datetime nullable | 后续 TTL 预留 |
| `deleted_at` | datetime nullable | 后续删除语义预留 |

不新增 per-turn `AgentExecution` 表。用户输入的 `turn_id` / `client_message_id` 属于 Redis、SDK Transcript 和前端临时关联，不进入长期关系模型。

### 约束与索引

- `sdk_session_id` 在非空时唯一；
- `(tenant_id, owner_type, owner_id, agent_id, deleted_at)`：当前用户/Agent 查询；
- `(status, owner_heartbeat_at)`：Celery stale reconciliation；
- `(tenant_id, app_id, last_active_at)`：归属和清理；
- owner claim 必须是条件更新：当前 owner 缺失、状态 idle，或 heartbeat 已过期时，递增 `owner_generation`；
- 所有 Runner 写回必须带 `id + owner_generation`；影响行数为 0 时停止发布状态。

跨 PostgreSQL/MySQL/SQLite 测试环境优先使用普通唯一索引和应用层条件更新，避免仅 PostgreSQL 可用的 partial unique index。

## Shared Session Store

### 存储职责

Shared Session Store 是完整 Claude 交互事实来源，保存：

- UserMessage；
- AssistantMessage；
- 工具调用和结果；
- SDK Resume 上下文；
- Session Transcript frame。

业务侧必须通过锁定 SDK 的 SessionStore/Session API 读取和恢复，禁止解析 Claude 私有 JSONL 路径、字段或 flush 格式。

### Dify Storage 布局

Dify Storage 分为两个命名空间：

#### Workspace（工作目录）

```text
workspaces/{app_id}/
├── CLAUDE.md
├── .claude/
│    ├── skills/
│    ├── rules/
│    ├── agents/
│    └── commands/
├── 项目文件
└── 用户上传文件
```

- 通过 `ClaudeAgentOptions.cwd` 指定；
- 跨 Session 共享，不因 Session 创建/删除而改变；
- 由 SDK `setting_sources=["project"]` 加载 `.claude/` 中的配置；
- 用户上传附件也放在 Workspace 中；
- 生命周期绑定 App/Agent。

#### SessionStore（SDK Transcript 镜像）

```text
agent-sessions/v1/
  tenant-{tenant_id}/
    owner-{owner_type}-{owner_id}/
      agent-{agent_id}/
        sdk-project-{project_key_hash}/
          session-{sdk_session_id}/
            main entries (opaque JSONL/SDK 管理)
            subkeys/
              {encoded-subagent-subpath} entries
```

- 由 DifySessionStore Adapter 实现 SDK `SessionStore` 接口；
- SDK 自动调用 `append(key, entries)` 镜像 Transcript；
- `key` 包含 `project_key + session_id + 可选 subpath`；
- 子 Agent Transcript 作为 `subpath` subkey 保存，不需要单独 ClaudeSDKClient；
- 所有 entries 是 opaque JSON，业务代码不得解析内部格式；
- `project_key` 由服务端基于 tenant + agent + app 稳定生成（精确规则由 SDK Contract Probe 确认）；
- Resume 时 SDK 通过 `load(key)` 和 `list_subkeys(key)` 自动恢复主 Session 和子 Agent；
- 生命周期绑定 Session；删除 Session 时清理对应 prefix。

#### 两者关系

```text
一个 Workspace（cwd）可以有多个 Session Transcript
  → 就像本地一个项目目录可以有多个 Claude 对话

Workspace 是项目文件和配置 → 持久
SessionStore 是对话记录和 Resume 数据 → 随 Session 生命周期
```

## Redis Streams

### Key 空间

| Key | 内容 | 生命周期 |
|---|---|---|
| `agent:session:wakeup:v1` | session_id 唤醒通知 | Consumer Group pending + 裁剪 |
| `agent:session:input:{session_id}` | 有序用户消息和 Stop | 活跃期间保留；Session 删除/TTL 后删除 |
| `stream:agent:session:{session_id}` | SDK 输出事件给 SSE | 短期 TTL，在线重连窗口 |

全部 key 使用仓库现有 Redis key prefix 工具，避免共享 Redis 多实例冲突。

### Wakeup Stream

- Consumer Group：`agent-session-workers-v1`；
- payload 只包含 `session_id`、协议版本和可选 created timestamp；
- 同一 Session 可有重复 Wakeup；健康 owner 已存在时确认并忽略；
- Pending Wakeup 由 Celery maintenance 结合 owner heartbeat reclaim；
- Wakeup 不含用户正文、文件路径、凭证或 Agent 配置。

### Input Stream

普通文本 payload：

```json
{
  "type": "user_message",
  "client_message_id": "uuid",
  "sequence": 1,
  "text": "分析 report.pdf 的内容",
  "files": []
}
```

带文件 payload：

```json
{
  "type": "user_message",
  "client_message_id": "uuid",
  "sequence": 2,
  "text": "分析这个文件",
  "files": [
    {
      "type": "document",
      "transfer_method": "local_file",
      "upload_file_id": "dify-upload-id",
      "name": "report.pdf",
      "workspace_path": "uploads/report.pdf"
    }
  ]
}
```

Stop payload：

```json
{
  "type": "stop",
  "client_message_id": "uuid",
  "sequence": 2
}
```

规则：

- 普通文本以 UTF-8 字节数限制为 65536；超限 HTTP 413，不自动转存；
- 文件先上传到 Workspace 对应路径，Input Stream 带 `files` 数组（含 `workspace_path`）；
- Session Runner 将 `files` 中的路径注入用户消息文本尾部，使 Claude 知道文件位置后通过 Read 工具自行读取；
- Input 与 Wakeup 通过 Redis Lua/事务一次原子写入；
- Input 成功交给 SDK 输入流后 XACK；XACK 前 Worker 崩溃可能重复输入，本期可接受；
- `client_message_id` 不承诺去重，只用于关联和诊断；
- Stop 与普通消息使用同一 Stream/sequence，保证相对顺序；
- 刷新时合并 Transcript 和未确认 Input，按 SDK UUID/client_message_id/sequence 去重。

### Event Stream

Event Stream 是在线数据，不是完整历史来源。事件公共字段、SSE 映射和序列号由接口契约冻结；文本阶段最小事件为 `message`、`message_end`、`error`。Stream 需设置 MAXLEN 和 TTL；Session 删除时删除对应 Input/Event key。

## 事务与故障窗口

本期不建立通用 Outbox 或 per-turn 数据库状态机。接受以下有限语义：

- Input + Wakeup Redis 原子写入，避免“消息存在但 Worker 未唤醒”；
- API 在 Redis 写入成功、HTTP 响应前崩溃时，客户端重试可能造成重复输入；文本阶段接受；
- 文件先持久化、再写 Input，Redis 失败只造成未引用文件，由 TTL 清理；
- Session Store 在 SDK 运行中负责完整 Transcript；不把 Storage 写入和 Redis 命令做跨系统原子事务；
- Worker 失联后可能损失 batched flush 尾帧；Session 元数据更新为不可用/可接管，由后续输入触发恢复；
- 工具、文件写入、MCP 或外部副作用启用前，必须增加严格消息幂等和更强可靠投递设计。

## 数据迁移

新增 Alembic migration：

1. 创建 `agent_sessions`；
2. 创建字段索引和 `sdk_session_id` 唯一约束；
3. 不回填历史 CLI Conversation/Message；
4. 不迁移 `AgentRuntimeSession.backend_run_id`；
5. 不删除旧 `AgentRuntimeSession`，因为 workflow/兼容路径仍可能引用；
6. Agent Detail 的 Preview Session pointer 使用 AgentSession ID，而非旧 Build `debug_conversation_id`。

实现前必须用项目标准命令确认 Alembic head/multiple heads，不能仅按 migration 文件日期选择 down_revision。

## 数据清理

| 对象 | 清理方式 |
|---|---|
| Event Stream | TTL + MAXLEN |
| 已确认 Input | Consumer Group/XACK 后按 Stream 裁剪策略 |
| 未引用文件 | Celery 定期按上传时间 TTL 清理 |
| 删除 Session | 后续 Session 管理阶段删除 Index、Store 前缀和 Streams |
| 过期 Session | 后续 TTL 策略清理；本期仅预留字段 |
| App/tenant 删除 | 扩展现有删除任务，按 tenant/app 清理 AgentSession、Store 前缀与 Streams |

## 修改清单

| 文件/目录 | 变更 | 原因 |
|---|---|---|
| `api/models/agent.py` 或 `agent_session.py` | 新增 AgentSession ORM | Session 元数据 |
| `api/migrations/versions/*` | 新 migration | 表、索引、约束 |
| `api/extensions/storage/*` | DifySessionStore Adapter | SDK SessionStore 接入 |
| `api/extensions/redis_names.py` | 新 key builder | 统一前缀 |
| `api/tasks/agent_session_maintenance.py` | pending/TTL/孤儿文件维护 | 低频补偿 |
| `api/tasks/remove_app_and_related_data_task.py` | 增加 Session 清理 | 生命周期正确性 |
| `packages/contracts/*` | AgentSession / SSE schema | 前后端生成契约 |

## 验证方式

- 数据库 migration 升级/降级、索引与唯一约束；
- owner claim、generation fencing、重复 Wakeup；
- 双租户无法读取或删除对方 Store 前缀；
- Local/OpenDAL Store 与共享对象存储 Adapter contract；
- Input+Wakeup Lua 原子性、Pending reclaim、XACK；
- 64KiB 边界、文件先上传后引用、未引用文件清理；
- Worker A/B Session Store 恢复；
- 刷新时 Transcript 与未确认 Input 合并；
- Session 删除/过期/损坏/Store 不可用错误。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| Store 不共享 | 跨 Worker 无法恢复 | 部署 preflight 检查共同 Storage |
| batched flush 丢尾帧 | 刷新缺少最后消息 | 产品明确接受；提示 Session 结果可能未完成 |
| Redis 重投 | 重复文本输入 | 文本 MVP 接受；工具前升级幂等 |
| Storage 与 Redis 双写 | 孤儿文件/延迟消息 | 先文件后 Input、TTL 清理、原子 Input+Wakeup |
| 对象路径泄露 | 跨租户数据访问 | 服务端 prefix、owner chain、前端只用 file ID |
| Session 表膨胀 | 元数据增长 | TTL/deleted 字段、后续清理任务 |
