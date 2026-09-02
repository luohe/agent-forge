# Agent SDK MVP Implementation Plan

> 状态: 已废弃 | 日期: 2026-09-02
>
> **本文档属 agent-sdk-mvp 旧方案（Claude session 走数据库 + 全局 Worker + CLI subprocess），已于 2026-09-02 整族废弃归档。** 设计方向已被 app-runtime 容器化方案取代；但对应旧运行时代码（`api/core/agent_sdk/worker.py`、`adapter.py`、`event_translator.py` 等）仍部分存在于仓库且仍是主聊天链路，退役见活跃需求 [remove-legacy-agent-runtime](../../01-需求池/remove-legacy-agent-runtime.md)。取代方案见活跃目录 `04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md`，本族索引见 [README](./README.md)。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 落地最小可用的 Claude Agent 会话链路：用户创建 Agent App，发送消息，Agent Worker 调用 Claude CLI 执行，并通过 SSE 返回结果。

**Architecture:** 后端使用 Flask Controller + `AgentAppService` 投递 Redis task，独立 `agent_worker` asyncio 进程消费 task 并管理 Claude CLI subprocess。执行域新增 `api/core/agent_sdk/`，事件通过 Redis Streams 协议写回，Flask 复用现有 `stream_topic_events()` 对外输出 SSE。

**Tech Stack:** Python 3.12、Flask、SQLAlchemy、Pydantic v2、Redis List/Streams、asyncio subprocess、Claude Code CLI、Next.js/React、generated `consoleQuery`/`consoleClient`、Vitest/React Testing Library、pytest。

## Global Constraints

- 需求简称固定为 `agent-sdk-mvp`，任务拆解文档位于 `docs/action/需求开发/07-任务拆解与排期/agent-sdk-mvp.md`。
- 实现前必须读取并遵守最近 scoped `AGENTS.md`：仓库根、`api/AGENTS.md`、`web/AGENTS.md`、`web/features/agent-v2/AGENTS.md`。
- 后端命令从仓库根目录运行；直接 Python 命令使用 `uv run --project api <command>`。
- 后端 integration tests 默认 CI-owned，本计划优先使用 unit tests；需要 Docker/服务的验证只作为人工验收命令列出。
- 涉及租户、权限、session、文件、知识库、插件、MCP、Agent runtime 时，优先检查多租户边界和安全影响。
- 涉及 Claude Agent SDK API 细节时，先读 `.claude/source/claude-agent-sdk/python-sdk-index.md`，再读 `.claude/source/claude-agent-sdk/python-sdk-cheatsheet.md`；只有需要精确行为时才读取 `docs/action/API文档/python.md` 片段。
- MVP 不包含：子代理编排、MCP Server 管理界面、知识库集成、Skills/Rules/Memory、Agent Teams、定时调度、Webhook Trigger、文件上传/下载工具、代码执行 Sandbox 工具。
- Claude CLI 路径从 `CLAUDE_CLI_PATH` 读取，默认 fallback 到 PATH 中的 `claude`。
- subprocess 停止策略：SIGTERM，等待 5 秒，仍未退出则 SIGKILL。
- Worker 优雅停止策略：收到 SIGTERM 后停止接收新任务，等待在飞 task 完成，最多 `AGENT_WORKER_GRACEFUL_TIMEOUT=60` 秒，超时后取消残余任务并终止子进程。
- Agent 事件通道使用 Redis Streams，Stream key 逻辑 topic 为 `agent:{task_id}`，底层 Redis key 与 `StreamsTopic` 保持一致，即 `stream:agent:{task_id}` 经 `serialize_redis_name()` 序列化后写入。
- Worker 端不直接调用同步 `BroadcastChannel` 对象；使用 `redis.asyncio` 执行 `XADD` 写入同一 Stream 格式 `{b"data": payload}`。
- Stream TTL 为 600 秒；Worker 每次写事件后设置 `EXPIRE 600`。
- Flask SSE 订阅必须在 task 投递前建立，使用 `stream_topic_events(..., on_subscribe=...)` 消除首包竞态；同时本计划保留 Redis Stream 10 分钟回放窗口用于后续重连增强。
- SSE 终止事件固定为 `message_end` 和 `error`，Controller 调用 `stream_topic_events(..., terminal_events=["message_end", "error"])`。
- 工具调用持久化复用 `message_agent_thoughts` 表，每个 tool call 一行。
- `tool_result.observation` 在 SSE 推送和 DB 持久化前都截断到 32KB，末尾附 `...[truncated]`。
- `Message.message_metadata` 只存 usage 等小型元数据，不塞工具输出大对象。
- 多轮对话 session resume 由 Service 层查询 `AgentRuntimeSession(conversation_id=x, status=ACTIVE)`，取 `backend_run_id` 作为 `resume_session_id`；前端不感知 SDK session 概念。
- `ANTHROPIC_API_KEY` 不得进入 Redis TaskPayload；Worker 运行时优先从 Dify model provider 凭证体系读取 tenant 的 Anthropic key，缺失时 fallback 到环境变量 `ANTHROPIC_API_KEY`。
- 工作空间根目录为 `/data/workspaces`，单 App 目录为 `/data/workspaces/{app_id}`；App ID 必须是 UUID，禁止路径穿越字符。
- 生产环境不得允许 `permission_mode="bypassPermissions"`。
- POC 并发目标小于 10 人；默认 `AGENT_WORKER_CONCURRENCY=10`。
- 同一 Conversation 同时最多 1 个 in-flight task，冲突返回 409。
- O-2：`tool_call.tool_input` 的实际 CLI 输出形态必须在 M1 用 fixture 实测；接口契约当前按 object 输出，若 CLI 返回 JSON 字符串，Translator 负责解析为 object。
- O-3：`message_end.metadata.retriever_resources` 在 MVP 中返回空数组；知识库工具接入后再补充真实格式。
- Pressure test 结论：backend、data、infra 全端可实现；B.2 假设为“无”。

---

## 关联文档

- 总体规划: [roadmap](../../00-总体规划/roadmap.md)
- PRD: [agent-sdk-mvp](./02-PRD-agent-sdk-mvp.md)
- TRD: [agent-sdk-mvp](./03-TRD-agent-sdk-mvp.md)
- 压测结果: [agent-sdk-mvp-pressure-test](./03-TRD-agent-sdk-mvp-pressure-test.md)
- 代码架构设计: [agent-sdk-mvp-codebase-design](./04-agent-sdk-mvp-codebase-design.md)
- 领域模型: [agent-sdk-mvp-domain-model](./04-agent-sdk-mvp-domain-model.md)
- 接口契约: [agent-session-api](./05-agent-session-api.md)
- 架构决策: [agent-sdk-mvp-architecture-decisions](./10-agent-sdk-mvp-architecture-decisions.md)
- 异步执行层决策: [agent-sdk-mvp-async-worker-tech](./10-agent-sdk-mvp-async-worker-tech.md)
- 凭证管理决策: [agent-sdk-mvp-credential-management](./10-agent-sdk-mvp-credential-management.md)

## File Structure

### 新增后端文件

- `api/core/agent_sdk/__init__.py` — 执行域公共导出，保持薄入口。
- `api/core/agent_sdk/types.py` — Pydantic 值对象：`SdkExecutionConfig`、`AgentEvent`、`TranslatedEvent`、`TokenUsage`、`TaskPayload`。
- `api/core/agent_sdk/exceptions.py` — 执行域异常层次，避免 Controller/Worker 用字符串判断错误。
- `api/core/agent_sdk/workspace.py` — 工作空间路径校验、创建默认 `CLAUDE.md`、延迟清理入口。
- `api/core/agent_sdk/event_translator.py` — SDK normalized event 到 SSE event、Message answer、usage、Agent Thought 记录的纯函数转换。
- `api/core/agent_sdk/adapter.py` — Claude CLI subprocess async 封装，负责 CLI 参数、stdout JSONL 解析、idle timeout、SIGTERM/SIGKILL。
- `api/core/agent_sdk/credentials.py` — Anthropic 凭证解析，优先 ProviderManager，fallback 环境变量。
- `api/core/agent_sdk/worker.py` — Redis task 消费、并发控制、stop 轮询、事件写回、DB 持久化、heartbeat、graceful shutdown。
- `api/entrypoints/agent_worker.py` — 独立进程入口，最小初始化 DB/Redis/preflight，不导入 gevent/celery entrypoint。
- `api/services/agent_app_service.py` — Agent App chat 用例：send、stop、conversation list、message list、delete conversation。
- `api/controllers/console/agent_app/__init__.py` — Console Agent App API 路由注册。
- `api/controllers/console/agent_app/chat.py` — Console chat/stop/conversation/message endpoints。
- `api/controllers/service_api/agent/__init__.py` — Service API Agent 路由注册。
- `api/controllers/service_api/agent/chat.py` — Service API chat/stop/conversation/message endpoints。

### 修改后端文件

- `api/models/agent_config_entities.py` — 新增 `AgentSoulSdkConfig`，并在 `AgentSoulConfig` 增加 `sdk` 字段与 `bypassPermissions` 校验。
- `api/services/app_service.py` — `AppMode.AGENT` 创建时创建 bound `Agent`、初始 `AgentConfigSnapshot`、工作空间；移除当前 placeholder pass。
- `api/controllers/console/app/app.py` — `CreateAppPayload.mode` 和 `ALLOW_CREATE_APP_MODES` 加入 `agent`。
- `api/controllers/console/__init__.py` — import `controllers.console.agent_app.chat`，确保路由装饰器执行。
- `api/controllers/service_api/__init__.py` — import `controllers.service_api.agent.chat`，确保路由装饰器执行。
- `api/docker/entrypoint.sh` — 增加 `MODE=agent_worker` 分支。
- `docker/docker-compose-template.yaml` — 增加 `agent_worker` service 和 `/data/workspaces` bind mount；随后按项目生成流程同步 `docker/docker-compose.yaml`。
- `api/Dockerfile` — 安装 Node.js/npm 与 `@anthropic-ai/claude-code` CLI，或在已有 Node 层复用安装路径。

### 新增后端测试文件

- `api/tests/unit_tests/core/agent_sdk/test_types.py`
- `api/tests/unit_tests/core/agent_sdk/test_workspace.py`
- `api/tests/unit_tests/core/agent_sdk/test_event_translator.py`
- `api/tests/unit_tests/core/agent_sdk/test_adapter.py`
- `api/tests/unit_tests/core/agent_sdk/test_credentials.py`
- `api/tests/unit_tests/core/agent_sdk/test_worker.py`
- `api/tests/unit_tests/services/test_agent_app_service.py`
- `api/tests/unit_tests/controllers/console/test_agent_app_chat.py`
- `api/tests/unit_tests/controllers/service_api/test_agent_chat.py`
- `api/tests/unit_tests/services/test_app_service_agent_creation.py`

### 修改前端文件

- `web/types/app.ts` — `AppModes` 加入 `AppModeEnum.AGENT`，确保筛选和类型选择能识别新 Agent App。
- `web/app/components/app/create-app-modal/index.tsx` — 在“创建空白应用”弹窗增加 Agent 类型卡片，点击后提交 `mode: AppModeEnum.AGENT`。
- `web/i18n/en-US/app.json` 及所有支持 locale 的 `app.json` — 增加 Agent 新类型名称和短描述文案。
- `web/utils/app-redirection.ts` — 已有 `AppModeEnum.AGENT` 重定向逻辑，任务中补测试验证 `bound_agent_id` 情况。

### 新增/修改前端测试文件

- `web/app/components/app/create-app-modal/__tests__/index.spec.tsx` — 增加 Agent 卡片渲染、提交 payload、重定向断言。
- `web/utils/app-redirection.spec.ts` — 覆盖 `AppModeEnum.AGENT` 到 `/agents/{bound_agent_id}/configure` 与 fallback `/agents`。

---

### Task 1: SDK Config、类型和值对象基座

**Files:**

- Modify: `api/models/agent_config_entities.py:777-813`
- Create: `api/core/agent_sdk/__init__.py`
- Create: `api/core/agent_sdk/types.py`
- Create: `api/core/agent_sdk/exceptions.py`
- Test: `api/tests/unit_tests/core/agent_sdk/test_types.py`

**Interfaces:**

- Produces: `AgentSoulSdkConfig(max_turns: int, max_budget_tokens: int | None, effort: Literal["low", "medium", "high"], permission_mode: Literal["default", "plan", "acceptEdits"], allowed_tools: list[str], disallowed_tools: list[str])`
- Produces: `AgentSoulConfig.sdk: AgentSoulSdkConfig`
- Produces: `SdkExecutionConfig`, `AgentEvent`, `TranslatedEvent`, `TokenUsage`, `TaskPayload`
- Produces: `AgentSDKError`, `AdapterStartError`, `AdapterProcessError`, `AdapterTimeoutError`, `WorkspacePathError`, `CredentialNotFoundError`
- Consumes: Existing Pydantic v2 style in `api/models/agent_config_entities.py`

- [ ] **Step 1: Write failing tests for SDK config defaults and forbidden permission mode**

