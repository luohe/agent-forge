# Agent SDK MVP — 代码架构设计（Codebase Design）

> 状态: 已废弃 | 日期: 2026-09-02
>
> **本文档属 agent-sdk-mvp 旧方案（Claude session 走数据库 + 全局 Worker + CLI subprocess），已于 2026-09-02 整族废弃归档。** 设计方向已被 app-runtime 容器化方案取代；但对应旧运行时代码（`api/core/agent_sdk/worker.py`、`adapter.py`、`event_translator.py` 等）仍部分存在于仓库且仍是主聊天链路，退役见活跃需求 [remove-legacy-agent-runtime](../../01-需求池/remove-legacy-agent-runtime.md)。取代方案见活跃目录 `04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md`，本族索引见 [README](./README.md)。
>
> （原状态行：状态: 已确认 | 日期: 2026-08-09）

## 关联文档

- PRD: [agent-sdk-mvp](./02-PRD-agent-sdk-mvp.md)
- TRD: [agent-sdk-mvp](./03-TRD-agent-sdk-mvp.md)
- 领域建模: [agent-sdk-mvp-domain-model](./04-agent-sdk-mvp-domain-model.md)
- 架构决策: [agent-sdk-mvp-architecture-decisions](./10-agent-sdk-mvp-architecture-decisions.md)
- 凭证管理: [agent-sdk-mvp-credential-management](./10-agent-sdk-mvp-credential-management.md)
- 异步执行层: [agent-sdk-mvp-async-worker-tech](./10-agent-sdk-mvp-async-worker-tech.md)

---

## 1. 模块总览

### 1.1 目录结构

```
api/
├── core/agent_sdk/                        # 新增：执行域核心模块集
│   ├── __init__.py                        #   公共接口导出（~10 行）
│   ├── types.py                           #   值对象 Pydantic 模型（~80 行）
│   ├── adapter.py                         #   ClaudeAdapter: subprocess 封装（~200 行）
│   ├── event_translator.py                #   EventTranslator: SDK→SSE 事件翻译（~100 行）
│   ├── worker.py                          #   AgentWorker: asyncio 消费循环（~150 行）
│   └── workspace.py                       #   WorkspaceManager: 文件系统管理（~50 行）
├── entrypoints/                           # 新增目录
│   └── agent_worker.py                    #   Worker 进程入口（~60 行）
├── services/
│   └── agent_app_service.py               # 新增：用例编排服务（~200 行）
├── controllers/console/agent_app/         # 新增目录
│   ├── __init__.py                        #   Blueprint 注册
│   └── chat.py                            #   Console Agent Chat API（~150 行）
├── controllers/service_api/agent/         # 新增目录
│   ├── __init__.py                        #   Blueprint 注册
│   └── chat.py                            #   Service Agent Chat API（~100 行）
└── models/
    └── agent_config_entities.py           # 修改：新增 AgentSoulSdkConfig（~20 行）
```

### 1.2 模块依赖图

```mermaid
graph TB
    subgraph HTTP["HTTP 层 (Flask/gevent)"]
        ConsoleCtrl["controllers/console/agent_app/chat.py"]
        ServiceCtrl["controllers/service_api/agent/chat.py"]
    end

    subgraph Service["Service 层"]
        AgentAppSvc["services/agent_app_service.py"]
    end

    subgraph Core["Core 层 (执行域)"]
        Worker["core/agent_sdk/worker.py"]
        Adapter["core/agent_sdk/adapter.py"]
        Translator["core/agent_sdk/event_translator.py"]
        Workspace["core/agent_sdk/workspace.py"]
        Types["core/agent_sdk/types.py"]
    end

    subgraph Infra["基础设施层 (已有)"]
        Redis["Redis (list + stream + key)"]
        DB["PostgreSQL (SQLAlchemy)"]
        BC["BroadcastChannel (stream_topic_events)"]
        Cred["ProviderManager (凭证)"]
    end

    subgraph Entry["进程入口"]
        EntryPt["entrypoints/agent_worker.py"]
    end

    ConsoleCtrl --> AgentAppSvc
    ServiceCtrl --> AgentAppSvc
    AgentAppSvc --> Redis
    AgentAppSvc --> DB
    AgentAppSvc --> BC

    EntryPt --> Worker
    Worker --> Adapter
    Worker --> Translator
    Worker --> Workspace
    Worker --> Redis
    Worker --> DB
    Worker --> Cred
    Adapter --> Types
    Translator --> Types

    style ConsoleCtrl fill:#e1f5fe
    style ServiceCtrl fill:#e1f5fe
    style AgentAppSvc fill:#fff3e0
    style Worker fill:#f3e5f5
    style Adapter fill:#f3e5f5
    style Translator fill:#f3e5f5
    style EntryPt fill:#e8f5e9
```

