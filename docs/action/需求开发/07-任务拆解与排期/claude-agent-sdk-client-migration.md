# Claude Agent SDK Client 迁移（App 容器运行时）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> 状态：已确认（计划编制）| 日期：2026-08-18
> 本计划取代旧“对象存储 SessionStore + immutable chunk + Redis Wakeup/Input/Event Streams + 跨 Worker owner fencing”任务链。旧 Task 1–5 已提交代码按架构 §16.1 保留分支历史、不回滚，随 Task 15 清理阶段处置。

**Goal:** 把 Agent Console Preview 迁移到「App 绑定节点的容器化运行时」：一个 App = 一台绑定 Node 上的一个 Docker 容器 + 一套本地文件空间，容器内每个 Session 独占一个 `ClaudeSDKClient`，会话由 Claude Code 本地文件承载。

**Architecture:** 三段链路 —— 浏览器↔Console API（gevent SSE surface）、Console API↔Node Agent（内网 HTTP，宿主机 systemd）、Node Agent↔Agent Runner（容器内 :8080）。PostgreSQL 只存 App→Node 绑定与状态，Redis 存易变心跳/资源，会话正文与业务文件在节点本地磁盘。

**Tech Stack:** Python 3.10+、Flask/gevent（Console API）、asyncio（Node Agent / Runner）、SQLAlchemy/Alembic、Redis、Docker、`claude-agent-sdk==0.2.139`（bundled runtime 2.1.233）、React/TypeScript、TanStack Query 生成客户端、Vitest/RTL、Cucumber/Playwright。

## Global Constraints

以下为压测（`03-TRD/claude-agent-sdk-client-migration-app-runtime-pressure-test.md`）闭合的 G-1~G-16 决策与架构硬约束，每个 Task 隐含遵守：

- G-1：`apps` 与 `agent_app_instances` 为 1:1，`app_id` 唯一。
- G-2：节点身份建 `nodes` 注册表（node_id/internal_url/status）；心跳、资源水位写 Redis，不落主表。
- G-3：`agent_app_instances.generation` 保留，语义为「容器代次」，每次重建递增，仅用于丢弃旧容器/旧进程迟到回写，非跨 Worker 抢占。
- G-4：`heartbeat_at`、`storage_bytes`、`last_active_at`、`runtime_url`、当前 model 等高频易变字段写 Redis，不入主表。
- G-5：Console API→Node Agent 的 SSE 用 gevent 协程流式代理；不在 Console API 引入 asyncio 事件循环。
- G-6：新建 `preview/sessions` surface，不复用旧 `chat-messages`。
- G-7：`session_id` 为平台 UUID（创建即定、路由与前端主键）；`sdk_session_id` 首条消息/ResultMessage 回传后回填，未回传留空，仅 resume/诊断；旁路回填不解析正文、不改字节流。
- G-8：Node Agent 为独立部署单元（代码在 api 工程，独立 entrypoint `entrypoints/agent_node.py`，与现有 agent_worker 同构），部署为专用 App 节点的宿主机 systemd 服务，该节点不跑 Console API（持 Docker Socket≈宿主 root，同机会击穿多租户）。
- G-9：容器内非 root 固定 UID；Node Agent 创建目录后 `chown` 到同 UID，保证挂载卷可写。
- G-10：App 节点与控制面/DB/Redis 节点物理分离；控制面沿用 compose，App 节点用 systemd。
- G-11：不使用只读 rootfs；只把 `workspace/`、`claude/` 以 `-v` 挂宿主持久盘，`runtime/` 与 pip/npm 依赖在容器默认可写层（重建即丢）；容器默认层必须配写满上限；pip/npm/PATH/cache 指向可控位置使 Bash 装的依赖可执行。
- G-12：Console API→Node Agent 内网无应用层认证，靠网络层限定仅控制面 IP 可访问，Node Agent 端口不暴露公网。
- G-13：接受冷启动延迟，前端显示「启动中」态，不预热/不保留停止容器。
- G-14：前端新建 `useAgentSession` + Session 列表，不复用 `useChat` 管理 Session；`<Chat>` 仅作展示复用。
- G-15：App 实例状态进页查一次 + SSE 驱动，不轮询。
- G-16：SSE 首事件 `message_accepted`，前端乐观插入用户消息 + 生成中态。
- SDK：`claude-agent-sdk==0.2.139`，bundled Claude Code runtime 2.1.233，精确 pin，禁止范围版本；生产代码只有 `adapters/claude_agent_sdk_runtime.py` 可 `import claude_agent_sdk`。
- 工具：第一期开放全部工具（Read/Write/Edit/Grep/Glob/Bash/WebSearch/MCP/Agents/Skills/Plugins）；`setting_sources=["project","local","user"]`；API Key 由 Node Agent 注入容器环境，不写 workspace 配置、不落库。
- 容器：rootful daemon 仅 Node Agent 访问；容器内非 root、drop ALL caps、no-new-privileges、不挂 docker.sock；2GB 内存/1CPU/256 PID；允许全部外网；json-file 日志 10MB×3；`GET /health` 30s×3 失败标记 unhealthy、不自动重启、下次请求重建。
- 目录：`/data/agent-apps/{app_id}/{workspace,claude}` 持久，`runtime/` 与依赖在默认层；`cwd=/app-data/workspace`、`CLAUDE_CONFIG_DIR=/app-data/claude`、`HOME/TMPDIR/XDG_CACHE_HOME` 在 `/app-data/runtime/*`。
- Session：每 Session 一个 `ClaudeSDKClient`（一 transport/一子进程/一 output reader/一 resume 上下文）；内存 `asyncio.Queue` 串行 `query()`/`interrupt()`，支持 mid-turn；Client 空闲 5 分钟 disconnect；容器整体空闲 30 分钟停删留目录。
- Stop：`interrupt()` 后 drain 到 `ResultMessage`，映射中性 `error(status=499, code=agent_stopped)`，Session 保留可继续。
- SSE：`message_accepted`/`message`(仅 StreamEvent text_delta 增量)/`agent_thought`(tool_use_id)/`message_end`(仅结束当前 Run)/`error`；公共字段 `session_id`/`sdk_session_id`/`run_id`/`sequence`/`sdk_uuid`；15s `: ping`；三段原样透传、不持久化、不做断点续传；浏览器断开不 interrupt。
- 文件：上传经 Console API 代理到绑定节点，写 `workspace/uploads/{安全原文件名}`，重名 `-v1/-v2`，权限 0755，单文件≤10MB、单次≤10 个、不限扩展名；节点不可用返回 409 `app_instance_unavailable`；文件管理由 Node Agent 直读写宿主机目录，不经 Runner，维护模式可用；最后写入生效，不加锁。
- 多租户：最终 RBAC 只在 Console API（按 app_id 校验 tenant/owner chain，不匹配统一 404）；Node Agent/Runner 只做路径与容器归属校验，不重做 RBAC。
- 范围：只做 Preview / 单一使用者，一个 App 共享单一文件空间；不迁移 Build/Debug、app-id Chat、Service API；不做多用户独立实例、Session 删除/重命名、前端独立文件面板。
- 阻塞前置：**Probe #1** = Claude 核心/会话数据只写 `claude/` 与 `workspace/`（决定持久挂载范围）；**镜像构建** = `api/Dockerfile:27-28` 引用的 `dify-agent/` 目录当前不在仓库，镜像构建不出，必须先补链路。
- 后端命令从仓库根用 `uv run --project api`；integration/真实 SDK/容器测试为 CI 或目标测试环境执行，不把外部依赖伪装成单测。
- 每个 Task 实施前读最近 scoped `AGENTS.md`；独立走 Red → Green → targeted checks → commit。

