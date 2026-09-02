# Agent SDK MVP 技术方案（TRD）

> 状态: 已废弃 | 日期: 2026-09-02
>
> **本文档属 agent-sdk-mvp 旧方案（Claude session 走数据库 + 全局 Worker + CLI subprocess），已于 2026-09-02 整族废弃归档。** 设计方向已被 app-runtime 容器化方案取代；但对应旧运行时代码（`api/core/agent_sdk/worker.py`、`adapter.py`、`event_translator.py` 等）仍部分存在于仓库且仍是主聊天链路，退役见活跃需求 [remove-legacy-agent-runtime](../../01-需求池/remove-legacy-agent-runtime.md)。取代方案见活跃目录 `04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md`，本族索引见 [README](./README.md)。
>
> （原状态行：状态: 已确认 | 日期: 2026-08-09）

## 关联文档

- PRD: [agent-sdk-mvp](./02-PRD-agent-sdk-mvp.md)
- 架构决策: [agent-sdk-mvp-architecture-decisions](./10-agent-sdk-mvp-architecture-decisions.md)
- 异步执行层选型: [agent-sdk-mvp-async-worker-tech](./10-agent-sdk-mvp-async-worker-tech.md)
- 总体规划: [roadmap](../../00-总体规划/roadmap.md)（阶段 C）

---

## 1. 目标

基于 Claude Agent SDK subprocess 模式，实现 Web 版 Claude Code 的 MVP 后端。用户通过 API 发送消息，后端启动 Claude Agent Session，Agent 自主使用工具、流式返回结果。

**不在 MVP 范围内：** 子代理编排、MCP Server 管理界面、知识库集成。

**前端改动（极小）：** 仅在「创建空白应用」对话框中新增 "Agent" 类型卡片。创建后复用已有的 agent v2 配置页（`/agents/{id}/configure`）和 preview chat panel，SSE 渲染零改动。

---

## 2. 数据模型

### 2.1 核心决策：复用现有 Agent 模型体系

不新建 `AgentConfig` / `AgentSession` 独立表，全部映射到已有模型：

| PRD 概念 | 映射到 | 说明 |
|----------|--------|------|
| Agent App 配置 | `Agent` + `AgentConfigSnapshot.config_snapshot` | JSON 列存 `AgentSoulConfig` |
| Agent 运行时 Session | `AgentRuntimeSession` | `backend_run_id` 存 SDK session ID |
| SDK session 恢复 | `AgentRuntimeSession.session_snapshot` | 存 SDK resume token |
| 对话 & 消息 | `Conversation` + `Message` | 直接复用 |
| App 类型标识 | `AppMode.AGENT` | 已定义在枚举中 |

### 2.2 AgentSoulConfig 扩展

在 `api/models/agent_config_entities.py` 的 `AgentSoulConfig` 中新增 `sdk` 子配置：

```python
class AgentSoulSdkConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_turns: int = 200
    max_budget_tokens: int | None = None
    effort: Literal["low", "medium", "high"] = "high"
    permission_mode: Literal["default", "plan", "acceptEdits"] = "default"
    allowed_tools: list[str] = Field(default_factory=list)
    disallowed_tools: list[str] = Field(default_factory=list)
```

`AgentSoulConfig` 新增字段：

```python
sdk: AgentSoulSdkConfig = Field(default_factory=AgentSoulSdkConfig)
```

### 2.3 AgentRuntimeSession 字段使用

| 字段 | 用途 |
|------|------|
| `backend_run_id` | 存 Claude SDK session ID（用于 resume） |
| `session_snapshot` | 存 SDK 完整 session 状态 JSON |
| `owner_type` | `CONVERSATION`（多轮对话场景） |
| `conversation_id` | 关联 Conversation |
| `agent_config_snapshot_id` | 绑定创建时的配置快照 |
| `status` | `ACTIVE` / `CLEANED` |

### 2.4 工作空间

