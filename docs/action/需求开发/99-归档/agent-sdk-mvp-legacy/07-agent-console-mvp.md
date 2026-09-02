# Agent Console MVP 前端闭环 Implementation Plan

> 状态: 已废弃 | 日期: 2026-09-02
>
> **本文档属 agent-sdk-mvp 旧方案（Claude session 走数据库 + 全局 Worker + CLI subprocess），已于 2026-09-02 整族废弃归档。** 设计方向已被 app-runtime 容器化方案取代；但对应旧运行时代码（`api/core/agent_sdk/worker.py`、`adapter.py`、`event_translator.py` 等）仍部分存在于仓库且仍是主聊天链路，退役见活跃需求 [remove-legacy-agent-runtime](../../01-需求池/remove-legacy-agent-runtime.md)。取代方案见活跃目录 `04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md`，本族索引见 [README](./README.md)。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让用户从工作室创建 Agent V2 后，能在独立 `/agents` 列表找到它、进入配置页保存最小配置、并在控制台完成一次成功的流式调试。

**Architecture:** 后端新增 `/console/api/agent/{agent_id}/*` roster + composer + chat adapter 控制器，内部按租户解析绑定 App 后复用已实现的 `AgentAppService`；配置保存原子创建并激活 immutable snapshot；worker 改为 fail-closed；前端补 `/agents` App Router 并复用现有 Agent V2 组件，对未接通能力禁用/隐藏。

**Tech Stack:** Python / Flask-RESTX / SQLAlchemy / Pydantic v2（后端）；Next.js App Router / React / TanStack Query / `@langgenius/dify-ui`（前端）；oRPC 生成合同（`@dify/contracts`）。

## Global Constraints

- 方案 A：仅实现 P0 的 8 条 `/agent/{agent_id}/*` 路由；versions / build-draft / sandbox / config-skills / config-files / api-keys / api-access / copy / drive / suggested-questions / referencing-workflows 一律不实现，对应 UI 禁用或隐藏、不发请求。
- 后端向前端既有 agent-id 契约对齐；agent-id chat/stop/history adapter 只在服务端按 `tenant_id + scope=roster + source=agent_app + status=active + app_id not null` 解析绑定 App，绝不接受客户端传入 `app_id` / `tenant_id` / `config_snapshot_id`。
- 新建 Agent 时 `active_config_is_published = False`；不批量改写历史数据；Console readiness 以 active snapshot 实际内容为准，不单独依赖 `active_config_has_model` 派生 flag 放行运行。
- readiness 三层 fail-closed：前端 `runtime_ready=false` 禁发 / `AgentAppService.send_message` 未就绪抛 422 `agent_config_not_ready` 不入队 / worker 删除 `claude-sonnet-5` fallback，缺 model 或 system_prompt 抛领域错误并发 error event。
- composer 保存：`SELECT ... FOR UPDATE` 锁 Agent → 校验 model provider/model 非空、`system_prompt.strip()` 非空、禁 `permission_mode=bypassPermissions` → 与 active snapshot 内容比较，相同则 no-op → 不同则建下一 version immutable `AgentConfigSnapshot` → 原子更新 `active_config_snapshot_id` + `active_config_has_model=True` → commit 后返回。P0 只接受白名单字段：`model`、`system_prompt`、`max_turns`、`effort`、`permission_mode`、`allowed_tools`、`disallowed_tools`；其余 422 `unsupported_runtime_config`。
- 不手改生成合同 `packages/contracts/generated/**`；先补 OpenAPI 再跑生成流程。
- 用户可见文案走 `web/i18n/en-US/` key 并同步所有 locale；前端新调用用 `@/service/client` 的 `consoleQuery`/`consoleClient`，不新增手写 REST helper。
- RBAC 映射：list/detail/composer-get → `APP_VIEW_LAYOUT` 等价；composer-put → `APP_EDIT` 等价；chat/stop → `APP_TEST_AND_RUN`；history → `APP_VIEW_LAYOUT`。跨租户/不存在/无权限统一受控不可发现（优先 404），不泄露资源信息。
- 触及 `api/models/**`、生成合同、tenant/RBAC 前先做影响面扫描；涉及 Agent runtime/权限用 `/agent-runtime-security`、`/tenant-boundary-review`。

---

## File Structure

