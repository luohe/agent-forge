# Claude Agent SDK Client Migration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> 状态：已完成（计划编制） | 日期：2026-08-17

**Goal:** 将 Agent Console Configure Preview 从 Redis List + 自管 Claude CLI + Conversation/Message 正文持久化迁移到基于 `ClaudeSDKClient`、PostgreSQL Session 元数据、Redis Streams 和 Dify Shared Session Store 的可恢复多轮 Session Runtime。

**Architecture:** Preview 使用独立 HTTP/SSE surface；API 只校验权限并写入 Session command，原生 asyncio `agent_worker` 以一个 Runner 独占一个 `ClaudeSDKClient`。应用层只依赖端口，SQLAlchemy、Redis、Dify Storage、Provider 凭证和 Claude Agent SDK 均位于适配器层；Build/Debug、Console app-id Chat 和 Service API 保持旧路径。

**Tech Stack:** Python 3.10+、Flask、SQLAlchemy/Alembic、Redis Streams、Celery、Dify Storage、`claude-agent-sdk==0.2.139`（bundled runtime 2.1.233）、React/TypeScript、TanStack Query 生成客户端、Vitest/RTL、Cucumber/Playwright。

## Global Constraints

- Pressure Test 结论为“可实现”；data/backend/infra/frontend 均为“可实现”，B.2 无条件假设，G-1～G-16 全部闭合。
- G-1：`sdk_session_id` 由 SDK 回传，平台不得预生成；Contract Probe 必须确认首个可用回传位置。
- G-2：SessionStore 使用 SDK 传入的原始 `project_key`，平台只对其做可逆安全编码或对象键 hash，不改写业务值。
- G-3：owner claim/renew/release 使用所有支持数据库都能执行的统一条件 `UPDATE`/CAS，`owner_generation` 是 fencing token。
- G-4：每 Session Input Stream 使用近似 `MAXLEN` 裁剪，不使用 TTL 代替输入保留策略。
- G-5：已授权文件先落入 Agent Workspace；Runner 把相对 `workspace_path` 追加到用户文本末尾，不把文件内容嵌入 SDK message。
- G-6：Input Stream 由 Session Runner 使用 `XREAD` 独占读取，cursor 保存于 PostgreSQL；不得使用 `XREADGROUP`/`XACK` 处理 Input Stream。Wakeup Stream 仍使用 Consumer Group。
- G-7：工具可见性用 `tools=["Read", "Write", "Edit", "Grep", "Glob"]` 限制；`allowed_tools` 只用于自动批准，不能作为可见性边界。
- G-8：恢复时由 SDK 配合 `session_store` 与 continuation/resume 选项自动 materialize；业务层不得解析或手工重建 Transcript。
- G-9：配置更新不主动断开活跃 Runner；每次新建 Runner/重新打开 Session 时读取最新 active config。
- G-10：先在目标镜像 Probe SDK wheel 与 bundled runtime；Probe 通过前保留 Node/npm/旧 CLI 安装，真实 Preview 验收后才删除全局 npm CLI。
- G-11：Worker 使用受控 `HOME` 和 `CLAUDE_CONFIG_DIR=/tmp`；Probe 必须确认恢复依赖外部 SessionStore，而非个人 `~/.claude`。
- G-12：Runner idle disconnect、Worker shutdown 和 SDK disconnect 共用同一 graceful timeout 配置。
- G-13：文件上传复用现有 `/files/upload` API，不新增 Workspace upload endpoint。
- G-14：`agent_thought.id` 使用 SDK `tool_use_id`，不得使用数组位置。
- G-15：刷新读取使用新 `SessionMessageView`，不得复用 `MessageDetailResponse` 或从旧 Message 表恢复正文。
- G-16：前端新建 `useAgentSession`，不得用 `useChat` 管理 Session command、pending input、generation 或 sequence。
- SDK 精确固定为 `claude-agent-sdk==0.2.139`，bundled Claude Code runtime 为 2.1.233；禁止范围版本和运行时下载 latest。
- 生产代码只有 `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py` 可以导入 `claude_agent_sdk`；Probe/测试可导入以核验契约。
- 本期不开放 Bash、WebSearch、MCP、Agents、Skills、Plugins；`mcp_servers={}`、`strict_mcp_config=True`、`setting_sources=[]`、`agents=None`、`skills=[]`、`plugins=[]`。
- 一个 Agent Session 只对应 PostgreSQL 一条元数据；不创建 per-turn `AgentExecution`，完整 Transcript 只由 SDK SessionStore 写入 Dify Storage。
- Workspace 与 SessionStore 使用独立命名空间；Session 删除不删除 App Workspace。
- Redis key 固定为 Wakeup `agent:session:wakeup:v1`、Input `agent:session:input:{session_id}`、Event `stream:agent:session:{session_id}`，并继续经过 `serialize_redis_name()` 加部署前缀。
- Input 与 Wakeup 必须由 Lua 在一次 Redis 执行中原子写入；Wakeup 不携带 prompt、凭证、tenant、模型或文件内容。
- 一个 Runner 独占一个 `ClaudeSDKClient` 和一个 output reader；空闲 300 秒 disconnect。
- Stop 是同一 Input Stream 的有序命令：立即停止转发旧 generation/run 输出，调用 `interrupt()`，继续 drain 到 Result，并发布 `status=499, code=agent_stopped` 的中性 error；Session 随后仍可继续。
- 文本 SSE 只从 partial `StreamEvent` 增量输出；完整 `AssistantMessage.TextBlock` 仅校验，整次无 partial 时才回退输出；`ResultMessage.result` 不得重复拼接。
- SSE 最小事件为 `message`、`message_end`、`error`、`agent_thought`；共同字段为 `contract_version`、`session_id`、`sdk_session_id`、`run_id`、`owner_generation`、`sequence`、`sdk_uuid`，并暂留 `task_id`、`conversation_id`、`id` 兼容字段。
- `message_end` 只结束当前 Run，不结束 Session；前端必须按 `(owner_generation, sequence)` 丢弃旧输出和重复事件。
- 普通消息与 Stop 都由浏览器生成 UUID `client_message_id`；文本按 UTF-8 字节最大 65536，前端预检但后端 HTTP 413 为权威。
- tenant、owner、Agent、App owner chain 在 HTTP、Repository、Storage、Workspace/file 每个边界重新验证；不可达或跨租户资源统一返回 404，ID/key 均不是授权凭据。
- 生产禁用全局 `ANTHROPIC_API_KEY` fallback；不得继承个人 Claude OAuth、默认模型和本地代理变量。
- 日志与指标不得记录 API key、原始 prompt、完整 output、Transcript 或绝对对象存储路径；Workspace cwd 不是安全沙箱。
- Preview-only：不得迁移 Console Build/Debug、Console app-id Agent Chat、Service API 或历史 `AgentRuntimeSession` 数据。
- 前端 HTTP 必须使用生成的 `consoleClient`/`consoleQuery`；不得增加手写 REST helper 或 DTO mirror；SSE 特殊解析集中在 `session-stream-adapter.ts`。
- 后端直接 Python 命令从仓库根目录使用 `uv run --project api`；integration/真实 SDK/多 Worker 测试由 CI 或目标测试环境执行，不把外部依赖伪装成单测。
- 每个任务实施前读取其最近的 scoped `AGENTS.md`；每个任务独立走 Red → Green → targeted checks → commit。

---

## File Structure

### 后端核心与数据

- `api/models/agent_session.py`：只定义 AgentSession 元数据、状态枚举和索引，不保存正文。
- `api/core/agent_sdk/application/contracts.py`：纯 Python/Pydantic Session command、lease、context、runtime event 和 message view。
- `api/core/agent_sdk/application/ports.py`：应用层拥有 Repository、Streams、SessionStore、Workspace、Credential、Runtime 端口。
- `api/core/agent_sdk/application/session_owner.py`：owner claim/heartbeat/release 用例。
- `api/core/agent_sdk/application/session_commands.py`：创建/发送/Stop/Restart/Read 用例与 64KiB、文件授权规则。
- `api/core/agent_sdk/application/session_runner.py`：单 Client 输入生产、单 reader 输出、Stop drain、idle 和 fencing。
- `api/core/agent_sdk/application/session_reconciliation.py`：失联 owner 与 Wakeup reclaim 的纯用例。
- `api/core/agent_sdk/adapters/sqlalchemy_agent_session_repository.py`：SQLAlchemy 查询、CAS 和 cursor 持久化。
- `api/core/agent_sdk/adapters/redis_session_streams.py`：key builder、Lua 原子写、Wakeup group、Input XREAD 和 Event publish。
- `api/core/agent_sdk/adapters/dify_session_store.py`：SDK opaque entries 与 Dify Storage 之间的适配。
- `api/core/agent_sdk/adapters/dify_credential_resolver.py`：严格按 tenant owner chain 解析 Anthropic Provider。
- `api/core/agent_sdk/adapters/filesystem_workspace_provider.py`：Workspace 与文件相对路径校验/落盘。
- `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py`：唯一 SDK import 边界、Options、message mapping、interrupt/disconnect。
- `api/core/agent_sdk/worker.py`：Wakeup consumer 和 Runner registry composition，不再包含 ORM/SDK 翻译业务。
- `api/services/agent_session_service.py`：Console controller 的薄 orchestration 门面。
- `api/controllers/console/agent/preview_sessions.py`：Preview Session Pydantic HTTP/SSE surface。
- `api/tasks/agent_session_maintenance.py`：短事务、幂等 maintenance task。