路径：`/data/workspaces/{app_id}/`（ADR Q5 决策，覆盖 PRD 中的 `/data/tenants/{tenant_id}/`）

- App 创建时创建目录
- App 删除时延迟清理（7 天后物理删除）
- 目录内容：CLAUDE.md、用户上传文件、Agent 产出文件
- 所有使用该 App 的用户共享同一目录

---

## 3. 系统架构

### 3.1 整体拓扑

```
┌─ Flask 主服务 (gevent) ─────────────────────────────────────────┐
│                                                                   │
│  POST /agent-apps/{id}/chat-messages                             │
│    → 认证 + 限流                                                 │
│    → 创建 Conversation / Message                                 │
│    → redis.lpush("agent_tasks", task_payload)                    │
│    → stream_topic_events(topic) → SSE → 前端                    │
│                                                                   │
│  POST /agent-apps/{id}/chat-messages/{task_id}/stop              │
│    → redis.setex("generate_task_stopped:{task_id}", 600, 1)      │
│                                                                   │
└──────────────────────────────────────────────────────────────────┘
         │ Redis list (lpush)              ↑ BroadcastChannel
         ▼                                 │ (topic.publish)
┌─ Agent Worker 进程 (asyncio) ────────────────────────────────────┐
│                                                                   │
│  async main():                                                    │
│    while True:                                                    │
│      _, payload = await redis.brpop("agent_tasks")               │
│      asyncio.create_task(run_agent(payload))                     │
│                                                                   │
│  async run_agent(payload):                                        │
│    workspace = ensure_workspace(app_id)                           │
│    client = ClaudeSDKClient(cwd=workspace)                       │
│    async for event in client.send_message(query, **sdk_config):  │
│      if is_stopped(task_id): client.disconnect(); break          │
│      topic.publish(translate_event(event))                       │
│    save_results_to_db(conversation_id, message_id, ...)          │
│                                                                   │
└──────────────────────────────────────────────────────────────────┘
```

### 3.2 模块结构

```
api/
├── core/agent_sdk/
│   ├── __init__.py
│   ├── worker.py              # asyncio 主循环 + 并发控制
│   ├── adapter.py             # ClaudeSDKClient 封装
│   ├── event_translator.py    # SDK event → BroadcastChannel event
│   └── workspace.py           # 工作空间管理
├── entrypoints/
│   └── agent_worker.py        # 独立入口（不 import gevent）
└── services/
    └── agent_app_service.py   # App CRUD + 消息发送编排
```

### 3.3 与现有系统的边界

| 现有组件 | 关系 |
|----------|------|
| `app_generate_service.py` | 现有 `_dispatch_generate` 已 stub，Agent 模式走新路径不经过此处 |
| `BroadcastChannel` | 直接复用 `topic.publish()` / `stream_topic_events()` |
| `generate_task_stopped` | 直接复用同一 Redis key 约定 |
| Celery Worker | 无关联 — Agent Worker 是独立 asyncio 进程 |
| gevent | 隔离 — Agent Worker 入口不 import gevent patched 模块 |

---

## 4. 核心流程

### 4.1 发送消息（主流程）

```
1. Flask 收到 POST /agent-apps/{id}/chat-messages
2. 认证 + 权限检查（tenant_id 匹配）
3. 查找或创建 Conversation（conversation_id 可选传入）
4. 创建 Message 记录（status=normal, query=用户输入）
5. 生成 task_id (UUID)
6. 构造 task_payload（见 4.2）
7. redis.lpush("agent_tasks", json.dumps(task_payload))
8. 构造 BroadcastChannel topic key: "agent:{task_id}"
9. 返回 SSE 流 — stream_topic_events(topic, idle_timeout=300)
```

### 4.2 Task Payload

