# Claude Agent SDK Client 迁移规划

> 状态: 进行中 | 优先级: P0 | 日期: 2026-09-07
>
> Preview 功能主体已实现；2026-08-30、commit `78731a90` 留有本机核心链路 E2E 的历史通过记录，但本轮未重跑，且目标环境 release gate 仍未执行。当前消息模型为 **POST ACK + 独立 GET events 流**。
>
> **进度收口（2026-09-07）**：旧全局 Worker / Redis 队列 / 自管 CLI subprocess 代码已于 2026-09-03、commit `8bca5a5f` 删除，原旧 chat 端点下线；这不等于主聊天已接入 app-runtime，也不解除目标环境门禁。roadmap 保持「进行中」，直至 [agent-app-runtime-release-gate](../01-需求池/agent-app-runtime-release-gate.md) 有目标环境通过证据，并另行完成主聊天生产入口接入。权限/HITL 与 Publish 数据层是独立需求，不纳入迁移主体完成判断。
>
> **Session 管理立项（2026-09-20）**：[Agent Session 管理](../01-需求池/agent-session-management.md) 已正式立项，需求与 [ADR](../10-决策记录/agent-session-management-decisions.md) 已确认：Claude Transcript 是全项目唯一消息源，禁止 SessionStore、PostgreSQL fallback、旧 `Conversation` / `Message` 副本或其他消息恢复副本；MVP 平台 Session ID 与 Claude SDK Session ID 使用同一 ID，不做解耦。分组与物理删除属于该新管理需求，不回写为本迁移已完成事实。

## 关联文档