## Task Dependency Order

`0 → 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8 → 9 → 10 → 11 → 12 → 13 → 14 → 15`

阻塞门禁：Task 0（镜像构建链路 + Probe #1）未通过前，不得执行依赖真实容器的 Task 5、7、9、14 的组件验证；Task 15（旧 CLI/Streams 清理）必须在真实 Preview E2E（Task 14）通过后才执行。

---

### Task 0: 修复镜像构建链路并冻结容器契约 Probe

**Files:**

- Modify: `api/Dockerfile`
- Modify: `api/pyproject.toml`
- Modify: `api/uv.lock`
- Create: `api/tests/integration_tests/agent_sdk/test_app_runtime_probe.py`
- Create: `api/tests/integration_tests/agent_sdk/fixtures/probe_workspace.py`

**Interfaces:**

- Consumes: `claude-agent-sdk==0.2.139`；目标镜像非 root 固定 UID。
- Produces: `AppRuntimeProbeResult(sdk_version, runtime_version, writes_outside_persisted_dirs: bool, visible_tools, resumed, stopped_cleanly, no_orphan_procs)`；冻结「claude/ 唯一写入点」结论与镜像可构建性，供 Task 5/7/9 依赖。

- [ ] **Step 1: 写镜像构建与 Probe 失败测试**

```python
# api/tests/integration_tests/agent_sdk/test_app_runtime_probe.py
import importlib.metadata
import pytest


@pytest.mark.app_runtime_probe
async def test_claude_writes_only_persisted_dirs(app_runtime_probe):
    result = await app_runtime_probe.run()
    assert importlib.metadata.version("claude-agent-sdk") == "0.2.139"
    assert result.runtime_version == "2.1.233"
    # Probe #1：claude/ 与 workspace/ 之外无写入
    assert result.writes_outside_persisted_dirs is False
    assert result.visible_tools >= {"Read", "Write", "Edit", "Grep", "Glob", "Bash"}
    assert result.resumed is True
    assert result.stopped_cleanly is True
    assert result.no_orphan_procs is True
```

- [ ] **Step 2: 运行并确认构建/依赖/Probe 缺失**

Run: `docker build -f api/Dockerfile -t agentforge-app-probe api 2>&1 | tail -20`
Expected: FAIL，报 `dify-agent/` 路径不存在（COPY 失败），确认阻塞点。

- [ ] **Step 3: 补齐构建链路与 Probe fixture**

先 `rg -n 'dify-agent' api/Dockerfile` 定位 COPY 行，确认其提供的本地包/依赖来源；补齐缺失目录或改为从 `claude-agent-sdk` wheel 安装，移除对不存在路径的 COPY。`api/pyproject.toml` 精确 pin `claude-agent-sdk==0.2.139` 并 `uv lock`。Probe fixture 在容器内：设 `cwd=/app-data/workspace`、`CLAUDE_CONFIG_DIR=/app-data/claude`，用 `strace`/`inotifywait` 或文件系统快照 diff 捕获 Claude 一次完整会话（connect→发消息→工具调用→ResultMessage→interrupt→disconnect）期间的写路径集合，判定是否只落 `workspace/`、`claude/`。

- [ ] **Step 4: 目标镜像内运行 Probe**

Run: `docker build -f api/Dockerfile -t agentforge-app-probe api && uv run --project api pytest api/tests/integration_tests/agent_sdk/test_app_runtime_probe.py -m app_runtime_probe -q`
Expected: 构建成功；Probe PASS。若 `writes_outside_persisted_dirs=True`，记录实际写路径，本任务内更新架构 §5 / data TRD 的持久挂载范围后再提交（这是 Probe #1 的既定处置）。

- [ ] **Step 5: Commit**

```bash
git add api/Dockerfile api/pyproject.toml api/uv.lock api/tests/integration_tests/agent_sdk
git commit -m "build: fix app runtime image and freeze container probe"
```

---

### Task 1: nodes 与 agent_app_instances schema 与迁移

**Files:**

- Create: `api/models/agent_app_instance.py`
- Modify: `api/models/__init__.py`
- Create: `api/migrations/versions/2026_08_18_1000-<rev>_add_agent_app_instances_and_nodes.py`
- Create: `api/tests/unit_tests/models/test_agent_app_instance.py`

**Interfaces:**

- Consumes: G-1~G-4；实施时 `uv run --project api flask db heads` 的唯一 head。
- Produces: `Node`（node_id PK、internal_url、status、时间戳）；`AgentAppInstance`（id、app_id 唯一、tenant_id、node_id、status、generation、container_id、local_data_path、时间戳）；`AppInstanceStatus` 枚举 `initializing/ready/running/stopped/unavailable/maintenance/deleting`；`NodeStatus` 枚举 `online/offline`。

- [ ] **Step 1: 写“只存元数据、无正文、app_id 唯一”失败测试**

```python
# api/tests/unit_tests/models/test_agent_app_instance.py
from sqlalchemy import inspect
from models.agent_app_instance import AgentAppInstance, Node, AppInstanceStatus


def test_instance_metadata_only_and_unique_app():
    cols = {c.key for c in inspect(AgentAppInstance).columns}
    assert {"prompt", "answer", "transcript", "storage_bytes", "heartbeat_at", "runtime_url"}.isdisjoint(cols)
    assert {"id", "app_id", "tenant_id", "node_id", "status", "generation", "container_id", "local_data_path"} <= cols
    assert any(c.name == "app_id" and c.unique for c in inspect(AgentAppInstance).columns)
    assert AppInstanceStatus.INITIALIZING.value == "initializing"
    node_cols = {c.key for c in inspect(Node).columns}
    assert {"node_id", "internal_url", "status"} <= node_cols
```

- [ ] **Step 2: 运行确认模块缺失**

Run: `uv run --project api pytest api/tests/unit_tests/models/test_agent_app_instance.py -q`
Expected: FAIL `ModuleNotFoundError: models.agent_app_instance`。

- [ ] **Step 3: 实现模型与 migration**

`AgentAppInstance` 含 app_id 唯一约束、`(tenant_id, node_id)` 复合索引、`(status)` 索引；`storage_bytes/heartbeat_at/last_active_at/runtime_url` 等易变字段**不建列**（走 Redis）；`generation` 用 `BigInteger`。`Node` 含 node_id 主键。migration `down_revision` 用本步骤刚 `flask db heads` 确认的唯一 head。不改、不删旧 `AgentRuntimeSession`。

- [ ] **Step 4: 验证模型与 migration graph**

Run: `uv run --project api pytest api/tests/unit_tests/models/test_agent_app_instance.py -q && uv run --project api flask db heads`
Expected: PASS；单 head。

- [ ] **Step 5: Commit**

```bash
git add api/models/agent_app_instance.py api/models/__init__.py api/migrations/versions/*add_agent_app_instances_and_nodes.py api/tests/unit_tests/models/test_agent_app_instance.py
git commit -m "feat: add app instance and node metadata models"
```