### 前端

- `web/features/agent-v2/agent-detail/configure/components/preview/session-runtime.ts`：生成类型的 UI 投影类型与常量。
- `web/features/agent-v2/agent-detail/configure/components/preview/session-stream-adapter.ts`：保留完整 envelope 的 SSE parser。
- `web/features/agent-v2/agent-detail/configure/components/preview/session-command-state.ts`：pending input 与 generation/sequence reducer。
- `web/features/agent-v2/agent-detail/configure/components/preview/hooks/use-agent-session.ts`：生成 HTTP client、SSE 和 reducer 的组合 hook。
- `web/features/agent-v2/agent-detail/configure/components/preview/chat-history.ts`：`SessionMessageView` → `ChatItemInTree` 映射。
- `web/features/agent-v2/agent-detail/configure/components/preview/chat-runtime.tsx`、`chat-conversation.tsx`：Preview UI 接入；Build 不变。
- `web/features/agent-v2/agent-detail/configure/components/composer-session.tsx`：分离 `debug_conversation_id` 与 `preview_session_id`。

### 测试、迁移与运维

- `api/tests/integration_tests/agent_sdk/test_sdk_contract_probe.py`：真实 0.2.139/runtime、SessionStore、Stop、受控环境 Probe。
- `api/migrations/versions/2026_08_17_1400-c4b1e7a92d6f_add_agent_sessions.py`：AgentSession schema；实施时先重新确认唯一 Alembic head。
- `e2e/features/agent-v2/preview_session_runtime.feature`：真实 Preview 多轮、刷新、mid-turn、Stop、文件和配置更新。
- `e2e/step_definitions/agent-v2/preview-session-runtime.ts`：场景步骤，不增加永久 skip。
- `docs/action/需求开发/08-测试验收/claude-agent-sdk-client-migration.md`：部署 Probe 与验收证据。

## Task Dependency Order

`1 → 2 → 3 → 4 → 5 → 6 → 7 → 8 → 9 → 10 → 11 → 12 → 13`。Task 1 的真实 Probe 未通过前不得执行 Task 13 的 CLI/runtime 删除；Task 8 之前不得把 Preview 路由切换到新 Runtime；Task 10 的生成客户端完成前不得写手工前端 HTTP DTO。

### Task 1: 固定 SDK 并建立真实 Contract Probe

**Files:**

- Modify: `api/pyproject.toml`
- Modify: `api/uv.lock`
- Create: `api/tests/integration_tests/agent_sdk/test_sdk_contract_probe.py`
- Create: `api/tests/integration_tests/agent_sdk/fixtures/recording_session_store.py`

**Interfaces:**

- Consumes: `claude-agent-sdk==0.2.139`、目标镜像的非 root `dify` 用户、测试 tenant Provider key。
- Produces: `ContractProbeResult(sdk_version, runtime_version, sdk_session_id, project_keys, visible_tools, resumed, stopped_cleanly, runtime_reaped)`；冻结 `SessionStore` 实际方法签名和 `ClaudeSDKClient` message shape，供 Task 5/6 使用。

- [ ] **Step 1: 写依赖断言和 Probe 失败测试**

```python
# api/tests/integration_tests/agent_sdk/test_sdk_contract_probe.py
import importlib.metadata
import os

import pytest


@pytest.mark.agent_sdk_contract
async def test_sdk_runtime_contract(contract_probe):
    result = await contract_probe.run()
    assert importlib.metadata.version("claude-agent-sdk") == "0.2.139"
    assert result.runtime_version == "2.1.233"
    assert result.sdk_session_id
    assert result.project_keys and all(result.project_keys)
    assert result.visible_tools == {"Read", "Write", "Edit", "Grep", "Glob"}
    assert result.resumed is True
    assert result.stopped_cleanly is True
    assert result.runtime_reaped is True
    assert os.environ["CLAUDE_CONFIG_DIR"] == "/tmp"
    assert "ANTHROPIC_API_KEY" not in result.inherited_environment
```

- [ ] **Step 2: 运行测试并确认依赖缺失或 Probe fixture 缺失**

Run: `uv run --project api pytest api/tests/integration_tests/agent_sdk/test_sdk_contract_probe.py -m agent_sdk_contract -q`

Expected: FAIL，明确报告未安装 `claude-agent-sdk==0.2.139` 或 `contract_probe` fixture 不存在；不得以 skip 作为通过。

- [ ] **Step 3: 固定依赖并实现 recording store/Probe fixture**

```toml
# api/pyproject.toml
"claude-agent-sdk==0.2.139",
```

```python
# api/tests/integration_tests/agent_sdk/fixtures/recording_session_store.py
class RecordingSessionStore:
    def __init__(self) -> None:
        self.project_keys: list[str] = []
        self.entries: dict[tuple[str, str, tuple[str, ...]], list[dict[str, object]]] = {}

    async def append(self, key, entries) -> None:
        identity = (key.project_key, key.session_id, tuple(key.subpath or ()))
        self.project_keys.append(key.project_key)
        self.entries.setdefault(identity, []).extend(entries)

    async def load(self, key):
        identity = (key.project_key, key.session_id, tuple(key.subpath or ()))
        return list(self.entries.get(identity, ()))

    async def list_subkeys(self, key):
        prefix = (key.project_key, key.session_id)
        return [list(identity[2]) for identity in self.entries if identity[:2] == prefix and identity[2]]
```

fixture 必须用 `ClaudeSDKClient.connect(AsyncIterable)` + 单个 `receive_messages()` reader 实测：首条响应取得 `session_id`；运行中再送一条输入；`interrupt()` 后 drain 到 Result；disconnect 后检查子进程；第二个 Client 使用同一 store 恢复。执行 `uv lock --project api` 更新锁文件。

- [ ] **Step 4: 在目标容器运行 Probe 并保存精确观测值**

Run: `uv lock --check --project api && uv run --project api pytest api/tests/integration_tests/agent_sdk/test_sdk_contract_probe.py -m agent_sdk_contract -q`

Expected: PASS；输出只含版本、布尔结果、工具名和脱敏 ID，不含 prompt、output 或 key。若实际 SessionStore 签名与 Step 3 不同，本任务内同步 fixture 与 Task 5 接口后再提交。

- [ ] **Step 5: Commit**

```bash
git add api/pyproject.toml api/uv.lock api/tests/integration_tests/agent_sdk
git commit -m "test: lock agent sdk runtime contract"
```

### Task 2: 建立 AgentSession schema 与纯应用契约

**Files:**

- Create: `api/models/agent_session.py`
- Modify: `api/models/__init__.py`
- Create: `api/migrations/versions/2026_08_17_1400-c4b1e7a92d6f_add_agent_sessions.py`
- Create: `api/core/agent_sdk/application/contracts.py`
- Create: `api/tests/unit_tests/models/test_agent_session.py`

**Interfaces:**

- Consumes: G-1～G-4、单 Session 单行元数据约束；实施时 `uv run --project api flask db heads` 返回的唯一 head。
- Produces: `AgentSession`；`SessionStatus`；`OwnerType`；`InputCommand`、`UserMessageCommand`、`StopCommand`、`SessionLease`、`TrustedSessionContext`、`RuntimeEvent`、`SessionMessageView`；字段名在后续任务保持不变。

- [ ] **Step 1: 写模型、枚举和“无正文列”失败测试**

