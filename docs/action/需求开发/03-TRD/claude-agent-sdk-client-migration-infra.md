# Claude Agent SDK Client 迁移 — 基础设施 TRD

> 状态: 草稿 | 日期: 2026-08-16

## 关联文档

- PRD: [Claude Agent SDK Client 迁移](../02-PRD/claude-agent-sdk-client-migration/prd.md)
- 架构设计: [Claude Agent SDK Client 迁移架构设计](../04-架构设计/claude-agent-sdk-client-migration-session-runtime-architecture.md)
- 架构决策: [Claude Agent SDK Client 迁移架构决策](../10-决策记录/claude-agent-sdk-client-migration-session-runtime-decisions.md)
- 术语: [CONTEXT](./CONTEXT.md)
- 后端 TRD: [后端](./claude-agent-sdk-client-migration-backend.md)
- 数据 TRD: [数据与存储](./claude-agent-sdk-client-migration-data.md)
- 集成 TRD: [SDK 与外部集成](./claude-agent-sdk-client-migration-integration.md)
- 前端 TRD: [前端](./claude-agent-sdk-client-migration-frontend.md)
- 接口契约: [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)

## 概述

本文件定义 SDK Session Runtime 的部署、进程边界、Redis/Storage 依赖、受控环境、容量、健康检查、Celery 维护任务和发布回滚。目标是最大化复用 Dify 的 Flask/gevent、Celery/gevent、Redis、PostgreSQL、Dify Storage 和 Docker 基础设施；不引入 Temporal、Taskiq、新数据库或独立 Outbox/Sweeper 服务。

## 部署拓扑

```text
api (Flask/gevent)
  ├─ HTTP / tenant authentication / Session command write
  └─ SSE subscription to Redis Event Streams

agent_worker (native asyncio)
  ├─ Wakeup Stream Consumer Group
  ├─ SessionRunner × N
  ├─ ClaudeSDKClient v0.2.139
  └─ Dify Storage SessionStore Adapter

worker + worker_beat (Celery/gevent)
  ├─ stale Session reconciliation
  ├─ Wakeup pending reclaim
  ├─ stream/file/session lifecycle cleanup
  └─ existing Dify background tasks

postgresql
  └─ AgentSession metadata

redis
  ├─ Wakeup/Input/Event Streams
  ├─ existing BroadcastChannel / cache
  └─ existing Celery broker/backend

Dify Storage
  └─ Shared Session Store transcript and file objects
```

`agent_worker` 是独立 asyncio 进程，不能运行在 Flask/gevent 或 Celery/gevent 进程内。API、Celery 和 Agent Worker 继续使用同一 Dify API 镜像，但使用不同 `MODE` 和独立进程入口。

## 容器与进程配置

### 保留的服务

继续保留 Docker Compose：

- `api`；
- `worker`；
- `worker_beat`；
- `agent_worker`；
- `redis`；
- 当前 Dify PostgreSQL/其他支持数据库；
- `init_permissions`；
- Dify Storage 对应持久卷或外部对象存储。

不增加 Temporal、Temporal 数据库、Taskiq Worker 或额外 Relay/Sweeper 容器。

### agent_worker

`MODE=agent_worker` 继续执行：

```bash
python -m entrypoints.agent_worker
```

entrypoint 创建一个原生 asyncio event loop。它启动：

1. Wakeup Consumer Group 循环；
2. 活跃 SessionRunner registry；
3. Redis Input/Event async 客户端；
4. owner heartbeat/idle disconnect 管理；
5. 优雅关闭协调。

Celery maintenance 不在该进程中常驻运行。

### 新增配置