---

### Task 2: 应用契约与端口（含 SessionMessageView、SSE 事件、AppRuntime 端口）

**Files:**

- Create: `api/core/agent_sdk/application/contracts.py`（重写）
- Create: `api/core/agent_sdk/application/ports.py`（重写）
- Create: `api/core/agent_sdk/application/app_runtime.py`
- Create: `api/core/agent_sdk/exceptions.py`（重写）
- Create: `api/tests/unit_tests/core/agent_sdk/application/test_contracts.py`

**Interfaces:**

- Consumes: 05 接口契约 §2/§3.4/§6；Task 1 状态枚举。
- Produces: `SessionMessageView`、`SseEvent`（含 `message_accepted/message/agent_thought/message_end/error` 与公共字段）、`SendMessageCommand`、`StopCommand`、`RuntimeRef`、`RuntimeStatus`；`AppRuntime` Protocol（`ensure_instance/start/stop/inspect/destroy`）；`AppInstanceUnavailable`、`AppInstanceMaintenance`、`SessionIncompatible`、`AccessRevoked` 异常。

- [ ] **Step 1: 写契约字段与可序列化失败测试**

```python
def test_sse_event_public_fields_and_json():
    from core.agent_sdk.application.contracts import SseEvent
    e = SseEvent(event="message", session_id="s", sdk_session_id=None,
                 run_id="r", sequence=1, sdk_uuid="u", payload={"answer": "hi"})
    import json
    d = e.to_wire()
    assert {"event","session_id","run_id","sequence","sdk_uuid"} <= set(d)
    assert json.loads(json.dumps(d))["answer"] == "hi"


def test_app_runtime_is_protocol_without_docker_import():
    import core.agent_sdk.application.app_runtime as m
    assert "docker" not in getattr(m, "__dict__", {})
```

- [ ] **Step 2: 运行确认缺失**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/application/test_contracts.py -q`
Expected: FAIL import error。

- [ ] **Step 3: 实现纯应用契约**

Pydantic v2 / dataclass；不 import `claude_agent_sdk`、不 import docker。`SseEvent.to_wire()` 展平公共字段 + payload 为单层 dict，供 `data: {json}` 序列化。`AppRuntime` 为 `typing.Protocol`。异常继承项目现有领域异常基类。

- [ ] **Step 4: 验证**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/application/test_contracts.py -q`
Expected: PASS。

- [ ] **Step 5: Commit**

```bash
git add api/core/agent_sdk/application/contracts.py api/core/agent_sdk/application/ports.py api/core/agent_sdk/application/app_runtime.py api/core/agent_sdk/exceptions.py api/tests/unit_tests/core/agent_sdk/application/test_contracts.py
git commit -m "feat: add app runtime application contracts and ports"
```

---

### Task 3: Redis 易变状态存取（节点心跳/资源、实例 runtime）

**Files:**

- Create: `api/core/agent_sdk/adapters/redis_runtime_state.py`
- Modify: `api/extensions/redis_names.py`
- Create: `api/tests/unit_tests/core/agent_sdk/adapters/test_redis_runtime_state.py`

**Interfaces:**

- Consumes: `serialize_redis_name()`；G-4。
- Produces: `RedisRuntimeState.record_node_heartbeat(node_id, resource)`、`get_online_nodes() -> list[NodeResource]`、`set_app_runtime(app_id, runtime)`、`get_app_runtime(app_id) -> AppRuntimeState | None`、`clear_app_runtime(app_id)`；心跳/资源带 TTL。

- [ ] **Step 1: 写 TTL、前缀、丢失降级失败测试**

```python
async def test_heartbeat_ttl_and_prefix(state, redis):
    await state.record_node_heartbeat("node-a", resource(disk_free_pct=50))
    assert "node-a" in [n.node_id for n in await state.get_online_nodes()]
    key = state.node_heartbeat_key("node-a")
    assert await redis.ttl(key) > 0            # 有 TTL
    assert key != "agent:node:heartbeat:node-a"  # 经 serialize_redis_name 前缀
```

- [ ] **Step 2: 运行确认缺失**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/adapters/test_redis_runtime_state.py -q`
Expected: FAIL `ModuleNotFoundError`。

- [ ] **Step 3: 实现**

key 先构造固定逻辑名（`agent:node:heartbeat:{id}`、`agent:node:resource:{id}`、`agent:app:runtime:{app_id}`）再 `serialize_redis_name`；心跳与资源 `SET ... EX`；`get_online_nodes` 只返回未过期心跳节点；Redis 缺失/异常按空集降级不抛。

- [ ] **Step 4: 验证**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/adapters/test_redis_runtime_state.py -q`
Expected: PASS，覆盖 TTL 过期后不在线、runtime set/get/clear。

- [ ] **Step 5: Commit**

```bash
git add api/core/agent_sdk/adapters/redis_runtime_state.py api/extensions/redis_names.py api/tests/unit_tests/core/agent_sdk/adapters/test_redis_runtime_state.py
git commit -m "feat: add redis runtime state for nodes and app instances"
```

---

### Task 4: 容器内 Agent Runner 应用逻辑（SessionActor/registry/SSE/投影）

**Files:**

- Create: `api/core/agent_sdk/application/runner/session_actor.py`
- Create: `api/core/agent_sdk/application/runner/session_registry.py`
- Create: `api/core/agent_sdk/application/runner/sse_events.py`
- Create: `api/core/agent_sdk/application/runner/message_projection.py`
- Create: `api/tests/unit_tests/core/agent_sdk/application/runner/test_session_actor.py`

**Interfaces:**

- Consumes: Task 2 契约；一个抽象 `SdkRuntimePort`（Task 6 的 adapter 实现），本任务用 fake。
- Produces: `SessionActor.enqueue(command)`、`SessionActor.events() -> AsyncIterator[SseEvent]`、`SessionActor.stop()`、`SessionActor.close()`、`SessionActor.idle_seconds`；`SessionRegistry.get_or_create(session_id)`；`project_sessions()`、`project_messages()`。

- [ ] **Step 1: 写 Queue 顺序、mid-turn、Stop drain、单 reader 失败测试**

```python
async def test_stop_drains_then_session_continues(actor_harness):
    await actor_harness.enqueue(user_msg("first"))
    await actor_harness.runtime.emit_text("visible")
    await actor_harness.enqueue(stop())
    await actor_harness.runtime.emit_text("late")     # Stop 后旧输出
    await actor_harness.runtime.emit_aborted_result()
    await actor_harness.enqueue(user_msg("second"))
    await actor_harness.runtime.emit_success_result("done")
    events = await actor_harness.collect()
    assert "visible" in text_of(events) and "late" not in text_of(events)
    assert terminal_codes(events) == ["agent_stopped", "completed"]
    assert actor_harness.runtime.output_reader_count == 1
```