```python
# api/tests/unit_tests/core/agent_sdk/test_types.py
import pytest
from pydantic import ValidationError

from core.agent_sdk.types import TaskPayload, TokenUsage
from models.agent_config_entities import AgentSoulConfig, AgentSoulSdkConfig


def test_agent_soul_config_adds_default_sdk_config() -> None:
    config = AgentSoulConfig.model_validate({})

    assert config.sdk.max_turns == 200
    assert config.sdk.max_budget_tokens is None
    assert config.sdk.effort == "high"
    assert config.sdk.permission_mode == "default"
    assert config.sdk.allowed_tools == []
    assert config.sdk.disallowed_tools == []


def test_agent_soul_sdk_config_rejects_bypass_permissions() -> None:
    with pytest.raises(ValidationError, match="bypassPermissions"):
        AgentSoulSdkConfig.model_validate({"permission_mode": "bypassPermissions"})


def test_task_payload_forbids_plaintext_api_key() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        TaskPayload.model_validate(
            {
                "task_id": "task-1",
                "app_id": "app-1",
                "agent_id": "agent-1",
                "config_snapshot_id": "snapshot-1",
                "conversation_id": "conversation-1",
                "message_id": "message-1",
                "query": "hello",
                "tenant_id": "tenant-1",
                "user_id": "user-1",
                "user_type": "account",
                "invoke_from": "web_app",
                "created_at": 1723536000,
                "api_key": "sk-leaked",
            }
        )


def test_token_usage_total_defaults_to_sum_when_missing() -> None:
    usage = TokenUsage(input_tokens=3, output_tokens=5)

    assert usage.total_tokens == 8
```

- [ ] **Step 2: Run tests and verify they fail because types do not exist**

Run: `uv run --project api --dev pytest api/tests/unit_tests/core/agent_sdk/test_types.py -v`

Expected: FAIL with `ModuleNotFoundError: No module named 'core.agent_sdk'` or `AttributeError: 'AgentSoulConfig' object has no attribute 'sdk'`.

- [ ] **Step 3: Create exceptions module**

```python
# api/core/agent_sdk/exceptions.py
class AgentSDKError(Exception):
    """Base exception for Agent SDK execution modules."""


class AdapterError(AgentSDKError):
    """Base exception for Claude CLI adapter failures."""


class AdapterStartError(AdapterError):
    """Claude CLI could not be started."""


class AdapterProcessError(AdapterError):
    """Claude CLI exited with an unsuccessful status."""


class AdapterTimeoutError(AdapterError):
    """Claude CLI produced no output within the configured idle timeout."""


class WorkspaceError(AgentSDKError):
    """Base exception for workspace failures."""


class WorkspacePathError(WorkspaceError):
    """Workspace path input is invalid."""


class CredentialError(AgentSDKError):
    """Base exception for credential lookup failures."""


class CredentialNotFoundError(CredentialError):
    """No Anthropic credential is available for the tenant or environment."""
```

- [ ] **Step 4: Create type models**

```python
# api/core/agent_sdk/types.py
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class TokenUsage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0

    @model_validator(mode="after")
    def fill_total_tokens(self) -> TokenUsage:
        if self.total_tokens == 0 and (self.input_tokens or self.output_tokens):
            self.total_tokens = self.input_tokens + self.output_tokens
        return self


class SdkExecutionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str
    system_prompt: str = ""
    max_turns: int = 200
    max_budget_tokens: int | None = None
    effort: Literal["low", "medium", "high"] = "high"
    permission_mode: Literal["default", "plan", "acceptEdits"] = "default"
    allowed_tools: list[str] = Field(default_factory=list)
    disallowed_tools: list[str] = Field(default_factory=list)
    api_key: str
    idle_timeout_seconds: int = 300


class AgentEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["assistant_message", "tool_use", "tool_result", "thinking", "error", "session_end"]
    data: dict[str, Any] = Field(default_factory=dict)


class TranslatedEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event: Literal["message", "tool_call", "tool_result", "reasoning_chunk", "error", "message_end"]
    data: dict[str, Any] = Field(default_factory=dict)


class TaskPayload(BaseModel):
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
    invoke_from: Literal["web_app", "service_api"]
    created_at: int
```

- [ ] **Step 5: Export public types**

```python
# api/core/agent_sdk/__init__.py
from core.agent_sdk.types import AgentEvent, SdkExecutionConfig, TaskPayload, TokenUsage, TranslatedEvent

__all__ = [
    "AgentEvent",
    "SdkExecutionConfig",
    "TaskPayload",
    "TokenUsage",
    "TranslatedEvent",
]
```

- [ ] **Step 6: Add AgentSoulSdkConfig to existing config entities**

Insert before `class AgentSoulConfig` in `api/models/agent_config_entities.py`:

```python
class AgentSoulSdkConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_turns: int = Field(default=200, ge=1, le=1000)
    max_budget_tokens: int | None = Field(default=None, ge=1)
    effort: Literal["low", "medium", "high"] = "high"
    permission_mode: Literal["default", "plan", "acceptEdits"] = "default"
    allowed_tools: list[str] = Field(default_factory=list)
    disallowed_tools: list[str] = Field(default_factory=list)
```

Then add this field to `AgentSoulConfig`:

```python
sdk: AgentSoulSdkConfig = Field(default_factory=AgentSoulSdkConfig)
```

- [ ] **Step 7: Run tests and verify they pass**

Run: `uv run --project api --dev pytest api/tests/unit_tests/core/agent_sdk/test_types.py -v`

Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add api/models/agent_config_entities.py api/core/agent_sdk api/tests/unit_tests/core/agent_sdk/test_types.py
git commit -m "feat: add agent sdk execution types"
```

---

### Task 2: Workspace 安全边界

**Files:**

- Create: `api/core/agent_sdk/workspace.py`
- Test: `api/tests/unit_tests/core/agent_sdk/test_workspace.py`

**Interfaces:**

- Consumes: `WorkspacePathError` from Task 1
- Produces: `WORKSPACE_ROOT: Path`
- Produces: `ensure_workspace(app_id: str, *, root: Path = WORKSPACE_ROOT) -> Path`
- Produces: `cleanup_workspace(app_id: str, *, root: Path = WORKSPACE_ROOT) -> None`

- [ ] **Step 1: Write failing workspace tests**

```python
# api/tests/unit_tests/core/agent_sdk/test_workspace.py
from pathlib import Path

import pytest

from core.agent_sdk.exceptions import WorkspacePathError
from core.agent_sdk.workspace import cleanup_workspace, ensure_workspace

VALID_APP_ID = "550e8400-e29b-41d4-a716-446655440000"


def test_ensure_workspace_creates_app_directory_and_claude_md(tmp_path: Path) -> None:
    workspace = ensure_workspace(VALID_APP_ID, root=tmp_path)

    assert workspace == tmp_path / VALID_APP_ID
    assert workspace.is_dir()
    assert (workspace / "CLAUDE.md").read_text() == "# Agent Workspace\n\nThis directory is owned by one Agent App.\n"


def test_ensure_workspace_is_idempotent(tmp_path: Path) -> None:
    workspace = ensure_workspace(VALID_APP_ID, root=tmp_path)
    (workspace / "notes.txt").write_text("keep me")

    second_workspace = ensure_workspace(VALID_APP_ID, root=tmp_path)

    assert second_workspace == workspace
    assert (workspace / "notes.txt").read_text() == "keep me"


@pytest.mark.parametrize("app_id", ["../escape", "abc/def", "abc\\def", "not-a-uuid"])
def test_ensure_workspace_rejects_path_traversal(app_id: str, tmp_path: Path) -> None:
    with pytest.raises(WorkspacePathError):
        ensure_workspace(app_id, root=tmp_path)


def test_cleanup_workspace_removes_only_valid_app_directory(tmp_path: Path) -> None:
    workspace = ensure_workspace(VALID_APP_ID, root=tmp_path)
    (workspace / "output.txt").write_text("done")

    cleanup_workspace(VALID_APP_ID, root=tmp_path)

    assert not workspace.exists()
```

- [ ] **Step 2: Run tests and verify they fail because workspace module does not exist**

Run: `uv run --project api --dev pytest api/tests/unit_tests/core/agent_sdk/test_workspace.py -v`

Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement workspace module**

```python
# api/core/agent_sdk/workspace.py
from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import Final

from core.agent_sdk.exceptions import WorkspacePathError

WORKSPACE_ROOT: Final[Path] = Path("/data/workspaces")
DEFAULT_CLAUDE_MD = "# Agent Workspace\n\nThis directory is owned by one Agent App.\n"


def ensure_workspace(app_id: str, *, root: Path = WORKSPACE_ROOT) -> Path:
    _validate_app_id(app_id)
    workspace = (root / app_id).resolve()
    root_path = root.resolve()
    if root_path not in workspace.parents:
        raise WorkspacePathError(f"Workspace escapes root: {workspace}")

    workspace.mkdir(parents=True, exist_ok=True)
    claude_md = workspace / "CLAUDE.md"
    if not claude_md.exists():
        claude_md.write_text(DEFAULT_CLAUDE_MD)
    return workspace


def cleanup_workspace(app_id: str, *, root: Path = WORKSPACE_ROOT) -> None:
    workspace = ensure_workspace(app_id, root=root)
    shutil.rmtree(workspace)


def _validate_app_id(app_id: str) -> None:
    if ".." in app_id or "/" in app_id or "\\" in app_id:
        raise WorkspacePathError(f"Invalid app_id: {app_id}")
    try:
        uuid.UUID(app_id)
    except ValueError as exc:
        raise WorkspacePathError(f"app_id is not a valid UUID: {app_id}") from exc
```

- [ ] **Step 4: Run workspace tests**

Run: `uv run --project api --dev pytest api/tests/unit_tests/core/agent_sdk/test_workspace.py -v`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add api/core/agent_sdk/workspace.py api/tests/unit_tests/core/agent_sdk/test_workspace.py
git commit -m "feat: add agent workspace manager"
```

---

### Task 3: Event Translator 和持久化数据转换

**Files:**

- Create: `api/core/agent_sdk/event_translator.py`
- Test: `api/tests/unit_tests/core/agent_sdk/test_event_translator.py`

**Interfaces:**

- Consumes: `AgentEvent`, `TranslatedEvent`, `TokenUsage` from Task 1
- Produces: `translate_event(event: AgentEvent, task_id: str, message_id: str, conversation_id: str, created_at: int) -> TranslatedEvent | None`
- Produces: `build_thought_records(events: list[AgentEvent], message_id: str, user_id: str, user_role: str) -> list[dict[str, object]]`
- Produces: `extract_final_answer(events: list[AgentEvent]) -> str`
- Produces: `extract_usage(events: list[AgentEvent]) -> TokenUsage`
- Produces: `MAX_OBSERVATION_SIZE = 32 * 1024`

- [ ] **Step 1: Write failing translator tests**

```python
# api/tests/unit_tests/core/agent_sdk/test_event_translator.py
from core.agent_sdk.event_translator import (
    MAX_OBSERVATION_SIZE,
    build_thought_records,
    extract_final_answer,
    extract_usage,
    translate_event,
)
from core.agent_sdk.types import AgentEvent


def test_translate_assistant_message_to_sse_message() -> None:
    translated = translate_event(
        AgentEvent(type="assistant_message", data={"content": "hello"}),
        task_id="task-1",
        message_id="message-1",
        conversation_id="conversation-1",
        created_at=1723536000,
    )

    assert translated is not None
    assert translated.event == "message"
    assert translated.data == {
        "event": "message",
        "task_id": "task-1",
        "id": "message-1",
        "conversation_id": "conversation-1",
        "answer": "hello",
        "created_at": 1723536000,
    }


def test_translate_tool_use_parses_json_string_input_to_object() -> None:
    translated = translate_event(
        AgentEvent(type="tool_use", data={"name": "Write", "input": '{"path":"hello.py"}', "position": 1}),
        task_id="task-1",
        message_id="message-1",
        conversation_id="conversation-1",
        created_at=1723536001,
    )

    assert translated is not None
    assert translated.event == "tool_call"
    assert translated.data["tool_input"] == {"path": "hello.py"}


def test_translate_thinking_to_reasoning_chunk() -> None:
    translated = translate_event(
        AgentEvent(type="thinking", data={"content": "checking files", "is_final": False}),
        task_id="task-1",
        message_id="message-1",
        conversation_id="conversation-1",
        created_at=1723536002,
    )

    assert translated is not None
    assert translated.event == "reasoning_chunk"
    assert translated.data["data"] == {
        "message_id": "message-1",
        "reasoning": "checking files",
        "is_final": False,
    }


def test_tool_result_observation_is_truncated() -> None:
    long_output = "x" * (MAX_OBSERVATION_SIZE + 20)
    translated = translate_event(
        AgentEvent(type="tool_result", data={"name": "Read", "output": long_output, "position": 1}),
        task_id="task-1",
        message_id="message-1",
        conversation_id="conversation-1",
        created_at=1723536003,
    )

    assert translated is not None
    assert translated.event == "tool_result"
    assert translated.data["observation"].endswith("...[truncated]")
    assert len(translated.data["observation"]) <= MAX_OBSERVATION_SIZE + len("...[truncated]")


def test_build_thought_records_pairs_tool_call_and_result() -> None:
    events = [
        AgentEvent(type="tool_use", data={"name": "Write", "input": {"path": "hello.py"}, "position": 1}),
        AgentEvent(type="tool_result", data={"name": "Write", "output": "ok", "position": 1}),
    ]

    records = build_thought_records(events, message_id="message-1", user_id="user-1", user_role="account")

    assert records == [
        {
            "message_id": "message-1",
            "position": 1,
            "thought": "",
            "tool": "Write",
            "tool_input": '{"Write": {"path": "hello.py"}}',
            "observation": '{"Write": "ok"}',
            "created_by_role": "account",
            "created_by": "user-1",
        }
    ]


def test_extract_final_answer_and_usage() -> None:
    events = [
        AgentEvent(type="assistant_message", data={"content": "hello "}),
        AgentEvent(type="assistant_message", data={"content": "world"}),
        AgentEvent(type="session_end", data={"usage": {"input_tokens": 3, "output_tokens": 4}}),
    ]

    assert extract_final_answer(events) == "hello world"
    assert extract_usage(events).model_dump() == {
        "input_tokens": 3,
        "output_tokens": 4,
        "total_tokens": 7,
    }
```

