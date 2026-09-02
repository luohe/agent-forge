# Agent Console MVP 前端闭环 — 技术方案（TRD）

> 状态: 已废弃 | 日期: 2026-09-02
>
> **本文档属 agent-sdk-mvp 旧方案（Claude session 走数据库 + 全局 Worker + CLI subprocess），已于 2026-09-02 整族废弃归档。** 设计方向已被 app-runtime 容器化方案取代；但对应旧运行时代码（`api/core/agent_sdk/worker.py`、`adapter.py`、`event_translator.py` 等）仍部分存在于仓库且仍是主聊天链路，退役见活跃需求 [remove-legacy-agent-runtime](../../01-需求池/remove-legacy-agent-runtime.md)。取代方案见活跃目录 `04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md`，本族索引见 [README](./README.md)。
>
> （原状态行：状态：草稿 | 日期：2026-08-14）

## 关联文档

- PRD：[Agent Console MVP 前端闭环](./02-PRD-agent-console-mvp.md)
- 产品简报：[Agent Console MVP 前端闭环](./brief-agent-console-mvp-2026-08-14/brief.md)
- 上位 PRD：[Agent SDK MVP](./02-PRD-agent-sdk-mvp.md)
- 上位 TRD：[Agent SDK MVP](./03-TRD-agent-sdk-mvp.md)
- 接口契约：[Agent SDK MVP 接口与数据契约](./05-agent-session-api.md)
- UX设计：[Agent SDK MVP UX-designs](../../ux-designs)

## 1. 目标与边界

本 TRD 落地 Agent Console MVP P0：工作室创建 Agent V2 → 独立 roster 可见 → Configure 保存最小配置 → Console 流式调试 → 停止、多轮和最小恢复。

仅支持工作室创建的公开 Agent App：

```text
App(mode=agent)
  ← Agent.app_id
Agent(scope=roster, source=agent_app)
```

不处理 workflow-only、纯 roster、imported Agent 的运行解析，也不实现完整 Build/Preview/Publish、Knowledge、MCP、Files、Service API 或 Runtime Cockpit。

## 2. 事实与约束

| 事实 | 设计影响 |
|---|---|
| 工作室已创建 App、绑定 Agent、初始快照和 workspace。 | 复用此入口，不启用语义未落地的 roster 第二创建入口。 |
| `web/app` 缺少 `/agents` 路由。 | 补齐 App Router。 |
| roster 生成合同存在，Python controller/service 未找到真实实现和注册。 | 补齐真实 API，不把生成合同当实现。 |
| 已实现 Chat API 是 `/agent-apps/{app_id}/...`。 | P0 全部运行调用统一使用该 API。 |
| Roster Agent 使用 `Agent.app_id`；`backing_app_id` 用于 workflow-only。 | 本期 runtime App ID 只能取授权详情的 `app_id`，禁止 fallback。 |
| 初始 snapshot 为空，worker 当前缺模型时会默认使用 Sonnet。 | 建 readiness gate，worker fail closed。 |
| worker 可信读取 active snapshot；stop 最终为 499 error。 | 保存原子激活 snapshot；前端按 error code 映射停止。 |

## 3. 总体架构

```text
Studio POST /apps (mode=agent)
  └─ AppService transaction
       ├─ App(mode=agent)
       ├─ Agent(roster/agent_app, app_id=App.id)
       ├─ empty initial snapshot (not ready)
       └─ workspace

/agents routes → AgentRosterController/Service → Agent rows
       │
       ▼
/agents/{agentId}/configure
  ├─ authorized Agent detail/composer
  ├─ PUT composer: validate → immutable snapshot → activate
  └─ AgentConsoleRuntimeAdapter(agentId, runtimeAppId=Agent.app_id)
       ├─ /agent-apps/{appId}/chat-messages
       ├─ /agent-apps/{appId}/.../stop
       └─ /agent-apps/{appId}/conversations/.../messages
                 │
                 ▼
       existing AgentAppService → Redis worker → SSE
```

原则：

1. Agent 是页面身份，App 是运行资源。
2. Active immutable snapshot 是运行配置唯一事实来源。
3. 保存后对 Console 生效，但不等于外部发布。
4. Chat/Stop/History 使用唯一 Agent App API。
5. 绑定、模型、Prompt、权限或 tenant 任一校验失败即拒绝运行。

## 4. 路由与页面挂载

### 4.1 新增 App Router

```text
web/app/(commonLayout)/agents/page.tsx
web/app/(commonLayout)/agents/(agentDetailLayout)/[agentId]/layout.tsx
web/app/(commonLayout)/agents/(agentDetailLayout)/[agentId]/page.tsx
web/app/(commonLayout)/agents/(agentDetailLayout)/[agentId]/[section]/page.tsx
web/app/(commonLayout)/@detailSidebar/agents/[agentId]/sidebar-page.tsx
web/app/(commonLayout)/@detailSidebar/agents/[agentId]/[section]/page.tsx
```