**依赖方向规则：** HTTP → Service → Core → Infra。外层不引用内层实现细节。

---

## 2. 各模块深度设计

### 2.1 ClaudeAdapter — `core/agent_sdk/adapter.py`

**定位：** 系统中最深的模块。隐藏 Claude CLI subprocess 的全部复杂度。

#### 接口签名

```python
class ClaudeAdapter:
    """Claude CLI subprocess 的 async 封装。
    
    一个实例管理一个 subprocess 的完整生命周期。
    不可跨 Task 复用实例（进程退出后实例废弃）。
    """

    def __init__(self, cli_path: str = "claude") -> None: ...

    async def execute(
        self,
        query: str,
        *,
        workspace: Path,
        config: SdkExecutionConfig,
        resume_session_id: str | None = None,
    ) -> AsyncIterator[AgentEvent]:
        """启动 subprocess 并逐行产出事件。
        
        Args:
            query: 用户输入文本
            workspace: 工作目录绝对路径
            config: SDK 执行参数（含 API key）
            resume_session_id: 恢复之前 session 的 ID（可选）
            
        Yields:
            AgentEvent — 每个 SDK 输出行解析为一个事件
            
        Raises:
            AdapterStartError: CLI 路径不存在或启动失败
            AdapterProcessError: subprocess 非零退出
            AdapterTimeoutError: idle 超过 config.idle_timeout_seconds 无输出
        """
        ...

    async def terminate(self) -> None:
        """SIGTERM → wait 5s → SIGKILL。幂等，多次调用安全。"""
        ...

    @property
    def session_id(self) -> str | None:
        """从 SDK 输出中解析的 session ID。execute 完成前可能为 None。"""
        ...

    @property
    def usage(self) -> TokenUsage:
        """累计 token 用量。"""
        ...
```

#### Interface vs Implementation

```
Interface (极小 — 3 个方法 + 2 个属性):
┌──────────────────────────────────────────┐
│  execute(query, workspace, config,       │
│          resume_session_id)              │
│    → AsyncIterator[AgentEvent]           │
│  terminate() → None                     │
│  session_id → str | None                │
│  usage → TokenUsage                     │
└──────────────────────────────────────────┘

Implementation (大 — ~200 行):
┌──────────────────────────────────────────┐
│  CLI 参数构造 (--output-format stream-   │
│    json --resume --model --max-turns)    │
│  asyncio.create_subprocess_exec          │
│  env 注入 (ANTHROPIC_API_KEY)            │
│  stdout 逐行 JSON 解析                    │
│  stderr 捕获（诊断信息）                   │
│  session_id 从输出中提取                   │
│  token usage 累计                         │
│  idle timeout 检测                        │
│  SIGTERM → wait → SIGKILL 序列           │
│  进程退出码翻译为异常                      │
└──────────────────────────────────────────┘
```

#### 依赖分类

| 依赖 | 分类 | 测试策略 |
|------|------|---------|
| `asyncio.create_subprocess_exec` | Local I/O | mock subprocess，预录 stdout |
| 文件系统 (workspace) | Local I/O | tmp_path fixture |
| 环境变量 (API key) | Pure computation | 直接传入 config |

#### Deletion Test

删除 ClaudeAdapter 后：subprocess 启动参数构造、stdout 解析、进程生命周期管理、idle 超时检测、SIGTERM/SIGKILL 序列全部散布到 Worker。**深度高，必须存在。**

#### 测试策略

```python
# 单元测试：mock subprocess
async def test_execute_yields_events():
    adapter = ClaudeAdapter(cli_path="/mock/claude")
    with patch("asyncio.create_subprocess_exec") as mock_exec:
        mock_proc = AsyncMock()
        mock_proc.stdout.__aiter__ = mock_lines([
            b'{"type":"assistant","content":"hello"}',
            b'{"type":"result","session_id":"sess-123"}',
        ])
        mock_exec.return_value = mock_proc
        events = [e async for e in adapter.execute("hi", workspace=Path("/tmp"), config=config)]
        assert events[0].type == "assistant_message"
        assert adapter.session_id == "sess-123"
```

