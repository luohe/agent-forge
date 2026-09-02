# Agent SDK MVP 架构决策记录

> 状态: 已废弃 | 日期: 2026-09-02
>
> **本文档属 agent-sdk-mvp 旧方案（Claude session 走数据库 + 全局 Worker + CLI subprocess），已于 2026-09-02 整族废弃归档。** 设计方向已被 app-runtime 容器化方案取代；但对应旧运行时代码（`api/core/agent_sdk/worker.py`、`adapter.py`、`event_translator.py` 等）仍部分存在于仓库且仍是主聊天链路，退役见活跃需求 [remove-legacy-agent-runtime](../../01-需求池/remove-legacy-agent-runtime.md)。取代方案见活跃目录 `04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md`，本族索引见 [README](./README.md)。
>
> （原状态行：状态: 已确认 | 日期: 2026-08-09）

## 关联文档

- PRD: [agent-sdk-mvp](./02-PRD-agent-sdk-mvp.md)
- 总体规划: [roadmap](../../00-总体规划/roadmap.md)（阶段 C）
- TRD: [agent-sdk-mvp](./03-TRD-agent-sdk-mvp.md)

## 背景

通过 grilling 方法论对 Agent SDK MVP 架构进行压力测试，逐层确认设计决策。以下是完整的决策树和结论。

---

## 决策总览

| # | 问题 | 决策 | 理由 |
|---|------|------|------|
| Q1 | 产品定位 | Web 版 Claude Code | 已记录在 roadmap.md |
| Q2 | 技术路线 | SDK subprocess 模式 | Tool Runner 缺少内置工具/subagents，无法实现竞争差异化 |
| Q3 | Session 模型 | 1 session = 1 subprocess | 官方文档明确，进程不可跨 session 共享 |
| Q4 | 进程共享 | 不可共享 | 官方确认（GitHub #632），SDK 实例与 CLI 进程绑定 |
| Q5 | 工作空间 | Per-App 共享目录，生命周期绑定 App | 与客户端 Claude 体验一致 |
| Q6 | 并发规模 | POC < 10 人 | 资源基准：1 GiB RAM + 1 CPU / session |
| Q7 | 执行模型 | 后台 Worker（支持多任务并发） | 即时对话的超集，N task = N subprocess |
| Q8 | 部署方式 | asyncio Worker 进程（非独立微服务） | 文件系统天然共享、事件回传复用已有 BroadcastChannel、前端零改动 |

---

## Q1 — 产品定位

**决策：** Web 版 Claude Code

将 Claude Code 的核心能力以 Web 服务形态交付给团队和企业用户。核心能力包括：自主推理、文件读写、代码执行、工具调用、子代理编排。

已记录于 `docs/action/需求开发/00-总体规划/roadmap.md`。

---

## Q2 — 技术路线：SDK subprocess vs Tool Runner vs 直接 API

**决策：** 必须使用 SDK subprocess 模式

**排除方案：**
- **Tool Runner**（`client.beta.messages.tool_runner`）：只是"带工具的对话机器人"，工具全部需要自行定义，没有内置 Read/Write/Edit/Bash/Grep/WebSearch/subagents
- **直接 Anthropic API + 手动 tool loop**：性能更好但失去 SDK 工具生态，实现成本极高

**subprocess 模式的独有优势：**
- 内置工具：Read、Write、Edit、Bash、Grep、Glob、WebSearch、WebFetch
- 子代理编排（subagents）
- Session 持久化 + resume
- Hooks、权限控制、context management
- 这些是 Claude Code 产品体验的核心，只有 subprocess 模式提供

---

## Q3 — Session 模型

**决策：** 1 session = 1 CLI subprocess

**官方文档明确：**
- 每个 `ClaudeSDKClient` 实例对应一个 CLI 子进程
- Session 状态（transcript）绑定在进程内存中
- `disconnect()` 释放进程，`resume=session_id` 在新进程中恢复
- 资源基准：1 GiB RAM + 1 CPU per session（官方推荐起点）

---

## Q4 — 多任务共享实例

**决策：** 不可共享。N 个并发会话 = N 个独立子进程

**依据：**
- GitHub issue #632 确认：SDK 实例与 CLI 进程 1:1 绑定
- 进程内维护完整对话上下文，无法在进程间复用
- 通过进程池（connect/disconnect + resume）优化资源利用

---

## Q5 — 工作空间模型

### Q5a — 目录归属
**决策：** 每个 App 有独立目录（`/data/workspaces/{app_id}/`）

### Q5b — 共享模式
**决策：** 对所有使用该 App 的用户共享读写

类比：与在客户端打开同一个项目目录使用 Claude 的体验一致。

### Q5c — 目录生命周期
**决策：** 与 App 绑定
- App 创建 → 创建工作空间目录
- App 删除 → 清理工作空间（延迟删除）

### Q5d — 目录内容
- Claude 配置（CLAUDE.md 等）
- Git repos（可选）
- 用户上传文件
- Agent 产出文件

---

## Q6 — 并发规模

**决策：** POC 阶段 < 10 并发用户

**资源规划：**
- 官方推荐：1 GiB RAM + 1 CPU per session
- 公式：`agents_per_host = (host_RAM - overhead) / per_session_RAM_ceiling`
- 16 GiB 主机：约 12-14 个并发 session（留 2-4 GiB overhead）

---

## Q7 — 执行模型

**决策：** 后台 Worker 执行

