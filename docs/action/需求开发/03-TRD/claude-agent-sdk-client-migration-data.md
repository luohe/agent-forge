# Claude Agent SDK Client 迁移 — 数据与存储 TRD

> 状态: 已完成 | 日期: 2026-08-18 | 完成口径: 2026-09-02（数据/存储主体已交付；遗留已拆独立需求，见迁移测试验收文档结论）

> 本文对齐 [App 容器运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)。旧“对象存储 SessionStore + immutable chunk + owner-generation 跨 Worker fencing + Redis Wakeup/Input/Event Streams”方案已被取代。

## 关联文档

- 架构设计: [App 容器运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- 设计压测: [App 容器运行时压测](./claude-agent-sdk-client-migration-app-runtime-pressure-test.md)
- 术语: [CONTEXT](./CONTEXT.md)
- 接口契约: [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)
- 后端 TRD: [后端](./claude-agent-sdk-client-migration-backend.md)
- 基础设施 TRD: [基础设施](./claude-agent-sdk-client-migration-infra.md)

## 概述

本文定义 App 运行实例与节点的持久数据、Redis 易变状态、本地文件目录与生命周期。完整 Claude 会话由 Claude Code 保存在容器挂载的本地目录 `claude/`；PostgreSQL 只保存 App 运行实例与节点的轻量元数据，不保存会话正文、工具结果、文件内容或 per-turn 记录。

事实来源分层：

```text
Claude 会话正文     → 节点本地 claude/（Claude Code 托管，平台不解析）
业务/上传文件       → 节点本地 workspace/
App→Node 绑定/状态  → PostgreSQL（低频）
心跳/资源/易变状态  → Redis（高频）
在线 SSE 事件       → 不持久化（三段流式代理）
```

## 数据模型

### nodes（节点注册表）

```text
nodes
| 字段 | 类型 | 说明 |
| node_id      | varchar PK | 部署时固定配置 |
| internal_url | varchar    | 内网地址，Node Agent 启动注册，可变 |
| status       | enum       | online / offline |
| created_at / updated_at | datetime | |
```

心跳、disk/cpu/mem、active_apps 等高频易变数据写 Redis，不落本表。

### agent_app_instances（运行实例）

与 App 1:1（app_id 唯一）。名称以实现时项目模型命名规范为准。

```text
| 字段 | 类型 | 说明 |
| id              | UUID PK    | 实例记录 ID |
| app_id          | UUID 唯一  | FK -> apps.id，1:1 |
| tenant_id       | UUID       | 租户边界 |
| node_id         | varchar    | FK -> nodes.node_id，绑定永久 |
| status          | enum       | initializing/ready/running/stopped/unavailable/maintenance/deleting |
| generation      | bigint     | 容器代次，每次重建递增 |
| container_id    | varchar 可空 | 当前容器 ID |
| local_data_path | varchar    | /data/agent-apps/{app_id} |
| sdk_session_id  | 见下        | 见“会话标识”说明 |
| created_at / updated_at | datetime | |
```

高频易变字段（heartbeat_at、storage_bytes、last_active_at、runtime_url、当前 model 等）不入主表，写 Redis。

### 会话标识

- 平台 `session_id`（UUID）为路由与前端主键，创建 Session 时即定。
- `sdk_session_id` 首条消息/ResultMessage 回传后回填，未回传留空，仅用于 resume/诊断。
- session_id → sdk_session_id 映射保存位置：可放独立轻量表 `agent_sessions`（session_id PK、app_id、sdk_session_id 可空、title 可空、created_at），或由容器内 `list_sessions` 投影 + 平台仅存 session_id 列表。第一期倾向最小化：只在需要跨重建稳定引用时持久化 session_id↔sdk_session_id，正文一律不存。

### 约束与索引

- `nodes.node_id` 主键；`agent_app_instances.app_id` 唯一。
- `(tenant_id, node_id)` 复合索引：按节点与租户查询。
- `(status)` 索引：维护任务扫描 unavailable/deleting。
- 不使用 partial unique index，保持跨 PostgreSQL/MySQL/SQLite 兼容。
- generation 用普通 bigint + 条件 UPDATE 递增（仅用于丢弃旧容器迟到回写，非跨 Worker 抢占）。

## Redis 易变状态

| Key（经 serialize_redis_name 前缀） | 内容 | 生命周期 |
|---|---|---|
| `agent:node:heartbeat:{node_id}` | 节点心跳时间、状态 | TTL，缺失即视为待重新心跳 |
| `agent:node:resource:{node_id}` | disk/cpu/mem、active_apps | 心跳刷新，TTL |
| `agent:app:runtime:{app_id}` | 容器 runtime_url、last_active_at、storage_bytes、当前 model | 容器活跃期间，删除/重建刷新 |

规则：

- Redis 丢失按“节点待重新心跳、实例待重建”降级，不作事实来源。
- 不再使用 Redis Wakeup/Input/Event Streams；输入走容器内内存 Queue，SSE 走三段流式代理。
- 全部 key 使用现有 Redis key prefix 工具，避免多实例冲突。

## 本地文件目录

宿主机每 App：

```text
/data/agent-apps/{app_id}/
├── workspace/   # -v 持久挂载：业务文件、uploads、项目级 .claude/、CLAUDE.md
└── claude/      # -v 持久挂载：Claude Code 托管 Session 与内部状态
```

- 只有 `workspace/`、`claude/` 持久化；`runtime/` 与 pip/npm 依赖在容器默认可写层，重建即丢。
- Node Agent 创建 App 时初始化 `workspace/`（含 `.claude`、`uploads`）与 `claude/`，chown 到容器固定 UID，不预置配置文件。
- 上传写入 `workspace/uploads/{安全原文件名}`，重名 `-v1/-v2`，权限 0755。
- **Probe #1（阻塞）**：验证 Claude 核心/Session 数据只写 `claude/` 与 `workspace/`，否则将新写路径纳入持久挂载。

## 存储配额

- 配额统计对象：App 持久目录（workspace + claude）；容器默认层由 Docker 写满上限单独兜底。
- 节点剩余 < 总量 10% 或 < 20 GB：保护状态，不分配新 App、不接受上传。
- 单 App 软上限 10 GB；10–12 GB 拒绝上传、容器继续运行、可删文件；> 12 GB 停删容器 + 维护容器仅可删。

## 生命周期与故障

- 创建：选健康节点 → `initializing` → Node Agent 建目录 → 启动容器自检 → 通过则删容器置 `ready`，失败回滚。
- 空闲：Session Client 5 分钟 disconnect；容器整体空闲 30 分钟停删，目录保留。
- 冷启动：请求到达按最新镜像重建容器，挂载原目录，Client 按需 resume。
- 崩溃/unhealthy：不自动重启，标记异常，下次请求重建；未完成 Run 视为中断。
- 节点不可用：绑定 App 的消息/文件/删除操作失败（409），不自动迁移；节点恢复后按需重建。
- App 删除：节点可用时同步删容器 + 整个本地目录后提交 DB 删除；节点不可用则拒绝删除、稍后重试。

## 数据迁移

新增 Alembic migration：

1. 创建 `nodes`；
2. 创建 `agent_app_instances`（app_id 唯一、复合索引）；
3. 如需，创建最小 `agent_sessions`（session_id↔sdk_session_id 映射，无正文）；
4. 不回填历史 CLI Conversation/Message；
5. 不迁移、不删除旧 `AgentRuntimeSession`（workflow/兼容路径可能仍引用）。

实施前用项目标准命令确认 Alembic head，不按文件日期猜 down_revision。

## 数据清理

| 对象 | 清理方式 |
|---|---|
| 停止容器 | 空闲 30 分钟删除，目录保留 |
| 未引用上传文件 | 按需在维护/配额触发时清理 |
| 删除 App | 同步删容器 + 整个本地目录 + DB 记录 |
| Redis 易变 key | TTL 自然过期 |
| App/tenant 删除 | 扩展现有删除任务，按 tenant/app 清理实例记录与本地目录 |

## 修改清单

| 文件/目录 | 变更 | 原因 |
|---|---|---|
| `api/models/agent_app_instance.py` | 新增 AppInstance/nodes ORM | 实例与节点元数据 |
| `api/models/agent_session.py` | 改造为最小 session_id↔sdk_session_id 映射（可选） | 去掉对象存储/fencing 字段 |
| `api/migrations/versions/*` | 新 migration | 表、索引 |
| `api/extensions/redis_names.py` | 新 key builder | 节点/实例易变状态 |
| `api/tasks/*` | App/tenant 删除清理扩展 | 生命周期正确性 |

## 验证方式

- migration 升降级、app_id 唯一、复合索引；
- generation 条件 UPDATE 丢弃旧容器回写；
- 双租户无法读取/删除对方实例记录与本地目录；
- Redis 丢失降级、心跳 TTL 过期判定；
- Probe #1：claude/ 唯一写入点；
- 配额阈值、维护模式、删除清理。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 本地文件唯一副本 | 节点磁盘损坏丢数据 | 第一期显式接受；第二期 NAS 同步 |
| claude/ 之外有写入 | 重建丢会话 | Probe #1 阻塞验证 |
| 容器默认层写爆 | 影响宿主机 | storage-opt/quota 写满上限 |
| Redis 丢失 | 调度视图缺失 | 按待重新心跳降级，DB 保留绑定 |
| generation 误用为跨 Worker 抢占 | 语义混淆 | 明确仅丢弃迟到回写，单节点单容器 |