- [ ] **Step 2: 运行确认缺失**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/application/runner/test_session_actor.py -q`
Expected: FAIL `ModuleNotFoundError`。

- [ ] **Step 3: 实现**

`SessionActor`：内存 `asyncio.Queue`，单 input writer 串行 `query()`/`interrupt()`；单 output reader 消费 SDK 事件转 `SseEvent`；首事件 `message_accepted`；`message` 仅取 text_delta 增量；Stop 记水位→interrupt→丢弃旧输出到 aborted Result→发 `agent_stopped`；success Result→`message_end`；`idle_seconds` 供 5 分钟 disconnect。`SessionRegistry` 维护 `session_id → SessionActor`。投影函数把 SDK 只读结果转 `SessionMessageView`。

- [ ] **Step 4: 验证**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/application/runner/test_session_actor.py -q`
Expected: PASS，覆盖 mid-turn 不新建 Run 记录、单 reader、Stop drain、message_end 不结束 Session、SSE 唯一终态。

- [ ] **Step 5: Commit**

```bash
git add api/core/agent_sdk/application/runner api/tests/unit_tests/core/agent_sdk/application/runner
git commit -m "feat: add container agent runner application logic"
```

---

### Task 5: ClaudeAgentSdkRuntime adapter（唯一 SDK import）

**Files:**

- Create: `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py`
- Create: `api/tests/unit_tests/core/agent_sdk/adapters/test_claude_agent_sdk_runtime.py`

**Interfaces:**

- Consumes: Task 0 冻结的 message shape；Task 2 `SdkRuntimePort`；Task 4 SessionActor 期望的事件形态。
- Produces: `ClaudeAgentSdkRuntime` 实现 `SdkRuntimePort`：`open(session_id, options) -> RuntimeSession`、`send`、`messages()`、`interrupt()`、`disconnect()`；`build_options(request)` 产出 `ClaudeAgentOptions`。

- [ ] **Step 1: 写 Options 全量工具 + setting_sources + 无重复文本失败测试**

```python
async def test_build_options_opens_all_tools_and_settings(runtime_factory, request):
    rt = await runtime_factory.open("s1", request)
    o = rt.captured_options
    assert {"Read","Write","Edit","Grep","Glob","Bash","WebSearch"} <= set(o.allowed_tools)
    assert o.setting_sources == ["project", "local", "user"]
    assert o.include_partial_messages is True
    assert o.cwd.endswith("/app-data/workspace")


def test_partial_text_not_duplicated(translator):
    out = []
    out += translator.translate(partial_text("hello"))
    out += translator.translate(assistant_text("hello"))
    out += translator.translate(success_result("hello"))
    assert [e.payload.get("answer") for e in out if e.event == "message"] == ["hello"]
```

- [ ] **Step 2: 运行确认缺失**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/adapters/test_claude_agent_sdk_runtime.py -q`
Expected: FAIL。

- [ ] **Step 3: 实现（唯一 import 边界）**

只有本模块 `from claude_agent_sdk import ClaudeSDKClient, ClaudeAgentOptions`。`build_options` 设 cwd、CLAUDE_CONFIG_DIR、`include_partial_messages=True`、`setting_sources=["project","local","user"]`、全量工具、`session_store=None`（resume 依赖本地 claude/）。message 翻译：partial text_delta → message；完整 AssistantMessage 只在整 Run 无 partial 时降级一次；ResultMessage → 唯一终态；未知类型记类型名不崩。

- [ ] **Step 4: 验证 + import 扫描**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/adapters/test_claude_agent_sdk_runtime.py -q && test "$(rg -l '^\s*(from|import) claude_agent_sdk' api --glob '*.py' --glob '!**/tests/**')" = "api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py"`
Expected: PASS；唯一命中该文件。

- [ ] **Step 5: Commit**

```bash
git add api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py api/tests/unit_tests/core/agent_sdk/adapters/test_claude_agent_sdk_runtime.py
git commit -m "feat: add claude agent sdk runtime adapter"
```

---

### Task 6: Agent Runner HTTP surface 与 composition root（:8080）

**Files:**

- Create: `api/core/agent_sdk/application/runner/http_surface.py`
- Create: `api/entrypoints/agent_runner.py`
- Create: `api/tests/unit_tests/core/agent_sdk/application/runner/test_runner_http_surface.py`

**Interfaces:**

- Consumes: Task 4 SessionRegistry/SessionActor、Task 5 runtime、05 §5 端点。
- Produces: asyncio HTTP app（`GET /health`、`POST /sessions/{id}/messages` 返回 SSE、`POST /sessions/{id}/stop`、`GET /sessions`、`GET /sessions/{id}/messages`、`POST /sessions/{id}/close`）；Bearer Token 校验中间件；`entrypoints/agent_runner.py` 组装 registry+runtime+workspace/claude 路径。

- [ ] **Step 1: 写 Bearer 校验、SSE 首事件、健康检查失败测试**

```python
async def test_messages_requires_token_and_streams_accepted(client):
    r = await client.post("/sessions/s1/messages", json=msg(), headers={})
    assert r.status == 401
    r = await client.post("/sessions/s1/messages", json=msg(), headers=auth())
    assert r.headers["content-type"].startswith("text/event-stream")
    first = await read_first_sse(r)
    assert first["event"] == "message_accepted"
```

- [ ] **Step 2: 运行确认缺失**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/application/runner/test_runner_http_surface.py -q`
Expected: FAIL。

- [ ] **Step 3: 实现**

asyncio 原生栈（如 aiohttp）；Bearer Token 从环境注入、缺失/不符 401；messages 返回 `text/event-stream`，逐事件 `data: {json}\n\n` + 15s `: ping`；stop/list/get/close 走 registry。entrypoint 绑定容器内 :8080，读取注入的 app_id、token、workspace/claude 路径与 Provider 凭证。

- [ ] **Step 4: 验证**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/application/runner/test_runner_http_surface.py -q`
Expected: PASS。

- [ ] **Step 5: Commit**

```bash
git add api/core/agent_sdk/application/runner/http_surface.py api/entrypoints/agent_runner.py api/tests/unit_tests/core/agent_sdk/application/runner/test_runner_http_surface.py
git commit -m "feat: expose agent runner http surface"
```

---

### Task 7: DockerAppRuntime（容器生命周期实现）

**Files:**

- Create: `api/core/agent_sdk/adapters/docker_app_runtime.py`
- Create: `api/tests/unit_tests/core/agent_sdk/adapters/test_docker_app_runtime.py`

**Interfaces:**

- Consumes: Task 2 `AppRuntime` 端口、Task 0 镜像、容器规格（infra）。
- Produces: `DockerAppRuntime` 实现 `ensure_instance/start/stop/inspect/destroy`；封装镜像、`-v` 挂 workspace/claude、非 root 固定 UID、drop caps、no-new-privileges、2GB/1CPU/256PID、默认层写满上限、随机绑定 127.0.0.1、注入 Bearer Token 与 Provider 凭证、`label=agentforge-app`/`app_id`。

- [ ] **Step 1: 写挂载/规格/label 参数失败测试（fake docker client）**

```python
async def test_ensure_instance_mounts_only_persisted_dirs(runtime, fake_docker):
    ref = await runtime.ensure_instance("app-1", "node-a", "/data/agent-apps/app-1")
    spec = fake_docker.created_spec
    assert spec.mounts == [("/data/agent-apps/app-1/workspace", "/app-data/workspace", "rw"),
                           ("/data/agent-apps/app-1/claude", "/app-data/claude", "rw")]
    assert spec.read_only is False and spec.cap_drop == ["ALL"]
    assert spec.labels["agentforge-app"] == "app-1"
    assert spec.storage_opt_size is not None
    assert spec.port_bind.startswith("127.0.0.1:")
```