```python
# api/tests/unit_tests/models/test_agent_session.py
from sqlalchemy import inspect

from models.agent_session import AgentSession, SessionStatus


def test_agent_session_keeps_only_session_metadata():
    columns = {column.key for column in inspect(AgentSession).columns}
    assert {"prompt", "answer", "transcript", "file_content", "content_hash"}.isdisjoint(columns)
    assert {"id", "sdk_session_id", "tenant_id", "owner_id", "agent_id", "app_id"} <= columns
    assert {"owner_generation", "input_cursor", "last_input_sequence", "last_output_sequence"} <= columns
    assert AgentSession.status.default.arg == SessionStatus.IDLE.value
```

- [ ] **Step 2: 运行测试并确认模块不存在**

Run: `uv run --project api pytest api/tests/unit_tests/models/test_agent_session.py -q`

Expected: FAIL with `ModuleNotFoundError: models.agent_session`。

- [ ] **Step 3: 实现模型、契约和 migration**

```python
# api/core/agent_sdk/application/contracts.py
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class FileReference:
    upload_file_id: str
    name: str
    workspace_path: str


@dataclass(frozen=True)
class UserMessageCommand:
    contract_version: Literal["1"]
    sequence: int
    client_message_id: str
    text: str
    files: tuple[FileReference, ...]


@dataclass(frozen=True)
class StopCommand:
    contract_version: Literal["1"]
    sequence: int
    client_message_id: str


InputCommand = UserMessageCommand | StopCommand


@dataclass(frozen=True)
class SessionLease:
    session_id: str
    worker_id: str
    owner_generation: int
    input_cursor: str


@dataclass(frozen=True)
class RuntimeEvent:
    event: Literal["message", "message_end", "error", "agent_thought"]
    session_id: str
    sdk_session_id: str | None
    run_id: str
    owner_generation: int
    sequence: int
    sdk_uuid: str | None
    payload: dict[str, object]
```

`AgentSession` 必须包含契约列、复合 tenant/owner/agent/app 索引、owner heartbeat 索引、唯一可空 `sdk_session_id` 索引；migration 的 `down_revision` 使用本步骤刚确认的唯一 head，不依赖文件日期猜测。

- [ ] **Step 4: 验证模型和 migration graph**

Run: `uv run --project api pytest api/tests/unit_tests/models/test_agent_session.py -q && uv run --project api flask db heads`

Expected: PASS；只显示 `c4b1e7a92d6f (head)`，不存在多 head。

- [ ] **Step 5: Commit**

```bash
git add api/models/agent_session.py api/models/__init__.py api/migrations/versions/2026_08_17_1400-c4b1e7a92d6f_add_agent_sessions.py api/core/agent_sdk/application/contracts.py api/tests/unit_tests/models/test_agent_session.py
git commit -m "feat: add agent session metadata model"
```

### Task 3: 实现 Repository CAS、cursor 与 owner fencing

**Files:**

- Create: `api/core/agent_sdk/application/ports.py`
- Create: `api/core/agent_sdk/application/session_owner.py`
- Create: `api/core/agent_sdk/adapters/sqlalchemy_agent_session_repository.py`
- Create: `api/tests/unit_tests/core/agent_sdk/adapters/test_sqlalchemy_agent_session_repository.py`
- Create: `api/tests/unit_tests/core/agent_sdk/application/test_session_owner.py`

**Interfaces:**

- Consumes: `SessionLease`、`TrustedSessionContext`、`AgentSession.owner_generation/input_cursor`。
- Produces: `AgentSessionRepository.claim_session(session_id, worker_id) -> SessionLease | None`、`renew_owner(session_id, generation, now) -> bool`、`release_owner(session_id, generation) -> bool`、`advance_input_cursor(session_id, generation, cursor, sequence) -> bool`、`reserve_output_sequence(session_id, generation) -> int | None`、`load_session_context(session_id, generation) -> TrustedSessionContext`。

- [ ] **Step 1: 写 stale generation 无法更新的失败测试**

```python
async def test_stale_generation_cannot_advance_cursor(repository, session_id):
    first = await repository.claim_session(session_id, "worker-a")
    assert first is not None
    await repository.release_owner(session_id, first.owner_generation)
    second = await repository.claim_session(session_id, "worker-b")
    assert second is not None

    updated = await repository.advance_input_cursor(
        session_id, first.owner_generation, "1700000000000-0", 1
    )

    assert updated is False
    assert (await repository.get(session_id)).input_cursor != "1700000000000-0"
```

- [ ] **Step 2: 运行 targeted tests 并确认端口/适配器缺失**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/adapters/test_sqlalchemy_agent_session_repository.py api/tests/unit_tests/core/agent_sdk/application/test_session_owner.py -q`

Expected: FAIL with import error for repository/owner modules。

- [ ] **Step 3: 实现统一条件 UPDATE 和 owner 用例**

```python
# api/core/agent_sdk/adapters/sqlalchemy_agent_session_repository.py
async def advance_input_cursor(self, session_id: str, generation: int, cursor: str, sequence: int) -> bool:
    statement = (
        update(AgentSession)
        .where(
            AgentSession.id == session_id,
            AgentSession.owner_generation == generation,
            AgentSession.deleted_at.is_(None),
        )
        .values(input_cursor=cursor, last_input_sequence=sequence, last_active_at=self._clock.now())
    )
    result = await self._session.execute(statement)
    await self._session.commit()
    return result.rowcount == 1
```

`claim_session` 在同一 `UPDATE` 中校验 owner 为空或 heartbeat 已失联，并令 `owner_generation = owner_generation + 1`；随后按 ID 读取并只返回本 worker 的 lease。所有 context 查询必须同时带 tenant/owner/agent/app chain。

- [ ] **Step 4: 运行 CAS、并发 claim 与权限测试**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/adapters/test_sqlalchemy_agent_session_repository.py api/tests/unit_tests/core/agent_sdk/application/test_session_owner.py -q`

Expected: PASS；两个并发 claim 只有一个获得 lease，旧 generation 的 renew/release/cursor/output sequence 全部返回 false/None。

- [ ] **Step 5: Commit**

```bash
git add api/core/agent_sdk/application/ports.py api/core/agent_sdk/application/session_owner.py api/core/agent_sdk/adapters/sqlalchemy_agent_session_repository.py api/tests/unit_tests/core/agent_sdk
git commit -m "feat: fence agent session ownership"
```

### Task 4: 实现 Redis Wakeup/Input/Event Streams

**Files:**

- Create: `api/core/agent_sdk/adapters/redis_session_streams.py`
- Create: `api/tests/unit_tests/core/agent_sdk/adapters/test_redis_session_streams.py`
- Modify: `api/configs/feature/__init__.py`

**Interfaces:**

- Consumes: `InputCommand`、`RuntimeEvent`、`serialize_redis_name()`、配置 `AGENT_SESSION_INPUT_STREAM_MAXLEN` 与 `AGENT_SESSION_EVENT_STREAM_MAXLEN=5000`。
- Produces: `enqueue_input(session_id, command) -> str`（Lua 同时 XADD Input/Wakeup）、`read_inputs(session_id, after_cursor, block_ms) -> list[StreamEntry]`（XREAD）、`publish_event(event) -> str`、Wakeup group 的 `read_wakeups/ack_wakeup/reclaim_wakeups`。

- [ ] **Step 1: 写原子 enqueue、XREAD 和 key prefix 失败测试**

```python
async def test_enqueue_uses_lua_for_input_and_wakeup(streams, redis):
    entry_id = await streams.enqueue_input("session-1", user_command(sequence=1))

    assert entry_id != "0-0"
    assert await redis.xlen(streams.input_key("session-1")) == 1
    assert await redis.xlen(streams.wakeup_key()) == 1
    entries = await streams.read_inputs("session-1", "0-0", block_ms=1)
    assert entries[0].command.sequence == 1
    assert "XREADGROUP" not in streams.input_read_operation
```

- [ ] **Step 2: 运行测试并确认适配器缺失**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/adapters/test_redis_session_streams.py -q`

Expected: FAIL with `ModuleNotFoundError`。

- [ ] **Step 3: 实现固定 key、Lua 与 XREAD**

```python
ENQUEUE_INPUT_LUA = """
local input_id = redis.call('XADD', KEYS[1], 'MAXLEN', '~', ARGV[1], '*',
  'contract_version', ARGV[2], 'sequence', ARGV[3], 'type', ARGV[4],
  'client_message_id', ARGV[5], 'payload', ARGV[6])
redis.call('XADD', KEYS[2], '*', 'contract_version', '1',
  'session_id', ARGV[7], 'created_at', ARGV[8])
return input_id
"""