---

### 2.2 EventTranslator — `core/agent_sdk/event_translator.py`

**定位：** 纯计算模块。SDK 事件 → SSE 事件 + 持久化记录。

#### 接口签名

```python
def translate_event(event: AgentEvent, task_id: str) -> TranslatedEvent | None:
    """将 SDK 原始事件翻译为 SSE 就绪格式。
    
    部分 SDK 内部事件（如 heartbeat）返回 None（不推送）。
    """
    ...

def build_thought_records(
    events: list[AgentEvent],
    message_id: str,
    user_id: str,
    user_role: str,
) -> list[dict]:
    """从事件流中提取工具调用记录，构造 MessageAgentThought 插入数据。
    
    observation 字段截断至 MAX_OBSERVATION_SIZE (32KB)。
    """
    ...

def extract_final_answer(events: list[AgentEvent]) -> str:
    """从事件流中拼接 Agent 最终文本回复。"""
    ...

def extract_usage(events: list[AgentEvent]) -> TokenUsage:
    """从 session_end/result 事件中提取 token 用量。"""
    ...

MAX_OBSERVATION_SIZE: Final[int] = 32 * 1024  # 32KB
```

#### 依赖分类

全部 In-process（纯计算）。无 I/O、无外部依赖。

#### Deletion Test

删除后：事件类型映射、32KB 截断逻辑、answer 拼接、usage 提取散布到 Worker 主循环。**中等深度，封装有价值。**

#### 测试策略

直接单元测试。输入 `AgentEvent` 列表，断言输出 `TranslatedEvent` 和 thought records。

---

### 2.3 AgentWorker — `core/agent_sdk/worker.py`

**定位：** 编排模块。连接 Redis queue → Adapter → Translator → DB → Event Channel。

#### 接口签名

```python
class AgentWorker:
    """Agent Task 消费者。
    
    一个实例管理一个 asyncio 主循环。通过 SIGTERM 触发优雅关闭。
    """

    def __init__(
        self,
        *,
        redis: aioredis.Redis,
        db_session_factory: Callable[[], Session],
        broadcast_redis: aioredis.Redis,
        concurrency: int = 10,
        graceful_timeout: int = 60,
    ) -> None: ...

    async def run_forever(self) -> NoReturn:
        """主循环：brpop → dispatch → run_agent。永不正常返回。
        
        Raises:
            WorkerShutdownError: 收到 shutdown 信号后退出
        """
        ...

    async def shutdown(self) -> None:
        """优雅关闭：停止接收 → 等待在飞任务 → 超时后强制退出。"""
        ...
```

#### 并发模型伪代码