- [ ] **Step 2: 运行确认缺失**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/adapters/test_docker_app_runtime.py -q`
Expected: FAIL。

- [ ] **Step 3: 实现**

用注入的 docker client（docker-py 或异步封装），业务层不直接 import docker（通过本 adapter 收敛）。挂载只含 workspace/claude；runtime 在默认层；设 storage-opt/quota 写满上限；env 注入 cwd/CLAUDE_CONFIG_DIR/HOME/TMPDIR/XDG_CACHE_HOME/PATH/pip/npm 目标、Bearer Token、Provider Key。

- [ ] **Step 4: 验证**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/adapters/test_docker_app_runtime.py -q`
Expected: PASS，覆盖 ensure/start/stop/inspect/destroy 与规格断言。

- [ ] **Step 5: Commit**

```bash
git add api/core/agent_sdk/adapters/docker_app_runtime.py api/tests/unit_tests/core/agent_sdk/adapters/test_docker_app_runtime.py
git commit -m "feat: add docker app runtime adapter"
```

---

### Task 8: Node Agent 应用逻辑（容器管理/文件/心跳/代理）

**Files:**

- Create: `api/core/agent_sdk/node/container_manager.py`
- Create: `api/core/agent_sdk/node/local_file_store.py`
- Create: `api/core/agent_sdk/node/heartbeat.py`
- Create: `api/core/agent_sdk/node/runner_proxy.py`
- Create: `api/tests/unit_tests/core/agent_sdk/node/test_container_manager.py`
- Create: `api/tests/unit_tests/core/agent_sdk/node/test_local_file_store.py`

**Interfaces:**

- Consumes: Task 7 `DockerAppRuntime`、Task 3 Redis 心跳、G-9 固定 UID。
- Produces: `ContainerManager.ensure(app_id, node_id, data_path)`（按 app_id `asyncio.Lock` + label 复查，保证一个 App 一个容器）、`stop`、`destroy`、`self_check`；`LocalFileStore.list/read/write/delete`（防穿越/符号链接、维护模式）、`init_app_dirs`（建目录 + chown 固定 UID）、`enforce_upload_naming`（重名 -v1/-v2、0755）；`Heartbeat.start()`（注册 nodes + 10s Redis 上报）；`RunnerProxy.stream_sse`、`proxy_upload`。

- [ ] **Step 1: 写并发去重、路径逃逸、上传命名失败测试**

```python
async def test_ensure_is_single_container_under_concurrency(manager, fake_docker):
    await asyncio.gather(*[manager.ensure("app-1", "node-a", "/data/agent-apps/app-1") for _ in range(5)])
    assert fake_docker.create_calls == 1

def test_reject_path_traversal_and_symlink(store, tmp_app_dir):
    with pytest.raises(PathOutsideApp):
        store.resolve("../other-app/secret")
    make_symlink(tmp_app_dir / "workspace/link", "/etc/passwd")
    with pytest.raises(PathOutsideApp):
        store.read("workspace/link")

def test_upload_versioning(store):
    assert store.enforce_upload_naming("report.pdf") == "uploads/report.pdf"
    store.touch("uploads/report.pdf")
    assert store.enforce_upload_naming("report.pdf") == "uploads/report-v1.pdf"
```

- [ ] **Step 2: 运行确认缺失**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/node -q`
Expected: FAIL。

- [ ] **Step 3: 实现**

`ContainerManager` 按 app_id `asyncio.Lock`，临界区内先 `docker ps -f label` 复查再创建。`LocalFileStore` 用 `realpath` 解析后判定必须落在 `/data/agent-apps/{app_id}` 内，拒绝穿越与软链；维护模式只允许 list/read/delete。`Heartbeat` 启动注册 internal_url 写 nodes 表、10s 写 Redis。`RunnerProxy` 逐块转发 Runner SSE 与 multipart 上传。

- [ ] **Step 4: 验证**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/node -q`
Expected: PASS。

- [ ] **Step 5: Commit**

```bash
git add api/core/agent_sdk/node api/tests/unit_tests/core/agent_sdk/node
git commit -m "feat: add node agent container and file management"
```

---

### Task 9: Node Agent HTTP surface 与 composition root（systemd）

**Files:**

- Create: `api/core/agent_sdk/node/http_surface.py`
- Create: `api/entrypoints/agent_node.py`
- Create: `api/tests/unit_tests/core/agent_sdk/node/test_node_http_surface.py`
- Modify: `api/configs/feature/__init__.py`

**Interfaces:**

- Consumes: Task 8 组件、05 §4 端点、Global Constraints 配置项。
- Produces: asyncio HTTP surface（`/nodes/apps/{app_id}/ensure`、`.../sessions/{id}/messages` 透传 SSE、`.../sessions/{id}/stop`、`.../sessions`、`.../sessions/{id}/messages`、`.../files` GET/POST/DELETE）；`entrypoints/agent_node.py` 组装并注册心跳、启动清理 label 容器；`AgentNodeConfig` 配置项。

- [ ] **Step 1: 写启动清理、ensure 冷启动、文件不依赖容器失败测试**

```python
async def test_startup_removes_labeled_containers(node_app, fake_docker):
    fake_docker.seed_container(label="agentforge-app", app_id="old")
    await node_app.on_startup()
    assert fake_docker.removed == ["old"]

async def test_files_work_without_running_container(node_client, tmp_app_dir):
    (tmp_app_dir / "claude/session.json").write_text("{}")
    r = await node_client.get("/nodes/apps/app-1/files?scope=claude")
    assert r.status == 200 and "session.json" in await r.text()
```