| 配置 | 默认 | 说明 |
|---|---:|---|
| `AGENT_SESSION_IDLE_SECONDS` | 300 | Runner 无输入且无运行时 disconnect 阈值 |
| `AGENT_WORKER_MAX_ACTIVE_SESSIONS` | 10 | 单进程活跃 Runner 上限 |
| `AGENT_TENANT_MAX_ACTIVE_SESSIONS` | 3 | 单 tenant 活跃 Runner 上限 |
| `AGENT_SESSION_OWNER_HEARTBEAT_SECONDS` | 30 | owner heartbeat 周期 |
| `AGENT_SESSION_OWNER_STALE_SECONDS` | 90 | Celery 可接管的失联阈值 |
| `AGENT_SESSION_INLINE_TEXT_MAX_BYTES` | 65536 | 内联 Redis 文本上限 |
| `AGENT_SESSION_INPUT_STREAM_MAXLEN` | 部署值 | 单 Session Input Stream 裁剪上限 |
| `AGENT_SESSION_EVENT_STREAM_MAXLEN` | 5000 | 单 Session Event Stream 裁剪上限 |
| `AGENT_SESSION_EVENT_TTL_SECONDS` | 600 | Event Stream 在线恢复窗口 |
| `AGENT_SESSION_RECONCILE_INTERVAL_SECONDS` | 60 | Celery maintenance 周期 |
| `AGENT_RUNTIME_HOME` | `/app/api/runtime-home` | 无个人 Claude 配置的受控 HOME |
| `API_TIMEOUT_MS` | 120000 | SDK 单 API 请求超时 |
| `CLAUDE_CODE_MAX_RETRIES` | 2 | 有界 SDK retry |
| `CLAUDE_ENABLE_STREAM_WATCHDOG` | 1 | 开启 SDK stream watchdog |

精确 Redis MAXLEN、TTL 和 worker 资源阈值必须由真实 SDK Runtime 压测确定。不要将并发上限等同于 CPU 数；每个活跃 `ClaudeSDKClient` 可能管理 Claude Code Runtime 进程、网络连接和 Session 状态。

## SDK Runtime 安装

### 版本固定

`api/pyproject.toml` 必须加入：

```text
claude-agent-sdk==0.2.139
```

更新 `api/uv.lock` 后，Docker 继续用 `uv sync --frozen` 构建，禁止镜像构建时安装未锁定 latest SDK。

### CLI/runtime 关系

v0.2.139 bundled Claude Code runtime 为 2.1.233。业务代码不自行调用 CLI，但 SDK 仍管理底层 runtime。Docker 变更必须先通过 container probe 验证：

- wheel 是否可独立提供支持的 runtime；
- `cli_path=None` 实际使用什么 runtime；
- 是否仍需要 Node/npm；
- 非 root `dify` 用户能否运行、写临时 runtime 数据和 Session Store；
- SDK/runtime 版本是否可观测。

验证通过前，不得盲目删除 Dockerfile 中 Node/npm 或 Claude Code 安装步骤；验证通过后必须删除未锁定的全局 npm CLI 安装，避免 SDK bundled runtime 与全局 CLI 版本漂移。

### 删除的旧配置

在 SDK Runtime 通过真实 Preview 验收后，删除：

- `CLAUDE_CLI_PATH`；
- `agent_worker` 的全局 `ANTHROPIC_API_KEY` 环境变量；
- `claude --version` preflight；
- 自管 subprocess、stream-json 和 CLI 参数测试；
- 旧 Adapter fallback。

## 受控环境与 HOME

`ClaudeAgentOptions.env` 叠加父进程环境，不能作为唯一安全边界。因此 `agent_worker` 容器本身必须最小化敏感环境：

- 不注入全局 `ANTHROPIC_API_KEY`；
- 不注入开发者 OAuth token、个人 `.claude` 配置、默认模型/代理变量；
- 使用 `AGENT_RUNTIME_HOME`，并在启动时以 `dify` 用户创建且设置最小权限；
- 只允许当前 tenant Provider 解析出的 Key/可选 Base URL 在本次 SDK Options 中注入；
- 保留 DB、Redis、Storage 的必要非敏感连接配置；
- 运行时日志不打印环境快照。

本地 Compose 的 `/app/api/storage` 必须同时挂载给 `api` 和 `agent_worker`，使 Local/OpenDAL Session Store 共享。多节点生产部署必须改用共享 Dify Storage 后端；同路径的不同本地盘不满足跨 Worker Resume。

## Redis 配置与维护

### Streams

- Wakeup Stream 使用 Consumer Group，Consumer ID 必须含 Worker 实例唯一标识；
- Input Stream 与 Wakeup Stream 通过 Lua/Redis transaction 原子写入；
- Event Stream 复用现有 BroadcastChannel/Redis Streams SSE 链路；
- Redis ACL、TLS、key prefix 复用 Dify 现有 Redis 配置；
- Input 正文不写日志；文件只传 file ID/reference；
- Session 删除时清理对应 Input/Event Stream。

### Celery maintenance

新增低频 Celery task，放入独立命名队列或现有 maintenance/retention 队列：