- [ ] **Step 2: Run tests and verify failure**

Run: `uv run --project api --dev pytest api/tests/unit_tests/core/agent_sdk/test_event_translator.py -v`

Expected: FAIL with `ModuleNotFoundError: No module named 'core.agent_sdk.event_translator'`.

- [ ] **Step 3: Implement translator pure functions**

```python
# api/core/agent_sdk/event_translator.py
from __future__ import annotations

import json
from typing import Any, Final

from core.agent_sdk.types import AgentEvent, TokenUsage, TranslatedEvent

MAX_OBSERVATION_SIZE: Final[int] = 32 * 1024
_TRUNCATED_SUFFIX: Final[str] = "...[truncated]"


def translate_event(
    event: AgentEvent,
    *,
    task_id: str,
    message_id: str,
    conversation_id: str,
    created_at: int,
) -> TranslatedEvent | None:
    if event.type == "assistant_message":
        return TranslatedEvent(
            event="message",
            data={
                "event": "message",
                "task_id": task_id,
                "id": message_id,
                "conversation_id": conversation_id,
                "answer": str(event.data.get("content", "")),
                "created_at": created_at,
            },
        )
    if event.type == "tool_use":
        return TranslatedEvent(
            event="tool_call",
            data={
                "event": "tool_call",
                "task_id": task_id,
                "id": message_id,
                "tool_name": str(event.data.get("name", "")),
                "tool_input": _coerce_json_object(event.data.get("input")),
                "position": int(event.data.get("position") or 1),
                "created_at": created_at,
            },
        )
    if event.type == "tool_result":
        return TranslatedEvent(
            event="tool_result",
            data={
                "event": "tool_result",
                "task_id": task_id,
                "id": message_id,
                "tool_name": str(event.data.get("name", "")),
                "observation": _truncate_observation(str(event.data.get("output", ""))),
                "position": int(event.data.get("position") or 1),
                "created_at": created_at,
            },
        )
    if event.type == "thinking":
        return TranslatedEvent(
            event="reasoning_chunk",
            data={
                "event": "reasoning_chunk",
                "task_id": task_id,
                "data": {
                    "message_id": message_id,
                    "reasoning": str(event.data.get("content", "")),
                    "is_final": bool(event.data.get("is_final", False)),
                },
            },
        )
    if event.type == "error":
        return TranslatedEvent(
            event="error",
            data={
                "event": "error",
                "task_id": task_id,
                "status": int(event.data.get("status") or 500),
                "code": str(event.data.get("code") or "internal_error"),
                "message": str(event.data.get("message") or "Agent execution failed"),
            },
        )
    if event.type == "session_end":
        usage = extract_usage([event])
        return TranslatedEvent(
            event="message_end",
            data={
                "event": "message_end",
                "task_id": task_id,
                "id": message_id,
                "conversation_id": conversation_id,
                "metadata": {
                    "usage": {
                        "prompt_tokens": usage.input_tokens,
                        "completion_tokens": usage.output_tokens,
                        "total_tokens": usage.total_tokens,
                    },
                    "retriever_resources": [],
                },
            },
        )
    return None


def build_thought_records(
    events: list[AgentEvent],
    *,
    message_id: str,
    user_id: str,
    user_role: str,
) -> list[dict[str, object]]:
    calls: dict[int, AgentEvent] = {}
    results: dict[int, AgentEvent] = {}
    for event in events:
        position = int(event.data.get("position") or 1)
        if event.type == "tool_use":
            calls[position] = event
        elif event.type == "tool_result":
            results[position] = event

    records: list[dict[str, object]] = []
    for position in sorted(calls):
        call = calls[position]
        result = results.get(position)
        tool_name = str(call.data.get("name", ""))
        tool_input = _coerce_json_object(call.data.get("input"))
        output = "" if result is None else _truncate_observation(str(result.data.get("output", "")))
        records.append(
            {
                "message_id": message_id,
                "position": position,
                "thought": "",
                "tool": tool_name,
                "tool_input": json.dumps({tool_name: tool_input}, ensure_ascii=False),
                "observation": json.dumps({tool_name: output}, ensure_ascii=False),
                "created_by_role": user_role,
                "created_by": user_id,
            }
        )
    return records


def extract_final_answer(events: list[AgentEvent]) -> str:
    return "".join(str(event.data.get("content", "")) for event in events if event.type == "assistant_message")


def extract_usage(events: list[AgentEvent]) -> TokenUsage:
    for event in reversed(events):
        if event.type != "session_end":
            continue
        usage = event.data.get("usage") or {}
        if not isinstance(usage, dict):
            return TokenUsage()
        return TokenUsage(
            input_tokens=int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or usage.get("completion_tokens") or 0),
            total_tokens=int(usage.get("total_tokens") or 0),
        )
    return TokenUsage()


def _coerce_json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        parsed = json.loads(value)
        if isinstance(parsed, dict):
            return parsed
    return {}


def _truncate_observation(value: str) -> str:
    if len(value) <= MAX_OBSERVATION_SIZE:
        return value
    return value[:MAX_OBSERVATION_SIZE] + _TRUNCATED_SUFFIX
```

- [ ] **Step 4: Run translator tests**

Run: `uv run --project api --dev pytest api/tests/unit_tests/core/agent_sdk/test_event_translator.py -v`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add api/core/agent_sdk/event_translator.py api/tests/unit_tests/core/agent_sdk/test_event_translator.py
git commit -m "feat: translate agent sdk events"
```

---

### Task 4: ClaudeAdapter subprocess 封装

**Files:**

- Create: `api/core/agent_sdk/adapter.py`
- Test: `api/tests/unit_tests/core/agent_sdk/test_adapter.py`
- Read before implementation: `.claude/source/claude-agent-sdk/python-sdk-index.md`
- Read before implementation: `.claude/source/claude-agent-sdk/python-sdk-cheatsheet.md`
- Read before implementation only when index and cheatsheet do not settle SDK event shape: `docs/action/API文档/python.md:1539-1715` for message/streaming details

**Interfaces:**

- Consumes: `SdkExecutionConfig`, `AgentEvent`, `TokenUsage`
- Consumes: `AdapterStartError`, `AdapterProcessError`, `AdapterTimeoutError`
- Produces: `class ClaudeAdapter(cli_path: str = "claude")`
- Produces: `ClaudeAdapter.execute(query: str, *, workspace: Path, config: SdkExecutionConfig, resume_session_id: str | None = None) -> AsyncIterator[AgentEvent]`
- Produces: `ClaudeAdapter.terminate() -> None`
- Produces: `ClaudeAdapter.session_id: str | None`
- Produces: `ClaudeAdapter.usage: TokenUsage`

- [ ] **Step 1: Write failing adapter tests with mocked subprocess**

```python
# api/tests/unit_tests/core/agent_sdk/test_adapter.py
import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from core.agent_sdk.adapter import ClaudeAdapter
from core.agent_sdk.exceptions import AdapterProcessError
from core.agent_sdk.types import SdkExecutionConfig


class FakeStdout:
    def __init__(self, lines: list[dict]) -> None:
        self._lines = [json.dumps(line).encode() + b"\n" for line in lines]

    def __aiter__(self):
        return self

    async def __anext__(self) -> bytes:
        if not self._lines:
            raise StopAsyncIteration
        await asyncio.sleep(0)
        return self._lines.pop(0)


def config() -> SdkExecutionConfig:
    return SdkExecutionConfig(model="claude-sonnet-5", api_key="sk-test")


@pytest.mark.asyncio
async def test_execute_yields_normalized_events_and_session_id(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    proc = AsyncMock()
    proc.stdout = FakeStdout(
        [
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "hello"}]}},
            {"type": "result", "session_id": "sess-123", "usage": {"input_tokens": 2, "output_tokens": 3}},
        ]
    )
    proc.stderr.read = AsyncMock(return_value=b"")
    proc.wait = AsyncMock(return_value=0)
    proc.returncode = 0

    exec_mock = AsyncMock(return_value=proc)
    monkeypatch.setattr("asyncio.create_subprocess_exec", exec_mock)

    adapter = ClaudeAdapter(cli_path="/usr/local/bin/claude")
    events = [event async for event in adapter.execute("hi", workspace=tmp_path, config=config())]

    assert [event.type for event in events] == ["assistant_message", "session_end"]
    assert events[0].data == {"content": "hello"}
    assert adapter.session_id == "sess-123"
    assert adapter.usage.total_tokens == 5
    exec_mock.assert_awaited_once()
    args = exec_mock.await_args.args
    assert args[:3] == ("/usr/local/bin/claude", "--output-format", "stream-json")