后端：
- `api/services/agent_roster_service.py`（新增）：roster 列表、详情、composer 读写、绑定解析。
- `api/controllers/console/agent/__init__.py`（新增）：导出。
- `api/controllers/console/agent/roster.py`（新增）：list / detail / composer 路由。
- `api/controllers/console/agent/chat.py`（新增）：agent-id chat/stop/conversations/messages adapter。
- `api/controllers/console/__init__.py`（改）：注册新控制器。
- `api/services/app_service.py`（改）：创建段 `active_config_is_published=False`。
- `api/services/agent_app_service.py`（改）：`send_message` readiness gate。
- `api/core/agent_sdk/worker.py`（改）：删除模型 fallback，fail-closed。
- `api/openapi/**`（改）：补 8 条路由定义。

前端：
- `web/app/(commonLayout)/agents/page.tsx`（新增）
- `web/app/(commonLayout)/agents/(agentDetailLayout)/[agentId]/layout.tsx`、`page.tsx`、`[section]/page.tsx`（新增）
- `web/app/(commonLayout)/@detailSidebar/agents/[agentId]/sidebar-page.tsx`、`[section]/page.tsx`（新增）
- `web/app/components/main-nav/routes.ts`（改）：加 feature-gated `/agents`
- `web/features/agent-v2/agent-detail/navigation.tsx`（改）：P0 仅 Configure
- `web/features/agent-v2/agent-detail/configure/**`（改）：Save Bar 状态、Debug Header 配置来源、未接通禁用、Roster 状态

---

### Task 1: Agent roster service — 列表与详情

**Files:**
- Create: `api/services/agent_roster_service.py`
- Test: `api/tests/unit_tests/services/test_agent_roster_service.py`

**Interfaces:**
- Produces:
  - `list_roster_agents(*, session, tenant_id: str, limit: int, page: int, sort_by: str, name: str | None, is_created_by_me: bool, account_id: str) -> tuple[list[Agent], bool]`（返回项 + has_more）
  - `get_roster_agent(*, session, tenant_id: str, agent_id: str) -> Agent | None`（受控，越权/不存在返回 None）
  - `resolve_runtime_app(*, session, tenant_id: str, agent_id: str) -> App | None`（解析绑定 App，供 Task 5 chat adapter 复用）

- [ ] **Step 1: Write the failing test**

```python
# api/tests/unit_tests/services/test_agent_roster_service.py
def test_list_only_returns_active_roster_agent_apps(sqlite_session, tenant_a):
    _make_agent_app(sqlite_session, tenant_a, name="visible")
    _make_workflow_only_agent(sqlite_session, tenant_a)  # scope=workflow_only
    agents, has_more = agent_roster_service.list_roster_agents(
        session=sqlite_session, tenant_id=tenant_a.id,
        limit=30, page=1, sort_by="last_modified", name=None,
        is_created_by_me=False, account_id="acc-1",
    )
    assert [a.name for a in agents] == ["visible"]
    assert has_more is False

def test_get_roster_agent_cross_tenant_returns_none(sqlite_session, tenant_a, tenant_b):
    agent = _make_agent_app(sqlite_session, tenant_a, name="a")
    assert agent_roster_service.get_roster_agent(
        session=sqlite_session, tenant_id=tenant_b.id, agent_id=agent.id) is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --project api pytest api/tests/unit_tests/services/test_agent_roster_service.py -v`
Expected: FAIL（模块/函数未定义）

- [ ] **Step 3: Write minimal implementation**

```python
# api/services/agent_roster_service.py
from sqlalchemy import select
from sqlalchemy.orm import Session
from models.agent import Agent, AgentScope, AgentSource, AgentStatus, APP_BACKED_AGENT_SOURCES
from models.model import App, AppMode

def _roster_filters(tenant_id: str):
    return [
        Agent.tenant_id == tenant_id,
        Agent.scope == AgentScope.ROSTER,
        Agent.source.in_(APP_BACKED_AGENT_SOURCES),
        Agent.status == AgentStatus.ACTIVE,
        Agent.app_id.is_not(None),
    ]

def list_roster_agents(*, session, tenant_id, limit, page, sort_by, name, is_created_by_me, account_id):
    conds = _roster_filters(tenant_id)
    if name:
        conds.append(Agent.name.ilike(f"%{name}%"))
    if is_created_by_me:
        conds.append(Agent.created_by == account_id)
    stmt = select(Agent).where(*conds).order_by(Agent.updated_at.desc())
    rows = session.scalars(stmt.limit(limit + 1).offset((page - 1) * limit)).all()
    has_more = len(rows) > limit
    return list(rows[:limit]), has_more

def get_roster_agent(*, session, tenant_id, agent_id):
    return session.scalars(select(Agent).where(Agent.id == agent_id, *_roster_filters(tenant_id))).one_or_none()

def resolve_runtime_app(*, session, tenant_id, agent_id):
    agent = get_roster_agent(session=session, tenant_id=tenant_id, agent_id=agent_id)
    if agent is None:
        return None
    return session.scalars(
        select(App).where(App.id == agent.app_id, App.tenant_id == tenant_id, App.mode == AppMode.AGENT)
    ).one_or_none()
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run --project api pytest api/tests/unit_tests/services/test_agent_roster_service.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add api/services/agent_roster_service.py api/tests/unit_tests/services/test_agent_roster_service.py
git commit -m "feat: add agent roster service list/detail/resolve"
```