```python
{
    "task_id": "uuid",
    "app_id": "uuid",
    "agent_id": "uuid",
    "config_snapshot_id": "uuid",
    "conversation_id": "uuid",
    "message_id": "uuid",
    "query": "用户输入文本",
    "resume_session_id": "sdk-session-id | null",
    "tenant_id": "uuid",
    "user_id": "uuid",
    "user_type": "account | end_user"
}
```

### 4.3 Worker 执行流程

```python
async def run_agent(payload: dict):
    task_id = payload["task_id"]
    topic = broadcast_channel.topic(f"agent:{task_id}")

    # 1. 准备工作空间
    workspace = ensure_workspace(payload["app_id"])

    # 2. 加载配置
    config = load_agent_config(payload["config_snapshot_id"])

    # 3. 连接 SDK
    client = ClaudeSDKClient(
        cwd=workspace,
        model=config.model.model,
        system_prompt=config.prompt.system_prompt,
        max_turns=config.sdk.max_turns,
        permission_mode=config.sdk.permission_mode,
    )

    # 4. 发送消息（resume 或 new）
    session_id = payload.get("resume_session_id")
    event_stream = client.send_message(
        query=payload["query"],
        resume=session_id,
    )

    # 5. 事件循环
    async for event in event_stream:
        # 每收到一个事件即检查停止信号（无额外轮询，事件驱动）
        if await is_stopped(task_id):
            client.terminate()
            topic.publish(json.dumps({"event": "error", "data": {"message": "Task stopped by user"}}))
            break

        # 翻译并推送事件
        translated = translate_event(event)
        if translated:
            topic.publish(json.dumps(translated))

    # 6. 保存结果
    await asyncio.to_thread(
        save_session_result,
        payload=payload,
        session_id=client.session_id,
        total_tokens=client.usage.total_tokens,
    )

    # 7. 发送终止事件
    topic.publish(json.dumps({"event": "message_end", "data": {"task_id": task_id}}))
```

### 4.4 事件翻译与持久化

**事件通道：** Agent 固定使用独立的 Redis Streams BroadcastChannel 实例（不依赖全局 `PUBSUB_REDIS_CHANNEL_TYPE`）。Flask 端 subscriber 使用 `last_id="0"` 回放该 task 所有已发布事件，彻底消除时序竞态。Stream key 格式 `agent:stream:{task_id}`，EXPIRE TTL 10 分钟自动过期。

**SDK 事件 → SSE 事件映射（1:1）：**

| SDK 事件类型 | → SSE event | data 格式 |
|-------------|-------------|-----------|
| `assistant_message` | `message` | `{"content": "...", "task_id": "..."}` |
| `tool_use` | `tool_call` | `{"tool_name": "...", "tool_input": {...}, "task_id": "..."}` |
| `tool_result` | `tool_result` | `{"tool_name": "...", "output": "...", "task_id": "..."}` |
| `thinking` | `thinking` | `{"content": "...", "task_id": "..."}` |
| `error` | `error` | `{"message": "...", "code": "...", "task_id": "..."}` |
| session 结束 | `message_end` | `{"task_id": "...", "usage": {...}}` |

**持久化策略：**
- 工具调用记录（tool_call / tool_result）→ 写入 `message_agent_thoughts` 表（每个 tool call 一行）
- `tool_result.observation` 字段做 **32KB 截断**（实测单 tool_result 最大 689KB，88% 是输出内容）
- `Message.message_metadata` 只存 usage 元数据（<1KB）
- `Message.answer` 存 Agent 最终文本回复

### 4.5 停止任务

```
1. Flask 收到 POST /chat-messages/{task_id}/stop
2. 验证 task 归属（redis key generate_task_belong:{task_id}）
3. redis.setex("generate_task_stopped:{task_id}", 600, 1)
4. Worker 检测到 → disconnect SDK → 推送 error event → 清理
```

### 4.6 多轮对话（Session Resume）

