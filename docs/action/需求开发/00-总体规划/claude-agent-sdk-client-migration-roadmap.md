# Claude Agent SDK Client 迁移规划

> 状态: 进行中 | 优先级: P0 | 日期: 2026-08-16

## 关联文档

- 总体路线: [AgentForge 开发路线图](./roadmap.md)
- Product Brief: [Claude Agent SDK Client 迁移](./claude-agent-sdk-client-migration-brief.md)
- PRD: [Claude Agent SDK Client 迁移](../02-PRD/claude-agent-sdk-client-migration/prd.md)
- 当前架构: [Session Runtime 架构](../04-架构设计/claude-agent-sdk-client-migration-session-runtime-architecture.md)
- 当前决策: [Session Runtime 架构决策](../10-决策记录/claude-agent-sdk-client-migration-session-runtime-decisions.md)
- 分端 TRD: [Claude Agent SDK Client 迁移](../03-TRD/)
- 接口契约: [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)
- 后续完整 Session 管理: [Agent Session 持久化路线](./agent-session-persistence-roadmap.md)

## 1. 目标

将 Agent Console Configure Preview 从业务侧自管 Claude CLI subprocess、参数拼接和 stream-json 解析，迁移为官方 `claude-agent-sdk==0.2.139` 的长期 Session Runtime。

平台业务代码不再直接创建 `claude` subprocess、拼接 CLI 参数、解析 CLI stdout/stderr、依据 CLI exit code 决定业务状态或回退旧 CLI Adapter。SDK 管理其受支持的 Claude Code Runtime；这不等于操作系统中不存在 SDK 管理的底层 runtime 进程。

## 2. 当前实施范围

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

| 阶段 | 状态 | 交付 |
|---|---|---|
| M0 SDK contract probe | 待实现 | v0.2.139 wheel/runtime、Streaming Input、Stop、SessionStore、环境、消息 shape 验证 |
| M1 Session 数据与 Storage | 待实现 | AgentSession migration、Dify SessionStore Adapter、Session Reader |
| M2 Redis Session 路由 | 待实现 | Wakeup/Input/Event Streams、owner generation、Session Runner |
| M3 Preview 接入 | 待实现 | 新 API/生成契约、SSE 适配、刷新和 Stop UI |
| M4 多 Worker 与维护 | 待实现 | Worker A/B Resume、Celery reconciliation、容量/idle/清理 |
| M5 CLI 遗留清理 | 待实现 | 删除旧 Adapter、配置、CLI preflight、无锁定 npm runtime 和旧测试 |
| M6 验收与归档 | 待实现 | 真实 E2E、双租户、文档状态更新；本规划移入归档 |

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
- [ ] 本规划完成后归档，完整 Session 管理由 [Agent Session 持久化路线](./agent-session-persistence-roadmap.md) 继续维护。