---

### Task 2: Composer 读取与保存激活（后端）

**Files:**
- Modify: `api/services/agent_roster_service.py`
- Test: `api/tests/unit_tests/services/test_agent_roster_service.py`

**Interfaces:**
- Consumes: `get_roster_agent`（Task 1）
- Produces:
  - `get_composer(*, session, tenant_id, agent_id) -> dict`（含 `agent_soul`、`active_config_snapshot`、`runtime_ready`）
  - `save_composer(*, session, tenant_id, agent_id, account_id, soul: dict) -> dict`（返回新 `snapshot_id`、`version`、`runtime_ready`）
  - 异常：`AgentConfigNotReadyError`、`UnsupportedRuntimeConfigError`、`AgentConfigConflictError`

- [ ] **Step 1: Write the failing test**

```python
def test_save_composer_creates_active_snapshot_when_model_and_prompt_present(sqlite_session, tenant_a):
    agent = _make_agent_app(sqlite_session, tenant_a, name="a")  # 初始空 snapshot v1
    result = agent_roster_service.save_composer(
        session=sqlite_session, tenant_id=tenant_a.id, agent_id=agent.id, account_id="acc-1",
        soul={"model": {"model_provider": "anthropic", "model": "claude-sonnet-5"},
              "prompt": {"system_prompt": "You are helpful."}},
    )
    assert result["version"] == 2
    assert result["runtime_ready"] is True
    sqlite_session.refresh(agent)
    assert agent.active_config_snapshot_id == result["snapshot_id"]
    assert agent.active_config_has_model is True

def test_save_composer_rejects_missing_model(sqlite_session, tenant_a):
    agent = _make_agent_app(sqlite_session, tenant_a, name="a")
    with pytest.raises(agent_roster_service.AgentConfigNotReadyError):
        agent_roster_service.save_composer(
            session=sqlite_session, tenant_id=tenant_a.id, agent_id=agent.id, account_id="acc-1",
            soul={"prompt": {"system_prompt": "hi"}})

def test_save_composer_noop_when_identical(sqlite_session, tenant_a):
    agent = _make_agent_app(sqlite_session, tenant_a, name="a")
    soul = {"model": {"model_provider": "anthropic", "model": "claude-sonnet-5"},
            "prompt": {"system_prompt": "hi"}}
    first = agent_roster_service.save_composer(session=sqlite_session, tenant_id=tenant_a.id, agent_id=agent.id, account_id="acc-1", soul=soul)
    second = agent_roster_service.save_composer(session=sqlite_session, tenant_id=tenant_a.id, agent_id=agent.id, account_id="acc-1", soul=soul)
    assert second["snapshot_id"] == first["snapshot_id"]
    assert second["version"] == first["version"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --project api pytest api/tests/unit_tests/services/test_agent_roster_service.py -k composer -v`
Expected: FAIL（save_composer 未定义）

- [ ] **Step 3: Write minimal implementation**