| 文件 | 职责 |
|---|---|
| `agents/page.tsx` | 渲染现有 roster page。 |
| `[agentId]/layout.tsx` | 渲染现有 `AgentDetailLayout`。 |
| `[agentId]/page.tsx` | 重定向到 Configure。 |
| `[section]/page.tsx` | 白名单校验并渲染 `AgentDetailPage`。 |
| sidebar-page | 复用现有 `AgentDetailSidebar`。 |
| sidebar section page | 为合法详情 section 返回 sidebar slot。 |

Common layout 已有根级 `@detailSidebar/default.tsx`，无需新增 Agent default。

### 4.2 路由规则

- P0 可见 section 仅 `configure`。
- `/agents/{id}` → `/agents/{id}/configure`。
- 非法 section 统一 `notFound()`。
- feature flag 关闭时受控 not found。
- API 层负责不存在/跨 tenant/无权限的无泄露策略；客户端只渲染受控状态，不以重定向代替授权。
- Access/Logs/Monitoring 未验证前从导航隐藏。

测试覆盖列表/详情直接访问、硬刷新、默认跳转、非法 section、feature gate、无效/越权 ID。

## 5. Roster API 与可信绑定

### 5.1 P0 API

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/console/api/agent` | 当前 tenant roster 列表。 |
| GET | `/console/api/agent/{agent_id}` | Agent 详情和运行绑定。 |
| GET | `/console/api/agent/{agent_id}/composer` | 当前 Console 配置与 readiness。 |
| PUT | `/console/api/agent/{agent_id}/composer` | 保存最小配置并激活 snapshot。 |

`POST /agent` 不进入 P0。Roster 中已有创建入口隐藏或改为复用工作室 `POST /apps mode=agent`。

### 5.2 查询边界

Roster 查询固定：

```python
Agent.tenant_id == current_tenant_id
Agent.scope == AgentScope.ROSTER
Agent.source == AgentSource.AGENT_APP
Agent.status == AgentStatus.ACTIVE
```

详情/composer/绑定额外验证：

```python
Agent.app_id is not None
App.id == Agent.app_id
App.tenant_id == Agent.tenant_id
App.mode == AppMode.AGENT
```

不满足时 fail closed，禁止 fallback 到 `backing_app_id`。

### 5.3 最小响应

列表项至少返回：`id`、名称、描述、图标、`runtime_ready`、更新时间、`can_edit`。

详情/composer 返回授权后的 `app_id`、Agent 数据、runtime readiness、active snapshot 摘要。`app_id` 不能来自客户端任意输入。

### 5.4 权限

- 列表/详情/读取 composer：Agent roster view / `APP_VIEW_LAYOUT` 等价能力。
- 保存 composer：Agent roster edit / `APP_EDIT` 等价能力。
- Chat/Stop：现有 `APP_TEST_AND_RUN`。
- History：现有 `APP_VIEW_LAYOUT`。

最终 permission key 映射集中封装，避免 controller 分散判断。

## 6. 配置持久化与 Readiness

### 6.1 最小方案

本期不恢复完整 shared draft、debug-build 和 Publish 后端：

> 每次显式保存最小配置，都在单事务中创建新的 immutable `AgentConfigSnapshot`，并激活为 Console active snapshot。

- 创建：空初始 snapshot，待配置，不可调试。
- 未保存编辑：只在客户端内存，不影响运行。
- 保存：校验、创建 snapshot、切 active pointer。
- 发布：非本期；`active_config_is_published` 不作为 Console readiness。

### 6.2 创建状态

```python
agent.active_config_snapshot_id = initial_snapshot.id
agent.active_config_has_model = False
agent.active_config_is_published = False
```

初始空 snapshot 保留以兼容 active pointer 非空假设，但 Chat 必须拒绝运行。

### 6.3 Composer PUT 事务

只接受 P0 白名单：model、非空 system prompt，以及已验证消费的 `max_turns`、`effort`、`permission_mode`、allow/disallow tools。

步骤：

1. Tenant/scope/source/权限加载 Agent，`SELECT ... FOR UPDATE`。
2. 验证绑定 App。
3. 归一化和验证配置；禁止 `bypassPermissions`。
4. 与 active snapshot 的 canonical P0 JSON 比较；相同则 no-op。
5. 不同则创建下一 version immutable snapshot。
6. 原子更新 active pointer、`active_config_has_model=true`、updated fields。
7. 提交后返回 snapshot/version/`runtime_ready=true`。

Agent 行锁串行同 Agent 保存，唯一索引兜底。冲突有限重试或返回 409，不静默覆盖。

### 6.4 三层门禁

1. 前端 `runtime_ready=false` 时禁发，提示先保存模型和 Prompt。
2. Chat service 实际读取 active snapshot 并复验模型、Prompt，失败 422 `agent_config_not_ready`，不入队。
3. Worker 删除默认 Sonnet fallback；缺模型/Prompt fail closed，发布规范 error。

`active_config_has_model` 用于快速展示，运行以 snapshot 内容为最终事实。

### 6.5 前端保存

P0 改为显式保存：

- 保留 dirty 状态；
- 点击保存才 PUT；
- dirty 时发送提示先保存；
- 页面离开不 keepalive 自动保存，提示保存或放弃；
- 隐藏 Publish、Build、版本和未接入能力；
- 现有 Publish Bar 改成 Save Bar，避免第二套控件。

相同内容 no-op 防止版本膨胀。后续完整 draft 模型落地后再考虑 autosave。

## 7. Console Runtime Adapter

### 7.1 身份

```ts
type AgentConsoleRuntimeIdentity = {
  agentId: string
  runtimeAppId: string // authorized Agent.app_id
}
```

只有详情返回 `app_id` 且满足 roster/app-backed 约束时构造；否则显示不可运行，不发请求。

### 7.2 API 映射

```text
POST   /console/api/agent-apps/{runtimeAppId}/chat-messages
POST   /console/api/agent-apps/{runtimeAppId}/chat-messages/{taskId}/stop
GET    /console/api/agent-apps/{runtimeAppId}/conversations
GET    /console/api/agent-apps/{runtimeAppId}/conversations/{conversationId}/messages
DELETE /console/api/agent-apps/{runtimeAppId}/conversations/{conversationId}
```

移除 P0 对旧 `/agent/{agentId}/chat-messages...` 和 Suggested Questions 的依赖。

先补 OpenAPI 并重新生成 `consoleQuery`/`consoleClient`；不得手写重复 DTO。SSE 可复用已有 `ssePost` 边界，但请求/响应类型须与合同一致。

### 7.3 会话与历史

- 首轮不传 Conversation ID。
- 在首个 `message` 或 `message_end` 保存 conversation/task 标识。
- 后续复用 Conversation ID。
- `message_end` 后刷新 `runtimeAppId + conversationId` 历史，以落库数据回填。
- Error/stopped 保留 partial，不假定 answer 完整。
- Query key 必须含 runtimeAppId。
- Agent/App 切换或卸载时 abort，旧流不得写入新会话。
- 新增窄 `AgentAppHistoryAdapter`，仅映射 query、answer、created_at、agent_thoughts；不假设旧 MessageDetailResponse 兼容。

## 8. SSE 与停止

| 事件 | 行为 |
|---|---|
| message | 保存标识并追加 `answer`。 |
| reasoning_chunk | 折叠追加 reasoning；无 node_id 使用稳定默认桶。 |
| message_end | completed，记录 usage，刷新历史，释放输入。 |
| 普通 error | 保留 partial，failed，释放输入。 |
| `error.code=agent_stopped` | stopped，不显示系统故障。 |
| tool events | P0 不依赖，可忽略或历史展示。 |
| unknown | 诊断日志后继续，不阻塞。 |
| 空流/解析/网络/HTTP 错误 | failed，释放输入并提供恢复动作。 |

共享 parser 当前 error 分支不会进入 `onUnhandledEvent`；需让 error code 进入 Agent Console adapter/状态机。

状态机：

```text
idle → starting → streaming → completed → idle
                  ├→ stopping → stopped → idle
                  └→ failed → idle