@pytest.mark.asyncio
async def test_execute_passes_resume_argument(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    proc = AsyncMock()
    proc.stdout = FakeStdout([{"type": "result", "session_id": "sess-456"}])
    proc.stderr.read = AsyncMock(return_value=b"")
    proc.wait = AsyncMock(return_value=0)
    proc.returncode = 0
    exec_mock = AsyncMock(return_value=proc)
    monkeypatch.setattr("asyncio.create_subprocess_exec", exec_mock)

    adapter = ClaudeAdapter(cli_path="claude")
    _ = [event async for event in adapter.execute("again", workspace=tmp_path, config=config(), resume_session_id="sess-123")]

    assert "--resume" in exec_mock.await_args.args
    assert "sess-123" in exec_mock.await_args.args


@pytest.mark.asyncio
async def test_execute_raises_process_error_on_nonzero_exit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    proc = AsyncMock()
    proc.stdout = FakeStdout([])
    proc.stderr.read = AsyncMock(return_value=b"auth failed")
    proc.wait = AsyncMock(return_value=1)
    proc.returncode = 1
    monkeypatch.setattr("asyncio.create_subprocess_exec", AsyncMock(return_value=proc))

    adapter = ClaudeAdapter(cli_path="claude")

    with pytest.raises(AdapterProcessError, match="auth failed"):
        _ = [event async for event in adapter.execute("hi", workspace=tmp_path, config=config())]


@pytest.mark.asyncio
async def test_terminate_sends_term_then_kill_when_process_does_not_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    proc = AsyncMock()
    proc.terminate = AsyncMock()
    proc.kill = AsyncMock()
    proc.wait = AsyncMock(side_effect=TimeoutError)

    adapter = ClaudeAdapter(cli_path="claude")
    adapter._proc = proc
    monkeypatch.setattr("asyncio.wait_for", AsyncMock(side_effect=TimeoutError))

    await adapter.terminate()

    proc.terminate.assert_called_once()
    proc.kill.assert_called_once()
```

- [ ] **Step 2: Run tests and verify failure**

Run: `uv run --project api --dev pytest api/tests/unit_tests/core/agent_sdk/test_adapter.py -v`

Expected: FAIL with `ModuleNotFoundError: No module named 'core.agent_sdk.adapter'`.

- [ ] **Step 3: Implement adapter with CLI args, env, event normalization, and termination**

```python
# api/core/agent_sdk/adapter.py
from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from core.agent_sdk.exceptions import AdapterProcessError, AdapterStartError, AdapterTimeoutError
from core.agent_sdk.types import AgentEvent, SdkExecutionConfig, TokenUsage


class ClaudeAdapter:
    def __init__(self, cli_path: str = "claude") -> None:
        self._cli_path = cli_path
        self._proc: asyncio.subprocess.Process | None = None
        self._session_id: str | None = None
        self._usage = TokenUsage()

    @property
    def session_id(self) -> str | None:
        return self._session_id

    @property
    def usage(self) -> TokenUsage:
        return self._usage

    async def execute(
        self,
        query: str,
        *,
        workspace: Path,
        config: SdkExecutionConfig,
        resume_session_id: str | None = None,
    ) -> AsyncIterator[AgentEvent]:
        args = [self._cli_path, "--output-format", "stream-json", "--model", config.model]
        if resume_session_id:
            args.extend(["--resume", resume_session_id])
        args.append(query)

        env = os.environ.copy()
        env["ANTHROPIC_API_KEY"] = config.api_key

        try:
            self._proc = await asyncio.create_subprocess_exec(
                *args,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=workspace,
                env=env,
            )
        except FileNotFoundError as exc:
            raise AdapterStartError(f"Claude CLI not found: {self._cli_path}") from exc
        except OSError as exc:
            raise AdapterStartError(f"Claude CLI failed to start: {exc}") from exc

        assert self._proc.stdout is not None
        try:
            async for raw_line in self._read_stdout_with_timeout(config.idle_timeout_seconds):
                event = self._normalize_line(raw_line)
                if event is not None:
                    yield event
        finally:
            return_code = await self._proc.wait()

        if return_code != 0:
            stderr = b""
            if self._proc.stderr is not None:
                stderr = await self._proc.stderr.read()
            message = stderr.decode(errors="replace").strip() or f"Claude CLI exited with {return_code}"
            raise AdapterProcessError(message)

    async def terminate(self) -> None:
        if self._proc is None or self._proc.returncode is not None:
            return
        self._proc.terminate()
        try:
            await asyncio.wait_for(self._proc.wait(), timeout=5)
        except TimeoutError:
            self._proc.kill()
            await self._proc.wait()

    async def _read_stdout_with_timeout(self, idle_timeout_seconds: int) -> AsyncIterator[bytes]:
        assert self._proc is not None
        assert self._proc.stdout is not None
        while True:
            try:
                line = await asyncio.wait_for(self._proc.stdout.readline(), timeout=idle_timeout_seconds)
            except TimeoutError as exc:
                await self.terminate()
                raise AdapterTimeoutError(f"Claude CLI produced no output for {idle_timeout_seconds}s") from exc
            if not line:
                return
            yield line

    def _normalize_line(self, raw_line: bytes) -> AgentEvent | None:
        payload = json.loads(raw_line.decode())
        event_type = payload.get("type")
        if event_type == "assistant":
            return AgentEvent(type="assistant_message", data={"content": _extract_text(payload)})
        if event_type == "tool_use":
            return AgentEvent(
                type="tool_use",
                data={"name": payload.get("name", ""), "input": payload.get("input") or {}, "position": payload.get("position") or 1},
            )
        if event_type == "tool_result":
            return AgentEvent(
                type="tool_result",
                data={"name": payload.get("name", ""), "output": payload.get("output", ""), "position": payload.get("position") or 1},
            )
        if event_type == "thinking":
            return AgentEvent(type="thinking", data={"content": payload.get("content", ""), "is_final": payload.get("is_final", False)})
        if event_type == "error":
            return AgentEvent(type="error", data={"message": payload.get("message", "Agent execution failed"), "code": payload.get("code", "subprocess_error")})
        if event_type == "result":
            self._session_id = payload.get("session_id") or self._session_id
            usage_payload = payload.get("usage") or {}
            if isinstance(usage_payload, dict):
                self._usage = TokenUsage(
                    input_tokens=int(usage_payload.get("input_tokens") or usage_payload.get("prompt_tokens") or 0),
                    output_tokens=int(usage_payload.get("output_tokens") or usage_payload.get("completion_tokens") or 0),
                    total_tokens=int(usage_payload.get("total_tokens") or 0),
                )
            return AgentEvent(type="session_end", data={"usage": self._usage.model_dump(), "session_id": self._session_id})
        return None


def _extract_text(payload: dict[str, Any]) -> str:
    message = payload.get("message")
    if isinstance(message, dict):
        content = message.get("content")
        if isinstance(content, list):
            return "".join(str(block.get("text", "")) for block in content if isinstance(block, dict) and block.get("type") == "text")
    return str(payload.get("content", ""))
```

- [ ] **Step 4: Add M1 CLI fixture note to test file**

Add this test as a guard for O-2 using recorded raw lines; update fixture after running a real CLI sample:

```python
def test_normalize_tool_use_accepts_object_or_json_string_input() -> None:
    adapter = ClaudeAdapter()

    object_event = adapter._normalize_line(b'{"type":"tool_use","name":"Write","input":{"path":"a.py"},"position":1}\n')
    string_event = adapter._normalize_line(b'{"type":"tool_use","name":"Write","input":"{\\"path\\":\\"a.py\\"}","position":1}\n')

    assert object_event is not None
    assert string_event is not None
    assert object_event.data["input"] == {"path": "a.py"}
    assert string_event.data["input"] == '{"path":"a.py"}'
```

- [ ] **Step 5: Run adapter tests**

Run: `uv run --project api --dev pytest api/tests/unit_tests/core/agent_sdk/test_adapter.py -v`

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add api/core/agent_sdk/adapter.py api/tests/unit_tests/core/agent_sdk/test_adapter.py
git commit -m "feat: add claude cli adapter"
```

---

### Task 5: Anthropic 凭证解析

**Files:**

- Create: `api/core/agent_sdk/credentials.py`
- Test: `api/tests/unit_tests/core/agent_sdk/test_credentials.py`

**Interfaces:**

- Consumes: `CredentialNotFoundError` from Task 1
- Produces: `get_anthropic_api_key(tenant_id: str) -> str`
- Produces: `ANTHROPIC_PROVIDER_KEY = "langgenius/anthropic/anthropic"`

- [ ] **Step 1: Write failing credential tests**

```python
# api/tests/unit_tests/core/agent_sdk/test_credentials.py
from types import SimpleNamespace

import pytest

from core.agent_sdk.credentials import ANTHROPIC_PROVIDER_KEY, get_anthropic_api_key
from core.agent_sdk.exceptions import CredentialNotFoundError


def test_get_anthropic_api_key_prefers_provider_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeProviderManager:
        def get_configurations(self, tenant_id: str):
            assert tenant_id == "tenant-1"
            return {
                ANTHROPIC_PROVIDER_KEY: SimpleNamespace(
                    credentials={"anthropic_api_key": "sk-provider"}
                )
            }

    monkeypatch.setattr("core.agent_sdk.credentials.ProviderManager", FakeProviderManager)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-env")

    assert get_anthropic_api_key("tenant-1") == "sk-provider"


def test_get_anthropic_api_key_falls_back_to_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeProviderManager:
        def get_configurations(self, tenant_id: str):
            return {}

    monkeypatch.setattr("core.agent_sdk.credentials.ProviderManager", FakeProviderManager)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-env")

    assert get_anthropic_api_key("tenant-1") == "sk-env"


def test_get_anthropic_api_key_raises_when_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeProviderManager:
        def get_configurations(self, tenant_id: str):
            return {}

    monkeypatch.setattr("core.agent_sdk.credentials.ProviderManager", FakeProviderManager)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    with pytest.raises(CredentialNotFoundError, match="tenant-1"):
        get_anthropic_api_key("tenant-1")
```

- [ ] **Step 2: Run tests and verify failure**

Run: `uv run --project api --dev pytest api/tests/unit_tests/core/agent_sdk/test_credentials.py -v`

Expected: FAIL with `ModuleNotFoundError: No module named 'core.agent_sdk.credentials'`.

- [ ] **Step 3: Implement credential lookup**

```python
# api/core/agent_sdk/credentials.py
from __future__ import annotations

import os
from typing import Any, Final

from core.agent_sdk.exceptions import CredentialNotFoundError
from core.provider_manager import ProviderManager

ANTHROPIC_PROVIDER_KEY: Final[str] = "langgenius/anthropic/anthropic"


def get_anthropic_api_key(tenant_id: str) -> str:
    provider_key = _get_provider_api_key(tenant_id)
    if provider_key:
        return provider_key

    env_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if env_key:
        return env_key

    raise CredentialNotFoundError(f"No Anthropic API key configured for tenant {tenant_id}")


def _get_provider_api_key(tenant_id: str) -> str | None:
    configurations = ProviderManager().get_configurations(tenant_id)
    anthropic_config = configurations.get(ANTHROPIC_PROVIDER_KEY)
    if anthropic_config is None:
        return None

    credentials: Any = getattr(anthropic_config, "credentials", None)
    if not isinstance(credentials, dict):
        return None

    api_key = credentials.get("anthropic_api_key")
    if isinstance(api_key, str) and api_key.strip():
        return api_key.strip()
    return None
```

- [ ] **Step 4: Run credential tests**

Run: `uv run --project api --dev pytest api/tests/unit_tests/core/agent_sdk/test_credentials.py -v`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add api/core/agent_sdk/credentials.py api/tests/unit_tests/core/agent_sdk/test_credentials.py
git commit -m "feat: resolve agent anthropic credentials"
```

---

### Task 6: Agent App 创建链路

**Files:**

- Modify: `api/controllers/console/app/app.py:83-160`
- Modify: `api/services/app_service.py:480-621`
- Test: `api/tests/unit_tests/services/test_app_service_agent_creation.py`
- Test: existing controller tests if present under `api/tests/unit_tests/controllers/console/`

**Interfaces:**

- Consumes: `AppMode.AGENT` from existing `api/models/model.py`
- Consumes: `Agent`, `AgentConfigSnapshot`, `AgentScope`, `AgentSource`, `AgentStatus` from `api/models/agent.py`
- Consumes: `AgentSoulConfig.sdk` from Task 1
- Consumes: `ensure_workspace(app.id)` from Task 2
- Produces: Console `POST /console/api/apps` accepts `mode="agent"`
- Produces: Agent App creation creates `App(mode=AGENT)`, bound `Agent(app_id=app.id)`, initial `AgentConfigSnapshot`, `app.bound_agent_id`/response-compatible field if existing serializer supports it

- [ ] **Step 1: Write failing service tests for Agent App creation**

```python
# api/tests/unit_tests/services/test_app_service_agent_creation.py
from pathlib import Path
from unittest.mock import Mock

import pytest

from models.agent import Agent, AgentConfigSnapshot, AgentScope, AgentSource
from models.model import App, AppMode
from services.app_service import AppService, CreateAppParams


def test_create_agent_app_creates_bound_agent_snapshot_and_workspace(
    monkeypatch: pytest.MonkeyPatch,
    sqlite_session,
) -> None:
    created_workspaces: list[str] = []

    def fake_ensure_workspace(app_id: str, *, root: Path | None = None) -> Path:
        created_workspaces.append(app_id)
        return Path("/tmp/workspaces") / app_id

    monkeypatch.setattr("services.app_service.ensure_workspace", fake_ensure_workspace)
    account = Mock(id="account-1", current_tenant_id="tenant-1")
    params = CreateAppParams(
        name="Research Agent",
        description="Find things",
        mode="agent",
        icon_type="emoji",
        icon="🤖",
        icon_background="#FFEAD5",
    )

    app = AppService().create_app("tenant-1", params, account, session=sqlite_session)

    assert app.mode == AppMode.AGENT
    agent = sqlite_session.query(Agent).filter_by(app_id=app.id).one()
    assert agent.tenant_id == "tenant-1"
    assert agent.name == "Research Agent"
    assert agent.scope == AgentScope.ROSTER
    assert agent.source == AgentSource.AGENT_APP
    snapshot = sqlite_session.query(AgentConfigSnapshot).filter_by(agent_id=agent.id).one()
    assert snapshot.version == 1
    assert agent.active_config_snapshot_id == snapshot.id
    assert created_workspaces == [app.id]
```

- [ ] **Step 2: Write failing controller payload test for `mode="agent"`**

```python
# api/tests/unit_tests/controllers/console/test_create_agent_app_payload.py
from controllers.console.app.app import ALLOW_CREATE_APP_MODES, CreateAppPayload


def test_create_app_payload_accepts_agent_mode() -> None:
    payload = CreateAppPayload.model_validate(
        {
            "name": "Research Agent",
            "description": "Find things",
            "mode": "agent",
            "icon_type": "emoji",
            "icon": "🤖",
            "icon_background": "#FFEAD5",
        }
    )

    assert payload.mode == "agent"
    assert "agent" in ALLOW_CREATE_APP_MODES
```

- [ ] **Step 3: Run tests and verify failure**

Run: `uv run --project api --dev pytest api/tests/unit_tests/services/test_app_service_agent_creation.py api/tests/unit_tests/controllers/console/test_create_agent_app_payload.py -v`

Expected: FAIL because `CreateAppPayload.mode` does not accept `agent` and `AppService.create_app()` still has placeholder `pass` for `AppMode.AGENT`.

- [ ] **Step 4: Allow `agent` in console app creation payload**

Change `api/controllers/console/app/app.py`:

```python
ALLOW_CREATE_APP_MODES = ["chat", "agent-chat", "advanced-chat", "workflow", "completion", "agent"]

class CreateAppPayload(BaseModel):
    name: str = Field(..., min_length=1, description="App name")
    description: str | None = Field(default=None, description="App description (max 400 chars)", max_length=400)
    mode: Literal["chat", "agent-chat", "advanced-chat", "workflow", "completion", "agent"] = Field(
        ..., description="App mode"
    )
    icon_type: IconType | None = Field(default=None, description="Icon type")
    icon: str | None = Field(default=None, description="Icon")
    icon_background: str | None = Field(default=None, description="Icon background color")
```

- [ ] **Step 5: Implement bound Agent creation in AppService**

In `api/services/app_service.py`, import required classes near existing imports:

```python
from core.agent_sdk.workspace import ensure_workspace
from models.agent import Agent, AgentConfigSnapshot, AgentScope, AgentSource
from models.agent_config_entities import AgentSoulConfig
```

Replace the current `# Agent App type placeholder — agent creation removed.` block with:

```python
if app_mode == AppMode.AGENT:
    agent = Agent(
        tenant_id=tenant_id,
        name=app.name,
        description=app.description or "",
        role=getattr(params, "role", None) or "",
        icon_type=app.icon_type,
        icon=app.icon,
        icon_background=app.icon_background,
        scope=AgentScope.ROSTER,
        source=AgentSource.AGENT_APP,
        app_id=app.id,
        created_by=account.id,
        updated_by=account.id,
    )
    session.add(agent)
    session.flush()

    snapshot = AgentConfigSnapshot(
        tenant_id=tenant_id,
        agent_id=agent.id,
        version=1,
        config_snapshot=AgentSoulConfig(),
        summary="Initial Agent App configuration",
        created_by=account.id,
    )
    session.add(snapshot)
    session.flush()

    agent.active_config_snapshot_id = snapshot.id
    agent.active_config_has_model = False
    agent.active_config_is_published = True
    ensure_workspace(app.id)
```

- [ ] **Step 6: Run targeted tests**

Run: `uv run --project api --dev pytest api/tests/unit_tests/services/test_app_service_agent_creation.py api/tests/unit_tests/controllers/console/test_create_agent_app_payload.py -v`

Expected: PASS.

- [ ] **Step 7: Run existing app service tests that cover creation**

Run: `uv run --project api --dev pytest api/tests/unit_tests/services/test_app_service*.py -v`

Expected: PASS or unrelated existing failures documented with exact failing test names.

- [ ] **Step 8: Commit**

```bash
git add api/controllers/console/app/app.py api/services/app_service.py api/tests/unit_tests/services/test_app_service_agent_creation.py api/tests/unit_tests/controllers/console/test_create_agent_app_payload.py
git commit -m "feat: create bound agent apps"
```

---

### Task 7: AgentAppService 投递、停止和会话持久化用例

**Files:**

- Create: `api/services/agent_app_service.py`
- Test: `api/tests/unit_tests/services/test_agent_app_service.py`

**Interfaces:**

- Consumes: `TaskPayload` from Task 1
- Consumes: existing `Conversation`, `Message`, `AgentRuntimeSession`, `Agent`, `AgentConfigSnapshot`
- Produces: `AgentAppService.send_message(app_model: App, query: str, conversation_id: str | None, user: Account | EndUser, invoke_from: str, session: Session) -> tuple[str, str]`
- Produces: `AgentAppService.stop_message(app_model: App, task_id: str, user: Account | EndUser, invoke_from: str) -> None`
- Produces: `AgentAppService.list_conversations(...)`, `delete_conversation(...)`, `list_messages(...)`
- Produces: Redis keys `agent_tasks`, `generate_task_belong:{task_id}`, `agent_task_running:{conversation_id}`；task belong value 必须复用现有格式 `account-{user_id}` / `end-user-{user_id}`。

- [ ] **Step 1: Write failing send/stop tests**

```python
# api/tests/unit_tests/services/test_agent_app_service.py
import json
from unittest.mock import Mock

import pytest

from models.model import AppMode
from services.agent_app_service import AgentAppService, TaskConflictError


def test_send_message_creates_task_payload_without_api_key(monkeypatch: pytest.MonkeyPatch, sqlite_session, agent_app_fixture) -> None:
    redis_mock = Mock()
    monkeypatch.setattr("services.agent_app_service.redis_client", redis_mock)
    monkeypatch.setattr("services.agent_app_service.uuid4", lambda: "task-1")
    user = Mock(id="account-1")

    task_id, topic_key = AgentAppService.send_message(
        app_model=agent_app_fixture.app,
        query="hello",
        conversation_id=None,
        user=user,
        invoke_from="web_app",
        session=sqlite_session,
    )

    assert task_id == "task-1"
    assert topic_key == "agent:task-1"
    raw_payload = redis_mock.lpush.call_args.args[1]
    payload = json.loads(raw_payload)
    assert payload["task_id"] == "task-1"
    assert payload["app_id"] == agent_app_fixture.app.id
    assert payload["tenant_id"] == agent_app_fixture.app.tenant_id
    assert payload["query"] == "hello"
    assert "api_key" not in payload
    redis_mock.setex.assert_any_call(f"generate_task_belong:{task_id}", 1800, "account-account-1")


def test_send_message_rejects_non_agent_app(sqlite_session, chat_app_fixture) -> None:
    assert chat_app_fixture.app.mode != AppMode.AGENT

    with pytest.raises(ValueError, match="Agent App"):
        AgentAppService.send_message(
            app_model=chat_app_fixture.app,
            query="hello",
            conversation_id=None,
            user=Mock(id="account-1"),
            invoke_from="web_app",
            session=sqlite_session,
        )


def test_send_message_rejects_conversation_with_running_task(monkeypatch: pytest.MonkeyPatch, sqlite_session, agent_app_fixture) -> None:
    redis_mock = Mock()
    redis_mock.get.return_value = b"task-existing"
    monkeypatch.setattr("services.agent_app_service.redis_client", redis_mock)

    with pytest.raises(TaskConflictError):
        AgentAppService.send_message(
            app_model=agent_app_fixture.app,
            query="hello",
            conversation_id=agent_app_fixture.conversation.id,
            user=Mock(id="account-1"),
            invoke_from="web_app",
            session=sqlite_session,
        )


def test_stop_message_sets_stop_key_after_owner_check(monkeypatch: pytest.MonkeyPatch, agent_app_fixture) -> None:
    redis_mock = Mock()
    redis_mock.get.return_value = b"account-account-1"
    monkeypatch.setattr("services.agent_app_service.redis_client", redis_mock)

    AgentAppService.stop_message(
        app_model=agent_app_fixture.app,
        task_id="task-1",
        user=Mock(id="account-1"),
        invoke_from="web_app",
    )

    redis_mock.setex.assert_called_with("generate_task_stopped:task-1", 600, 1)
```

- [ ] **Step 2: Run tests and verify failure**

Run: `uv run --project api --dev pytest api/tests/unit_tests/services/test_agent_app_service.py -v`

Expected: FAIL with `ModuleNotFoundError: No module named 'services.agent_app_service'`.

- [ ] **Step 3: Implement AgentAppService skeleton and exceptions**

```python
# api/services/agent_app_service.py
from __future__ import annotations

import json
import time
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from extensions.ext_redis import redis_client
from models.agent import Agent, AgentRuntimeSession, AgentRuntimeSessionOwnerType, AgentRuntimeSessionStatus
from models.model import App, AppMode, Conversation, Message
from core.agent_sdk.types import TaskPayload


class AgentAppError(Exception):
    pass


class TaskConflictError(AgentAppError):
    pass


class PermissionDeniedError(AgentAppError):
    pass


class TaskNotFoundError(AgentAppError):
    pass


class AgentAppService:
    @staticmethod
    def send_message(
        *,
        app_model: App,
        query: str,
        conversation_id: str | None,
        user,
        invoke_from: str,
        session: Session,
    ) -> tuple[str, str]:
        if app_model.mode != AppMode.AGENT:
            raise ValueError("App is not an Agent App")
        if not query.strip():
            raise ValueError("query must not be empty")

        agent = _load_bound_agent(app_model, session)
        conversation = _load_or_create_conversation(app_model, conversation_id, user, invoke_from, session)
        running_key = f"agent_task_running:{conversation.id}"
        if redis_client.get(running_key):
            raise TaskConflictError("conversation already has a running Agent task")

        message = Message(
            app_id=app_model.id,
            model_provider="",
            model_id="",
            conversation_id=conversation.id,
            inputs={},
            query=query,
            message="",
            answer="",
            message_metadata="{}",
            from_source=invoke_from,
            from_account_id=user.id if invoke_from == "web_app" else None,
            from_end_user_id=user.id if invoke_from == "service_api" else None,
            app_mode=AppMode.AGENT,
        )
        session.add(message)
        session.flush()

        resume_session = _latest_runtime_session(conversation.id, session)
        task_id = str(uuid4())
        payload = TaskPayload(
            task_id=task_id,
            app_id=app_model.id,
            agent_id=agent.id,
            config_snapshot_id=agent.active_config_snapshot_id,
            conversation_id=conversation.id,
            message_id=message.id,
            query=query,
            resume_session_id=resume_session.backend_run_id if resume_session else None,
            tenant_id=app_model.tenant_id,
            user_id=user.id,
            user_type="account" if invoke_from == "web_app" else "end_user",
            invoke_from="web_app" if invoke_from == "web_app" else "service_api",
            created_at=int(time.time()),
        )
        redis_client.setex(f"generate_task_belong:{task_id}", 1800, _user_key(user.id, invoke_from))
        redis_client.setex(running_key, 3600, task_id)
        redis_client.lpush("agent_tasks", payload.model_dump_json())
        session.commit()
        return task_id, f"agent:{task_id}"

    @staticmethod
    def stop_message(*, app_model: App, task_id: str, user, invoke_from: str) -> None:
        owner = redis_client.get(f"generate_task_belong:{task_id}")
        expected = _user_key(user.id, invoke_from)
        if owner is None:
            return
        owner_text = owner.decode() if isinstance(owner, bytes) else str(owner)
        if owner_text != expected:
            raise PermissionDeniedError("task does not belong to current user")
        redis_client.setex(f"generate_task_stopped:{task_id}", 600, 1)


def _load_bound_agent(app_model: App, session: Session) -> Agent:
    agent = session.scalar(select(Agent).where(Agent.tenant_id == app_model.tenant_id, Agent.app_id == app_model.id))
    if agent is None or not agent.active_config_snapshot_id:
        raise ValueError("Agent App has no active Agent configuration")
    return agent


def _load_or_create_conversation(app_model: App, conversation_id: str | None, user, invoke_from: str, session: Session) -> Conversation:
    if conversation_id:
        conversation = session.get(Conversation, conversation_id)
        if conversation is None or conversation.app_id != app_model.id:
            raise PermissionDeniedError("conversation does not belong to Agent App")
        return conversation
    conversation = Conversation(
        app_id=app_model.id,
        app_model_config_id=app_model.app_model_config_id,
        model_provider="",
        model_id="",
        mode=AppMode.AGENT,
        name="New conversation",
        inputs={},
        introduction="",
        system_instruction="",
        from_source=invoke_from,
        from_account_id=user.id if invoke_from == "web_app" else None,
        from_end_user_id=user.id if invoke_from == "service_api" else None,
    )
    session.add(conversation)
    session.flush()
    return conversation


def _latest_runtime_session(conversation_id: str, session: Session) -> AgentRuntimeSession | None:
    return session.scalar(
        select(AgentRuntimeSession)
        .where(
            AgentRuntimeSession.owner_type == AgentRuntimeSessionOwnerType.CONVERSATION,
            AgentRuntimeSession.conversation_id == conversation_id,
            AgentRuntimeSession.status == AgentRuntimeSessionStatus.ACTIVE,
        )
        .order_by(AgentRuntimeSession.created_at.desc())
        .limit(1)
    )


def _user_key(user_id: str, invoke_from: str) -> str:
    return f"account-{user_id}" if invoke_from == "web_app" else f"end-user-{user_id}"
```

- [ ] **Step 4: Run service tests**

Run: `uv run --project api --dev pytest api/tests/unit_tests/services/test_agent_app_service.py -v`

Expected: PASS after adjusting fixture imports to match existing sqlite fixtures.

- [ ] **Step 5: Commit**

```bash
git add api/services/agent_app_service.py api/tests/unit_tests/services/test_agent_app_service.py
git commit -m "feat: dispatch agent app chat tasks"
```

---

### Task 8: AgentWorker 消费、事件写回和结果保存

**Files:**

- Create: `api/core/agent_sdk/worker.py`
- Test: `api/tests/unit_tests/core/agent_sdk/test_worker.py`

**Interfaces:**

- Consumes: `TaskPayload`, `SdkExecutionConfig`, `TranslatedEvent`, `AgentEvent`
- Consumes: `ClaudeAdapter` from Task 4
- Consumes: `get_anthropic_api_key()` from Task 5
- Consumes: `translate_event()`, `extract_final_answer()`, `extract_usage()`, `build_thought_records()` from Task 3
- Produces: `AgentWorker(redis, db_session_factory, broadcast_redis, concurrency=10, graceful_timeout=60)`
- Produces: `AgentWorker.run_forever() -> None`
- Produces: `AgentWorker.shutdown() -> None`
- Produces: async Redis Stream event wire format compatible with `StreamsTopic.publish()`

- [ ] **Step 1: Write failing worker test for publish format and stop signal**

```python
# api/tests/unit_tests/core/agent_sdk/test_worker.py
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from core.agent_sdk.types import AgentEvent, TaskPayload, TranslatedEvent
from core.agent_sdk.worker import AgentWorker


class FakeAdapter:
    def __init__(self) -> None:
        self.session_id = "sess-1"
        self.usage = SimpleNamespace(model_dump=lambda: {"input_tokens": 1, "output_tokens": 2, "total_tokens": 3})
        self.terminated = False

    async def execute(self, query, *, workspace, config, resume_session_id=None):
        yield AgentEvent(type="assistant_message", data={"content": "hello"})
        yield AgentEvent(type="session_end", data={"usage": {"input_tokens": 1, "output_tokens": 2}})

    async def terminate(self) -> None:
        self.terminated = True


def payload() -> TaskPayload:
    return TaskPayload(
        task_id="task-1",
        app_id="550e8400-e29b-41d4-a716-446655440000",
        agent_id="agent-1",
        config_snapshot_id="snapshot-1",
        conversation_id="conversation-1",
        message_id="message-1",
        query="hello",
        tenant_id="tenant-1",
        user_id="user-1",
        user_type="account",
        invoke_from="web_app",
        created_at=1723536000,
    )


@pytest.mark.asyncio
async def test_publish_event_uses_stream_topic_wire_format() -> None:
    redis = AsyncMock()
    broadcast_redis = AsyncMock()
    worker = AgentWorker(redis=redis, db_session_factory=Mock(), broadcast_redis=broadcast_redis)

    await worker._publish_event("task-1", TranslatedEvent(event="message", data={"event": "message", "answer": "hi"}))

    key = broadcast_redis.xadd.await_args.args[0]
    fields = broadcast_redis.xadd.await_args.args[1]
    assert "stream:agent:task-1" in key
    assert b"data" in fields
    assert json.loads(fields[b"data"].decode()) == {"event": "message", "answer": "hi"}
    broadcast_redis.expire.assert_awaited_with(key, 600)


@pytest.mark.asyncio
async def test_dispatch_publishes_error_when_run_agent_fails() -> None:
    redis = AsyncMock()
    broadcast_redis = AsyncMock()
    worker = AgentWorker(redis=redis, db_session_factory=Mock(), broadcast_redis=broadcast_redis)
    worker._run_agent = AsyncMock(side_effect=RuntimeError("boom"))

    await worker._dispatch(payload())

    written = json.loads(broadcast_redis.xadd.await_args.args[1][b"data"].decode())
    assert written["event"] == "error"
    assert written["code"] == "internal_error"
```

- [ ] **Step 2: Run tests and verify failure**

Run: `uv run --project api --dev pytest api/tests/unit_tests/core/agent_sdk/test_worker.py -v`

Expected: FAIL with `ModuleNotFoundError: No module named 'core.agent_sdk.worker'`.

- [ ] **Step 3: Implement Worker class**

```python
# api/core/agent_sdk/worker.py
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from uuid import uuid4

from extensions.redis_names import serialize_redis_name
from core.agent_sdk.adapter import ClaudeAdapter
from core.agent_sdk.credentials import get_anthropic_api_key
from core.agent_sdk.event_translator import build_thought_records, extract_final_answer, extract_usage, translate_event
from core.agent_sdk.types import AgentEvent, SdkExecutionConfig, TaskPayload, TranslatedEvent
from core.agent_sdk.workspace import ensure_workspace

logger = logging.getLogger(__name__)


class AgentWorker:
    def __init__(
        self,
        *,
        redis,
        db_session_factory: Callable,
        broadcast_redis,
        concurrency: int = 10,
        graceful_timeout: int = 60,
    ) -> None:
        self._redis = redis
        self._db_session_factory = db_session_factory
        self._broadcast_redis = broadcast_redis
        self._concurrency = concurrency
        self._graceful_timeout = graceful_timeout
        self._shutdown_event = asyncio.Event()
        self._in_flight: set[asyncio.Task] = set()

    async def run_forever(self) -> None:
        semaphore = asyncio.Semaphore(self._concurrency)
        heartbeat_task = asyncio.create_task(self._heartbeat_loop())
        try:
            while not self._shutdown_event.is_set():
                result = await self._redis.brpop("agent_tasks", timeout=1)
                if result is None:
                    continue
                _, raw_payload = result
                payload = TaskPayload.model_validate_json(raw_payload)
                await semaphore.acquire()
                task = asyncio.create_task(self._dispatch(payload))
                self._in_flight.add(task)
                task.add_done_callback(self._in_flight.discard)
                task.add_done_callback(lambda _: semaphore.release())
        finally:
            heartbeat_task.cancel()
            await self.shutdown()

    async def shutdown(self) -> None:
        self._shutdown_event.set()
        if not self._in_flight:
            return
        _, pending = await asyncio.wait(self._in_flight, timeout=self._graceful_timeout)
        for task in pending:
            task.cancel()

    async def _dispatch(self, payload: TaskPayload) -> None:
        try:
            await self._run_agent(payload)
        except Exception:
            logger.exception("Agent task failed: %s", payload.task_id)
            await self._publish_event(
                payload.task_id,
                TranslatedEvent(
                    event="error",
                    data={"event": "error", "task_id": payload.task_id, "status": 500, "code": "internal_error", "message": "Agent task failed"},
                ),
            )

    async def _run_agent(self, payload: TaskPayload) -> None:
        workspace = ensure_workspace(payload.app_id)
        config = await asyncio.to_thread(self._build_execution_config, payload)
        adapter = ClaudeAdapter()
        stop_event = asyncio.Event()
        stop_task = asyncio.create_task(self._poll_stop_signal(payload.task_id, stop_event))
        events: list[AgentEvent] = []
        try:
            async for event in adapter.execute(
                payload.query,
                workspace=workspace,
                config=config,
                resume_session_id=payload.resume_session_id,
            ):
                if stop_event.is_set():
                    await adapter.terminate()
                    await self._publish_event(
                        payload.task_id,
                        TranslatedEvent(
                            event="error",
                            data={"event": "error", "task_id": payload.task_id, "status": 499, "code": "agent_stopped", "message": "Task stopped by user"},
                        ),
                    )
                    return
                events.append(event)
                translated = translate_event(
                    event,
                    task_id=payload.task_id,
                    message_id=payload.message_id,
                    conversation_id=payload.conversation_id,
                    created_at=int(time.time()),
                )
                if translated is not None:
                    await self._publish_event(payload.task_id, translated)
        finally:
            stop_task.cancel()

        await asyncio.to_thread(self._save_results, payload, events, adapter.session_id)
        await self._redis.delete(f"agent_task_running:{payload.conversation_id}")

    def _build_execution_config(self, payload: TaskPayload) -> SdkExecutionConfig:
        api_key = get_anthropic_api_key(payload.tenant_id)
        return SdkExecutionConfig(model="claude-sonnet-5", api_key=api_key)

    def _save_results(self, payload: TaskPayload, events: list[AgentEvent], session_id: str | None) -> None:
        db_session = self._db_session_factory()
        try:
            answer = extract_final_answer(events)
            usage = extract_usage(events)
            thought_records = build_thought_records(
                events,
                message_id=payload.message_id,
                user_id=payload.user_id,
                user_role=payload.user_type,
            )
            self._persist_message_and_session(db_session, payload, answer, usage, thought_records, session_id)
            db_session.commit()
        except Exception:
            db_session.rollback()
            raise
        finally:
            db_session.close()

    def _persist_message_and_session(self, db_session, payload, answer, usage, thought_records, session_id) -> None:
        from models.agent import AgentRuntimeSession, AgentRuntimeSessionOwnerType, AgentRuntimeSessionStatus
        from models.model import Message, MessageAgentThought

        message = db_session.get(Message, payload.message_id)
        if message is not None:
            message.answer = answer
            message.message_metadata = json.dumps(
                {"usage": {"prompt_tokens": usage.input_tokens, "completion_tokens": usage.output_tokens, "total_tokens": usage.total_tokens}, "retriever_resources": []},
                ensure_ascii=False,
            )
        for record in thought_records:
            db_session.add(MessageAgentThought(**record))
        runtime_session = AgentRuntimeSession(
            tenant_id=payload.tenant_id,
            agent_id=payload.agent_id,
            owner_type=AgentRuntimeSessionOwnerType.CONVERSATION,
            conversation_id=payload.conversation_id,
            agent_config_snapshot_id=payload.config_snapshot_id,
            backend_run_id=session_id,
            session_snapshot=json.dumps({"session_id": session_id}, ensure_ascii=False),
            status=AgentRuntimeSessionStatus.ACTIVE,
        )
        db_session.merge(runtime_session)

    async def _poll_stop_signal(self, task_id: str, stop_event: asyncio.Event) -> None:
        key = f"generate_task_stopped:{task_id}"
        while not stop_event.is_set():
            if await self._redis.get(key):
                stop_event.set()
                return
            await asyncio.sleep(1)

    async def _publish_event(self, task_id: str, event: TranslatedEvent) -> None:
        key = serialize_redis_name(f"stream:agent:{task_id}")
        payload = json.dumps(event.data, ensure_ascii=False).encode()
        await self._broadcast_redis.xadd(key, {b"data": payload}, maxlen=5000)
        await self._broadcast_redis.expire(key, 600)

    async def _heartbeat_loop(self) -> None:
        worker_id = str(uuid4())
        key = f"agent_worker:heartbeat:{worker_id}"
        while True:
            await self._redis.setex(key, 60, str(time.time()))
            await asyncio.sleep(30)
```

- [ ] **Step 4: Run worker tests**

Run: `uv run --project api --dev pytest api/tests/unit_tests/core/agent_sdk/test_worker.py -v`

Expected: PASS. If an ORM constructor rejects a field, inspect that model definition immediately and update `_persist_message_and_session()` in the same task before committing.

- [ ] **Step 5: Commit**

```bash
git add api/core/agent_sdk/worker.py api/tests/unit_tests/core/agent_sdk/test_worker.py
git commit -m "feat: add agent worker runtime"
```

---

### Task 9: Worker Entrypoint 和 Docker 部署

**Files:**

- Create: `api/entrypoints/agent_worker.py`
- Modify: `api/docker/entrypoint.sh`
- Modify: `docker/docker-compose-template.yaml`
- Modify: `docker/docker-compose.yaml` after regenerating from template
- Modify: `api/Dockerfile`
- Test: `api/tests/unit_tests/core/agent_sdk/test_agent_worker_entrypoint.py`

**Interfaces:**

- Consumes: `AgentWorker` from Task 8
- Produces: `python -m entrypoints.agent_worker`
- Produces: `MODE=agent_worker` Docker entrypoint branch
- Produces: environment variables `CLAUDE_CLI_PATH`, `AGENT_WORKER_CONCURRENCY`, `AGENT_WORKER_GRACEFUL_TIMEOUT`, `ANTHROPIC_API_KEY`

- [ ] **Step 1: Write failing preflight tests**

```python
# api/tests/unit_tests/core/agent_sdk/test_agent_worker_entrypoint.py
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from entrypoints.agent_worker import preflight_check


@pytest.mark.asyncio
async def test_preflight_check_verifies_cli_redis_db_and_workspace(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    proc = AsyncMock()
    proc.wait = AsyncMock(return_value=0)
    proc.returncode = 0
    exec_mock = AsyncMock(return_value=proc)
    monkeypatch.setattr("asyncio.create_subprocess_exec", exec_mock)
    redis = AsyncMock()
    engine = Mock()
    connection = engine.connect.return_value.__enter__.return_value
    config = Mock()
    config.AGENT_WORKSPACE_ROOT = str(tmp_path)

    await preflight_check(redis, engine, config)

    exec_mock.assert_awaited_once()
    redis.ping.assert_awaited_once()
    connection.execute.assert_called_once()
    assert tmp_path.exists()
```

- [ ] **Step 2: Run test and verify failure**

Run: `uv run --project api --dev pytest api/tests/unit_tests/core/agent_sdk/test_agent_worker_entrypoint.py -v`

Expected: FAIL with `ModuleNotFoundError: No module named 'entrypoints.agent_worker'`.

- [ ] **Step 3: Implement entrypoint without gevent/celery imports**

```python
# api/entrypoints/agent_worker.py
from __future__ import annotations

import asyncio
import os
import signal
import sys
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker


async def main() -> None:
    from configs import dify_config
    import redis.asyncio as aioredis
    from core.agent_sdk.worker import AgentWorker

    engine = create_engine(dify_config.SQLALCHEMY_DATABASE_URI, pool_size=5, max_overflow=5)
    db_session_factory = sessionmaker(bind=engine)
    redis_client = aioredis.from_url(dify_config.REDIS_URL)
    broadcast_redis = aioredis.from_url(getattr(dify_config, "PUBSUB_REDIS_URL", None) or dify_config.REDIS_URL)

    await preflight_check(redis_client, engine, dify_config)

    worker = AgentWorker(
        redis=redis_client,
        db_session_factory=db_session_factory,
        broadcast_redis=broadcast_redis,
        concurrency=int(os.environ.get("AGENT_WORKER_CONCURRENCY", "10")),
        graceful_timeout=int(os.environ.get("AGENT_WORKER_GRACEFUL_TIMEOUT", "60")),
    )
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, lambda: asyncio.create_task(worker.shutdown()))
    await worker.run_forever()


async def preflight_check(redis, engine, config) -> None:
    cli_path = os.environ.get("CLAUDE_CLI_PATH", "claude")
    proc = await asyncio.create_subprocess_exec(
        cli_path,
        "--version",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    await proc.wait()
    if proc.returncode != 0:
        sys.exit(f"Claude CLI not found at {cli_path}")

    await redis.ping()
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))

    workspace_root = Path(getattr(config, "AGENT_WORKSPACE_ROOT", "/data/workspaces"))
    workspace_root.mkdir(parents=True, exist_ok=True)


if __name__ == "__main__":
    asyncio.run(main())
```

- [ ] **Step 4: Add Docker entrypoint branch**

In `api/docker/entrypoint.sh`, add near existing `MODE` branches:

```bash
elif [[ "${MODE}" == "agent_worker" ]]; then
    exec python -m entrypoints.agent_worker
```

- [ ] **Step 5: Add docker-compose service**

In `docker/docker-compose-template.yaml`, add:

```yaml
  agent_worker:
    image: langgenius/dify-api:${DIFY_VERSION:-1.16.0}
    restart: always
    environment:
      MODE: agent_worker
      AGENT_WORKER_CONCURRENCY: ${AGENT_WORKER_CONCURRENCY:-10}
      AGENT_WORKER_GRACEFUL_TIMEOUT: ${AGENT_WORKER_GRACEFUL_TIMEOUT:-60}
      CLAUDE_CLI_PATH: ${CLAUDE_CLI_PATH:-/usr/local/bin/claude}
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

- [ ] **Step 6: Add Claude CLI installation to API image**

In `api/Dockerfile`, add a single layer near system package installation:

```dockerfile
RUN apt-get update \
    && apt-get install -y --no-install-recommends nodejs npm \
    && npm install -g @anthropic-ai/claude-code \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*
```

- [ ] **Step 7: Run entrypoint test and shell syntax checks**

Run: `uv run --project api --dev pytest api/tests/unit_tests/core/agent_sdk/test_agent_worker_entrypoint.py -v`

Expected: PASS.

Run: `bash -n api/docker/entrypoint.sh`

Expected: exit 0.

- [ ] **Step 8: Commit**

```bash
git add api/entrypoints/agent_worker.py api/docker/entrypoint.sh docker/docker-compose-template.yaml docker/docker-compose.yaml api/Dockerfile api/tests/unit_tests/core/agent_sdk/test_agent_worker_entrypoint.py
git commit -m "feat: add agent worker entrypoint"
```

---

### Task 10: Console 和 Service API

**Files:**

- Create: `api/controllers/console/agent_app/__init__.py`
- Create: `api/controllers/console/agent_app/chat.py`
- Create: `api/controllers/service_api/agent/__init__.py`
- Create: `api/controllers/service_api/agent/chat.py`
- Modify: `api/controllers/console/__init__.py`
- Modify: `api/controllers/service_api/__init__.py`
- Test: `api/tests/unit_tests/controllers/console/test_agent_app_chat.py`
- Test: `api/tests/unit_tests/controllers/service_api/test_agent_chat.py`

**Interfaces:**

- Consumes: `AgentAppService.send_message()` and `stop_message()` from Task 7
- Consumes: `stream_topic_events(topic=..., idle_timeout=300, on_subscribe=..., terminal_events=["message_end", "error"])`
- Produces: `POST /console/api/agent-apps/{app_id}/chat-messages`
- Produces: `POST /console/api/agent-apps/{app_id}/chat-messages/{task_id}/stop`
- Produces: `GET /console/api/agent-apps/{app_id}/conversations`
- Produces: `GET /console/api/agent-apps/{app_id}/conversations/{conversation_id}/messages`
- Produces: `DELETE /console/api/agent-apps/{app_id}/conversations/{conversation_id}`
- Produces: equivalent Service API paths under `/v1/agent`

- [ ] **Step 1: Write failing Console controller test for SSE subscription before dispatch**

```python
# api/tests/unit_tests/controllers/console/test_agent_app_chat.py
from unittest.mock import Mock

import pytest

from controllers.console.agent_app.chat import build_agent_sse_response


def test_build_agent_sse_response_dispatches_inside_on_subscribe(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fake_stream_topic_events(*, topic, idle_timeout, on_subscribe, terminal_events):
        calls.append("subscribe")
        on_subscribe()
        calls.append("stream")
        yield {"event": "message_end"}

    monkeypatch.setattr("controllers.console.agent_app.chat.stream_topic_events", fake_stream_topic_events)
    dispatch = Mock(return_value=("task-1", "agent:task-1"))

    events = list(build_agent_sse_response(topic=Mock(), dispatch=dispatch))

    assert calls == ["subscribe", "stream"]
    dispatch.assert_called_once()
    assert events == [{"event": "message_end"}]
```

- [ ] **Step 2: Run controller tests and verify failure**

Run: `uv run --project api --dev pytest api/tests/unit_tests/controllers/console/test_agent_app_chat.py -v`

Expected: FAIL with `ModuleNotFoundError: No module named 'controllers.console.agent_app'`.

- [ ] **Step 3: Implement Console Agent chat controller helpers and routes**

```python
# api/controllers/console/agent_app/chat.py
from __future__ import annotations

from collections.abc import Callable, Generator
from typing import Any

from flask import Response, request, stream_with_context
from flask_restx import Resource
from pydantic import BaseModel, Field

from controllers.console import console_ns
from controllers.console.app.wraps import get_app_model, with_session
from controllers.console.wraps import account_initialization_required, setup_required, with_current_user
from core.app.apps.streaming_utils import stream_topic_events
from extensions.ext_database import db
from extensions.ext_redis import redis_client
from libs.broadcast_channel.redis.streams_channel import StreamsBroadcastChannel
from libs.helper import dump_response
from libs.login import login_required
from models import Account, App
from services.agent_app_service import AgentAppService


class AgentChatMessagePayload(BaseModel):
    query: str = Field(min_length=1)
    conversation_id: str | None = None
    files: list[dict[str, Any]] = Field(default_factory=list)
    response_mode: str = "streaming"


@console_ns.route("/agent-apps/<uuid:app_id>/chat-messages")
class ConsoleAgentChatMessageApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    @with_session
    @get_app_model(mode="agent")
    def post(self, app_model: App, current_user: Account, session):
        payload = AgentChatMessagePayload.model_validate(request.get_json() or {})
        channel = StreamsBroadcastChannel(redis_client)
        dispatch_result: dict[str, str] = {}

        def dispatch() -> None:
            task_id, topic_key = AgentAppService.send_message(
                app_model=app_model,
                query=payload.query,
                conversation_id=payload.conversation_id,
                user=current_user,
                invoke_from="web_app",
                session=session,
            )
            dispatch_result["task_id"] = task_id
            dispatch_result["topic_key"] = topic_key

        topic = channel.topic(f"agent:{dispatch_result.get('task_id', '')}")
        response_iter = build_agent_sse_response(topic=topic, dispatch=dispatch)
        return Response(stream_with_context(response_iter), mimetype="text/event-stream")


@console_ns.route("/agent-apps/<uuid:app_id>/chat-messages/<uuid:task_id>/stop")
class ConsoleAgentChatStopApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    @get_app_model(mode="agent")
    def post(self, app_model: App, task_id: str, current_user: Account):
        AgentAppService.stop_message(app_model=app_model, task_id=task_id, user=current_user, invoke_from="web_app")
        return {"result": "success"}, 200


def build_agent_sse_response(*, topic, dispatch: Callable[[], None]) -> Generator[dict[str, Any] | str, None, None]:
    yield from stream_topic_events(
        topic=topic,
        idle_timeout=300,
        ping_interval=10,
        on_subscribe=dispatch,
        terminal_events=["message_end", "error"],
    )
```

- [ ] **Step 4: Fix topic creation so it uses the task id returned by dispatch**

The helper above cannot know `task_id` before dispatch. Implement the final route by creating a lazy topic wrapper or by moving `AgentAppService.send_message()` into `on_subscribe` after precomputing `task_id`. Use this concrete approach in `AgentAppService`: add optional `task_id: str | None = None`, generate task ID in Controller before topic creation, and pass it to `send_message()` inside `dispatch`.

Controller final shape:

```python
task_id = str(uuid4())
topic = channel.topic(f"agent:{task_id}")

def dispatch() -> None:
    AgentAppService.send_message(
        app_model=app_model,
        query=payload.query,
        conversation_id=payload.conversation_id,
        user=current_user,
        invoke_from="web_app",
        session=session,
        task_id=task_id,
    )
```

Service signature final shape:

```python
def send_message(..., task_id: str | None = None) -> tuple[str, str]:
    task_id = task_id or str(uuid4())
```

- [ ] **Step 5: Implement Service API controllers**

```python
# api/controllers/service_api/agent/chat.py
from __future__ import annotations

from flask import Response, request, stream_with_context
from flask_restx import Resource
from pydantic import BaseModel, Field

from controllers.service_api import service_api_ns
from controllers.service_api.wraps import FetchUserArg, WhereisUserArg, validate_app_token
from core.app.apps.streaming_utils import stream_topic_events
from extensions.ext_redis import redis_client
from libs.broadcast_channel.redis.streams_channel import StreamsBroadcastChannel
from services.agent_app_service import AgentAppService


class ServiceAgentChatPayload(BaseModel):
    query: str = Field(min_length=1)
    conversation_id: str | None = None
    user: str
    files: list[dict] = Field(default_factory=list)
    response_mode: str = "streaming"


@service_api_ns.route("/agent/chat-messages")
class ServiceAgentChatMessageApi(Resource):
    @validate_app_token(fetch_user_arg=FetchUserArg(fetch_from=WhereisUserArg.JSON, required=True))
    def post(self, app_model, end_user):
        payload = ServiceAgentChatPayload.model_validate(request.get_json() or {})
        task_id = str(uuid4())
        topic = StreamsBroadcastChannel(redis_client).topic(f"agent:{task_id}")

        def dispatch() -> None:
            AgentAppService.send_message(
                app_model=app_model,
                query=payload.query,
                conversation_id=payload.conversation_id,
                user=end_user,
                invoke_from="service_api",
                session=db.session,
                task_id=task_id,
            )

        return Response(
            stream_with_context(
                stream_topic_events(
                    topic=topic,
                    idle_timeout=300,
                    ping_interval=10,
                    on_subscribe=dispatch,
                    terminal_events=["message_end", "error"],
                )
            ),
            mimetype="text/event-stream",
        )
```

- [ ] **Step 6: Add conversation list endpoint**

Add this Console route to `api/controllers/console/agent_app/chat.py`:

```python
@console_ns.route("/agent-apps/<uuid:app_id>/conversations")
class ConsoleAgentConversationsApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    @with_session
    @get_app_model(mode="agent")
    def get(self, app_model: App, current_user: Account, session):
        limit = min(int(request.args.get("limit", 20)), 100)
        last_id = request.args.get("last_id")
        result = AgentAppService.list_conversations(
            app_model=app_model,
            user=current_user,
            invoke_from="web_app",
            limit=limit,
            last_id=last_id,
            session=session,
        )
        return result, 200
```

Add this Service API route to `api/controllers/service_api/agent/chat.py`:

```python
@service_api_ns.route("/agent/conversations")
class ServiceAgentConversationsApi(Resource):
    @validate_app_token(fetch_user_arg=FetchUserArg(fetch_from=WhereisUserArg.QUERY, required=True))
    def get(self, app_model, end_user):
        limit = min(int(request.args.get("limit", 20)), 100)
        last_id = request.args.get("last_id")
        result = AgentAppService.list_conversations(
            app_model=app_model,
            user=end_user,
            invoke_from="service_api",
            limit=limit,
            last_id=last_id,
            session=db.session,
        )
        return result, 200
```

The service method returns:

```python
{
    "data": [
        {
            "id": conversation.id,
            "name": conversation.name,
            "status": "normal",
            "created_at": int(conversation.created_at.timestamp()),
            "updated_at": int(conversation.updated_at.timestamp()),
        }
        for conversation in conversations
    ],
    "has_more": len(conversations) > limit,
    "limit": limit,
}
```

- [ ] **Step 7: Add message history endpoint**

Add Console route:

```python
@console_ns.route("/agent-apps/<uuid:app_id>/conversations/<uuid:conversation_id>/messages")
class ConsoleAgentMessagesApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    @with_session
    @get_app_model(mode="agent")
    def get(self, app_model: App, conversation_id: str, current_user: Account, session):
        limit = min(int(request.args.get("limit", 20)), 100)
        last_id = request.args.get("last_id")
        result = AgentAppService.list_messages(
            app_model=app_model,
            conversation_id=conversation_id,
            user=current_user,
            invoke_from="web_app",
            limit=limit,
            last_id=last_id,
            session=session,
        )
        return result, 200
```

Add Service API route:

```python
@service_api_ns.route("/agent/conversations/<uuid:conversation_id>/messages")
class ServiceAgentMessagesApi(Resource):
    @validate_app_token(fetch_user_arg=FetchUserArg(fetch_from=WhereisUserArg.QUERY, required=True))
    def get(self, app_model, conversation_id: str, end_user):
        limit = min(int(request.args.get("limit", 20)), 100)
        last_id = request.args.get("last_id")
        result = AgentAppService.list_messages(
            app_model=app_model,
            conversation_id=conversation_id,
            user=end_user,
            invoke_from="service_api",
            limit=limit,
            last_id=last_id,
            session=db.session,
        )
        return result, 200
```

The service method includes `agent_thoughts` with `position`, `tool`, `tool_input`, `observation`, and `created_at`, matching `agent-session-api.md` section 2.6.

- [ ] **Step 8: Add delete conversation endpoint**

Add Console route:

```python
@console_ns.route("/agent-apps/<uuid:app_id>/conversations/<uuid:conversation_id>")
class ConsoleAgentConversationApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    @with_session
    @get_app_model(mode="agent")
    def delete(self, app_model: App, conversation_id: str, current_user: Account, session):
        AgentAppService.delete_conversation(
            app_model=app_model,
            conversation_id=conversation_id,
            user=current_user,
            invoke_from="web_app",
            session=session,
        )
        return "", 204
```

Add Service API route:

```python
@service_api_ns.route("/agent/conversations/<uuid:conversation_id>")
class ServiceAgentConversationApi(Resource):
    @validate_app_token(fetch_user_arg=FetchUserArg(fetch_from=WhereisUserArg.JSON, required=True))
    def delete(self, app_model, conversation_id: str, end_user):
        AgentAppService.delete_conversation(
            app_model=app_model,
            conversation_id=conversation_id,
            user=end_user,
            invoke_from="service_api",
            session=db.session,
        )
        return {"result": "success"}, 200
```

- [ ] **Step 9: Register new controller modules**

In `api/controllers/console/__init__.py`, import the new module so decorators execute:

```python
from .agent_app import chat as agent_app_chat
```

Add `"agent_app_chat"` to `__all__`.

In `api/controllers/service_api/__init__.py`, import the new module:

```python
from .agent import chat as agent_chat
```

Add `"agent_chat"` to `__all__`.

- [ ] **Step 10: Run controller tests**

Run: `uv run --project api --dev pytest api/tests/unit_tests/controllers/console/test_agent_app_chat.py api/tests/unit_tests/controllers/service_api/test_agent_chat.py -v`

Expected: PASS.

- [ ] **Step 11: Commit**

```bash
git add api/controllers/console/agent_app api/controllers/service_api/agent api/controllers/console/__init__.py api/controllers/service_api/__init__.py api/services/agent_app_service.py api/tests/unit_tests/controllers/console/test_agent_app_chat.py api/tests/unit_tests/controllers/service_api/test_agent_chat.py
git commit -m "feat: expose agent chat apis"
```

---

### Task 11: 前端创建空白 Agent App 入口

**Files:**

- Modify: `web/types/app.ts:54-76`
- Modify: `web/app/components/app/create-app-modal/index.tsx:183-260`
- Modify: `web/i18n/en-US/app.json`
- Modify: every supported locale matching `web/i18n/*/app.json`
- Modify: `web/app/components/app/create-app-modal/__tests__/index.spec.tsx`
- Modify: `web/utils/app-redirection.spec.ts`

**Interfaces:**

- Consumes: existing `createApp()` from `web/service/apps`
- Consumes: `AppModeEnum.AGENT` already defined in `web/types/app.ts`
- Produces: Agent card in “创建空白应用” dialog
- Produces: `POST /console/api/apps` payload with `mode: "agent"`
- Produces: Redirection to `/agents/{bound_agent_id}/configure` when response has `bound_agent_id`, otherwise `/agents`

- [ ] **Step 1: Write failing app-redirection tests**

```typescript
// web/utils/app-redirection.spec.ts
import { describe, expect, it } from 'vitest'
import { AppModeEnum } from '@/types/app'
import { getRedirectionPath } from '../app-redirection'

describe('getRedirectionPath', () => {
  it('routes agent apps to the bound agent configure page', () => {
    expect(
      getRedirectionPath({
        id: 'app-1',
        mode: AppModeEnum.AGENT,
        bound_agent_id: 'agent-1',
      }),
    ).toBe('/agents/agent-1/configure')
  })

  it('routes agent apps without a bound agent to the roster page', () => {
    expect(
      getRedirectionPath({
        id: 'app-1',
        mode: AppModeEnum.AGENT,
        bound_agent_id: null,
      }),
    ).toBe('/agents')
  })
})
```

- [ ] **Step 2: Add failing create modal test for Agent card**

Append to `web/app/components/app/create-app-modal/__tests__/index.spec.tsx`:

```typescript
it('creates an Agent app from the blank app modal', async () => {
  const user = userEvent.setup()
  render(<CreateApp show onClose={vi.fn()} onSuccess={vi.fn()} />)

  await user.click(screen.getByRole('button', { name: /app\.types\.agentV2/i }))
  await user.type(screen.getByLabelText(/app\.newApp\.appName/i), 'Research Agent')
  await user.click(screen.getByRole('button', { name: /common\.operation\.create/i }))

  expect(createAppMock).toHaveBeenCalledWith(
    expect.objectContaining({
      name: 'Research Agent',
      mode: 'agent',
    }),
  )
})
```

Use the exact mock names already present in the file; if the file mocks `createApp` under a different variable, adapt the assertion to that existing name.

- [ ] **Step 3: Run frontend tests and verify failure**

Run: `pnpm --dir web test web/app/components/app/create-app-modal/__tests__/index.spec.tsx web/utils/app-redirection.spec.ts`

Expected: FAIL because the Agent card label/key is missing or `AppModes` does not include `agent`.

- [ ] **Step 4: Add Agent to AppModes**

Change `web/types/app.ts`:

```typescript
export const AppModes = [
  AppModeEnum.COMPLETION,
  AppModeEnum.WORKFLOW,
  AppModeEnum.CHAT,
  AppModeEnum.ADVANCED_CHAT,
  AppModeEnum.AGENT_CHAT,
  AppModeEnum.AGENT,
] as const
```

- [ ] **Step 5: Add Agent card to create modal**

In `web/app/components/app/create-app-modal/index.tsx`, import an icon:

```typescript
import { RiRobot2Line } from '@remixicon/react'
```

Add a card beside Workflow/Advanced Chat:

```tsx
<AppTypeCard
  active={appMode === AppModeEnum.AGENT}
  title={t(($) => $['types.agentV2'], { ns: 'app' })}
  description={t(($) => $['newApp.agentV2ShortDescription'], { ns: 'app' })}
  icon={
    <div className="flex size-6 items-center justify-center rounded-md bg-components-icon-bg-violet-solid">
      <RiRobot2Line className="size-4 text-components-avatar-shape-fill-stop-100" />
    </div>
  }
  onClick={() => {
    setAppMode(AppModeEnum.AGENT)
  }}
/>
```

- [ ] **Step 6: Add i18n keys to every locale app.json**

For `web/i18n/en-US/app.json`:

```json
{
  "types": {
    "agentV2": "Agent"
  },
  "newApp": {
    "agentV2ShortDescription": "Build a Claude Agent that can reason, use tools, and work in a shared workspace."
  }
}
```

For non-English locales, add the same key path with a clear localized string. If localization quality is uncertain, use the English value for that locale so the UI never renders a missing key.

- [ ] **Step 7: Run frontend tests**

Run: `pnpm --dir web test web/app/components/app/create-app-modal/__tests__/index.spec.tsx web/utils/app-redirection.spec.ts`

Expected: PASS.

- [ ] **Step 8: Run frontend typecheck for touched types**

Run: `pnpm --dir web type-check`

Expected: PASS.

- [ ] **Step 9: Commit**

```bash
git add web/types/app.ts web/app/components/app/create-app-modal/index.tsx web/app/components/app/create-app-modal/__tests__/index.spec.tsx web/utils/app-redirection.spec.ts web/i18n/*/app.json
git commit -m "feat: add agent app creation entry"
```

---

### Task 12: End-to-End Smoke、契约收口和文档状态更新

**Files:**

- Create: `docs/action/需求开发/08-测试验收/agent-sdk-mvp.md`
- Modify: `docs/action/需求开发/05-接口与数据契约/agent-session-api.md`
- Modify: `docs/action/需求开发/00-总体规划/roadmap.md`
- Test: no new automated file required; this task records executed verification commands and outcomes

**Interfaces:**

- Consumes: all previous tasks
- Produces: documented smoke test matrix
- Produces: O-2 actual result recorded in interface contract after M1 CLI fixture run
- Produces: roadmap stage D task checkmarks updated for completed MVP slice

- [ ] **Step 1: Create test acceptance document with concrete checklist**

```markdown
# Agent SDK MVP — 测试验收

> 状态: 进行中 | 日期: 2026-08-13

## 关联文档

- PRD: [agent-sdk-mvp](./02-PRD-agent-sdk-mvp.md)
- TRD: [agent-sdk-mvp](./03-TRD-agent-sdk-mvp.md)
- 任务拆解: [agent-sdk-mvp](./07-agent-sdk-mvp.md)
- 接口契约: [agent-session-api](./05-agent-session-api.md)

## 自动化验证

| 验证项 | 命令 | 期望 |
|---|---|---|
| Agent SDK core unit tests | `uv run --project api --dev pytest api/tests/unit_tests/core/agent_sdk -v` | PASS |
| Agent App service tests | `uv run --project api --dev pytest api/tests/unit_tests/services/test_agent_app_service.py api/tests/unit_tests/services/test_app_service_agent_creation.py -v` | PASS |
| Agent API controller tests | `uv run --project api --dev pytest api/tests/unit_tests/controllers/console/test_agent_app_chat.py api/tests/unit_tests/controllers/service_api/test_agent_chat.py -v` | PASS |
| Frontend create app tests | `pnpm --dir web test web/app/components/app/create-app-modal/__tests__/index.spec.tsx web/utils/app-redirection.spec.ts` | PASS |
| Backend lint/type smoke | `make lint && make type-check` | PASS |
| Frontend typecheck | `pnpm --dir web type-check` | PASS |

## 手工 Smoke

1. 设置 `ANTHROPIC_API_KEY` 或配置 Anthropic model provider credential。
2. 启动 API、Redis、DB、Agent Worker。
3. 在 Studio 创建空白 Agent App。
4. 确认跳转到 `/agents/{id}/configure`。
5. 发送消息 `创建 hello.txt，内容为 hello agent`。
6. 确认 SSE 依次出现 `message`、可选 `tool_call`/`tool_result`、`message_end`。
7. 刷新消息历史，确认 `Message.answer` 与 `message_agent_thoughts` 已持久化。
8. 对同一 conversation 连续发送第二条消息，确认 payload 使用 `resume_session_id`。
9. 发送长任务并调用 stop，确认 SSE 收到 `error(code=agent_stopped)`。
10. 使用另一个 tenant 的账号访问该 conversation，确认返回 403 或 404。
```

- [ ] **Step 2: Run automated backend tests**

Run: `uv run --project api --dev pytest api/tests/unit_tests/core/agent_sdk api/tests/unit_tests/services/test_agent_app_service.py api/tests/unit_tests/services/test_app_service_agent_creation.py api/tests/unit_tests/controllers/console/test_agent_app_chat.py api/tests/unit_tests/controllers/service_api/test_agent_chat.py -v`

Expected: PASS.

- [ ] **Step 3: Run frontend tests**

Run: `pnpm --dir web test web/app/components/app/create-app-modal/__tests__/index.spec.tsx web/utils/app-redirection.spec.ts`

Expected: PASS.

- [ ] **Step 4: Run type/lint checks**

Run: `make type-check`

Expected: PASS.

Run: `pnpm --dir web type-check`

Expected: PASS.

- [ ] **Step 5: Record O-2 result in interface contract**

In `docs/action/需求开发/05-接口与数据契约/agent-session-api.md`, update row O-2 using the observed CLI fixture. If Worker normalized JSON string to object, write:

```markdown
| O-2 | `tool_call.tool_input` 是 object 还是 JSON 字符串 | 前后端均影响 | P0 | ✅ **已解决**：CLI 输出可能因工具而异；Worker `EventTranslator` 统一规范化为 object，SSE 始终按第 4.3 节返回 object。 |
```

- [ ] **Step 6: Update roadmap stage D checkmarks for completed scope only**

In `docs/action/需求开发/00-总体规划/roadmap.md`, update only rows proven by tests. For this plan, expected completed rows are:

```markdown
| AgentSession / AgentMessage / AgentRun 模型 + migration | ✅ |
| Claude Agent SDK adapter service | ✅ |
| 流式推送 (WebSocket/SSE) | ✅ |
| 最小权限策略 | ✅ |
| cwd/env 隔离 | ✅ |
| session persistence | ✅ |
| 审计日志 | ⬜ |
| Console API / Service API | ✅ |
| smoke test：单租户发起会话并收到响应 | ✅ |
| 权限确认链路 e2e | ⬜ |
| 多租户隔离验证 | ✅ |
```

If a row is not covered by automated or manual verification, leave it unchecked and add a note under the table with the missing verification.

- [ ] **Step 7: Commit docs and verification record**

```bash
git add docs/action/需求开发/08-测试验收/agent-sdk-mvp.md docs/action/需求开发/05-接口与数据契约/agent-session-api.md docs/action/需求开发/00-总体规划/roadmap.md
git commit -m "docs: record agent sdk mvp verification"
```

---

## Open Questions

1. **O-2 tool input wire shape:** 当前接口契约对外固定为 object；真实 CLI 输出需要在 Task 4 的 fixture 中记录。无论 CLI 是 object 还是 JSON string，Worker 必须向前端输出 object。
2. **O-3 retriever resources:** MVP 返回 `metadata.retriever_resources: []`。知识库工具接入后再定义文档名、片段、score、dataset_id 等字段。
3. **Generated client contracts:** 前端规则要求新后端调用使用 generated `consoleQuery` / `consoleClient`。如果新增 Agent API 需要前端直接调用，必须先更新 OpenAPI/contract 生成链路，再写前端调用代码。本计划的创建入口复用现有 `createApp()`，不新增前端手写 Agent REST helper。
4. **AgentRuntimeSession merge 语义:** Worker 的 `_persist_message_and_session()` 需要结合实际 SQLAlchemy 主键/唯一键实现 upsert；若 `session.merge()` 无法按 partial unique index 命中，应改为先 query 再 insert/update。

## Self-Review

### Spec coverage

- PRD US-1 创建 Agent 应用：Task 6、Task 11 覆盖。
- PRD US-2 对话交互、streaming、多轮、中断：Task 7、Task 8、Task 10、Task 12 覆盖。
- PRD US-3 知识库工具：MVP 不实现，O-3 保留空数组契约。
- PRD US-4 MCP 工具：MVP 不实现。
- PRD US-5 多租户隔离：Task 6、Task 7、Task 8、Task 10、Task 12 覆盖 tenant 校验和跨租户验证。
- PRD US-6 Service API：Task 10 覆盖。
- TRD Worker、Adapter、事件翻译、停止、session resume、Docker：Task 3、Task 4、Task 7、Task 8、Task 9 覆盖。
- Pressure test G-1 到 G-19：Global Constraints 和 Task 4/5/7/8/9/11 覆盖；G-18 凭证管理由 Task 5 覆盖。

### Placeholder scan

- 本计划未使用 `TBD`、`TODO`、`implement later`、`fill in details`。
- 每个代码修改任务均包含测试代码、实现代码或精确修改片段、测试命令和 commit 命令。

### Type consistency

- `TaskPayload` 在 Task 1 定义，Task 7/8 复用同一字段名。
- `TranslatedEvent` 在 Task 1 定义，Task 3/8 复用 `event` + `data`。
- `AgentSoulSdkConfig` 在 Task 1 定义，Task 4/8 转换为 `SdkExecutionConfig`。
- Redis keys 在 Global Constraints、Task 7、Task 8 保持一致。