```python
# api/services/agent_roster_service.py（追加）
from sqlalchemy import func
from models.agent import AgentConfigSnapshot
from models.agent_config_entities import AgentSoulConfig

class AgentConfigNotReadyError(Exception): ...
class UnsupportedRuntimeConfigError(Exception): ...
class AgentConfigConflictError(Exception): ...

_ALLOWED_SDK = {"max_turns", "effort", "permission_mode", "allowed_tools", "disallowed_tools"}

def _validate_soul(soul: dict) -> AgentSoulConfig:
    model = (soul or {}).get("model") or {}
    prompt = (soul or {}).get("prompt") or {}
    if not model.get("model_provider") or not model.get("model"):
        raise AgentConfigNotReadyError("model provider and model are required")
    if not (prompt.get("system_prompt") or "").strip():
        raise AgentConfigNotReadyError("system_prompt must not be empty")
    sdk = (soul.get("sdk") or {})
    if sdk.get("permission_mode") == "bypassPermissions":
        raise UnsupportedRuntimeConfigError("bypassPermissions is not allowed")
    if set(sdk) - _ALLOWED_SDK:
        raise UnsupportedRuntimeConfigError("unsupported sdk fields")
    return AgentSoulConfig.model_validate(soul)

def get_composer(*, session, tenant_id, agent_id):
    agent = get_roster_agent(session=session, tenant_id=tenant_id, agent_id=agent_id)
    if agent is None:
        return None
    snap = session.get(AgentConfigSnapshot, agent.active_config_snapshot_id)
    return {
        "agent_soul": snap.config_snapshot.model_dump() if snap else {},
        "active_config_snapshot": {"id": snap.id, "version": snap.version} if snap else None,
        "runtime_ready": bool(agent.active_config_has_model),
    }

def save_composer(*, session, tenant_id, agent_id, account_id, soul):
    config = _validate_soul(soul)
    agent = session.scalars(
        select(Agent).where(Agent.id == agent_id, *_roster_filters(tenant_id)).with_for_update()
    ).one_or_none()
    if agent is None:
        raise AgentConfigNotReadyError("agent not found")
    current = session.get(AgentConfigSnapshot, agent.active_config_snapshot_id)
    if current and current.config_snapshot.model_dump() == config.model_dump():
        return {"snapshot_id": current.id, "version": current.version, "runtime_ready": True}
    next_version = (session.scalar(
        select(func.max(AgentConfigSnapshot.version)).where(AgentConfigSnapshot.agent_id == agent.id)) or 0) + 1
    snap = AgentConfigSnapshot(tenant_id=tenant_id, agent_id=agent.id, version=next_version,
                               config_snapshot=config, summary=f"Console save v{next_version}", created_by=account_id)
    session.add(snap)
    session.flush()
    agent.active_config_snapshot_id = snap.id
    agent.active_config_has_model = True
    agent.updated_by = account_id
    session.commit()
    return {"snapshot_id": snap.id, "version": snap.version, "runtime_ready": True}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run --project api pytest api/tests/unit_tests/services/test_agent_roster_service.py -k composer -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add api/services/agent_roster_service.py api/tests/unit_tests/services/test_agent_roster_service.py
git commit -m "feat: add composer read/save with atomic snapshot activation"
```

---

### Task 3: 创建态修正 + worker fail-closed + send_message readiness gate

**Files:**
- Modify: `api/services/app_service.py:638`
- Modify: `api/core/agent_sdk/worker.py:196`
- Modify: `api/services/agent_app_service.py`（`send_message` readiness）
- Test: `api/tests/unit_tests/services/test_app_service_agent_creation.py`、`api/tests/unit_tests/core/agent_sdk/test_worker.py`、`api/tests/unit_tests/services/test_agent_app_service.py`

**Interfaces:**
- Consumes: 无新依赖
- Produces: `send_message` 在未就绪时抛 `AgentConfigNotReadyError`（复用 Task 2 异常或等价 422 映射）

- [ ] **Step 1: Write the failing tests**

```python
# test_app_service_agent_creation.py
def test_new_agent_app_is_not_published(sqlite_session, tenant_a, account):
    app = app_service.create_app(...mode="agent"...)
    agent = sqlite_session.query(Agent).filter_by(app_id=app.id).one()
    assert agent.active_config_is_published is False
    assert agent.active_config_has_model is False

# test_worker.py
def test_worker_fails_closed_when_snapshot_has_no_model(worker_ctx_without_model):
    with pytest.raises(AgentConfigError):
        worker._build_execution_config(worker_ctx_without_model)

# test_agent_app_service.py
def test_send_message_rejects_when_not_runtime_ready(sqlite_session, tenant_a):
    agent = _make_agent_app(sqlite_session, tenant_a)  # 空 snapshot
    with pytest.raises(AgentConfigNotReadyError):
        AgentAppService(...).send_message(query="hi", ...)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run --project api pytest api/tests/unit_tests/services/test_app_service_agent_creation.py::test_new_agent_app_is_not_published api/tests/unit_tests/core/agent_sdk/test_worker.py -k fails_closed -v`