```
1. 首次对话：resume_session_id = null → SDK 创建新 session
2. Worker 完成后：将 session_id 写入 AgentRuntimeSession.backend_run_id
3. 后续对话：Flask 查询该 Conversation 最近的 AgentRuntimeSession
4. 取 backend_run_id 作为 resume_session_id 传入 payload
5. Worker 使用 resume=session_id 恢复上下文
```

---

## 5. API 设计

### 5.1 Console API

**创建 Agent App：** 复用现有 `POST /console/api/apps`，payload 中 `mode: "agent"`。后端走分支创建 Agent + 初始 ConfigSnapshot + workspace 目录。

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/console/api/apps` | 创建应用（mode="agent"） |
| POST | `/console/api/agent-apps/{id}/chat-messages` | 发送消息（SSE） |
| POST | `/console/api/agent-apps/{id}/chat-messages/{task_id}/stop` | 中断 |
| GET | `/console/api/agent-apps/{id}/conversations` | 会话列表 |
| DELETE | `/console/api/agent-apps/{id}/conversations/{conv_id}` | 删除会话 |
| GET | `/console/api/agent-apps/{id}/conversations/{conv_id}/messages` | 消息历史 |

Agent App 的 CRUD（详情/更新/删除）通过已有的 `/agents/{id}` v2 接口完成。

### 5.2 Service API

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/v1/agent/chat-messages` | 发送消息（SSE） |
| POST | `/v1/agent/chat-messages/{task_id}/stop` | 中断 |
| GET | `/v1/agent/conversations` | 会话列表 |
| GET | `/v1/agent/conversations/{conv_id}/messages` | 消息历史 |
| DELETE | `/v1/agent/conversations/{conv_id}` | 删除会话 |

### 5.3 发送消息请求体

```json
{
    "query": "帮我创建一个 hello world 的 Python 文件",
    "conversation_id": "uuid (可选，不传则新建)",
    "files": []
}
```

### 5.4 SSE 响应格式

```
event: message
data: {"content": "我来帮你创建...", "task_id": "xxx"}

event: tool_call
data: {"tool_name": "Write", "tool_input": {"path": "hello.py", "content": "print('hello')"}, "task_id": "xxx"}

event: tool_result
data: {"tool_name": "Write", "output": "File written successfully", "task_id": "xxx"}

event: message
data: {"content": "文件已创建完成。", "task_id": "xxx"}

event: message_end
data: {"task_id": "xxx", "usage": {"input_tokens": 1234, "output_tokens": 567}}
```

---

## 6. Worker 进程设计

### 6.1 入口文件

`api/entrypoints/agent_worker.py` — 独立于 Flask/gevent 的 asyncio 入口。

启动方式：`python -m entrypoints.agent_worker`

初始化顺序：
1. 启动预检（fast-fail）：检查 CLAUDE_CLI_PATH 可执行、Redis 可达、DB 可连、/data/workspaces 可写
2. 加载 Flask app context（仅用于 config 和 DB session factory）
3. 初始化 Redis 连接（asyncio redis client）
4. 初始化独立 Streams BroadcastChannel 实例（Agent 专用，不依赖全局 PUBSUB_REDIS_CHANNEL_TYPE）
5. 注册 SIGTERM handler（graceful shutdown）
6. 启动 asyncio 主循环

### 6.2 并发控制

```python
semaphore = asyncio.Semaphore(int(os.environ.get("AGENT_WORKER_CONCURRENCY", "10")))

async def dispatch(payload):
    async with semaphore:
        await run_agent(payload)
```

### 6.3 健康检查与优雅停止

**心跳：** Worker 每 30 秒向 Redis 写入心跳 key：
```
agent_worker:heartbeat:{worker_id} = timestamp (TTL 60s)
```

**Graceful Shutdown：** 收到 SIGTERM 后：
1. 停止 brpop（不再接收新任务）
2. 等待在飞 task 完成（最多 graceful_timeout=60s）
3. 超时后 SIGKILL 残余子进程
4. 退出