```python
class AgentWorker:
    async def run_forever(self):
        self._semaphore = asyncio.Semaphore(self._concurrency)
        self._shutdown_event = asyncio.Event()
        self._in_flight: set[asyncio.Task] = set()

        # 心跳
        heartbeat_task = asyncio.create_task(self._heartbeat_loop())

        try:
            while not self._shutdown_event.is_set():
                # brpop 带 1s timeout（允许检查 shutdown）
                result = await self._redis.brpop("agent_tasks", timeout=1)
                if result is None:
                    continue

                _, raw_payload = result
                payload = TaskPayload.model_validate_json(raw_payload)

                # 获取信号量（排队不拒绝）
                await self._semaphore.acquire()
                task = asyncio.create_task(self._dispatch(payload))
                self._in_flight.add(task)
                task.add_done_callback(self._in_flight.discard)
                task.add_done_callback(lambda _: self._semaphore.release())
        finally:
            heartbeat_task.cancel()

    async def _dispatch(self, payload: TaskPayload):
        try:
            await self._run_agent(payload)
        except Exception:
            logger.exception("Task %s failed", payload.task_id)
            await self._publish_error(payload.task_id, "Internal error")
            await self._mark_message_error(payload)

    async def _run_agent(self, payload: TaskPayload):
        # 1. 验证资源归属
        app = await asyncio.to_thread(self._load_and_verify_app, payload)

        # 2. 准备工作空间
        workspace = ensure_workspace(payload.app_id)

        # 3. 加载配置 + 解密凭证
        config = await asyncio.to_thread(
            self._build_execution_config, payload, app.tenant_id
        )

        # 4. 创建 Adapter
        adapter = ClaudeAdapter()

        # 5. 启动停止信号轮询
        stop_event = asyncio.Event()
        stop_task = asyncio.create_task(
            self._poll_stop_signal(payload.task_id, stop_event)
        )

        # 6. 执行 + 事件流
        collected_events: list[AgentEvent] = []
        try:
            async for event in adapter.execute(
                payload.query,
                workspace=workspace,
                config=config,
                resume_session_id=payload.resume_session_id,
            ):
                if stop_event.is_set():
                    await adapter.terminate()
                    await self._publish_error(
                        payload.task_id, "Task stopped by user"
                    )
                    break

                collected_events.append(event)
                translated = translate_event(event, payload.task_id)
                if translated:
                    await self._publish_event(payload.task_id, translated)
        finally:
            stop_task.cancel()

        # 7. 持久化结果
        await asyncio.to_thread(
            self._save_results,
            payload=payload,
            events=collected_events,
            session_id=adapter.session_id,
            usage=adapter.usage,
        )

        # 8. 发送终止事件
        await self._publish_event(
            payload.task_id,
            TranslatedEvent(
                event="message_end",
                data={"task_id": payload.task_id, "usage": adapter.usage.model_dump()},
            ),
        )

    async def _poll_stop_signal(self, task_id: str, stop_event: asyncio.Event):
        key = f"generate_task_stopped:{task_id}"
        while not stop_event.is_set():
            if await self._redis.get(key):
                stop_event.set()
                return
            await asyncio.sleep(1)

    async def _publish_event(self, task_id: str, event: TranslatedEvent):
        key = f"agent:stream:{task_id}"  # 需加 Redis prefix
        payload = json.dumps({"event": event.event, "data": event.data}).encode()
        await self._broadcast_redis.xadd(key, {"data": payload}, maxlen=5000)
        await self._broadcast_redis.expire(key, 600)

    async def _heartbeat_loop(self):
        worker_id = str(uuid4())
        key = f"agent_worker:heartbeat:{worker_id}"
        while True:
            await self._redis.setex(key, 60, str(time.time()))
            await asyncio.sleep(30)

    async def shutdown(self):
        self._shutdown_event.set()
        if self._in_flight:
            _, pending = await asyncio.wait(
                self._in_flight, timeout=self._graceful_timeout
            )
            for task in pending:
                task.cancel()
```

#### 依赖分类

| 依赖 | 分类 | 注入方式 | 测试替身 |
|------|------|---------|---------|
| `aioredis.Redis` (task queue) | Remote-owned | constructor | `fakeredis.aioredis` |
| `aioredis.Redis` (broadcast) | Remote-owned | constructor | `fakeredis.aioredis` |
| `db_session_factory` | Local-substitutable | constructor | test DB session |
| `ClaudeAdapter` | In-process | 内部实例化 | mock（测试时 monkey-patch） |

#### Deletion Test

删除后：brpop 循环、并发控制、stop 轮询、心跳、graceful shutdown 全部暴露给 entrypoint。**中等深度，编排归一处有价值。**

---

### 2.4 WorkspaceManager — `core/agent_sdk/workspace.py`

**定位：** 小而安全关键。隐藏路径构造和文件系统操作。

#### 接口签名

```python
WORKSPACE_ROOT: Final[Path] = Path("/data/workspaces")

def ensure_workspace(app_id: str) -> Path:
    """确保工作空间目录存在并返回绝对路径。
    
    首次调用时创建目录和默认 CLAUDE.md。
    
    Args:
        app_id: App UUID 字符串
        
    Returns:
        工作空间绝对路径
        
    Raises:
        WorkspacePathError: app_id 包含路径穿越字符
    """
    ...

def cleanup_workspace(app_id: str) -> None:
    """删除工作空间目录（同步，用于 App 删除延迟清理任务）。"""
    ...
```

#### 安全规则