- [ ] **Step 2: 运行确认缺失**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/node/test_node_http_surface.py -q`
Expected: FAIL。

- [ ] **Step 3: 实现**

asyncio HTTP surface；`ensure` 触发 ContainerManager（冷启动重建）；`sessions/*` 经 RunnerProxy 透传；`files` 走 LocalFileStore 不经容器；启动清理 label 容器保留目录。`configs/feature` 增 `AGENT_NODE_*`、`AGENT_APP_CONTAINER_IDLE_SECONDS`、`AGENT_APP_SOFT_QUOTA_BYTES` 等（Global Constraints 默认值）。

- [ ] **Step 4: 验证**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/node/test_node_http_surface.py -q`
Expected: PASS。

- [ ] **Step 5: Commit**

```bash
git add api/core/agent_sdk/node/http_surface.py api/entrypoints/agent_node.py api/configs/feature/__init__.py api/tests/unit_tests/core/agent_sdk/node/test_node_http_surface.py
git commit -m "feat: run node agent http surface and entrypoint"
```

---

### Task 10: 控制面服务（调度、AppInstance 状态机、NodeAgentClient 网关）

**Files:**

- Create: `api/services/agent_app_instance_service.py`
- Create: `api/services/agent_node_scheduler.py`
- Create: `api/core/agent_sdk/adapters/node_agent_client.py`
- Create: `api/tests/unit_tests/services/test_agent_app_instance_service.py`
- Create: `api/tests/unit_tests/services/test_agent_node_scheduler.py`

**Interfaces:**

- Consumes: Task 1 模型、Task 3 Redis 状态、Task 9 Node Agent 端点、`resolve_runtime_app`（owner chain）。
- Produces: `AgentAppInstanceService.resolve_for_request(agent_id, tenant_id) -> ResolvedInstance`、`create_instance`、`delete_instance`、`ensure_running(app_id)`、`transition(app_id, to, generation)`；`AgentNodeScheduler.pick_node()`；`NodeAgentClient.stream_messages/stop/list/get/upload`（gevent 流式）。

- [ ] **Step 1: 写 generation fencing、保护线选节点、409 映射失败测试**

```python
def test_stale_generation_write_is_dropped(service, instance):
    service.transition(instance.app_id, "running", generation=instance.generation)
    ok = service.transition(instance.app_id, "stopped", generation=instance.generation - 1)
    assert ok is False  # 旧 generation 影响 0 行

def test_scheduler_skips_protected_nodes(scheduler, redis):
    set_node(redis, "node-a", disk_free_pct=5)   # < 10%
    set_node(redis, "node-b", disk_free_pct=60)
    assert scheduler.pick_node().node_id == "node-b"

def test_unavailable_instance_maps_409(service):
    with pytest.raises(AppInstanceUnavailable):
        service.resolve_for_request(agent_id="a", tenant_id="t", require_serviceable=True)
```

- [ ] **Step 2: 运行确认缺失**

Run: `uv run --project api pytest api/tests/unit_tests/services/test_agent_app_instance_service.py api/tests/unit_tests/services/test_agent_node_scheduler.py -q`
Expected: FAIL。

- [ ] **Step 3: 实现**

`resolve_for_request`：owner chain 404 → 查实例 → 查 node online/水位 → unavailable/离线/deleting 抛 `AppInstanceUnavailable`、maintenance 抛 `AppInstanceMaintenance`。状态跃迁带 generation 条件 UPDATE，旧 generation rowcount=0。创建：选节点→initializing→调 Node ensure 自检→ready，失败回滚。删除：deleting→Node destroy→删记录+清 Redis。对 Node 的 I/O 不在打开事务内。`NodeAgentClient` gevent 逐块流式，不解析正文，仅嗅探 sdk_session_id 旁路回填。

- [ ] **Step 4: 验证**

Run: `uv run --project api pytest api/tests/unit_tests/services/test_agent_app_instance_service.py api/tests/unit_tests/services/test_agent_node_scheduler.py -q`
Expected: PASS。

- [ ] **Step 5: Commit**

```bash
git add api/services/agent_app_instance_service.py api/services/agent_node_scheduler.py api/core/agent_sdk/adapters/node_agent_client.py api/tests/unit_tests/services
git commit -m "feat: orchestrate app instances and node scheduling"
```

---

### Task 11: Preview surface（Console API 路由 + SSE + 上传）

**Files:**

- Create: `api/controllers/console/agent/preview_sessions.py`
- Modify: `api/controllers/console/__init__.py`
- Create: `api/tests/unit_tests/controllers/console/test_agent_preview_sessions.py`

**Interfaces:**

- Consumes: Task 10 服务、05 §3 端点与错误码。
- Produces: `/console/api/agent/{agent_id}/preview/sessions`（创建）、`.../sessions/{id}/messages`（SSE）、`.../sessions/{id}/stop`、`GET .../sessions`、`GET .../sessions/{id}`、`.../sessions/files`（上传）。

- [ ] **Step 1: 写鉴权 404、413、422、SSE 首事件、409 失败测试**

```python
def test_owner_chain_mismatch_404(client, other_tenant_agent):
    assert client.post(preview_url(other_tenant_agent) + "/sessions").status_code == 404

def test_text_over_64k_413(client, session_url):
    r = client.post(session_url + "/messages", json={"client_message_id": uuid(), "text": "界"*21846, "files": []})
    assert r.status_code == 413

def test_send_returns_sse_with_accepted(client, session_url):
    r = client.post(session_url + "/messages", json=valid_msg(), stream=True)
    assert r.headers["content-type"].startswith("text/event-stream")
    assert first_event(r)["event"] == "message_accepted"

def test_unavailable_instance_409(client, session_url_on_offline_node):
    r = client.post(session_url_on_offline_node + "/messages", json=valid_msg())
    assert r.status_code == 409 and r.json()["code"] == "app_instance_unavailable"
```

- [ ] **Step 2: 运行确认缺失**

Run: `uv run --project api pytest api/tests/unit_tests/controllers/console/test_agent_preview_sessions.py -q`
Expected: FAIL（404 或路由不存在）。

- [ ] **Step 3: 实现**

薄 controller：现有 Console 鉴权装饰器 + Pydantic Payload/Response；`text` UTF-8≤65536 超限 413、空且无文件 422；调 Service 解析 node，gevent `stream_with_context` 透传 Runner SSE，首事件 message_accepted；stop/list/get/upload 普通请求；领域异常翻译 409/404。注册路由，不改 `chat.py`。

- [ ] **Step 4: 验证（含旧 surface 回归）**

Run: `uv run --project api pytest api/tests/unit_tests/controllers/console/test_agent_preview_sessions.py api/tests/unit_tests/controllers/console/test_agent_roster_chat.py -q`
Expected: PASS；旧 chat 测试不变。

- [ ] **Step 5: Commit**

```bash
git add api/controllers/console/agent/preview_sessions.py api/controllers/console/__init__.py api/tests/unit_tests/controllers/console/test_agent_preview_sessions.py
git commit -m "feat: expose preview session console surface"
```

---

### Task 12: 生成 API 契约与前端协议层

**Files:**

- Modify: `packages/contracts/openapi/console-openapi.json`（经生成流程）
- Modify: generated `packages/contracts/generated/api/console/agent/*`
- Create: `web/features/agent-v2/agent-detail/configure/components/preview/session-stream-adapter.ts`
- Create: `web/features/agent-v2/agent-detail/configure/components/preview/session-command-state.ts`
- Create: `web/features/agent-v2/agent-detail/configure/components/preview/__tests__/session-stream-adapter.spec.ts`
- Create: `web/features/agent-v2/agent-detail/configure/components/preview/__tests__/session-command-state.spec.ts`

**Interfaces:**

- Consumes: Task 11 OpenAPI；05 §3.4 SSE 公共字段。
- Produces: generated Preview endpoint 方法与 `SessionMessageView` 类型；`parseSessionEvent(line) -> SessionStreamEvent | null`；`reduceSessionState(state, event)`（按 sequence 去重、旧输出过滤、message_end 结束当前 Run 不清 Session）。

- [ ] **Step 1: 写 envelope 保留、sequence 去重、agent_stopped 中性失败测试**

```ts
it('keeps envelope and treats agent_stopped as neutral', () => {
  const e = parseSessionEvent('data: {"event":"error","session_id":"s","run_id":"r","sequence":9,"status":499,"code":"agent_stopped"}')
  expect(e).toMatchObject({ event:'error', sessionId:'s', runId:'r', sequence:9, code:'agent_stopped', neutral:true })
})
it('drops duplicate and stale sequence', () => {
  const s = state({ lastSequence: 8 })
  expect(reduceSessionState(s, msg(8))).toBe(s)
  expect(reduceSessionState(s, msg(9)).lastSequence).toBe(9)
})
```

- [ ] **Step 2: 运行确认缺失**

Run: `cd web && vp test run features/agent-v2/agent-detail/configure/components/preview/__tests__/session-stream-adapter.spec.ts features/agent-v2/agent-detail/configure/components/preview/__tests__/session-command-state.spec.ts`
Expected: FAIL unresolved module。

- [ ] **Step 3: 按仓库脚本生成契约 + 实现 parser/reducer**

用现有 `pnpm -C packages/contracts gen-api-contract` 生成 Preview 端点与类型，提交生成 diff（不手改生成文件）。parser 展平公共字段并标 `neutral`（agent_stopped）；reducer 按 sequence 单调水位去重、丢弃旧 Run 迟到 message、message_end 只结束当前 Run。

- [ ] **Step 4: 验证 + 生成漂移检查**

Run: `cd web && vp test run features/agent-v2/agent-detail/configure/components/preview/__tests__/session-stream-adapter.spec.ts features/agent-v2/agent-detail/configure/components/preview/__tests__/session-command-state.spec.ts && vp check`
Expected: PASS，无手写 DTO。

- [ ] **Step 5: Commit**

```bash
git add packages/contracts/openapi packages/contracts/generated web/features/agent-v2/agent-detail/configure/components/preview/session-stream-adapter.ts web/features/agent-v2/agent-detail/configure/components/preview/session-command-state.ts web/features/agent-v2/agent-detail/configure/components/preview/__tests__
git commit -m "feat: add preview session web protocol layer"
```

---

### Task 13: useAgentSession 与 Preview UI 接入

**Files:**

- Create: `web/features/agent-v2/agent-detail/configure/components/preview/hooks/use-agent-session.ts`
- Create: `web/features/agent-v2/agent-detail/configure/components/preview/session-list.tsx`
- Modify: `web/features/agent-v2/agent-detail/configure/components/preview/chat-conversation.tsx`
- Modify: `web/features/agent-v2/agent-detail/configure/components/preview/chat-runtime.tsx`
- Create: `web/features/agent-v2/agent-detail/configure/components/preview/__tests__/use-agent-session.spec.tsx`
- Modify: `web/i18n/en-US/agent-v-2.json`（+ 全 locale）

**Interfaces:**

- Consumes: Task 12 生成 client、parser/reducer、G-13/G-14/G-15/G-16。
- Produces: `useAgentSession({agentId, sessionId})` 返回 `messages, instanceStatus, isRunning, canSend, sendMessage, stop, refresh`；进页 list_sessions、点击 get_session_messages、发送 SSE 乐观插入、Stop、实例状态进页查一次 + SSE 驱动、409 提示重试。

- [ ] **Step 1: 写乐观插入、状态驱动、断线不 interrupt 失败测试**

```tsx
it('optimistically inserts on message_accepted and stays sendable', async () => {
  const { result } = renderHook(() => useAgentSession({ agentId:'a', sessionId:'s' }), { wrapper })
  await act(() => result.current.sendMessage({ text:'hi', files:[] }))
  act(() => result.current.onEvent(acceptedEvent()))
  expect(result.current.messages.at(-1)).toMatchObject({ role:'user', content:'hi' })
  expect(result.current.isRunning).toBe(true)
  expect(result.current.canSend).toBe(true)
})
it('shows initializing then ready without polling', async () => {
  const { result } = renderHook(() => useAgentSession({ agentId:'a', sessionId:'s' }), { wrapper })
  expect(result.current.instanceStatus).toBe('initializing')
})
```

- [ ] **Step 2: 运行确认缺失**

Run: `cd web && vp test run features/agent-v2/agent-detail/configure/components/preview/__tests__/use-agent-session.spec.tsx`
Expected: FAIL。

- [ ] **Step 3: 实现**

`useAgentSession` 用生成 client + Task 12 reducer；发送生成 `client_message_id` UUID、乐观插入、SSE 驱动 message/message_end/error；Stop 调 stop 端点；实例状态进页查一次 + SSE 驱动、不轮询；409 `app_instance_unavailable`/`maintenance` 映射提示。`<Chat>` 仅展示复用，不用 `useChat` 管 Session；Session 列表新组件；Build 路径不动。文件上传按钮沿用输入框，成功后作为 files 发送。i18n key 加 `agentDetail.configure.preview.*` 并同步全 locale。

- [ ] **Step 4: 验证 + 静态检查 + i18n**

Run: `cd web && vp test run features/agent-v2/agent-detail/configure/components/preview && vp check && pnpm i18n:check --file agent-v-2`
Expected: PASS；Build mode 测试不变。

- [ ] **Step 5: Commit**

```bash
git add web/features/agent-v2/agent-detail/configure/components/preview web/i18n
git commit -m "feat: connect preview ui to app runtime sessions"
```

---

### Task 14: Docker/systemd/部署与真实 E2E 发布门禁

**Files:**

- Modify: `docker/docker-compose.yaml`（或生成模板）与 `docker/.env.example`
- Create: `docker/agent-node/agent-node.service`（systemd unit 示例）
- Modify: `api/Dockerfile`（App 容器镜像/Runner entrypoint）
- Create: `e2e/features/agent-v2/preview_app_runtime.feature`
- Create: `e2e/step_definitions/agent-v2/preview-app-runtime.ts`
- Create: `docs/action/需求开发/08-测试验收/claude-agent-sdk-client-migration.md`

**Interfaces:**

- Consumes: Task 0 镜像、Task 6/9 entrypoints、全套后端与前端。
- Produces: App 节点 systemd 部署方式、控制面与 App 节点分离配置、`@agent-v2 and @preview-app-runtime` 可执行场景、单/双 App 与冷启动/节点不可用验收证据。

- [ ] **Step 1: 写可执行 E2E 场景与容器契约断言**

```gherkin
@agent-v2 @preview-app-runtime
Feature: Preview app container runtime
  Scenario: Cold start, multi-turn, stop, refresh recover
    Given an Agent V2 preview bound to a healthy node
    When I send "inspect the workspace"
    And the app container cold-starts
    Then the response streams and message_accepted is received first
    When I stop the current run
    Then the stopped run keeps its text without a failure toast
    When I refresh the preview
    Then history is restored from the session reader
```

容器断言脚本核验：容器非 root 固定 UID、仅 workspace/claude 为 -v 挂载、非只读 rootfs、drop ALL caps、无 docker.sock、默认层 storage-opt 生效、Runner 端口仅 127.0.0.1。

- [ ] **Step 2: dry-run 确认 steps/配置缺失**

Run: `docker compose -f docker/docker-compose.yaml config >/tmp/c.yaml && pnpm -C e2e e2e -- --tags "@agent-v2 and @preview-app-runtime" --dry-run`
Expected: FAIL，缺 step/配置；不得用 skip 掩盖。

- [ ] **Step 3: 完成部署配置与 steps**

App 容器镜像（含 agent_runner entrypoint）；Node Agent systemd unit 与环境变量（AGENT_NODE_ID/CONTROL_PLANE_URL/NODE_INTERNAL_URL/APPS_ROOT）；控制面 compose 不含 App 节点。E2E steps 用 UI 可见行为验证冷启动、多轮、mid-turn、Stop、刷新恢复、文件上传、节点不可用 409、双 App 隔离。验收文档记录命令、环境、SDK/runtime 版本、Probe #1 结果、单/双 App、节点不可用与恢复。

- [ ] **Step 4: 目标环境跑发布门禁**

Run: `E2E_START_AGENT_BACKEND=1 pnpm -C e2e e2e -- --tags "@agent-v2 and @preview-app-runtime"`
Expected: PASS；并完成 Task 0 Probe、双 App 隔离、冷启动、节点不可用 409、容器规格断言。环境不可用则本任务不得完成，验收文档留失败命令与原因。

- [ ] **Step 5: Commit**

```bash
git add api/Dockerfile docker e2e/features/agent-v2/preview_app_runtime.feature e2e/step_definitions/agent-v2/preview-app-runtime.ts docs/action/需求开发/08-测试验收/claude-agent-sdk-client-migration.md
git commit -m "test: gate preview app runtime release"
```

---

### Task 15: 清理旧对象存储/Redis Streams/CLI 运行时

**Files:**

- Modify/Delete: `api/core/agent_sdk/worker.py`、`adapter.py`、`event_translator.py`
- Modify/Delete: `api/core/agent_sdk/adapters/{dify_session_store,redis_session_streams,sqlalchemy_agent_session_repository,dify_credential_resolver}.py`
- Modify: `api/core/agent_sdk/application/session_*.py`（旧 owner/cursor/reconciliation）
- Modify: `api/controllers/console/agent/chat.py`（旧 chat-messages Redis 路径）
- Modify: 对应旧测试

**Interfaces:**

- Consumes: Task 14 真实 Preview E2E 全绿；确认 Build/Debug/app-id/Service API 不依赖待删模块。
- Produces: Preview 链路无旧全局 Worker、Redis Session Streams、DifySessionStore chunk、跨 Worker CAS/fencing、旧 chat-messages Redis 路径。

- [ ] **Step 1: 写“新链路无旧依赖”architecture 测试**

```python
def test_new_runtime_has_no_legacy_deps():
    src = read_sources("api/core/agent_sdk/application", "api/core/agent_sdk/node",
                       "api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py",
                       "api/controllers/console/agent/preview_sessions.py")
    for tok in ("DifySessionStore", "redis_session_streams", "TaskPayload",
                "agent_tasks", "owner_generation", "XREADGROUP"):
        assert tok not in src
```

- [ ] **Step 2: 运行确认旧符号仍在**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk -k legacy -q`
Expected: FAIL（architecture 测试报旧符号存在）。

- [ ] **Step 3: 按引用扫描删除**

先 `rg -n 'DifySessionStore|redis_session_streams|sqlalchemy_agent_session_repository|TaskPayload|agent_tasks|owner_generation' api`，逐项确认归属；删除 Preview 链路已不用的旧模块与测试；若 Build/Debug/app-id/Service API 仍依赖某符号则保留并只移除 Preview 引用，直到独立迁移覆盖。旧 `agent_worker` compose 服务与 Redis Streams 配置一并清理（infra）。

- [ ] **Step 4: 全套 targeted 回归 + 最终扫描**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk api/tests/unit_tests/controllers/console api/tests/unit_tests/services -q && uv run --project api ruff check api/core/agent_sdk && rg -n 'redis_session_streams|DifySessionStore' api/core/agent_sdk/application api/core/agent_sdk/node api/controllers/console/agent/preview_sessions.py`
Expected: 测试/ruff PASS；最终 rg 无 Preview/新链路命中。随后复跑 Task 14 `@preview-app-runtime` E2E，PASS。

- [ ] **Step 5: Commit**

```bash
git add -A api/core/agent_sdk api/controllers/console/agent api/tests/unit_tests docker
git commit -m "refactor: remove legacy session store and redis streams runtime"
```

---

## Final Verification Matrix

- [ ] Backend unit: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk api/tests/unit_tests/services api/tests/unit_tests/controllers/console api/tests/unit_tests/models/test_agent_app_instance.py -q`
- [ ] Backend static: `uv run --project api ruff check api/core/agent_sdk api/services api/controllers/console/agent/preview_sessions.py api/entrypoints/agent_node.py api/entrypoints/agent_runner.py`
- [ ] Migration: `uv run --project api flask db heads` 单 head；升降级由 CI 数据库矩阵验证。
- [ ] Frontend: `cd web && vp test run features/agent-v2/agent-detail/configure/components/preview && vp check && pnpm i18n:check --file agent-v-2`
- [ ] App runtime probe（阻塞）: `docker build -f api/Dockerfile -t agentforge-app-probe api && uv run --project api pytest -m app_runtime_probe -q`（含 Probe #1 claude/ 唯一写入点）
- [ ] Browser E2E: `E2E_START_AGENT_BACKEND=1 pnpm -C e2e e2e -- --tags "@agent-v2 and @preview-app-runtime"`
- [ ] 安全：tenant A/B、owner chain、路径穿越/符号链接、Node Agent 端口仅控制面 IP、唯一 SDK import 扫描、日志脱敏。
- [ ] 韧性：generation 丢弃旧容器回写、并发创建单容器、冷启动、节点不可用 409、Stop drain、容器重建 resume。

## Spec Coverage

- 数据模型/nodes/AppInstance/无正文：Task 1、3。
- 应用契约/SessionMessageView/SSE/AppRuntime 端口：Task 2。
- 容器内 Runner/SessionActor/Queue/Stop/SSE：Task 4、6。
- SDK adapter/Options/工具/唯一 import：Task 5。
- DockerAppRuntime/容器规格/挂载：Task 7。
- Node Agent/容器管理/文件/心跳/代理/systemd：Task 8、9。
- 控制面调度/状态机/generation/网关：Task 10。
- Preview surface/SSE/上传/错误码：Task 11。
- 生成契约/前端协议/useAgentSession/UI/i18n：Task 12、13。
- 镜像构建/Probe #1/部署/真实 E2E：Task 0、14。
- 旧运行时清理：Task 15。
- 各端 TRD、接口契约、压测 G-1~G-16：Global Constraints 全量承接。

## Open Questions（实现中验证，非阻塞设计）

- Node Agent 与 Runner 的 HTTP 栈（aiohttp 等）与异步 Docker 客户端选型：Task 6/8/9 实施时定，接口契约不变。
- `delete_session`/`rename_session` 在 0.2.139 的实际可用性：Task 0/5 Probe 确认；第一期不做删除/重命名，不阻塞。
- session_id↔sdk_session_id 映射是否需独立 `agent_sessions` 表：若跨重建稳定引用需要则加最小表（data TRD 已预留），否则仅存 session_id 列表 + 投影。
- 容器默认层 `--storage-opt size` 依赖存储驱动（overlay2 + xfs pquota）：Task 7/14 目标环境验证。
- App 容器镜像瘦身（后续优化，非第一期）：当前复用 Dify 全后端镜像（约 4.94GB，.venv 2.75GB + Node/Claude Code/字体/编译链）。第一期用现有镜像验证跑通；后续做只含 Claude Code runtime + Agent Runner 必需依赖的精简镜像，剥离向量库/知识库/provider 等 Dify 专属大依赖，目标降到 1GB 级。Task 0 已验证现有镜像可构建（经 Docker Desktop 代理拉取 flask-restx GitHub fork 依赖）。
