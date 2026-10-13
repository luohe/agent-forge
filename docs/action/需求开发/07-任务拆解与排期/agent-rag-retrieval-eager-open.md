# eager 知识检索打开时序 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** eager 在 events 打开时用当前 principal 完成检索，超时或失败不污染 system prompt，前端能看到预置终态。

**Architecture:** Host 把 principal 放在发往 Node 的 events 请求头里。Node 仅在该会话没有正在中继的 events 时写入 `_SESSION_ACTOR_KEY`，再打开 Runner。容器仍只传 `session_id`。知识终态在 `events()` seed 里补发。

**Tech Stack:** Python aiohttp / pytest，React + Vitest。

## Global Constraints

- 请求头名是 `X-Dify-Actor-Type` 和 `X-Dify-Actor-Id`。不使用 query。
- Node → Runner 的 events GET 不带 actor。
- `actor_type` 只接受 `account`、`end_user`、`service_end_user`。
- 中继计数为 0 才在 events 路径覆盖 actor。`_messages` 和 `_runs` 始终覆盖。
- 不删除 `_SESSION_ACTOR_KEY` 条目。`open_events` 失败也必须把中继计数减回去。
- `EAGER_KNOWLEDGE_BUDGET_SECONDS = 3.0`。超时、`is_error`、空结果不写入 system prompt。
- 知识事件是 `system` 的 `knowledge_ready`、`knowledge_failed`、`knowledge_none`，seed 在 `runtime_state` 之后。
- 不把 actor 放进容器 launch，不移除反向映射。
- 用户没有要求提交时不创建 git commit。

---

### Task 1: Host 到 Node 的 actor 头，以及中继计数

**Files:**

- Modify: `api/core/agent_sdk/application/session_runtime/facade.py`
- Modify: `api/core/agent_sdk/application/session_runtime/ports.py`
- Modify: `api/core/agent_sdk/adapters/node_session_gateway.py`
- Modify: `api/core/agent_sdk/adapters/node_agent_client.py`
- Modify: `api/core/agent_sdk/adapters/node_http_transport.py`
- Modify: `api/core/agent_sdk/node/http_surface.py`
- Test: `api/tests/unit_tests/core/agent_sdk/application/session_runtime/test_facade.py`
- Test: `api/tests/unit_tests/core/agent_sdk/adapters/test_node_session_gateway.py`
- Test: `api/tests/unit_tests/core/agent_sdk/adapters/test_node_agent_client.py`
- Test: `api/tests/unit_tests/core/agent_sdk/node/test_node_http_surface.py`

**Interfaces:**

- Consumes: `RuntimePrincipal.actor_type` / `actor_id`
- Produces: `subscribe(key, session_id, *, actor_type=None, actor_id=None)`；`open_event_stream` 同样的关键字参数；Node 在 `open_events` 被调用前写入 `(app_id, role, session_id) → (actor_type, actor_id)`

- [x] **Step 1: 写失败测试**
- [x] **Step 2: 跑测试确认失败**
- [x] **Step 3: 实现头透传和中继计数**
- [x] **Step 4: 跑测试确认通过**

### Task 2: eager 短预算和失败不进 prompt

**Files:**

- Modify: `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py`
- Modify: `api/core/agent_sdk/adapters/node_knowledge_invoker.py`
- Test: `api/tests/unit_tests/core/agent_sdk/adapters/test_claude_agent_sdk_runtime.py`

**Interfaces:**

- Produces: `KnowledgeInjectOutcome`，取值 `injected` / `skipped` / `empty` / `failed`；`failed.reason` 含 `budget_timeout`

- [x] **Step 1: 写失败测试**
- [x] **Step 2: 跑测试确认失败**
- [x] **Step 3: 实现预算和 is_error 过滤**
- [x] **Step 4: 跑测试确认通过**

### Task 3: seed 知识终态

**Files:**

- Modify: `api/core/agent_sdk/application/runner/sdk_runtime_port.py`
- Modify: `api/core/agent_sdk/application/runner/session_actor.py`
- Modify: `api/core/agent_sdk/application/runner/sse_events.py`
- Test: `api/tests/unit_tests/core/agent_sdk/application/runner/test_session_actor.py`

- [x] **Step 1: 写失败测试**
- [x] **Step 2: 跑测试确认失败**
- [x] **Step 3: open 返回结果，events() seed 补发**
- [x] **Step 4: 跑测试确认通过**

### Task 4: 前端预置状态条

**Files:**

- Modify: `web/features/agent-v2/agent-detail/configure/components/preview/hooks/use-agent-session.ts`
- Modify: `web/features/agent-v2/agent-detail/configure/components/preview/preview-thread.tsx`
- Modify: `web/features/agent-v2/agent-detail/configure/components/preview/agent-session-chat.tsx`
- Test: `web/features/agent-v2/agent-detail/configure/components/preview/__tests__/use-agent-session.spec.tsx`

- [x] **Step 1: 写失败测试**
- [x] **Step 2: 跑测试确认失败**
- [x] **Step 3: 实现状态和状态条**
- [x] **Step 4: 跑测试确认通过**