```python
def _validate_app_id(app_id: str) -> None:
    if ".." in app_id or "/" in app_id or "\\" in app_id:
        raise WorkspacePathError(f"Invalid app_id: {app_id}")
    # UUID 格式校验
    try:
        uuid.UUID(app_id)
    except ValueError:
        raise WorkspacePathError(f"app_id is not a valid UUID: {app_id}")
```

#### Deletion Test

删除后：路径穿越防护逻辑散布到 Worker 和 Service。**浅但安全关键，必须存在。**

---

### 2.5 AgentAppService — `services/agent_app_service.py`

**定位：** 用例编排层。封装"发送消息"和"停止消息"两个完整用例。

#### 接口签名

```python
class AgentAppService:
    """Agent App 的用例编排。
    
    所有方法为 @staticmethod/@classmethod，无实例状态（遵循项目既有模式）。
    """

    @staticmethod
    def send_message(
        *,
        app_model: App,
        query: str,
        conversation_id: str | None,
        user: Account | EndUser,
        invoke_from: InvokeFrom,
        session: Session,
    ) -> tuple[str, str]:
        """发送消息到 Agent。
        
        1. 校验 app 为 AGENT mode
        2. 检查无 in-flight task（防并发）
        3. 查找/创建 Conversation
        4. 创建 Message (status=NORMAL, answer="")
        5. 查找最近 ACTIVE session 获取 resume_session_id
        6. 构造 TaskPayload
        7. redis.lpush("agent_tasks", payload)
        8. redis.setex("generate_task_belong:{task_id}", 1800, user_key)
        9. redis.setex("agent_task_running:{conversation_id}", 300, task_id)
        
        Returns:
            (task_id, stream_topic_key) — Controller 用 topic_key 建 SSE
            
        Raises:
            AppNotFoundError: app 不存在或非 AGENT mode
            ConversationNotFoundError: conversation_id 无效
            TaskConflictError: 该 conversation 已有 in-flight task
            PermissionDeniedError: tenant 不匹配
        """
        ...

    @staticmethod
    def stop_message(
        *,
        app_model: App,
        task_id: str,
        user: Account | EndUser,
        invoke_from: InvokeFrom,
    ) -> None:
        """停止运行中的 Agent Task。
        
        1. 验证 task 归属（generate_task_belong key）
        2. redis.setex("generate_task_stopped:{task_id}", 600, 1)
        
        Raises:
            TaskNotFoundError: task 不存在或已完成
            PermissionDeniedError: 非任务创建者
        """
        ...
```

#### Deletion Test

删除后：tenant 校验、Conversation 创建、Message 创建、Redis 投递、stop 权限检查全部暴露给 Controller。**深度高，用例完整性守护。**

---

### 2.6 Entrypoint — `entrypoints/agent_worker.py`

**定位：** Thin adapter。进程启动的最小化入口。

#### 完整伪代码

```python
"""Agent Worker 独立进程入口。

不 import gevent、gunicorn、celery_entrypoint 或任何 monkey-patched 模块。
启动方式：python -m entrypoints.agent_worker
Docker: MODE=agent_worker
"""
import asyncio
import os
import signal
import sys

async def main():
    # 1. 最小化配置加载（不走 Flask full app init）
    from configs import dify_config

    # 2. 初始化 DB（同步 engine，用于 to_thread）
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    engine = create_engine(dify_config.SQLALCHEMY_DATABASE_URI, pool_size=5, max_overflow=5)
    db_session_factory = sessionmaker(bind=engine)

    # 3. 初始化 async Redis
    import redis.asyncio as aioredis
    redis_client = aioredis.from_url(dify_config.REDIS_URL)
    broadcast_redis = aioredis.from_url(
        dify_config.PUBSUB_REDIS_URL or dify_config.REDIS_URL
    )

    # 4. 预检
    await _preflight_check(redis_client, engine, dify_config)

    # 5. 创建 Worker
    from core.agent_sdk.worker import AgentWorker
    concurrency = int(os.environ.get("AGENT_WORKER_CONCURRENCY", "10"))
    worker = AgentWorker(
        redis=redis_client,
        db_session_factory=db_session_factory,
        broadcast_redis=broadcast_redis,
        concurrency=concurrency,
    )

    # 6. 注册优雅关闭
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, lambda: asyncio.create_task(worker.shutdown()))

    # 7. 运行
    await worker.run_forever()


async def _preflight_check(redis, engine, config):
    """启动预检（fast-fail）"""
    # Claude CLI 可执行
    cli_path = os.environ.get("CLAUDE_CLI_PATH", "claude")
    proc = await asyncio.create_subprocess_exec(
        cli_path, "--version", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    await proc.wait()
    if proc.returncode != 0:
        sys.exit(f"Claude CLI not found at {cli_path}")

    # Redis 可达
    await redis.ping()

    # DB 可连
    from sqlalchemy import text
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))

    # Workspace 目录可写
    from core.agent_sdk.workspace import WORKSPACE_ROOT
    WORKSPACE_ROOT.mkdir(parents=True, exist_ok=True)


if __name__ == "__main__":
    asyncio.run(main())
```