- 总体路线: [AgentForge 开发路线图](./roadmap.md)
- Product Brief: [Claude Agent SDK Client 迁移](./claude-agent-sdk-client-migration-brief.md)
- PRD: [Claude Agent SDK Client 迁移](../02-PRD/claude-agent-sdk-client-migration/prd.md)
- 当前架构: [App 运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- 当前决策: [App 运行时架构决策](../10-决策记录/claude-agent-sdk-client-migration-app-runtime-decisions.md)
- 分端 TRD: [Claude Agent SDK Client 迁移](../03-TRD/)
- 接口契约: [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)
- 已正式立项的 Session 管理需求: [Agent Session 管理](../01-需求池/agent-session-management.md)
- Session 管理决策: [Agent Session 管理决策记录](../10-决策记录/agent-session-management-decisions.md)
- 历史持久化路线（已废弃并被上述新需求/ADR 取代）: [agent-session-persistence-roadmap](../99-归档/agent-session-persistence-roadmap.md)

## 1. 目标

将 Agent Console Configure Preview 从业务侧自管 Claude CLI subprocess、参数拼接和 stream-json 解析，迁移为官方 `claude-agent-sdk==0.2.152`（bundled Claude Code runtime 2.1.259）的长期 Session Runtime。

平台业务代码不再直接创建 `claude` subprocess、拼接 CLI 参数、解析 CLI stdout/stderr、依据 CLI exit code 决定业务状态或回退旧 CLI Adapter。SDK 管理其受支持的 Claude Code Runtime；这不等于操作系统中不存在 SDK 管理的底层 runtime 进程。

## 2. 当前实施范围

> **历史范围说明：本节下方「包含」清单记录迁移早期方向②，不再代表现行目标。其中 Redis Wakeup/Input/Event Streams、Dify Storage Shared Session Store、owner generation CAS、asyncio Agent Worker 等已被 [App 容器运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md) 取代。SessionStore 及其跨 Worker materialization/恢复验证也已被 [Agent Session 管理决策](../10-决策记录/agent-session-management-decisions.md) 取代：Claude Transcript 是全项目唯一消息源，不允许 SessionStore、PG fallback、旧 `Conversation` / `Message` 副本。**

### 包含

- 仅 Agent Console Configure Preview；
- `ClaudeSDKClient` Streaming Input、mid-turn 用户消息和 `interrupt()`；
- 每活跃 Session 一个 asyncio Session Runner；
- Redis Wakeup Stream、每 Session Input Stream、Event Stream；
- ~~Dify Storage Shared Session Store~~（历史方案，已被新 ADR 取代）；
- ~~Shared Store Transcript 刷新恢复和跨 Worker Resume~~（历史验证项，已被新 ADR 取代）；
- PostgreSQL 每 Session 一条元数据（历史方案）；现行新需求只允许轻量 Catalog 管理元数据，禁止保存消息正文、Transcript fallback 或恢复副本；
- 当前 active config、当前 tenant Provider 凭证和安全策略按每次 Run 重算；
- 文件引用、64KiB 内联文本限制、Stop、双租户隔离；
- Celery 低频维护、Dify Redis/SSE/Storage/DB/Docker 复用；
- 真实 Preview 前后端、双 Worker、Session Store、SDK contract 验收。

### 不包含

- Build/Debug、Service API、已发布 Agent；
- 旧 CLI Session/Conversation 迁移；
- 工具、MCP、Skills、Rules、Hooks、Agents、Plugins 和工具 UI；
- Session 列表、标题编辑 UI、分组、归档恢复、物理删除、TTL 管理、分享、分支和导出；其中分组与物理删除已纳入新立项的 [Agent Session 管理](../01-需求池/agent-session-management.md)，仍不属于本迁移的已完成事实；
- Temporal、Taskiq、新数据库、通用 Outbox、旧 Dify Workflow Runtime；
- 严格 per-message exactly-once；文本阶段接受 Redis 重投导致的偶发重复；
- 完整企业审计、消息正文/工具结果数据库镜像。

## 3. 当前链路与目标态

### 当前态（2026-09-07 代码核实）

```text
Preview UI
  → Console API（tenant / owner / Agent 校验）
  → POST message：提交输入并返回 ACK
  → GET events：独立消费事件流
  → Node Agent
  → App 容器 Runner / ClaudeSDKClient
  → App 节点本地持久目录（transcript + workspace）
```

PG 只保存 App 实例的绑定/状态元数据，不保存 Session 行或完整 transcript；平台 `session_id` 直接兼作 SDK 会话标识。新立项的 Session 管理 MVP 延续“平台 ID = SDK ID”，不预埋解耦或映射层；Claude Transcript 是全项目唯一消息源，禁止 SessionStore、PG fallback、旧 `Conversation` / `Message` 副本。当前链路不使用迁移早期方案中的 Redis Wakeup/Input/Event Streams、Dify Shared Session Store、owner generation CAS 或全局 asyncio Agent Worker。

### 目标态与未完成项

- 目标环境 release gate 通过后，才可给出生产发布结论；当前仍未执行。
- 旧链代码和旧 chat 端点已删除，但主聊天生产入口尚未接入 app-runtime。
- permission/HITL 和 Publish 数据层分别由独立需求承接，不作为本路线图内“已实现”能力。SDK 0.2.140 起 string prompt 已支持 `can_use_tool`，但当前产品 runtime 仍使用 `bypassPermissions`，且将模型可见工具集合同时传入 `tools` 与 `allowed_tools`（自动批准集合）；后续 HITL 不能只移除 bypass 并增加 callback，必须拆分可见、自动批准和禁止集合，并以危险工具真实触发 callback 作为门禁。

## 4. 里程碑

> **实际进度更新（代码与历史证据核实，2026-09-07）：** 本节里程碑按迁移最初的「SessionStore + 跨 Worker Resume」方向编制，后被 [App 容器运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md) 取代为「App 绑定节点 + 容器内文件 Session」方向。2026-08-30、commit `78731a90` 留有核心 Preview 本地 E2E 的历史记录，但不代表当前工作树或目标环境门禁。2026-09-03、commit `8bca5a5f` 已删除旧 CLI/Worker 链和旧 chat 端点；主聊天接入 app-runtime 未随删除完成。因此本规划仍不归档。

| 阶段 | 状态 | 交付 |
|---|---|---|
| M0 SDK contract probe | ✅ 已完成（历史证据） | v0.2.139 wheel/runtime、Streaming Input、Stop、环境、消息 shape 验证（SessionStore 项随方向变更由容器内文件 Session 取代） |
| M1 Session 数据与 Storage | ⚠️ 方向变更，已实现 | 原 Dify SessionStore Adapter 已不适用；改为容器内文件 Session + PG 权限/状态索引（`AgentRuntimeSession`） |
| M2 消息与事件路由 | ⚠️ 方向变更，已实现 | 原 Redis Wakeup/Input/Event Streams 已不适用；改为 App 绑定节点 + Node Agent + 容器 Runner，前端采用 POST ACK + GET events |
| M3 Preview 接入 | ✅ 功能已实现 | 新 API、事件适配、刷新和 Stop UI 已落地；本地真实 E2E 仅有 2026-08-30 历史证据，本轮未重跑 |
| M4 多 Worker 与维护 | ⚠️ 方向变更 | 原跨 Worker Resume 已不适用（App 绑定单节点）；idle/清理/容量治理部分随沙箱路线继续 |
| M5 CLI 遗留清理 | ✅ 代码删除完成 | `8bca5a5f` 已删除旧 Worker/Adapter/Redis 队列/CLI subprocess 与旧 chat 端点；主聊天 app-runtime 新入口未完成 |
| M6 验收与归档 | ⬜ 进行中 | 目标环境 release gate 未执行；通过并留证、且主聊天接入另行完成前不归档 |

## 5. SDK Contract Probe 门槛

实现前必须验证：

1. `claude-agent-sdk==0.2.152` 与 bundled runtime 2.1.259 的镜像安装关系；
2. 长期 AsyncIterable 输入与单一 `receive_messages()` 输出能稳定并行；
3. mid-turn 输入、Stop/interrupt、旧 Result drain 与后续输入时序；
4. ~~SessionStore 精确接口、batched flush 和 Worker A/B materialization~~（历史验证项；已被 [Agent Session 管理决策](../10-决策记录/agent-session-management-decisions.md) 取代，不再作为现行门槛）；
5. v0.2.152 StreamEvent、Result、Reset、TaskUpdated 等消息字段，以及 0.2.140 起新增 `ResultError` 的终态去重行为；
6. 当前 Provider key/base URL、受控 HOME、受控环境和禁用工具/MCP/Skills 的实际行为；
7. disconnect/Worker shutdown 后 SDK runtime 的资源回收；
8. SDK 不支持的动态配置变更如何由 Runner 安全重建 Client。

Probe 不通过时，Adapter 可以内部降级输入方式，但不得回退自管 CLI Adapter。

## 6. 完成定义

### 功能实现

- [x] `claude-agent-sdk==0.2.152`（bundled Claude Code runtime 2.1.259）已锁定至 `pyproject.toml` / `uv.lock`；
- [x] Preview 使用 App 容器 Runner + ClaudeSDKClient，Session 采用容器内文件持久化与 PG 权限/状态索引；
- [x] Preview 消息契约采用 POST ACK + GET events，支持 Stop、刷新与同 Session resume；
- [x] 旧全局 Worker、Redis `agent_tasks`、自管 CLI subprocess、旧 Adapter 和旧 chat 端点已删除；
- [ ] 主聊天生产入口接入 app-runtime。

### 本地核心验证

- [x] 2026-08-30、commit `78731a90` 留有 Preview 本地真实浏览器 + 容器 E2E 历史证据；
- [ ] 针对当前工作树重新执行相关自动化测试与本地核心 E2E。本轮文档修订未执行测试，历史证据不得替代本项。

### 目标环境发布门禁

- [ ] 在目标环境完成三段链路、容器规格、storage-opt 配额、节点不可用场景并归档证据；
- [ ] 发布门禁通过前不得宣称迁移“发布完成”；
- [ ] 文档、架构、ADR、契约和测试结论与当前代码一致后归档本规划。

permission/HITL 与 Publish 数据层分别由独立需求承接，不纳入上述迁移主体实现清单；完整 Session 管理已在 app-runtime 基础上以 [Agent Session 管理](../01-需求池/agent-session-management.md) 正式立项，当前状态为“已确认、待实施”。该需求中的分组与物理删除不得回写为本迁移已完成事实；原 [持久化路线](../99-归档/agent-session-persistence-roadmap.md) 及 SessionStore 验证项已废弃，并由新 [ADR](../10-决策记录/agent-session-management-decisions.md) 取代。