| 任务 | 职责 |
|---|---|
| `reconcile_stale_agent_sessions` | heartbeat 过期后使旧 owner generation 失效，允许下次 Wakeup 接管 |
| `reclaim_agent_session_wakeups` | reclaim Pending Wakeup，确保有输入的 Session 被重新唤醒 |
| `cleanup_agent_session_streams` | TTL/裁剪已确认 Input、Event Stream |
| `cleanup_orphan_agent_session_files` | 清理上传成功但未引用的文件 |
| `cleanup_expired_agent_sessions` | 后续 Session TTL/删除生命周期 |

这些 task 不调用 Claude SDK、不读取完整 Transcript、不代替 Session Runner 处理用户消息。它们必须幂等并在短事务内完成。

## 健康检查与可观测性

### agent_worker preflight

启动检查：

- Redis ping；
- 数据库连接与 AgentSession migration 可用；
- Dify Storage read/write probe；
- Workspace 与受控 HOME 可创建/写入；
- `claude_agent_sdk` import 与版本为 0.2.139；
- 最小 SDK runtime probe 仅在明确的启动/部署验证模式执行，避免每次启动产生模型调用。

不得执行 `claude --version` 或依赖系统级 CLI path。

### 指标

至少记录：

- 活跃 Runner 数、tenant 活跃数、idle disconnect 数；
- Wakeup/Input/Event Stream backlog、pending、reclaim；
- Session owner claim/release/generation conflict；
- SDK connect/first output/result/disconnect 耗时；
- SessionStore load/save/flush 失败与耗时；
- Stop、interrupt、aborted result 数；
- tenant/provider/model、usage/cost 摘要；
- 64KiB 拒绝、文件引用拒绝、session unavailable；
- Worker shutdown 时未完成 Runner 数。

指标和日志不得记录 API key、原始 prompt、完整 output、Transcript 或绝对对象存储路径。

## 发布与回滚

### 发布顺序

1. 加入并锁定 SDK 0.2.139；
2. 在测试镜像运行 SDK/runtime/env/Home Contract Probe；
3. 部署 AgentSession migration 和 Storage Adapter；
4. 部署 Redis Wakeup/Input/Event 支持与 Celery maintenance，但不开启 Preview feature flag；
5. 单 Worker 内部 Preview 真实联调；
6. 双 Worker Shared Session Store 恢复联调；
7. 开启仅 Preview Session Runtime feature flag；
8. 跑完整浏览器 E2E、租户、Stop、文件、配置更新验证；
9. 移除旧 CLI Adapter、全局 fallback 和无锁定 npm CLI；
10. 更新运行手册和文档状态。

### 回滚

Feature flag 只能在**创建新 Session**前选择旧路径或新路径。新 Runtime 创建的 Session 不得回退给旧 CLI Adapter；严重故障时：

- 停止创建新 SDK Session；
- 已有 Session 标记 unavailable；
- 保留 Session Store 数据和数据库 migration；
- 不让同一 Session 同时被新旧 Runtime 运行；
- 按诊断恢复后再次启用新路径。

## 验证方式

```bash
# Python 依赖、静态检查和 Agent 单元测试
uv run --project api pytest api/tests/unit_tests/core/agent_sdk
uv run --project api ruff check api/core/agent_sdk api/entrypoints/agent_worker.py

# Compose/真实 runtime 由测试环境运行
E2E_START_AGENT_BACKEND=1 pnpm -C e2e e2e -- --tags "@agent-v2 and @preview-runtime"
```

必须额外验证：

- 单/双 Agent Worker；
- Local/OpenDAL 与目标生产 Storage；
- Worker crash/idle/disconnect/reclaim；
- 无全局 Key、受控 HOME、Provider Base URL；
- 资源上限下的 Session 拒绝或容量提示；
- 容器重建后的 Session Store 恢复；
- Stop 后 Runtime 回收。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| SDK wheel/runtime 安装关系不明 | 镜像启动失败或版本漂移 | container probe 后再删除 npm CLI |
| Local volume 不共享 | 多 Worker Resume 失败 | 单机只允许一个共享卷；生产用对象存储/NFS |
| 长驻 Runner 资源耗尽 | Worker 过载 | 5 分钟 idle、Session/tenant 上限、监控 |
| Redis Pending 累积 | Session 消息滞留 | Celery reclaim 和 backlog 告警 |
| 环境继承泄露 secret | 跨租户风险 | 最小容器环境、受控 HOME、进程级测试 |
| Celery maintenance 误处理活跃 Session | 重复 Runner | heartbeat/generation 条件更新、短事务 |