Expected: FAIL

- [ ] **Step 3: Write minimal implementation**

```python
# app_service.py:638
agent.active_config_is_published = False

# worker.py:196 —— 删除 fallback
model_cfg = ownership.config_snapshot.model
if model_cfg is None or not model_cfg.model:
    raise AgentConfigError("agent config snapshot has no model")
model = model_cfg.model

# agent_app_service.py send_message —— 入队前
snapshot = self._load_active_snapshot(agent)
model_cfg = snapshot.config_snapshot.model if snapshot else None
prompt = snapshot.config_snapshot.prompt.system_prompt if snapshot else ""
if not (model_cfg and model_cfg.model and (prompt or "").strip()):
    raise AgentConfigNotReadyError("agent config not ready")
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --project api pytest api/tests/unit_tests/services/test_app_service_agent_creation.py api/tests/unit_tests/core/agent_sdk/test_worker.py api/tests/unit_tests/services/test_agent_app_service.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add api/services/app_service.py api/core/agent_sdk/worker.py api/services/agent_app_service.py api/tests/unit_tests
git commit -m "fix: fail closed on unready agent config across create/worker/send"
```

---

### Task 4: Roster controller（list / detail / composer）

**Files:**
- Create: `api/controllers/console/agent/__init__.py`、`api/controllers/console/agent/roster.py`
- Modify: `api/controllers/console/__init__.py`
- Test: `api/tests/unit_tests/controllers/console/test_agent_roster.py`

**Interfaces:**
- Consumes: `agent_roster_service.list_roster_agents/get_roster_agent/get_composer/save_composer`（Task 1/2）
- Produces（HTTP）：`GET /console/api/agent`、`GET /console/api/agent/{agent_id}`、`GET|PUT /console/api/agent/{agent_id}/composer`

- [ ] **Step 1: Write the failing test**

```python
def test_get_agent_list_scoped_to_tenant(client, auth_headers_tenant_a):
    resp = client.get("/console/api/agent?page=1&limit=30", headers=auth_headers_tenant_a)
    assert resp.status_code == 200
    assert "data" in resp.json and "has_more" in resp.json

def test_get_agent_detail_cross_tenant_is_not_found(client, auth_headers_tenant_b, agent_in_tenant_a):
    resp = client.get(f"/console/api/agent/{agent_in_tenant_a.id}", headers=auth_headers_tenant_b)
    assert resp.status_code == 404

def test_put_composer_missing_model_returns_422(client, auth_headers_tenant_a, agent_in_tenant_a):
    resp = client.put(f"/console/api/agent/{agent_in_tenant_a.id}/composer",
                      json={"variant": "agent_app", "agent_soul": {"prompt": {"system_prompt": "hi"}}},
                      headers=auth_headers_tenant_a)
    assert resp.status_code == 422
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --project api pytest api/tests/unit_tests/controllers/console/test_agent_roster.py -v`
Expected: FAIL（路由未注册，404/无模块）

- [ ] **Step 3: Write minimal implementation**

`roster.py`：按现有 `agent_app/chat.py` 的 `console_ns.route` + RBAC 装饰模式实现四个 Resource，映射 §Global Constraints 的 RBAC；异常 → 404/422。`console/__init__.py` 加 `from .agent import roster as agent_roster` 并加入注册列表。

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run --project api pytest api/tests/unit_tests/controllers/console/test_agent_roster.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add api/controllers/console/agent/ api/controllers/console/__init__.py api/tests/unit_tests/controllers/console/test_agent_roster.py
git commit -m "feat: expose agent roster and composer console apis"
```

---

### Task 5: Agent-id chat adapter（chat / stop / conversations / messages）

**Files:**
- Create: `api/controllers/console/agent/chat.py`
- Modify: `api/controllers/console/__init__.py`
- Test: `api/tests/unit_tests/controllers/console/test_agent_roster_chat.py`

**Interfaces:**
- Consumes: `agent_roster_service.resolve_runtime_app`（Task 1）、`AgentAppService`（已实现）
- Produces（HTTP）：`POST /console/api/agent/{agent_id}/chat-messages`、`POST .../chat-messages/{task_id}/stop`、`GET .../conversations`、`GET .../conversations/{conversation_id}/messages`

- [ ] **Step 1: Write the failing test**

```python
def test_agent_chat_resolves_binding_and_delegates(client, auth_headers_tenant_a, agent_in_tenant_a, monkeypatch):
    called = {}
    monkeypatch.setattr(AgentAppService, "send_message", lambda self, **kw: called.update(kw) or _sse_stub())
    resp = client.post(f"/console/api/agent/{agent_in_tenant_a.id}/chat-messages",
                       json={"query": "hi"}, headers=auth_headers_tenant_a)
    assert resp.status_code == 200
    assert called["app"].id == agent_in_tenant_a.app_id  # 服务端解析，非客户端传入