async def read_inputs(self, session_id: str, after_cursor: str, block_ms: int):
    rows = await self._redis.xread(
        {self.input_key(session_id): after_cursor}, block=block_ms, count=32
    )
    return self._decode_input_rows(rows)
```

`input_key/wakeup_key/event_key` 必须先构造固定逻辑名，再调用 `serialize_redis_name`；payload 只含 command JSON，不写日志。Event publish 使用 `MAXLEN ~ 5000` 并设置 600 秒 TTL。

- [ ] **Step 4: 运行 Redis adapter tests**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/adapters/test_redis_session_streams.py -q`

Expected: PASS；测试覆盖 Lua 任一写入错误时两条 Stream 都不新增、Input MAXLEN 参数存在、Event sequence 不由 Redis 自行充当业务 sequence。

- [ ] **Step 5: Commit**

```bash
git add api/core/agent_sdk/adapters/redis_session_streams.py api/tests/unit_tests/core/agent_sdk/adapters/test_redis_session_streams.py api/configs/feature/__init__.py
git commit -m "feat: add agent session redis streams"
```

### Task 5: 实现 Shared SessionStore、Workspace 与 tenant credential adapters

**Files:**

- Create: `api/core/agent_sdk/adapters/dify_session_store.py`
- Create: `api/core/agent_sdk/adapters/filesystem_workspace_provider.py`
- Create: `api/core/agent_sdk/adapters/dify_credential_resolver.py`
- Create: `api/tests/unit_tests/core/agent_sdk/adapters/test_dify_session_store.py`
- Create: `api/tests/unit_tests/core/agent_sdk/adapters/test_filesystem_workspace_provider.py`
- Create: `api/tests/unit_tests/core/agent_sdk/adapters/test_dify_credential_resolver.py`

**Interfaces:**

- Consumes: Task 1 冻结的真实 `SessionStore` 方法签名；`extensions.ext_storage.storage`；可信 `TrustedSessionContext`；现有 file upload/provider model 能力。
- Produces: `DifySessionStore`（opaque append/load/list_subkeys）；`FilesystemWorkspaceProvider.prepare_file(context, upload_file_id) -> FileReference`；`DifyCredentialResolver.resolve(context) -> RuntimeCredentials(api_key, base_url)`，无全局 fallback。

- [ ] **Step 1: 写跨 worker 恢复、路径穿越和无 fallback 失败测试**

```python
async def test_store_round_trips_opaque_entries_across_instances(storage, session_key):
    writer = DifySessionStore(storage, trusted_scope())
    reader = DifySessionStore(storage, trusted_scope())
    await writer.append(session_key, [{"type": "user", "message": {"content": "opaque"}}])
    assert await reader.load(session_key) == [{"type": "user", "message": {"content": "opaque"}}]


def test_workspace_rejects_parent_escape(provider):
    with pytest.raises(InvalidWorkspacePath):
        provider.resolve_relative_path("../tenant-b/secret.txt")


async def test_credentials_never_use_process_fallback(monkeypatch, resolver):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "global-key")
    with pytest.raises(ProviderCredentialUnavailable):
        await resolver.resolve(context_without_provider_key())
```

- [ ] **Step 2: 运行 adapter tests 并确认模块缺失**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/adapters/test_dify_session_store.py api/tests/unit_tests/core/agent_sdk/adapters/test_filesystem_workspace_provider.py api/tests/unit_tests/core/agent_sdk/adapters/test_dify_credential_resolver.py -q`

Expected: FAIL with import errors。

- [ ] **Step 3: 实现 server-owned prefix 和严格边界**

```python
# api/core/agent_sdk/adapters/dify_session_store.py
def _object_key(self, key) -> str:
    project_hash = hashlib.sha256(key.project_key.encode("utf-8")).hexdigest()
    subpath = "/".join(quote(part, safe="") for part in (key.subpath or ()))
    base = (
        f"agent-sessions/v1/tenant-{self._scope.tenant_id}/"
        f"owner-{self._scope.owner_type}-{self._scope.owner_id}/"
        f"agent-{self._scope.agent_id}/sdk-project-{project_hash}/"
        f"session-{key.session_id}"
    )
    return f"{base}/subkeys/{subpath}" if subpath else f"{base}/main"
```

每次 storage/file/provider 操作前调用 scope validator；entries 以 JSON-safe opaque list 保存，不提取正文；Workspace 只允许 `resolved_path.is_relative_to(workspace_root)`；Provider 缺失返回分类错误，不读取环境变量。

- [ ] **Step 4: 运行隔离与恢复 tests**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/adapters/test_dify_session_store.py api/tests/unit_tests/core/agent_sdk/adapters/test_filesystem_workspace_provider.py api/tests/unit_tests/core/agent_sdk/adapters/test_dify_credential_resolver.py -q`

Expected: PASS；额外断言不同 tenant/owner/agent 的相同 SDK key 生成不同 Storage key，日志 caplog 不含 entry/API key/绝对路径。

- [ ] **Step 5: Commit**

```bash
git add api/core/agent_sdk/adapters/dify_session_store.py api/core/agent_sdk/adapters/filesystem_workspace_provider.py api/core/agent_sdk/adapters/dify_credential_resolver.py api/tests/unit_tests/core/agent_sdk/adapters
git commit -m "feat: add secure agent session adapters"
```

### Task 6: 实现 ClaudeAgentSdkRuntime 与无重复事件翻译

**Files:**

- Create: `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py`
- Modify: `api/core/agent_sdk/event_translator.py`
- Create: `api/tests/unit_tests/core/agent_sdk/adapters/test_claude_agent_sdk_runtime.py`
- Modify: `api/tests/unit_tests/core/agent_sdk/test_event_translator.py`

**Interfaces:**

- Consumes: Task 1 message fixtures、Task 5 store/credentials/workspace；`RuntimeRequest` 和 `RuntimeEvent`。
- Produces: `ClaudeAgentSdkRuntime.open(request) -> AgentRuntimeSession`；session methods `send(frame)`, `messages()`, `interrupt()`, `disconnect()`；唯一 SDK import；`SdkEventTranslator.translate(message) -> tuple[RuntimeEventDraft, ...]`。

- [ ] **Step 1: 写 Options 安全边界和 partial 去重失败测试**

```python
async def test_runtime_builds_restricted_options(runtime_factory, request):
    runtime = await runtime_factory.open(request)
    options = runtime.captured_options
    assert options.tools == ["Read", "Write", "Edit", "Grep", "Glob"]
    assert options.allowed_tools == ["Read", "Write", "Edit", "Grep", "Glob"]
    assert options.mcp_servers == {}
    assert options.strict_mcp_config is True
    assert options.setting_sources == []
    assert options.skills == []
    assert options.agents is None
    assert options.plugins == []
    assert options.include_partial_messages is True


def test_partial_text_is_not_repeated_by_assistant_or_result(translator):
    emitted = []
    emitted += list(translator.translate(partial_text("hello")))
    emitted += list(translator.translate(assistant_text("hello")))
    emitted += list(translator.translate(success_result("hello")))
    assert [event.payload.get("answer") for event in emitted if event.event == "message"] == ["hello"]
```

- [ ] **Step 2: 运行 runtime/translator tests 并确认失败**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/adapters/test_claude_agent_sdk_runtime.py api/tests/unit_tests/core/agent_sdk/test_event_translator.py -q`

Expected: FAIL，因为 runtime module 和新 translator 行为不存在。

- [ ] **Step 3: 实现唯一 SDK boundary 和状态化 translator**

```python
# api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py
from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient


def build_options(request, session_store):
    return ClaudeAgentOptions(
        model=request.model,
        system_prompt=request.system_prompt,
        cwd=request.workspace,
        env=request.environment,
        include_partial_messages=True,
        session_store=session_store,
        session_store_flush="batched",
        setting_sources=[],
        tools=["Read", "Write", "Edit", "Grep", "Glob"],
        allowed_tools=["Read", "Write", "Edit", "Grep", "Glob"],
        mcp_servers={},
        strict_mcp_config=True,
        skills=[],
        agents=None,
        plugins=[],
        fallback_model=None,
    )
```

translator 以 `(sdk_uuid, content_block_index)` 记录 partial；Assistant 完整块仅在该 run 没有任何 partial 时产生一次 fallback；Result 只产生 terminal draft；ToolUse/ToolResult 使用 `tool_use_id` 生成 `agent_thought`；未知类型只记录脱敏类型名并继续。

- [ ] **Step 4: 运行事件矩阵与 import boundary 检查**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/adapters/test_claude_agent_sdk_runtime.py api/tests/unit_tests/core/agent_sdk/test_event_translator.py -q && test "$(rg -l '^from claude_agent_sdk|^import claude_agent_sdk' api --glob '*.py' --glob '!tests/**')" = "api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py"`