**排除方案：**
- 即时对话（同步 request-response）：阻塞 API 进程，不适合长任务

**后台 Worker 是即时对话的超集：**
- 用户发消息 → 投递到 Redis 任务队列
- Worker 异步执行 → 通过 BroadcastChannel 实时推送进度
- 支持多任务并发：N 个 task = N 个 subprocess 并行执行
- 支持任务取消：Redis stop flag

---

## Q8 — 部署方式

**决策：** asyncio Worker 进程（与 Flask 同机，非独立微服务）

### 排除方案：独立 FastAPI 微服务

| 维度 | 独立 FastAPI 服务 | asyncio Worker 进程 |
|------|------------------|-------------------|
| 文件系统 | 需要共享挂载/NFS | 同机天然共享 |
| 事件回传 | 需设计跨服务通道 | 直接用已有 BroadcastChannel |
| 前端改动 | 可能需连两个端点 | 零改动，走现有 SSE |
| 部署 | 两个服务+端口+健康检查 | 一个 Docker MODE 分支 |
| 复杂度 | 高 | 低 |

### 选定方案架构

```
┌─ Flask 主服务 (gevent) ─────────────────────────────────────┐
│ 用户认证、App CRUD、对话 CRUD、前端 SSE 推送                   │
│                                                               │
│  发任务 → Redis list (lpush)                                  │
│  消费进度 ← BroadcastChannel (已有 stream_topic_events)       │
└───────────────────────────────────────────────────────────────┘
         │ Redis list                    ↑ BroadcastChannel
         ▼                               │
┌─ Agent Worker 进程 (asyncio) ─────────────────────────────────┐
│ brpop 消费任务                                                 │
│ asyncio.create_task(run_agent(...)) — 支持并发                  │
│ 启动 subprocess，执行 SDK query()                              │
│ 进度写入 BroadcastChannel topic（Flask 已有消费机制）           │
│ 结果写入 PostgreSQL（通过 asyncio.to_thread 包装同步 ORM）     │
│ 共享同一个文件系统                                              │
└───────────────────────────────────────────────────────────────┘
```

### 关键实现要点

**任务投递：** Redis list（最简 producer/consumer）
```python
# Flask 端
redis.lpush("agent_tasks", json.dumps(task_payload))

# Worker 端
async def consume():
    while True:
        _, payload = await redis.brpop("agent_tasks")
        asyncio.create_task(run_agent(json.loads(payload)))
```

**事件回传：** 复用已有 BroadcastChannel
- Worker 向 `topic.publish(event)` 发送事件
- Flask 端 `stream_topic_events()` 消费 → SSE → 前端
- 无需任何新的通信协议

**DB 访问：** `asyncio.to_thread(sync_call)` 包装同步 ORM
- 不引入 sqlalchemy async 依赖
- POC 阶段够用（并发 < 10）

**gevent 隔离：** 新建独立入口 `agent_worker_entrypoint.py`
- 不 import gevent-patched 模块
- 独立初始化 Flask app context（仅用于 config 和 DB）

### 改动量评估

| 改动项 | 复杂度 | 行数估算 |
|--------|--------|----------|
| `agent_worker_entrypoint.py` | 低 | ~50 行 |
| `core/agent_sdk/worker.py` | 中 | ~150 行 |
| `core/agent_sdk/adapter.py` | 中 | ~200 行 |
| `core/agent_sdk/event_translator.py` | 低 | ~100 行 |
| `services/app_generate_service.py` 改动 | 低 | ~30 行 |
| `docker/entrypoint.sh` 加分支 | 低 | ~10 行 |
| `docker-compose.yaml` 加 service | 低 | ~20 行 |
| **合计** | | **~560 行** |

现有文件改动极少（仅 `app_generate_service.py` 和 entrypoint），绝大部分是新增文件。

### 已就绪的基础设施（零改动复用）

| 组件 | 现有实现 | Worker 复用方式 |
|------|----------|----------------|
| 事件回传 | `libs/broadcast_channel/` + Redis pub/sub/streams | `topic.publish(event)` |
| 流式消费 | `stream_topic_events()` | Flask SSE 零改动 |
| 停止信号 | Redis key `generate_task_stopped:{task_id}` | Worker 轮询同一 key |
| Docker 模式 | `entrypoint.sh` 按 MODE 分支 | 加 `MODE=agent_worker` |
| 消息模型 | `Conversation` / `Message` | 直接复用 |
| SSE 事件 | `agent_thought` / `agent_message` 前端已有渲染 | 直接复用 |

---

## 决策树

```
产品 = Web 版 Claude Code
  └─ 技术路线 = SDK subprocess（完整 Agent 能力）
       └─ 1 session = 1 subprocess（不可共享）
            └─ 工作空间 = Per-App 共享目录（生命周期绑定 App）
            └─ 执行模型 = 后台 Worker（支持多任务并发）
                 └─ 部署方式 = asyncio Worker 进程（非独立微服务）
                      ├─ 任务投递: Redis list (lpush/brpop)
                      ├─ 事件回传: BroadcastChannel (已有)
                      ├─ DB 访问: asyncio.to_thread (包装同步 ORM)
                      └─ gevent 隔离: 独立入口文件
```

---

## 后续步骤

1. 基于以上决策撰写完整 TRD → `docs/action/需求开发/03-TRD/agent-sdk-mvp.md`
2. 按里程碑实施（M1 → M5）