---

## 3. 跨模块数据流

### 3.1 正常流程时序图

```mermaid
sequenceDiagram
    participant C as Controller
    participant S as AgentAppService
    participant R as Redis
    participant W as AgentWorker
    participant A as ClaudeAdapter
    participant T as EventTranslator
    participant DB as PostgreSQL

    C->>S: send_message(app, query, user)
    S->>DB: find/create Conversation + create Message
    S->>R: lpush("agent_tasks", TaskPayload)
    S->>R: setex("generate_task_belong", 1800)
    S->>R: setex("agent_task_running:{conv_id}", 300)
    S-->>C: (task_id, topic_key)
    C-->>C: stream_topic_events(topic_key, terminal=["message_end","error"])

    R->>W: brpop("agent_tasks")
    W->>DB: load & verify App.tenant_id
    W->>W: ensure_workspace(app_id)
    W->>DB: load AgentConfigSnapshot → SdkExecutionConfig
    W->>A: execute(query, workspace, config, resume_id)

    loop 事件流
        A-->>W: AgentEvent
        W->>T: translate_event(event, task_id)
        T-->>W: TranslatedEvent
        W->>R: XADD agent:stream:{task_id} {"data": json}
        R-->>C: stream_topic_events 消费 → SSE
    end

    A-->>W: session_end
    W->>DB: UPDATE Message (answer, metadata)
    W->>DB: INSERT MessageAgentThought[] 
    W->>DB: UPSERT AgentRuntimeSession
    W->>R: XADD message_end event
    W->>R: DEL agent_task_running:{conv_id}
```

### 3.2 时序竞态分析

**问题**: `_StreamsSubscription` 使用 `last_id="$"`（只收新消息），而非 `"0"`（回放）。如果 Task 投递到 Worker 后、SSE 订阅建立前 Worker 已经开始推事件，这些事件会丢失。

**解决方案**（两层保护）：

1. **`on_subscribe` 回调**：`stream_topic_events` 支持 `on_subscribe` 参数，在订阅建立后才触发 Task 投递。AgentAppService.send_message 的 Redis lpush 放在 on_subscribe 回调内执行。

2. **Agent 独立 Stream 实例**：为 Agent 创建独立的 `StreamsBroadcastChannel` 实例，修改 `_StreamsSubscription._listen()` 使用 `last_id="0"` 而非 `"$"`，实现完整回放。这需要在 Agent 路径上使用独立的 BroadcastChannel 工厂。

**推荐**：MVP 阶段采用方案 1（on_subscribe），成本最低。

---

## 4. 错误处理契约

### 4.1 异常层次

```python
# core/agent_sdk/exceptions.py

class AgentSDKError(Exception):
    """Agent SDK 模块的基础异常。"""

# Adapter 层
class AdapterError(AgentSDKError): ...
class AdapterStartError(AdapterError): ...      # CLI 不存在 / 启动失败
class AdapterProcessError(AdapterError): ...    # subprocess 非零退出
class AdapterTimeoutError(AdapterError): ...    # idle 超时

# Worker 层
class WorkerError(AgentSDKError): ...
class WorkerShutdownError(WorkerError): ...     # 优雅关闭

# Workspace 层
class WorkspaceError(AgentSDKError): ...
class WorkspacePathError(WorkspaceError): ...   # 路径穿越

# Service 层
class AgentAppError(Exception): ...
class AppNotFoundError(AgentAppError): ...
class ConversationNotFoundError(AgentAppError): ...
class TaskConflictError(AgentAppError): ...     # 并发冲突
class TaskNotFoundError(AgentAppError): ...
class PermissionDeniedError(AgentAppError): ...
```