Expected: PASS；success/error/`aborted_streaming`/`aborted_tools`/无 Result/未知消息均恰好一个 terminal event。

- [ ] **Step 5: Commit**

```bash
git add api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py api/core/agent_sdk/event_translator.py api/tests/unit_tests/core/agent_sdk/adapters/test_claude_agent_sdk_runtime.py api/tests/unit_tests/core/agent_sdk/test_event_translator.py
git commit -m "feat: adapt claude sdk session runtime"
```

### Task 7: 实现单 reader SessionRunner、Stop drain 与 idle lifecycle

**Files:**

- Create: `api/core/agent_sdk/application/session_runner.py`
- Create: `api/tests/unit_tests/core/agent_sdk/application/test_session_runner.py`

**Interfaces:**

- Consumes: Repository、Streams、Workspace、Credential、Runtime ports；`SessionLease`；Input 使用 XREAD cursor。
- Produces: `SessionRunner.run(lease) -> None`、`request_shutdown() -> None`；严格一条 input loop + 一条 output loop；每个 Event 发布前 reserve output sequence 并复核 generation。

- [ ] **Step 1: 写 mid-turn、Stop、fencing 和 idle 失败测试**

```python
async def test_stop_suppresses_old_output_then_session_continues(runner_harness):
    await runner_harness.enqueue(user_command(sequence=1, text="first"))
    await runner_harness.runtime.emit(partial_text("visible"))
    await runner_harness.enqueue(stop_command(sequence=2))
    await runner_harness.runtime.emit(partial_text("late"))
    await runner_harness.runtime.emit(aborted_result())
    await runner_harness.enqueue(user_command(sequence=3, text="second"))
    await runner_harness.runtime.emit(success_result("done"))

    events = await runner_harness.finish()
    assert "visible" in message_text(events)
    assert "late" not in message_text(events)
    assert terminal_codes(events) == ["agent_stopped", "completed"]
    assert runner_harness.runtime.interrupt_calls == 1
    assert runner_harness.runtime.output_reader_count == 1
```

- [ ] **Step 2: 运行 runner tests 并确认模块缺失**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/application/test_session_runner.py -q`

Expected: FAIL with `ModuleNotFoundError`。

- [ ] **Step 3: 实现 Runner 协调算法**

```python
async def _publish(self, draft: RuntimeEventDraft) -> bool:
    sequence = await self._repository.reserve_output_sequence(
        self._lease.session_id, self._lease.owner_generation
    )
    if sequence is None:
        self._forwarding_enabled = False
        return False
    event = draft.bind(
        session_id=self._lease.session_id,
        owner_generation=self._lease.owner_generation,
        sequence=sequence,
    )
    await self._streams.publish_event(event)
    return True

async def _handle_stop(self) -> None:
    self._forwarding_enabled = False
    await self._runtime.interrupt()
    self._draining_stop = True
```

input loop 每交付一个命令后才以 CAS 推进 PostgreSQL cursor；文件提示固定追加 `\n\nWorkspace files:\n- {workspace_path}`；output loop 是唯一 `messages()` 消费者。Stop drain 到 aborted Result 后发布中性 error、恢复 forwarding；300 秒无输入且无 active run 时 disconnect/release；shutdown 使用同一 graceful timeout。

- [ ] **Step 4: 运行 Runner 全部时序测试**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/application/test_session_runner.py -q`

Expected: PASS；覆盖 mid-turn 不新建 per-turn DB 行、旧 generation 输出丢弃、cursor 仅成功交付后推进、SDK 输入 generator 异常转安全 error、idle/shutdown 均 disconnect 一次。

- [ ] **Step 5: Commit**

```bash
git add api/core/agent_sdk/application/session_runner.py api/tests/unit_tests/core/agent_sdk/application/test_session_runner.py
git commit -m "feat: run persistent agent sdk sessions"
```

### Task 8: 建立 Preview Session command/query API 与 SSE

**Files:**

- Create: `api/core/agent_sdk/application/session_commands.py`
- Create: `api/services/agent_session_service.py`
- Create: `api/controllers/console/agent/preview_sessions.py`
- Modify: `api/controllers/console/agent/chat.py`
- Modify: `api/controllers/console/agent/roster.py`
- Modify: `api/controllers/console/agent/__init__.py`
- Create: `api/tests/unit_tests/core/agent_sdk/application/test_session_commands.py`
- Modify: `api/tests/unit_tests/controllers/console/test_agent_roster_chat.py`
- Create: `api/tests/unit_tests/controllers/console/test_agent_preview_sessions.py`

**Interfaces:**

- Consumes: Task 3/4/5 ports、现有 Console auth、Pydantic `Payload`/`ResponseModel` 规范。
- Produces: `POST /agent/{agent_id}/preview/sessions`、`POST .../{session_id}/messages`、`POST .../{session_id}/stop`、`GET .../{session_id}`、`GET .../{session_id}/events`、`POST .../{session_id}/restart`；Agent detail 新增 `preview_session_id`。

- [ ] **Step 1: 写权限、64KiB、独立 pointer 与 accepted response 失败测试**

```python
def test_preview_message_rejects_utf8_payload_over_64k(client, session_url):
    response = client.post(session_url + "/messages", json={
        "client_message_id": "550e8400-e29b-41d4-a716-446655440000",
        "text": "界" * 21846,
        "file_ids": [],
    })
    assert response.status_code == 413


def test_agent_detail_keeps_build_and_preview_pointers_separate(client, agent):
    payload = client.get(f"/console/api/agent/{agent.id}").json
    assert "debug_conversation_id" in payload
    assert "preview_session_id" in payload
    assert payload["preview_session_id"] != payload["debug_conversation_id"]
```

- [ ] **Step 2: 运行 command/controller tests 并确认路由缺失**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/application/test_session_commands.py api/tests/unit_tests/controllers/console/test_agent_preview_sessions.py api/tests/unit_tests/controllers/console/test_agent_roster_chat.py -q`

Expected: FAIL，Preview Session route 为 404 或新 service import 不存在。

- [ ] **Step 3: 实现用例与 Pydantic surface**

```python
class PreviewMessagePayload(BaseModel):
    client_message_id: UUID
    text: str = ""
    file_ids: list[UUID] = Field(default_factory=list)


class AcceptedMessageResponse(BaseModel):
    session_id: str
    client_message_id: UUID
    input_sequence: int
    stream_url: str


def validate_inline_text(text: str, has_files: bool) -> None:
    if not text and not has_files:
        raise ValueError("message_requires_text_or_file")
    if len(text.encode("utf-8")) > 65536:
        raise InlineTextTooLarge
```

Controller 只做 auth/serialization；service 调用 command use case。所有查询以当前 tenant/owner/agent/app chain 定位，不匹配统一 404。Reader 从 SessionStore 转换 `SessionMessageView` 并与未进入 Transcript 的 Input 合并去重。SSE 从 Event Stream cursor 转发单行 `data: JSON\n\n`，不把 `message_end` 当 Session EOF。将当前 Configure Preview 在 `chat.py` 中对 `AgentAppService.send_message/stop/history` 的调用切到该独立 surface；保留 app-id Chat、Build/Debug 和 Service API 对旧 service 的调用，不改变它们的 URL 或 payload。

- [ ] **Step 4: 运行 API、旧 surface 回归与 schema checks**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/application/test_session_commands.py api/tests/unit_tests/controllers/console/test_agent_preview_sessions.py api/tests/unit_tests/controllers/console/test_agent_roster_chat.py api/tests/unit_tests/services/test_agent_app_service.py -q`

Expected: PASS；跨租户 Session/file 均为 404，空输入 422，UTF-8 超限 413；旧 app-id chat 和 Build/Debug 断言保持原行为。

- [ ] **Step 5: Commit**

```bash
git add api/core/agent_sdk/application/session_commands.py api/services/agent_session_service.py api/controllers/console/agent api/tests/unit_tests/core/agent_sdk/application/test_session_commands.py api/tests/unit_tests/controllers/console
git commit -m "feat: expose preview agent sessions"
```

### Task 9: 组装 agent_worker registry、preflight 与 maintenance/lifecycle

**Files:**