```

Stop HTTP 200 只表示登记；继续等待 SSE。仅 `message_end` 成功，只有 `error.code=agent_stopped` 表示停止。

## 9. 后端运行链调整

### Chat service

- 加载 App 与 roster/agent_app Agent。
- 读取并验证 active snapshot 所属关系。
- 复验 readiness；失败 422，不入队。
- TaskPayload 捕获 active snapshot ID。

### Worker

- 保留 App→Agent→snapshot→Conversation→Message trusted chain。
- 删除默认模型 fallback。
- Snapshot 与 active pointer 不一致 fail closed。
- 缺模型/Prompt发布明确 error。
- TaskPayload 禁止 credential、snapshot override、app/workspace override。
- 配置激活后旧排队 payload 拒绝执行，并映射可重试 `agent_config_changed`。

## 10. 主要改动边界

```text
api/controllers/console/agent/                    # roster/composer resources
api/services/agent_roster_service.py               # roster/detail/save use cases
api/services/agent_app_service.py                  # readiness gate
api/services/app_service.py                        # 新建初始非 published
api/core/agent_sdk/worker.py                       # fail closed config
api/openapi/...                                    # roster + runtime routes
packages/contracts/generated/api/console/agent/    # 重新生成，禁止手改
web/app/(commonLayout)/agents/...                  # 路由
web/app/(commonLayout)/@detailSidebar/agents/...   # 侧栏路由
web/features/agent-v2/roster/...                   # 真实 API、隐藏第二创建入口
web/features/agent-v2/agent-detail/configure/...  # Save Bar、P0 配置、runtime adapter
web/service/base.ts                                # 传递 SSE error code
```

具体命名遵循最近 scoped `AGENTS.md` 和现有 Console/OpenAPI 约定。

## 11. 测试

### 后端

1. App/Agent/初始记录/workspace 原子创建，初始 not ready。
2. Roster list/detail 的 tenant、scope/source/status、权限和绑定过滤。
3. Save：缺模型/Prompt 422、新 snapshot、同配置 no-op、旧 snapshot 不变、冲突、越权拒绝。
4. Chat readiness：未配置拒绝，保存后捕获 active snapshot，错绑定/错 snapshot/跨 tenant 拒绝。
5. Worker：无默认模型，只读可信 active snapshot，旧 payload 拒绝。
6. Chat/Stop/List/History 的 App mode、RBAC、tenant、account/source 隔离。
7. SSE translator 与停止 499 error。
8. OpenAPI 生成产物一致性。

### 前端

1. 路由访问、刷新、跳转、非法 section、flag、无权限。
2. Roster 空/错/成功及创建后重进。
3. P0 表单和 not-ready 禁发。
4. Save 成功/失败/dirty。
5. Send/Stop/History 全部使用 `Agent.app_id`，禁止 backing_app_id 和 agentId 充当 appId。
6. SSE 全状态、unknown、无 message 仅 message_end。
7. 防并发、两轮、卸载 abort。
8. 历史窄 adapter。

### E2E

覆盖 PRD 场景 A–F。后端 integration tests 默认 CI-owned；真实 Worker/Redis/CLI 在受控环境烟测。

## 12. 迁移、回滚与观测

### 数据

- 新 Agent 的 `active_config_is_published=false`。
- 不无条件批量重写历史 published flag；它可能代表真实发布态。
- Console readiness 直接复验 snapshot，必要修复须先审计后写条件迁移。
- 不修改旧 snapshot；新保存创建新 immutable snapshot。

### 回滚

- 路由/API 可 feature gate。
- Save 事务失败 active pointer 不变。
- Readiness gate 异常时拒绝新运行，不破坏历史。
- 不删除旧 snapshot。

### 日志

记录 correlation ID、tenant/agent/app/snapshot/conversation/message/task 标识、snapshot version/readiness、保存 no-op/冲突、SSE 终态、worker 拒绝类别；不得记录 Prompt 原文、凭据或完整工具输出。

## 13. 实施顺序

1. Roster controller/service、OpenAPI、生成合同。
2. `/agents` 与详情/侧栏路由，消除 404。
3. Roster list/detail，验证工作室创建对象可见。
4. 初始状态、Save snapshot 事务和 readiness gate。
5. Worker fail closed。
6. Runtime adapter，迁移 Chat/Stop/History。
7. Configure 收敛、显式 Save Bar、隐藏非 P0。
8. SSE 状态机和历史 adapter。
9. 权限/tenant/回归和受控 E2E。

## 14. 技术决策

| 决策 | 结论 |
|---|---|
| 创建 | 复用工作室 `POST /apps mode=agent`。 |
| Runtime App ID | `Agent.app_id`；禁止 `backing_app_id` fallback。 |
| Chat API | 已实现 `/agent-apps/{appId}`。 |
| 配置生效 | 显式保存创建并激活 immutable snapshot。 |
| Autosave | P0 关闭。 |
| 发布 | P0 隐藏，与 Console readiness 分离。 |
| 初始快照 | 保留但 fail closed。 |
| 历史 published flag | 不批量改写。 |
| Tool SSE | P0 非依赖。 |
| 会话 UI | 当前会话 + 最小恢复。 |

## 15. 非阻塞未决项

1. Roster controller/resource 命名与 OpenAPI 文件位置。
2. Agent 权限与 APP 权限最终映射。
3. Snapshot canonical JSON/hash 实现。
4. 并发编辑 409+刷新或最后写入胜出；推荐 409。
5. Conversation ID 存 URL、session storage 或 Jotai。
6. History 扩展完整 DTO 或使用窄 adapter；推荐窄 adapter。