### 4.2 异常传播路径

```
Adapter 异常 → Worker catch → error SSE event → Frontend 显示错误
                            → DB: Message.status = ERROR
                            → DB: AgentRuntimeSession.status = CLEANED

Service 异常 → Controller catch → HTTP 4xx/5xx → Frontend 显示错误
```

### 4.3 重试 vs 确定性失败

| 异常 | 类别 | 处理 |
|------|------|------|
| `AdapterStartError` (CLI not found) | 确定性 | 不重试，error event |
| `AdapterProcessError` (auth error) | 确定性 | 不重试，error event |
| `AdapterProcessError` (其他) | 可恢复 | 不重试（MVP），error event |
| `AdapterTimeoutError` | 可恢复 | 不重试，error event，Session 保留可 resume |
| Redis XADD 失败 | 瞬时 | 重试 1 次 |
| DB 写入失败 | 瞬时 | 重试 1 次，失败则日志告警 |

---

## 5. 类型系统设计

```python
# core/agent_sdk/types.py

from __future__ import annotations
from typing import Any, Final, Literal
from pydantic import BaseModel, ConfigDict, Field


class SdkExecutionConfig(BaseModel):
    """传递给 ClaudeAdapter 的执行参数。"""
    model_config = ConfigDict(extra="forbid")

    model: str                                    # e.g. "claude-sonnet-4-20250514"
    system_prompt: str = ""
    max_turns: int = 200
    effort: Literal["low", "medium", "high"] = "high"
    permission_mode: Literal["default", "plan", "acceptEdits"] = "default"
    allowed_tools: list[str] = Field(default_factory=list)
    disallowed_tools: list[str] = Field(default_factory=list)
    api_key: str                                  # 运行时注入，不持久化
    idle_timeout_seconds: int = 300               # 5 分钟


class AgentEvent(BaseModel):
    """SDK 原始事件的规范化表示。"""
    model_config = ConfigDict(extra="forbid")

    type: Literal[
        "assistant_message", "tool_use", "tool_result",
        "thinking", "error", "session_end",
    ]
    data: dict[str, Any]


class TranslatedEvent(BaseModel):
    """SSE 就绪的事件格式。"""
    model_config = ConfigDict(extra="forbid")

    event: str      # SSE event name: message/tool_call/tool_result/thinking/error/message_end
    data: dict[str, Any]


class TokenUsage(BaseModel):
    """Token 用量统计。"""
    model_config = ConfigDict(extra="forbid")

    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


class TaskPayload(BaseModel):
    """Flask → Worker 的任务投递格式。"""
    model_config = ConfigDict(extra="forbid")

    task_id: str
    app_id: str
    agent_id: str
    config_snapshot_id: str
    conversation_id: str
    message_id: str
    query: str
    resume_session_id: str | None = None
    tenant_id: str
    user_id: str
    user_type: Literal["account", "end_user"]
```

---

## 6. 配置设计

### 6.1 新增配置项

| 环境变量 | 类型 | 默认值 | 说明 | 注入方式 |
|---------|------|--------|------|---------|
| `CLAUDE_CLI_PATH` | str | `"claude"` | Claude CLI 可执行路径 | env var |
| `AGENT_WORKER_CONCURRENCY` | int | `10` | 最大并发 subprocess 数 | env var |
| `AGENT_WORKER_GRACEFUL_TIMEOUT` | int | `60` | 优雅关闭等待秒数 | env var |
| `ANTHROPIC_API_KEY` | str | — | Fallback API key（hosting 模式） | env var |

### 6.2 注入方式

MVP 阶段通过 `os.environ.get()` 直接读取，不纳入 `DifyConfig` 体系（Agent Worker 不走 Flask 完整初始化）。演进阶段可考虑新增 `AgentWorkerConfig` 到 `configs/feature/`。

---

## 7. Docker 部署集成

### 7.1 entrypoint.sh 新增

```bash
elif [[ "${MODE}" == "agent_worker" ]]; then
    exec python -m entrypoints.agent_worker
```

### 7.2 docker-compose 新增 service