- Modify: `api/core/agent_sdk/worker.py`
- Modify: `api/entrypoints/agent_worker.py`
- Create: `api/core/agent_sdk/application/session_reconciliation.py`
- Create: `api/tasks/agent_session_maintenance.py`
- Modify: `api/extensions/ext_celery.py`
- Modify: `api/tasks/remove_app_and_related_data_task.py`
- Modify: `api/tests/unit_tests/core/agent_sdk/test_worker.py`
- Modify: `api/tests/unit_tests/core/agent_sdk/test_agent_worker_entrypoint.py`
- Create: `api/tests/unit_tests/core/agent_sdk/application/test_session_reconciliation.py`
- Create: `api/tests/unit_tests/tasks/test_agent_session_maintenance.py`
- Modify: `api/tests/unit_tests/tasks/test_remove_app_and_related_data_task.py`

**Interfaces:**

- Consumes: Wakeup Consumer Group、SessionOwner、SessionRunner、配置 max active/tenant active、Dify DB/Redis/Storage/Workspace。
- Produces: `SessionRunnerRegistry.wake(session_id)`、graceful shutdown；preflight（SDK import/version、DB migration、Redis、Storage、Workspace、controlled HOME）；幂等 stale owner/reclaim/stream cleanup；App 删除按 tenant+app 清理 SessionStore/Streams/metadata。

- [ ] **Step 1: 写重复 Wakeup、容量、preflight 和 scoped cleanup 失败测试**

```python
async def test_duplicate_wakeup_creates_one_runner(worker, runner_factory):
    await worker.handle_wakeup("session-1")
    await worker.handle_wakeup("session-1")
    assert runner_factory.created_for("session-1") == 1


async def test_preflight_does_not_spawn_cli(preflight, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("system CLI must not be spawned")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", forbidden)
    result = await preflight.run()
    assert result.sdk_version == "0.2.139"
```

- [ ] **Step 2: 运行 worker/task tests 并确认旧 BRPOP/CLI 行为使测试失败**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/test_worker.py api/tests/unit_tests/core/agent_sdk/test_agent_worker_entrypoint.py api/tests/unit_tests/core/agent_sdk/application/test_session_reconciliation.py api/tests/unit_tests/tasks/test_agent_session_maintenance.py api/tests/unit_tests/tasks/test_remove_app_and_related_data_task.py -q`

Expected: FAIL，旧 worker 调用 `BRPOP` 或 preflight 调用 `claude --version`。

- [ ] **Step 3: 实现 registry、受控 preflight 与短事务 maintenance**

```python
async def handle_wakeup(self, session_id: str) -> None:
    if session_id in self._runners:
        return
    if len(self._runners) >= self._max_active_sessions:
        await self._metrics.capacity_rejected(session_id)
        return
    lease = await self._owner.claim(session_id, self._worker_id)
    if lease is None:
        return
    task = asyncio.create_task(self._runner_factory.create().run(lease))
    self._runners[session_id] = task
    task.add_done_callback(lambda finished: self._runners.pop(session_id, None))
```

preflight 禁止 subprocess，检查 `importlib.metadata.version`、DB schema、Redis ping、Storage 临时对象 roundtrip、Workspace/HOME 权限与 `CLAUDE_CONFIG_DIR=/tmp`。maintenance 只做 CAS/reclaim/cleanup，不调用 SDK或读取 Transcript。App 删除先校验 tenant+app，再删除其 Session Stream/Storage prefix/metadata，不触碰 Workspace 或其他 tenant。

- [ ] **Step 4: 运行 worker、maintenance 与 lifecycle tests**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/test_worker.py api/tests/unit_tests/core/agent_sdk/test_agent_worker_entrypoint.py api/tests/unit_tests/core/agent_sdk/application/test_session_reconciliation.py api/tests/unit_tests/tasks/test_agent_session_maintenance.py api/tests/unit_tests/tasks/test_remove_app_and_related_data_task.py -q`

Expected: PASS；重复 Wakeup 单 Runner、容量受控、shutdown 等待并 disconnect、stale generation 失效、任务可重复执行、跨 tenant 记录不删除。

- [ ] **Step 5: Commit**

```bash
git add api/core/agent_sdk/worker.py api/entrypoints/agent_worker.py api/core/agent_sdk/application/session_reconciliation.py api/tasks/agent_session_maintenance.py api/extensions/ext_celery.py api/tasks/remove_app_and_related_data_task.py api/tests/unit_tests
git commit -m "feat: operate agent session workers"
```

### Task 10: 生成 Console API 类型并实现前端 Session 协议层

**Files:**

- Modify: `packages/contracts/openapi.json`
- Modify: generated files under `web/service/generated/`
- Create: `web/features/agent-v2/agent-detail/configure/components/preview/session-runtime.ts`
- Create: `web/features/agent-v2/agent-detail/configure/components/preview/session-stream-adapter.ts`
- Create: `web/features/agent-v2/agent-detail/configure/components/preview/session-command-state.ts`
- Create: `web/features/agent-v2/agent-detail/configure/components/preview/__tests__/session-stream-adapter.spec.ts`
- Create: `web/features/agent-v2/agent-detail/configure/components/preview/__tests__/session-command-state.spec.ts`

**Interfaces:**

- Consumes: Task 8 OpenAPI/Pydantic response；SSE envelope 字段和 generated `consoleClient`/`consoleQuery`。
- Produces: generated Preview endpoint methods；`SessionMessageView` UI projection；`parseSessionEvent(line) -> SessionStreamEvent | null`；`reduceSessionState(state, event) -> SessionCommandState`。

- [ ] **Step 1: 写 envelope 保留、generation/sequence 去重失败测试**

```ts
it('preserves error location and treats stop as neutral', () => {
  const event = parseSessionEvent('data: {"event":"error","contract_version":"1","session_id":"s1","run_id":"r1","owner_generation":2,"sequence":9,"status":499,"code":"agent_stopped","diagnostic_code":"d1"}')
  expect(event).toMatchObject({
    event: 'error', sessionId: 's1', runId: 'r1', ownerGeneration: 2,
    sequence: 9, code: 'agent_stopped', diagnosticCode: 'd1', neutral: true,
  })
})

it('drops duplicate and stale-generation output', () => {
  const current = state({ ownerGeneration: 3, lastSequence: 8 })
  expect(reduceSessionState(current, messageEvent(2, 9))).toBe(current)
  expect(reduceSessionState(current, messageEvent(3, 8))).toBe(current)
  expect(reduceSessionState(current, messageEvent(3, 9)).lastSequence).toBe(9)
})
```

- [ ] **Step 2: 运行前端 tests 并确认模块缺失**

Run: `cd web && vp test run features/agent-v2/agent-detail/configure/components/preview/__tests__/session-stream-adapter.spec.ts features/agent-v2/agent-detail/configure/components/preview/__tests__/session-command-state.spec.ts`

Expected: FAIL with unresolved modules。

- [ ] **Step 3: 按仓库脚本刷新 OpenAPI/generated client 并实现 parser/reducer**

```ts
export function parseSessionEvent(line: string): SessionStreamEvent | null {
  if (!line.startsWith('data: ')) return null
  const wire = JSON.parse(line.slice(6)) as SessionEventWire
  return {
    ...wire,
    sessionId: wire.session_id,
    sdkSessionId: wire.sdk_session_id,
    runId: wire.run_id,
    ownerGeneration: wire.owner_generation,
    sdkUuid: wire.sdk_uuid,
    diagnosticCode: wire.diagnostic_code,
    neutral: wire.event === 'error' && wire.code === 'agent_stopped',
  }
}
```

使用仓库现有 OpenAPI 导出与 client generation 命令，提交实际生成 diff；不得创建 `preview-session-api.ts` 手写 fetch wrapper。Reducer 在更高 generation 到来时切换 generation 并重置 sequence watermark，同 generation 只接受更大 sequence。

- [ ] **Step 4: 运行协议 tests 和 generated drift check**

Run: `cd web && vp test run features/agent-v2/agent-detail/configure/components/preview/__tests__/session-stream-adapter.spec.ts features/agent-v2/agent-detail/configure/components/preview/__tests__/session-command-state.spec.ts && vp check`

Expected: PASS；TypeScript 无 DTO mirror，parser 保留 error 定位字段，`message_end` 只把当前 run 标为 idle。

- [ ] **Step 5: Commit**

```bash
git add packages/contracts/openapi.json web/service/generated web/features/agent-v2/agent-detail/configure/components/preview/session-runtime.ts web/features/agent-v2/agent-detail/configure/components/preview/session-stream-adapter.ts web/features/agent-v2/agent-detail/configure/components/preview/session-command-state.ts web/features/agent-v2/agent-detail/configure/components/preview/__tests__
git commit -m "feat: add preview session web protocol"
```