def test_agent_chat_cross_tenant_is_not_found(client, auth_headers_tenant_b, agent_in_tenant_a):
    resp = client.post(f"/console/api/agent/{agent_in_tenant_a.id}/chat-messages",
                       json={"query": "hi"}, headers=auth_headers_tenant_b)
    assert resp.status_code == 404
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --project api pytest api/tests/unit_tests/controllers/console/test_agent_roster_chat.py -v`
Expected: FAIL

- [ ] **Step 3: Write minimal implementation**

`chat.py`：四个 Resource，先 `resolve_runtime_app(tenant, agent_id)`，None → 404；拿到 App 后调用现有 `AgentAppService` 的 send/stop/list/messages；SSE 复用现有 `stream_topic_events`。payload 复用 `AgentChatMessagePayload`。`console/__init__.py` 注册。

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run --project api pytest api/tests/unit_tests/controllers/console/test_agent_roster_chat.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add api/controllers/console/agent/chat.py api/controllers/console/__init__.py api/tests/unit_tests/controllers/console/test_agent_roster_chat.py
git commit -m "feat: add agent-id chat adapter delegating to agent app service"
```

---

### Task 6: OpenAPI + 生成合同对齐

**Files:**
- Modify: `api/openapi/**`（8 条路由定义）
- Regenerate: `packages/contracts/generated/api/console/agent/*`
- Test: 合同一致性检查命令

**Interfaces:**
- Consumes: Task 4/5 已实现的路由
- Produces: `consoleQuery.agent.get` / `byAgentId.get` / `byAgentId.composer.get|put` / `byAgentId.chatMessages...` 解析到真实后端

- [ ] **Step 1: 写/更新 OpenAPI 定义**

为 8 条路由补 request/response schema（list 分页、detail readiness、composer soul、chat SSE）。

- [ ] **Step 2: 运行生成流程**

Run: 项目既定的合同生成命令（按 `packages/contracts` README）。
Expected: `generated/api/console/agent/*` 更新。

- [ ] **Step 3: 运行合同一致性检查**

Run: 项目 CI 合同校验命令。
Expected: PASS，无 drift。

- [ ] **Step 4: Commit**

```bash
git add api/openapi packages/contracts/generated/api/console/agent
git commit -m "chore: regenerate agent console contracts for roster p0"
```

---

### Task 7: 前端路由挂载

**Files:**
- Create: `web/app/(commonLayout)/agents/page.tsx`、`(agentDetailLayout)/[agentId]/layout.tsx`、`[agentId]/page.tsx`、`[agentId]/[section]/page.tsx`
- Create: `web/app/(commonLayout)/@detailSidebar/agents/[agentId]/sidebar-page.tsx`、`[section]/page.tsx`
- Modify: `web/app/components/main-nav/routes.ts`、`web/features/agent-v2/agent-detail/navigation.tsx`
- Test: `web/app/(commonLayout)/agents/__tests__/routing.spec.tsx`

**Interfaces:**
- Consumes: 现有 `RosterPage`、`AgentDetailLayout`、`AgentDetailPage`、`AgentDetailSidebar`
- Produces: 可访问的 `/agents`、`/agents/{id}`、`/agents/{id}/configure`

- [ ] **Step 1: Write the failing test**

```tsx
it('renders roster at /agents', () => { render(<AgentsPage />); expect(screen.getByRole('heading', { name: /agents/i })).toBeInTheDocument() })
it('redirects /agents/{id} to configure', () => { /* assert redirect('/agents/x/configure') */ })
it('unknown section calls notFound', () => { /* assert notFound called */ })
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd web && pnpm vitest run app/\(commonLayout\)/agents`
Expected: FAIL（文件不存在）