### 6.4 SDK subprocess 桥接

Claude Agent SDK 通过 CLI subprocess 执行。adapter 内部使用 `asyncio.create_subprocess_exec` 启动 `claude` CLI 进程，从 stdout 逐行读取 JSON 事件流。这是天然 async，无需 `to_thread` 包装：

```python
cli_path = os.environ.get("CLAUDE_CLI_PATH", "claude")

proc = await asyncio.create_subprocess_exec(
    cli_path, "--output-format", "stream-json", "--resume", session_id,
    stdin=asyncio.subprocess.PIPE,
    stdout=asyncio.subprocess.PIPE,
    stderr=asyncio.subprocess.PIPE,
    cwd=workspace_path,
)
# 逐行读取 stdout 作为事件流
async for line in proc.stdout:
    event = json.loads(line)
    yield event
```

**进程生命周期（混合模式）：**
- 首次对话：启动新 CLI 进程
- 后续对话：尝试复用存活进程（通过 stdin 写入新 query），超时后回退新启
- 停止：SIGTERM → 等 5s → SIGKILL

**API Key 获取：**
- 优先从 Dify model provider 凭证体系读取 tenant 的 Anthropic key
- Fallback 到 `ANTHROPIC_API_KEY` 环境变量（hosting 模式）

### 6.5 gevent 隔离策略

- `agent_worker.py` 入口文件不 import `gevent`、`gunicorn`、或任何被 monkey-patch 的模块
- DB 操作通过 `asyncio.to_thread()` 包装同步 SQLAlchemy 调用
- Redis 使用 `redis.asyncio` 客户端

---

## 7. Docker 部署

### 7.1 Entrypoint 分支

在 `api/docker/entrypoint.sh` 中新增：

```bash
elif [[ "${MODE}" == "agent_worker" ]]; then
    exec python -m entrypoints.agent_worker
```

### 7.2 docker-compose 新增 service

```yaml
agent_worker:
  build:
    context: .
    dockerfile: api/Dockerfile
  environment:
    MODE: agent_worker
    AGENT_WORKER_CONCURRENCY: "10"
    CLAUDE_CLI_PATH: /usr/local/bin/claude
  volumes:
    - ./volumes/workspaces:/data/workspaces
    - ./volumes/app/storage:/app/api/storage
  depends_on:
    - redis
    - db
```

### 7.3 Claude CLI 安装

Dockerfile 中新增（仅 agent_worker 需要）：

```dockerfile
RUN npm install -g @anthropic-ai/claude-code
```

环境变量：
- `ANTHROPIC_API_KEY`：Claude API key
- `AGENT_WORKER_CONCURRENCY`：最大并发 session 数（默认 10）

---

## 8. 错误处理

| 错误场景 | 处理方式 |
|----------|----------|
| SDK 进程崩溃 | catch exception → 推送 error event → 更新 Message status=error |
| SDK 超时（idle > 5min） | Worker 内 asyncio timeout → disconnect → 推送 error |
| Redis 连接断开 | Worker 重连循环（exponential backoff） |
| 工作空间目录不存在 | run_agent 开头 ensure_workspace 自动创建 |
| API key 无效 | SDK 返回 auth error → 翻译为 error event |
| 并发超限 | Semaphore 排队等待（不拒绝，排队） |
| 用户中断 | 停止信号 → disconnect → 清理 |

---

## 9. 安全与隔离

### 9.1 多租户隔离

- 工作空间按 `app_id` 物理隔离（不同目录）
- API 层校验 `tenant_id` 匹配
- SDK `permission_mode` 禁止使用 `bypassPermissions`

### 9.2 资源限制

- 单 session 默认 max_turns=200
- 单 session token budget 可配置
- Worker 级别并发 Semaphore
- Session idle timeout: 5 分钟无事件则断开

### 9.3 敏感信息

