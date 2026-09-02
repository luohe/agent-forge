# Claude Agent SDK Client 迁移规划

> 状态: 进行中 | 优先级: P0 | 日期: 2026-08-30
>
> 核心 Preview 链路已 E2E 验证通过；剩余 M5 旧 CLI/Worker 链退役（旧 subprocess 仍是主聊天链路）。详见第 4 节实际进度更新。
>
> **进度收口（2026-09-02）**：设计与主体实现文档（PRD/TRD×6/架构/接口）已标「已完成」；roadmap 保持「进行中」因两项遗留未了，均已拆为独立需求：① 目标环境发布门禁 → [agent-app-runtime-release-gate](../01-需求池/agent-app-runtime-release-gate.md)；② 旧 Worker 链退役 → [remove-legacy-agent-runtime](../01-需求池/remove-legacy-agent-runtime.md)（以①通过为前置）。两者收尾后本 roadmap 方可转「已完成」。

## 关联文档

- 总体路线: [AgentForge 开发路线图](./roadmap.md)
- Product Brief: [Claude Agent SDK Client 迁移](./claude-agent-sdk-client-migration-brief.md)
- PRD: [Claude Agent SDK Client 迁移](../02-PRD/claude-agent-sdk-client-migration/prd.md)
- 当前架构: [App 运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- 当前决策: [App 运行时架构决策](../10-决策记录/claude-agent-sdk-client-migration-app-runtime-decisions.md)
- 分端 TRD: [Claude Agent SDK Client 迁移](../03-TRD/)
- 接口契约: [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)
- 后续完整 Session 管理（旧方向②路线图已废弃归档，待 app-runtime 下重新立项）: [agent-session-persistence-roadmap](../99-归档/agent-session-persistence-roadmap.md)

## 1. 目标

将 Agent Console Configure Preview 从业务侧自管 Claude CLI subprocess、参数拼接和 stream-json 解析，迁移为官方 `claude-agent-sdk==0.2.139` 的长期 Session Runtime。

平台业务代码不再直接创建 `claude` subprocess、拼接 CLI 参数、解析 CLI stdout/stderr、依据 CLI exit code 决定业务状态或回退旧 CLI Adapter。SDK 管理其受支持的 Claude Code Runtime；这不等于操作系统中不存在 SDK 管理的底层 runtime 进程。

## 2. 当前实施范围

> **注：本节「包含」与第 3 节「目标链路」按迁移早期方向②编写，其中 Redis Wakeup/Input/Event Streams、Dify Storage Shared Session Store、owner generation CAS、asyncio Agent Worker 等已被 [App 容器运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md) 取代为「每 App 绑定节点 + 容器内 Runner + 容器内本地文件 Session + Node Agent 转发」。功能范围不变，底层机制以 app-runtime 为准（同第 4 节里程碑的方向变更说明）。**

### 包含

- 仅 Agent Console Configure Preview；
- `ClaudeSDKClient` Streaming Input、mid-turn 用户消息和 `interrupt()`；
- 每活跃 Session 一个 asyncio Session Runner；
- Redis Wakeup Stream、每 Session Input Stream、Event Stream；
- Dify Storage Shared Session Store；
- Shared Store Transcript 刷新恢复和跨 Worker Resume；
- PostgreSQL 每 Session 一条元数据，不保存完整 Transcript 或 per-turn 执行记录；
- 当前 active config、当前 tenant Provider 凭证和安全策略按每次 Run 重算；
- 文件引用、64KiB 内联文本限制、Stop、双租户隔离；
- Celery 低频维护、Dify Redis/SSE/Storage/DB/Docker 复用；
- 真实 Preview 前后端、双 Worker、Session Store、SDK contract 验收。

### 不包含

- Build/Debug、Service API、已发布 Agent；
- 旧 CLI Session/Conversation 迁移；
- 工具、MCP、Skills、Rules、Hooks、Agents、Plugins 和工具 UI；
- Session 列表、标题编辑 UI、删除 UI、TTL 管理、分享、分支和导出；
- Temporal、Taskiq、新数据库、通用 Outbox、旧 Dify Workflow Runtime；
- 严格 per-message exactly-once；文本阶段接受 Redis 重投导致的偶发重复；
- 完整企业审计、消息正文/工具结果数据库镜像。

## 3. 目标链路

```text
Preview API (Flask/gevent)
  → tenant/owner/Agent 校验
  → Redis 原子写 Input + Wakeup
  → asyncio Agent Worker
       → Session owner generation CAS
       → SessionRunner / ClaudeSDKClient
       → Shared Session Store (Dify Storage)
       → Redis Event Stream
  → Flask SSE
  → Preview UI

Celery/Beat
  → stale owner、Wakeup pending、Stream/孤儿文件与后续 TTL 清理
```

## 4. 里程碑

> **实际进度更新（结合代码与 08-测试验收，2026-08-30）：** 本节里程碑按迁移最初的「SessionStore + 跨 Worker Resume」方向编制，后被 [App 容器运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md) 取代为「App 绑定节点 + 容器内文件 Session」方向，故 M1/M2/M4 中 Dify SessionStore Adapter、Redis Session 路由、跨 Worker Resume 等具体交付已不适用，以 app-runtime 架构为准重新理解。**核心 Preview 链路已经真实浏览器 E2E 验证通过**（冷启动/多轮/Stop/刷新恢复/会话 resume/删除回收，见 [08-测试验收](../08-测试验收/claude-agent-sdk-client-migration.md)）。**剩余：M5 旧 CLI/Worker 链退役未完成——`api/core/agent_sdk/worker.py` + `adapter.py` 仍存在且是主聊天链路（`console/agent/chat.py`），仅 Preview 走新 SDK 容器路；旧全局 Worker 整条链待独立退役。** 因此本规划尚不整体归档，待 M5 完成后再移入 99-归档。

| 阶段 | 状态 | 交付 |
|---|---|---|
| M0 SDK contract probe | ✅ 已完成 | v0.2.139 wheel/runtime、Streaming Input、Stop、环境、消息 shape 验证（SessionStore 项随方向变更由容器内文件 Session 取代） |
| M1 Session 数据与 Storage | ⚠️ 方向变更 | 原 Dify SessionStore Adapter 已不适用；改为容器内文件 Session + PG 权限/状态索引（`AgentRuntimeSession`），已落地 |
| M2 Redis Session 路由 | ⚠️ 方向变更 | 原 Redis Wakeup/Input/Event Streams 已不适用；改为 App 绑定节点 + Node Agent + 容器 Runner，已落地 |
| M3 Preview 接入 | ✅ 已完成 | 新 API/生成契约、SSE 适配、刷新和 Stop UI，已真实 E2E 验证 |
| M4 多 Worker 与维护 | ⚠️ 方向变更 | 原跨 Worker Resume 已不适用（App 绑定单节点）；idle/清理/容量治理部分随沙箱路线继续 |
| M5 CLI 遗留清理 | ⬜ 进行中 | 删除旧 Adapter、CLI preflight、旧测试；**旧 subprocess Worker 链未退役，仍是主聊天链路** |
| M6 验收与归档 | ⬜ 进行中 | 真实 E2E 已通过、文档状态已更新；本规划待 M5 完成后移入归档 |

## 5. SDK Contract Probe 门槛

实现前必须验证：

1. `claude-agent-sdk==0.2.139` 与 bundled runtime 的镜像安装关系；
2. 长期 AsyncIterable 输入与单一 `receive_messages()` 输出能稳定并行；
3. mid-turn 输入、Stop/interrupt、旧 Result drain 与后续输入时序；
4. SessionStore 精确接口、batched flush 和 Worker A/B materialization；
5. v0.2.139 StreamEvent、Result、Reset、TaskUpdated 等消息字段；
6. 当前 Provider key/base URL、受控 HOME、受控环境和禁用工具/MCP/Skills 的实际行为；
7. disconnect/Worker shutdown 后 SDK runtime 的资源回收；
8. SDK 不支持的动态配置变更如何由 Runner 安全重建 Client。

Probe 不通过时，Adapter 可以内部降级输入方式，但不得回退自管 CLI Adapter。

## 6. 完成定义

- [ ] `claude-agent-sdk==0.2.139` 已锁定至 `pyproject.toml` / `uv.lock`；
- [ ] 业务生产路径不再有 CLI subprocess、CLI 参数、stream-json、CLI preflight 或旧 Adapter fallback；
- [ ] Shared Session Store、AgentSession、Session Reader、刷新恢复和跨 Worker Resume 可用；
- [ ] mid-turn 输入、Stop 后继续同 Session、idle disconnect 和 owner generation 通过验证；
- [ ] 文本、成功、错误 SSE 契约冻结；
- [ ] 当前 config/tenant Provider 动态生效且不串租户；
- [ ] Preview-only 真实前后端、双 Worker、文件、64KiB、Stop 和双租户 E2E 通过；
- [ ] 文档、架构、ADR、契约和测试结论一致；
- [ ] 本规划完成后归档；完整 Session 管理待在 app-runtime 基础上重新立项（原 [持久化路线](../99-归档/agent-session-persistence-roadmap.md) 已废弃归档）。