- [ ] **Step 3: Write minimal implementation**

薄页转发现有 feature 组件；`[agentId]/page.tsx` 服务端 redirect 到 configure；`[section]/page.tsx` 白名单校验非 `configure` → `notFound()`；`routes.ts` 加 feature-gated + `agent.manage` 的 `/agents`；`navigation.tsx` P0 仅保留 Configure 项。

- [ ] **Step 4: Run test to verify it passes**

Run: `cd web && pnpm vitest run app/\(commonLayout\)/agents`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add web/app/\(commonLayout\)/agents web/app/\(commonLayout\)/@detailSidebar/agents web/app/components/main-nav/routes.ts web/features/agent-v2/agent-detail/navigation.tsx
git commit -m "feat: mount agents app router and detail sidebar"
```

---

### Task 8: 前端配置/调试状态与未接通处置

**Files:**
- Modify: `web/features/agent-v2/agent-detail/configure/components/orchestrate/publish-bar.tsx`（→ Save Bar 状态）
- Modify: `web/features/agent-v2/agent-detail/configure/components/preview/header.tsx`（配置来源、pending-new-session）
- Modify: orchestrate 各 section（未接通禁用+说明）、roster 列表（空/错/无权限）
- Modify: `web/i18n/en-US/**` + 所有 locale（新 key）
- Test: `web/features/agent-v2/agent-detail/configure/components/__tests__/*.spec.tsx`

**Interfaces:**
- Consumes: `consoleQuery.agent.byAgentId.composer`（Task 6）、`runtime_ready`
- Produces: 状态驱动的 Save/Debug UI

- [ ] **Step 1: Write the failing test**

```tsx
it('disables send when runtime not ready', () => { render(<Configure agent={{runtime_ready:false}} />); expect(screen.getByRole('button',{name:/send/i})).toBeDisabled() })
it('shows saved-ready after successful save', async () => { /* save → assert "已保存，可调试" */ })
it('keeps conversation and shows pending-new-session after save', async () => { /* assert 提示存在且历史保留 */ })
it('maps agent_stopped to neutral stopped, input re-enabled', () => { /* assert 非 destructive 且可输入 */ })
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd web && pnpm vitest run features/agent-v2/agent-detail/configure`
Expected: FAIL

- [ ] **Step 3: Write minimal implementation**

改造 publish-bar 为 Save Bar 状态机（待配置/dirty/saving/saved/error）；Debug header 显示当前配置来源与保存后 pending-new-session；未接通 section 用 disabled + i18n 说明；roster 列表补空/错/无权限；保存后不清空对话、下一条 message 开新 conversation。chat 请求确认命中 `/agent/{agentId}/chat-messages`（现状已如此）。

- [ ] **Step 4: Run test to verify it passes**

Run: `cd web && pnpm vitest run features/agent-v2/agent-detail/configure`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add web/features/agent-v2 web/i18n
git commit -m "feat: agent console save/debug state and disabled unwired capabilities"
```

---

### Task 9: 端到端与回归验证

**Files:**
- Test: `e2e/features/agent-v2/**`（扩展）；后端 targeted 回归

**Interfaces:**
- Consumes: Task 1-8 全部

- [ ] **Step 1: 写 E2E 场景**

创建 → configure 无 404 → 保存模型+Prompt → 首轮流式 → 第二轮同 conversation → 停止得 agent_stopped → 返回 /agents 重进配置仍在。

- [ ] **Step 2: 跑多租户/RBAC 越权**

tenant B / 无权限账号访问 tenant A 的 detail/composer/chat/stop/history → 均受控拒绝。

- [ ] **Step 3: 跑 legacy 回归**

`agent-chat` 与其他 Chat UI 不受影响。

- [ ] **Step 4: 全量 targeted 验证**

Run: 后端 `uv run --project api pytest` 相关目录；前端 `cd web && pnpm typecheck && pnpm vitest run`。
Expected: PASS。

- [ ] **Step 5: Commit**

```bash
git add e2e api/tests web
git commit -m "test: agent console mvp e2e and multi-tenant regression"
```

---

## Open Questions

- Roster 的 Published/Draft 筛选与“待配置/可调试”并存展示方式（实现前澄清）。
- Build/Preview 两模式在真实可用性核验后的 disabled 文案。
- Access/Logs/Monitoring 在 P0 是否保留可点击，取决于路由与合同验收。