- `ANTHROPIC_API_KEY` 仅注入 Worker 容器环境变量
- 工作空间文件不跨 App 访问
- 用户上传文件存入工作空间前需扫描

---

## 10. 改动量评估

| 改动项 | 类型 | 行数估算 |
|--------|------|----------|
| `api/models/agent_config_entities.py` | 修改 | ~20 行（新增 AgentSoulSdkConfig） |
| `api/core/agent_sdk/__init__.py` | 新增 | ~5 行 |
| `api/core/agent_sdk/worker.py` | 新增 | ~150 行 |
| `api/core/agent_sdk/adapter.py` | 新增 | ~200 行 |
| `api/core/agent_sdk/event_translator.py` | 新增 | ~100 行 |
| `api/core/agent_sdk/workspace.py` | 新增 | ~50 行 |
| `api/entrypoints/agent_worker.py` | 新增 | ~60 行 |
| `api/services/agent_app_service.py` | 新增 | ~200 行 |
| `api/controllers/console/agent_app/` | 新增 | ~150 行 |
| `api/controllers/service_api/agent/` | 新增 | ~100 行 |
| `api/docker/entrypoint.sh` | 修改 | ~5 行 |
| `docker/docker-compose.yaml` | 修改 | ~20 行 |
| Dockerfile | 修改 | ~5 行 |
| **合计** | | **~1065 行** |

---

## 11. 里程碑

| 里程碑 | 内容 | 预计 | 接口契约待办 |
|--------|------|------|-------------|
| M1 | Worker 骨架 + SDK adapter + 单消息 e2e | 2 天 | ⚠️ **O-2**：实测 CLI `--output-format stream-json` 输出，确认 `tool_call.tool_input` 是 object 还是 JSON 字符串，更新 `05-接口与数据契约/agent-session-api.md` 第 4.3 节 |
| M2 | 多轮对话（session resume）+ 停止机制 | 1 天 | ⚠️ **O-3**：知识库工具接入后确认 `message_end.metadata.retriever_resources` 格式，更新接口契约第 4.6 节 |
| M3 | Console API + Service API 全量端点 | 1 天 | — |
| M4 | Docker 部署 + 环境变量 + 健康检查 | 0.5 天 | — |
| M5 | 集成测试 + 文档 | 0.5 天 | — |

---

## 12. 已复用基础设施（零改动）

| 组件 | 现有实现 | Worker 复用方式 |
|------|----------|----------------|
| 事件回传 | `libs/broadcast_channel/` | `topic.publish(event)` |
| 流式消费 | `stream_topic_events()` | Flask SSE 零改动 |
| 停止信号 | Redis key `generate_task_stopped:{task_id}` | Worker 轮询同一 key |
| Docker 模式 | `entrypoint.sh` 按 MODE 分支 | 加 `MODE=agent_worker` |
| 消息模型 | `Conversation` / `Message` | 直接复用 |
| Agent 模型 | `Agent` / `AgentConfigSnapshot` / `AgentRuntimeSession` | 直接复用 |
| 限流 | `_run_with_guardrails` | 复用 rate limiter 逻辑 |

---

## 13. 实现修正（代码审查后补充）

> 以下修正基于 2026-08-09 对实际代码的审查，补充 TRD 原文中与代码现状不一致或遗漏的实现细节。

### 13.1 BroadcastChannel 异步兼容

**问题：** `libs/broadcast_channel/` 的 `Producer.publish()` 是同步接口，底层用同步 `redis.Redis` 客户端。Worker 是 asyncio 进程，直接调用会阻塞事件循环。

**修正方案：** Worker 端不直接复用 `BroadcastChannel` Python 对象。改为用 `redis.asyncio` 客户端直接向同一 Redis Stream key 写入（`XADD`），保持数据格式与 `StreamsTopic` 一致：