### Task 11: 实现 useAgentSession 与 Preview UI 接入

**Files:**

- Create: `web/features/agent-v2/agent-detail/configure/components/preview/hooks/use-agent-session.ts`
- Modify: `web/features/agent-v2/agent-detail/configure/components/preview/chat-history.ts`
- Modify: `web/features/agent-v2/agent-detail/configure/components/preview/chat-runtime.tsx`
- Modify: `web/features/agent-v2/agent-detail/configure/components/preview/chat-conversation.tsx`
- Modify: `web/features/agent-v2/agent-detail/configure/components/preview/chat-error.ts`
- Modify: `web/features/agent-v2/agent-detail/configure/components/composer-session.tsx`
- Create: `web/features/agent-v2/agent-detail/configure/components/preview/__tests__/use-agent-session.spec.tsx`
- Create: `web/features/agent-v2/agent-detail/configure/components/preview/__tests__/chat-history.spec.ts`
- Modify: `web/features/agent-v2/agent-detail/configure/components/preview/__tests__/chat.spec.tsx`
- Create: `web/features/agent-v2/agent-detail/configure/components/preview/__tests__/composer-session.spec.tsx`

**Interfaces:**

- Consumes: generated endpoints、Task 10 parser/reducer、现有 `/files/upload`、`preview_session_id`。
- Produces: `useAgentSession({agentId, sessionId})` 返回 `messages, pendingInputs, isRunning, sendMessage, stop, restart, refresh`；输入生成期间仍可发送；刷新恢复 `SessionMessageView`；Build scope 继续使用 `debug_conversation_id`。

- [ ] **Step 1: 写刷新、mid-turn、Stop、UTF-8 与 pointer 分离失败测试**

```tsx
it('keeps composer enabled and sends mid-turn input with a UUID', async () => {
  const { result } = renderHook(() => useAgentSession({ agentId: 'a1', sessionId: 's1' }), { wrapper })
  act(() => result.current.onEvent(messageEvent({ runId: 'r1', answer: 'working' })))
  expect(result.current.isRunning).toBe(true)
  expect(result.current.canSend).toBe(true)
  await act(() => result.current.sendMessage({ text: 'continue', fileIds: [] }))
  expect(consoleClient.agent.byAgentId.preview.sessions.bySessionId.messages.post)
    .toHaveBeenCalledWith(expect.objectContaining({ client_message_id: expect.any(String), text: 'continue' }))
})

it('counts UTF-8 bytes rather than characters', () => {
  expect(validatePreviewText('界'.repeat(21846))).toEqual({ valid: false, reason: 'too_large' })
})
```

- [ ] **Step 2: 运行 Preview tests 并确认 hook/UI 仍走 useChat**

Run: `cd web && vp test run features/agent-v2/agent-detail/configure/components/preview/__tests__/use-agent-session.spec.tsx features/agent-v2/agent-detail/configure/components/preview/__tests__/chat-history.spec.ts features/agent-v2/agent-detail/configure/components/preview/__tests__/chat.spec.tsx features/agent-v2/agent-detail/configure/components/preview/__tests__/composer-session.spec.tsx`

Expected: FAIL，hook 不存在或 Stop 仍调用旧 `chatMessages.byTaskId.stop`。

- [ ] **Step 3: 实现 hook、history mapper 与 UI wiring**

```ts
const sendMessage = useCallback(async ({ text, fileIds }: SendInput) => {
  const clientMessageId = crypto.randomUUID()
  dispatch({ type: 'input-pending', clientMessageId, text, fileIds })
  await consoleClient.agent.byAgentId.preview.sessions.bySessionId.messages.post({
    params: { agentId, sessionId },
    body: { client_message_id: clientMessageId, text, file_ids: fileIds },
  })
}, [agentId, sessionId])

const stop = useCallback(async () => {
  await consoleClient.agent.byAgentId.preview.sessions.bySessionId.stop.post({
    params: { agentId, sessionId },
    body: { client_message_id: crypto.randomUUID() },
  })
}, [agentId, sessionId])
```

hook 只复用通用 Chat view，不调用 `useChat`。`chat-history.ts` 接受 `SessionMessageView[]`；普通 error 保存 sessionId/runId/diagnosticCode；`agent_stopped` 保留已显示文本且不 toast。`composer-session.tsx` 初始化 `{build: debug_conversation_id, preview: preview_session_id}`；Restart 更新 preview pointer，不改 build pointer。

- [ ] **Step 4: 运行 Preview 回归和静态检查**

Run: `cd web && vp test run features/agent-v2/agent-detail/configure/components/preview && vp check`

Expected: PASS；生成中 composer 可用、文件先经既有 upload、刷新不依赖 Message 表、Stop 后同 Session 可继续、Build mode tests 不变。

- [ ] **Step 5: Commit**

```bash
git add web/features/agent-v2/agent-detail/configure/components/preview web/features/agent-v2/agent-detail/configure/components/composer-session.tsx
git commit -m "feat: connect preview ui to agent sessions"
```

### Task 12: 完成 Docker/配置、真实 E2E 与发布验收门禁

**Files:**

- Modify: `api/Dockerfile`
- Modify: `docker/docker-compose.yaml`
- Modify: `docker/.env.example`
- Modify: `docker/entrypoint.sh`
- Create: `e2e/features/agent-v2/preview_session_runtime.feature`
- Create: `e2e/step_definitions/agent-v2/preview-session-runtime.ts`
- Create: `docs/action/需求开发/08-测试验收/claude-agent-sdk-client-migration.md`

**Interfaces:**

- Consumes: 完整 Preview Runtime；配置默认 idle=300、worker max=10、tenant max=3、heartbeat=30、stale=90、inline bytes=65536、event maxlen=5000、event TTL=600、reconcile=60；受控 HOME。
- Produces: 可部署 `MODE=agent_worker`、共享 Storage mount、`@agent-v2 and @preview-runtime` 可执行场景、单/双 Worker 验收证据和 feature flag 发布/回滚检查表。

- [ ] **Step 1: 写可执行 Cucumber 场景和容器环境断言**

```gherkin
@agent-v2 @preview-runtime @agent-backend-runtime
Feature: Agent Preview persistent session runtime
  Scenario: Continue the same session after refresh and stop
    Given an Agent V2 preview with the SDK session runtime enabled
    When I send "inspect the workspace"
    And I refresh the preview after the response completes
    Then the previous response is restored from the session reader
    When I send "start a longer answer"
    And I stop the current preview run
    Then the stopped run keeps its visible text without an error toast
    When I send "continue in the same session"
    Then the preview completes in the same AgentForge session
```

容器检查脚本断言 `HOME=$AGENT_RUNTIME_HOME`、`CLAUDE_CONFIG_DIR=/tmp`、agent_worker 无全局 `ANTHROPIC_API_KEY`，api/agent_worker 共享 Dify Storage 配置。

- [ ] **Step 2: 运行 compose config 与 E2E dry discovery，确认配置/steps 缺失**

Run: `docker compose -f docker/docker-compose.yaml config >/tmp/agent-session-compose.yaml && pnpm -C e2e e2e -- --tags "@agent-v2 and @preview-runtime" --dry-run`

Expected: FAIL，缺少新 step definition 或受控 runtime 配置；不得通过添加 skip 标签修复。

- [ ] **Step 3: 完成容器配置、steps 与验收文档**

```yaml
# agent_worker environment/compose values
AGENT_SESSION_IDLE_SECONDS: ${AGENT_SESSION_IDLE_SECONDS:-300}
AGENT_WORKER_MAX_ACTIVE_SESSIONS: ${AGENT_WORKER_MAX_ACTIVE_SESSIONS:-10}
AGENT_TENANT_MAX_ACTIVE_SESSIONS: ${AGENT_TENANT_MAX_ACTIVE_SESSIONS:-3}
AGENT_SESSION_OWNER_HEARTBEAT_SECONDS: ${AGENT_SESSION_OWNER_HEARTBEAT_SECONDS:-30}
AGENT_SESSION_OWNER_STALE_SECONDS: ${AGENT_SESSION_OWNER_STALE_SECONDS:-90}
AGENT_SESSION_INLINE_TEXT_MAX_BYTES: ${AGENT_SESSION_INLINE_TEXT_MAX_BYTES:-65536}
AGENT_RUNTIME_HOME: ${AGENT_RUNTIME_HOME:-/app/api/runtime-home}
CLAUDE_CONFIG_DIR: /tmp
```