```yaml
agent_worker:
  image: langgenius/dify-api:${DIFY_VERSION:-1.16.0}
  restart: always
  environment:
    MODE: agent_worker
    AGENT_WORKER_CONCURRENCY: ${AGENT_WORKER_CONCURRENCY:-10}
    CLAUDE_CLI_PATH: /usr/local/bin/claude
  env_file:
    - ./shared.env
    - ./api.env
    - ./security.env
  volumes:
    - ./volumes/workspaces:/data/workspaces
    - ./volumes/app/storage:/app/api/storage
  depends_on:
    redis:
      condition: service_healthy
    db_postgres:
      condition: service_healthy
  networks:
    - default
```

### 7.3 Dockerfile 修改

```dockerfile
# 仅 agent_worker 需要
RUN apt-get update && apt-get install -y nodejs npm \
    && npm install -g @anthropic-ai/claude-code \
    && apt-get clean
```

### 7.4 健康检查

```bash
# 检查 Worker 心跳 key
redis-cli -u $REDIS_URL EXISTS agent_worker:heartbeat:*
```

---

## 8. Seam 评估表

| 模块 | 外部 Seam | Adapter 数量 | 引入 Protocol? | 理由 |
|------|-----------|-------------|---------------|------|
| ClaudeAdapter | `execute()` 方法 | 1 (subprocess) | **否** | 只有一个实现，假想 seam |
| EventTranslator | `translate_event()` 函数 | 0 (纯函数) | **否** | 无多态需求 |
| AgentWorker | `run_forever()` / `shutdown()` | 1 (asyncio loop) | **否** | 入口直接实例化 |
| WorkspaceManager | `ensure_workspace()` 函数 | 1 (文件系统) | **否** | 测试用 tmp_path |
| AgentAppService | `send_message()` / `stop_message()` | 1 (Redis 投递) | **否** | 静态方法，无接口 |

**决策：MVP 阶段零 Protocol 抽象。** 当出现第二个 adapter 时（如 HTTP API adapter 替代 subprocess）再提取。

---

## 9. 演进路径

| 阶段 | 架构变化 | 影响模块 |
|------|---------|---------|
| **MVP** (当前) | 单 Worker, CLI subprocess, 无 Protocol | 全部新增模块 |
| **S1: 多租户加固** | per-tenant Semaphore, tenant 级 budget 限制 | Worker + Service |
| **S2: 知识治理** | Skills/Rules/Memory 注入 Soul Config | types.py (SdkExecutionConfig 扩展) |
| **S3: HTTP API adapter** | 提取 `AgentBackend` Protocol，subprocess / HTTP 两个 adapter | adapter.py 拆分 |
| **S4: 水平扩展** | 多 Worker 实例（Redis list 天然支持多消费者） | 无架构变化，配置调整 |
| **S5: 子代理** | nested session events, Agent Teams 编排 | Worker + Adapter 扩展 |

---

## 10. 与现有代码集成点

| 现有文件 | 修改类型 | 行数 | 说明 |
|---------|---------|------|------|
| `models/agent_config_entities.py` | 修改 | ~20 行 | 新增 `AgentSoulSdkConfig` + `AgentSoulConfig.sdk` 字段 |
| `controllers/console/app/__init__.py` | 修改 | ~5 行 | import 新 Blueprint |
| `controllers/service_api/app/__init__.py` | 修改 | ~5 行 | import 新 Blueprint |
| `docker/entrypoint.sh` | 修改 | ~3 行 | 新增 MODE=agent_worker 分支 |
| `docker/docker-compose.yaml` | 修改 | ~20 行 | 新增 agent_worker service |
| `api/Dockerfile` | 修改 | ~5 行 | 安装 Claude CLI |
| `libs/broadcast_channel/` | 不修改 | 0 行 | 协议复用（Worker 直接 XADD 同格式） |
| `core/app/apps/streaming_utils.py` | 不修改 | 0 行 | 传参使用（terminal_events） |
| `core/app/apps/base_app_queue_manager.py` | 不修改 | 0 行 | 复用 stop key pattern |
| `services/app_generate_service.py` | 不修改 | 0 行 | Agent 走独立 Service，不经过此处 |
| **新增文件合计** | — | **~990 行** | 8 个新文件 |
| **修改文件合计** | — | **~58 行** | 6 个已有文件 |
| **总计** | — | **~1048 行** | 与 TRD 估算 1065 行基本一致 |