```python
# worker 端 publish（async）
async def publish_event(redis_async: aioredis.Redis, topic_key: str, event: dict):
    await redis_async.xadd(topic_key, {"payload": json.dumps(event).encode()})
    await redis_async.expire(topic_key, 600)  # 与 StreamsTopic retention 一致
```

消费端（Flask `stream_topic_events`）无需任何改动——它读的是同一个 Stream。

**影响：** 第 12 节表格中"事件回传"更正为"协议复用（Stream key 格式一致），非对象复用"。

### 13.2 SSE 终止事件

**问题：** `stream_topic_events()` 默认 `terminal_events` 是 `{WORKFLOW_FINISHED, WORKFLOW_PAUSED}`。Agent 模式没有 workflow 事件。

**修正：** 在 Flask 端调用 `stream_topic_events` 时显式传入 Agent 终止事件：

```python
stream_topic_events(
    topic=topic,
    idle_timeout=300,
    terminal_events=["message_end", "error"],
)
```

### 13.3 gevent 隔离验证

**问题：** `celery_entrypoint.py` 在进程启动时执行 `grpc_gevent.init_gevent()` + `psycogreen` patch。如果 Agent Worker 入口通过 `from app import app` 触发了 Flask 应用初始化，可能间接拉入 gevent patch。

**修正：** Agent Worker 入口 **不 import `app` 模块**。只初始化必要的组件：

```python
# entrypoints/agent_worker.py
# 不要: from app import app
# 正确: 手动初始化最小 Flask context
from dify_app import DifyApp

app = DifyApp(__name__)
app.config.from_object(...)  # 只加载配置
# 手动初始化 DB session factory + Redis，不走 ext_celery
```

具体隔离策略在 M1 实现时以实际 import chain 验证为准。

### 13.4 停止信号时序

**问题：** TRD 4.3 节说"每收到一个事件即检查停止信号"。但 SDK subprocess 可能长时间无事件输出（等待 LLM 响应），期间停止信号无法及时检测。

**修正：** 用 `asyncio.wait` 同时等待事件流和停止信号：

```python
async def run_agent(payload):
    stop_event = asyncio.Event()

    # 并行任务：轮询 Redis stop flag
    async def poll_stop():
        while not stop_event.is_set():
            if await redis.get(f"generate_task_stopped:{task_id}"):
                stop_event.set()
                return
            await asyncio.sleep(1)

    stop_task = asyncio.create_task(poll_stop())

    async for event in client.send_message(query):
        if stop_event.is_set():
            client.terminate()
            break
        publish_event(event)

    stop_task.cancel()
```

### 13.5 Worker crash 后任务恢复策略

**决策：** POC 阶段不做自动恢复（G-9 选项 1）。

**理由：** Claude SDK session 状态持久化在 Anthropic 服务端。Worker crash 只丢失"当前正在执行的这一轮"，不丢对话历史。用户重发消息时，Worker 用 `resume=session_id`（从 `AgentRuntimeSession.backend_run_id` 获取）接续上下文。

**后续演进：** 如需自动恢复，在 Worker 启动时扫描 `AgentRuntimeSession` 中 `status=ACTIVE` 且 `backend_run_id IS NOT NULL` 的记录，标记为 `FAILED` 并通知用户。

### 13.6 `_dispatch_generate` 现状

**事实：** `AppGenerateService._dispatch_generate()` 当前为 `raise NotImplementedError("Workflow engine removed")`。所有生成模式的旧实现已被清空。

**影响：** Agent 模式不是"绕过旧路径"，而是需要在 Controller 层（或 Service 层）建立独立的投递入口。可选：
- 方案 A：在 `agent_app_service.py` 新建独立 Service，不复用 `AppGenerateService`
- 方案 B：在 `_dispatch_generate` 里按 `AppMode.AGENT` 分支路由到 Redis 投递

推荐方案 A（独立 Service），避免给已空壳的 `AppGenerateService` 加逻辑。`_run_with_guardrails` 中的限流逻辑可以提取为独立 utility 复用。