E2E steps 使用 UI 可见行为验证多轮、刷新、mid-turn、Stop、文件 workspace_path、配置更新在 Session 重开后生效；另用 API setup 创建 tenant A/B，证明跨租户 ID 返回 404。验收文档记录命令、环境、SDK/runtime 版本、单/双 Worker、crash/reclaim、Storage resume 和资源回收结果，不记录正文或 secret。

- [ ] **Step 4: 在目标环境运行发布门禁**

Run: `E2E_START_AGENT_BACKEND=1 pnpm -C e2e e2e -- --tags "@agent-v2 and @preview-runtime"`

Expected: PASS；并完成 Task 1 Probe、单 Worker、双 Worker、容器重建恢复、Worker crash/reclaim、Local/OpenDAL 与生产 Shared Storage 各项。若环境不可用，本任务不得标记完成，验收文档明确保留失败命令和原因。

- [ ] **Step 5: Commit**

```bash
git add api/Dockerfile docker/docker-compose.yaml docker/.env.example docker/entrypoint.sh e2e/features/agent-v2/preview_session_runtime.feature e2e/step_definitions/agent-v2/preview-session-runtime.ts docs/action/需求开发/08-测试验收/claude-agent-sdk-client-migration.md
git commit -m "test: gate preview session runtime release"
```

### Task 13: 在真实验收后清理 Preview 的旧 CLI 引用并完成回归

**Files:**

- Modify: `api/core/agent_sdk/adapter.py`（仅在无非 Preview 调用时删除文件，否则保留旧 surface 所需实现）
- Modify: `api/core/agent_sdk/types.py`
- Modify: `api/core/agent_sdk/credentials.py`
- Modify: `api/tests/unit_tests/core/agent_sdk/test_adapter.py`（仅随 `adapter.py` 一并删除）
- Modify: `api/tests/unit_tests/core/agent_sdk/test_credentials.py`
- Modify: `api/tests/unit_tests/services/test_agent_app_service.py`
- Modify: `api/Dockerfile`
- Modify: `docker/docker-compose.yaml`
- Modify: `docker/.env.example`

**Interfaces:**

- Consumes: Task 1 Probe 全绿、Task 12 真实 Preview E2E 全绿、确认 Console Build/Debug/app-id Chat/Service API 不 import `ClaudeAdapter`。
- Produces: Preview 调用链无 `TaskPayload`、`CLAUDE_CLI_PATH`、全局 `ANTHROPIC_API_KEY`、`claude --version`、自管 subprocess/stream-json；非 Preview 旧 surface 如仍依赖旧 adapter 则原样保留并通过回归。

- [ ] **Step 1: 写禁止旧 Preview 依赖的 architecture test**

```python
def test_preview_runtime_has_no_cli_or_task_payload_dependency():
    preview_sources = read_sources(
        "api/core/agent_sdk/application",
        "api/core/agent_sdk/adapters",
        "api/controllers/console/agent/preview_sessions.py",
    )
    forbidden = ("ClaudeAdapter", "TaskPayload", "CLAUDE_CLI_PATH", "stream-json", "create_subprocess_exec")
    for token in forbidden:
        assert token not in preview_sources
```

- [ ] **Step 2: 运行 architecture 与完整相关回归，确认旧符号仍存在**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk api/tests/unit_tests/controllers/console/test_agent_preview_sessions.py api/tests/unit_tests/controllers/console/test_agent_roster_chat.py api/tests/unit_tests/services/test_agent_app_service.py -q`

Expected: FAIL，仅 architecture test 报告旧 Preview CLI/TaskPayload 符号；功能测试保持通过。

- [ ] **Step 3: 删除已证实无调用的旧实现和镜像配置**

先运行 `rg -n 'ClaudeAdapter|TaskPayload|CLAUDE_CLI_PATH|agent_tasks|stream-json' api docker web e2e`，逐项确认引用归属。移除 Preview 调用链中的旧符号、`types.py` 中已无任何调用的 `TaskPayload`、agent_worker 的全局 credential fallback 和 CLI preflight；仅在 Task 1 容器 Probe 证明 bundled runtime 独立，且所有非 Preview surface 都不需要该安装时，才删除 compose `CLAUDE_CLI_PATH`、全局 key 和全局 npm Claude CLI。若旧 app-id Chat/Service API 仍真实依赖 `ClaudeAdapter`、`TaskPayload` 或 CLI 镜像资产，则保留对应文件、测试和镜像配置，只用 architecture test 证明 Preview 不再引用它们，直到独立迁移计划覆盖。

- [ ] **Step 4: 运行全套 targeted checks 与最终引用扫描**

Run: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk api/tests/unit_tests/controllers/console/test_agent_preview_sessions.py api/tests/unit_tests/controllers/console/test_agent_roster_chat.py api/tests/unit_tests/services/test_agent_app_service.py api/tests/unit_tests/tasks/test_remove_app_and_related_data_task.py -q && uv run --project api ruff check api/core/agent_sdk api/controllers/console/agent/preview_sessions.py api/entrypoints/agent_worker.py && rg -n 'CLAUDE_CLI_PATH|stream-json|claude --version' api/core/agent_sdk api/entrypoints/agent_worker.py docker`

Expected: tests/ruff PASS；最终 `rg` 无 Preview/worker/compose 命中。随后再次运行 Task 12 的 `@preview-runtime` E2E，结果 PASS。

- [ ] **Step 5: Commit**

```bash
git add -A api/core/agent_sdk api/entrypoints/agent_worker.py api/tests/unit_tests/core/agent_sdk api/Dockerfile docker/docker-compose.yaml docker/.env.example
git commit -m "refactor: remove legacy preview cli runtime"
```

## Final Verification Matrix

- [ ] Backend unit: `uv run --project api pytest api/tests/unit_tests/core/agent_sdk api/tests/unit_tests/controllers/console/test_agent_preview_sessions.py api/tests/unit_tests/controllers/console/test_agent_roster_chat.py api/tests/unit_tests/services/test_agent_app_service.py api/tests/unit_tests/tasks/test_agent_session_maintenance.py api/tests/unit_tests/tasks/test_remove_app_and_related_data_task.py -q`
- [ ] Backend static: `uv run --project api ruff check api/core/agent_sdk api/services/agent_session_service.py api/controllers/console/agent/preview_sessions.py api/entrypoints/agent_worker.py api/tasks/agent_session_maintenance.py`
- [ ] Migration: `uv run --project api flask db heads` 显示单 head；升级/降级由 CI 数据库矩阵验证。
- [ ] Frontend: `cd web && vp test run features/agent-v2/agent-detail/configure/components/preview && vp check`
- [ ] SDK contract: `uv run --project api pytest api/tests/integration_tests/agent_sdk/test_sdk_contract_probe.py -m agent_sdk_contract -q`
- [ ] Browser: `E2E_START_AGENT_BACKEND=1 pnpm -C e2e e2e -- --tags "@agent-v2 and @preview-runtime"`
- [ ] Security: tenant A/B、owner/agent/app chain、file path traversal、无全局 key、受控 HOME、日志脱敏均有自动断言。
- [ ] Resilience: 双 Worker owner fencing、crash/reclaim、idle/shutdown、Stop drain、Storage resume 和 container restart 全绿。

## Spec Coverage

- 数据模型、无 per-turn DB、SDK ID/project key、CAS/cursor：Task 2～3。
- Redis Wakeup/Input/Event、原子写、XREAD/MAXLEN：Task 4。
- Shared SessionStore、Workspace、文件、凭证与多租户：Task 5。
- SDK Options、工具限制、Streaming Input、事件翻译与 Stop：Task 1、6～7。
- Preview HTTP/SSE、刷新 reader、Restart 和兼容字段：Task 8。
- Worker registry、heartbeat/reclaim、maintenance、App lifecycle：Task 9。
- generated client、SessionMessageView、SSE envelope、useAgentSession、UI：Task 10～11。
- Docker、受控 HOME、真实单/双 Worker、发布/回滚验收：Task 12。
- 旧 CLI/TaskPayload/全局 fallback 的条件式最终删除：Task 13。
- Build/Debug、app-id Chat、Service API 回归保护：Task 8、11、13。

## Open Questions

无。Pressure Test 的 G-1～G-16 均已闭合；G-1、G-2、G-7、G-8、G-10、G-11 的实现前提由 Task 1 Contract Probe 冻结，不作为重新讨论设计决策的入口。
