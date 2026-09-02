# Agent Console MVP 前端闭环 — 产品需求文档（PRD）

> 状态: 已废弃 | 日期: 2026-09-02
>
> **本文档属 agent-sdk-mvp 旧方案（Claude session 走数据库 + 全局 Worker + CLI subprocess），已于 2026-09-02 整族废弃归档。** 设计方向已被 app-runtime 容器化方案取代；但对应旧运行时代码（`api/core/agent_sdk/worker.py`、`adapter.py`、`event_translator.py` 等）仍部分存在于仓库且仍是主聊天链路，退役见活跃需求 [remove-legacy-agent-runtime](../../01-需求池/remove-legacy-agent-runtime.md)。取代方案见活跃目录 `04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md`，本族索引见 [README](./README.md)。
>
> （原状态行：状态：已确认 | 日期：2026-08-14）

## 关联文档

- 产品简报：[Agent Console MVP 前端闭环](./brief-agent-console-mvp-2026-08-14/brief.md)
- 上位 PRD：[Agent SDK MVP](./02-PRD-agent-sdk-mvp.md)
- TRD：[Agent Console MVP 前端闭环](./03-TRD-agent-console-mvp.md)
- 上位 TRD：[Agent SDK MVP](./03-TRD-agent-sdk-mvp.md)
- 现有接口契约：[Agent Session API](./05-agent-session-api.md)

## 1. 文档定位

本 PRD 定义 Agent SDK MVP 中 **Agent Console 前端闭环子范围**，优先跑通 Agent V2 创建、列表、配置和控制台调试主路径。

本 PRD 不替代上位《Agent SDK MVP》。Knowledge/MCP、预算、Service API 与总体多租户要求保持有效；本 PRD 只规定当前阶段先交付的 Console 产品体验。

## 2. 背景与问题

Agent V2 已有工作室创建入口、Roster/详情/Configure 组件、模型与 Prompt 配置 UI、Console streaming 对话、停止执行、Conversation/Message/Runtime Session 基础，以及 App 与 Agent 的创建绑定逻辑。

当前仍无法形成可用闭环：

1. 创建后跳到 `/agents/{agentId}/configure`，因 App Router 未挂载而 404。
2. 独立 `/agents` 列表及后端 roster 资源未完整接通。
3. 配置 UI 暴露了尚未证明运行生效的能力。
4. 页面使用 `agentId`，稳定 Chat API 使用 `appId`，身份映射不一致。
5. 保存成功不等于运行实际读取了该配置。
6. stop 最终以 `agent_stopped` error 结束，普通错误交互不适用。

## 3. 产品目标

核心闭环：

```text
工作室创建 Agent V2
→ 正常进入 Configure
→ 独立 /agents 列表可见
→ 保存真实生效的最小配置
→ Console 完成流式调试
→ 支持停止、多轮和重新进入
```

保存有效配置后完成一次正常流式回复，即达到本子范围核心完成标准。

完整发布门槛还包括：列表重进、同 Conversation 第二轮、主动停止、关键错误不锁死、权限和 tenant 隔离。

## 4. 非目标

- 发布后运行；
- Service API 或嵌入页验收；
- Agent Studio 整体重构；
- 完整 Conversation 管理中心；
- Runtime Cockpit；
- 新增 Knowledge、MCP、Files、Skills、Rules、Memory；
- 实时 `tool_call` / `tool_result` 新交互；
- Logs、Monitoring、Access 深度建设；
- Agent V2 重复展示于工作室默认列表；
- legacy `agent-chat` 改造。

## 5. 产品对象与入口

### 5.1 类型区分

| 类型 | 标识 | 主入口 | 本 PRD |
|---|---|---|---|
| legacy Agent | `agent-chat` | 工作室应用列表 | 不涉及 |
| Agent V2 | `agent` | 工作室创建 + 独立 `/agents` | 涉及 |

### 5.2 本轮对象关系

工作室创建 Agent V2 时，同一原子操作建立：

- `App(mode=agent)`；
- `Agent(scope=roster, source=agent_app, app_id=App.id)`；
- 初始配置记录；
- Agent workspace。

页面和用户以 Agent 为主要对象，运行与会话由绑定 App 承载。该关系不泛化到 workflow-only、纯 roster 或 imported Agent。

### 5.3 入口规则

- 工作室保留 Agent V2 创建卡片。
- `/agents` 是 Agent V2 主列表。
- Agent V2 不出现在工作室默认应用列表。
- 创建成功进入 `/agents/{agentId}/configure`。
- legacy Agent 继续由工作室管理。

## 6. 用户角色

### Editor / Agent 创建者

创建 Agent、配置最小参数、保存并在 Console 验证运行。

### Tenant Admin

确保 Agent、配置与会话只在当前工作空间和授权范围内可见。

### 权限原则

- 前端入口遵守 feature flag 与 Console RBAC。
- 隐藏入口不能替代后端授权。
- 列表、详情、保存、Chat、Stop、History 均校验 tenant 与资源归属。
- 不存在与无权限不得泄露资源存在性或绑定信息。

## 7. 用户故事

### US-1：创建 Agent V2

作为 Editor，我希望从工作室创建 Agent V2，以开始配置和调试。

验收：

- 有权限且功能开启时可创建。
- 创建期间防重复提交。
- App、Agent、初始配置和 workspace 原子创建，tenant 与绑定一致。
- 创建后进入有效 Configure，无 404。
- 失败不留半成品，不错误跳转。

### US-2：浏览独立列表

作为 Editor，我希望在 `/agents` 找到当前工作空间的 Agent，以重新进入配置。

验收：

- `/agents` 可直接访问和刷新。
- 新 Agent 无需发布即可出现。
- 不混入 legacy Agent，不在工作室默认列表重复显示。
- 点击进入对应 Configure。
- 有 loading、empty、error 状态。
- 不展示其他 tenant 或无权限 Agent。

### US-3：进入 Configure

- `/agents/{agentId}/configure` 可直接访问和刷新。
- `/agents/{agentId}` 进入默认 Configure。
- 非法 section、无效 Agent、无权限进入受控状态。
- 查询失败可重试，不无限 loading。

### US-4：保存最小配置

作为 Editor，我希望保存模型和 System Prompt，并让 Console 使用该配置。

验收：

- 可选择可用模型、填写非空 System Prompt。
- 新 Agent 初始处于“待配置”，不可直接运行。
- 只开放执行链验证生效的参数。
- 保存有进行中、成功、失败状态。
- 刷新后保存值存在。
- 后续调试读取保存后的有效配置，而非初始空配置或未保存修改。

### US-5：流式调试

- 配置有效后可发送非空消息。
- 首轮自动创建 Conversation。
- 页面实时展示文本和可选 Reasoning。
- `message_end` 后恢复输入。
- 第二轮复用同一 Conversation，保留上下文。
- 同一 Conversation 运行时禁止并发发送。

### US-6：停止执行

- 响应期间可停止。
- 停止后进入中间状态，禁止重复点击。
- `agent_stopped` 展示为“已停止”，不是系统故障。
- 保留已收到文本，停止后可继续或新会话。

### US-7：重新进入和恢复

- 保存配置可恢复。
- 当前/最近调试消息可恢复，或明确开始新会话。
- 恢复失败不阻塞新会话。
- Runtime Session 不暴露给用户管理。

### US-8：错误恢复

- 保存失败、模型不可用、Worker 失败、SSE 中断、超时均退出 loading。
- 保留适用数据，提供重试、更换模型、开始新会话等动作。
- 所有终态解除输入锁定。

## 8. 功能需求

### 8.1 P0：导航与路由

| 编号 | 需求 |
|---|---|
| FR-001 | 按 feature flag 和权限展示 Agents 导航。 |
| FR-002 | 挂载 `/agents`。 |
| FR-003 | 挂载 `/agents/{agentId}/configure`。 |
| FR-004 | `/agents/{agentId}` 默认进入 Configure。 |
| FR-005 | 非法 section、无效 Agent、无权限进入受控状态。 |
| FR-006 | 不可用的 Access/Logs/Monitoring 隐藏，不能留下断链。 |

### 8.2 P0：创建与列表

| 编号 | 需求 |
|---|---|
| FR-010 | 复用工作室 Agent App 创建链路。 |
| FR-011 | 原子产生 App、绑定 Agent、待配置初始记录和 workspace。 |
| FR-012 | 创建响应提供绑定 Agent ID。 |
| FR-013 | `/agents` 展示当前 tenant 用户可查看的 roster Agent。 |
| FR-014 | 新 Agent 创建后可被列表查询命中。 |
| FR-015 | 列表至少展示名称、图标和配置状态。 |
| FR-016 | 工作室默认列表继续排除 Agent V2。 |
| FR-017 | Roster 第二创建入口隐藏、禁用或统一复用主链路。 |

搜索、排序、Published/Draft 筛选为 P1，不得阻塞 P0。

### 8.3 P0：配置

必须开放：模型、System Prompt。

可开放但须验证 worker/adapter 已消费：`max_turns`、`effort`、`permission_mode`、`allowed_tools`、`disallowed_tools`。

默认隐藏/禁用：Files、Knowledge、MCP、Skills、未消费预算和其他不影响本次运行的字段。上位 PRD 要求不因此取消。

| 编号 | 需求 |
|---|---|
| FR-020 | Configure 加载当前 Console 实际使用的配置。 |
| FR-021 | 可编辑模型和 System Prompt。 |
| FR-022 | 仅验证生效的参数正常展示。 |
| FR-023 | 未接入能力隐藏或明确禁用。 |
| FR-024 | 保存持久化并生成 Console 可解析的有效配置。 |
| FR-025 | 未保存变更不得显示为已生效。 |
| FR-026 | 保存状态清晰。 |
| FR-027 | 刷新恢复最近成功保存配置。 |

### 8.4 P0：Console Chat

| 编号 | 需求 |
|---|---|
| FR-030 | 页面使用唯一、可信的 Agent/App 映射调用 Chat。 |
| FR-031 | 首轮建立并保存 `conversation_id`。 |
| FR-032 | 后续消息携带同一 `conversation_id`。 |
| FR-033 | 实时追加 `message.answer`。 |
| FR-034 | `message_end` 结束响应。 |
| FR-035 | `error` 进入可恢复终态。 |
| FR-036 | `reasoning_chunk` 可折叠展示且不阻塞正文。 |
| FR-037 | 未知事件、空流、解析失败、断线不得永久 loading。 |
| FR-038 | 保存 `task_id` 用于停止。 |
| FR-039 | 同 Conversation 响应时禁止再发送。 |
| FR-040 | 正常结束后允许下一轮。 |

产品要求用户只理解 Agent。具体实现必须选择唯一合同：页面从授权详情取得绑定 `appId` 后调用 `/agent-apps/{appId}`，或由服务端 Agent-ID 适配层解析。不得混用、猜测 ID 或接受客户端任意绑定。

### 8.5 P0：停止和恢复

| 编号 | 需求 |
|---|---|
| FR-050 | 运行中显示停止。 |
| FR-051 | 使用当前 SSE `task_id`。 |
| FR-052 | Stop 后进入“正在停止”，禁重复提交。 |
| FR-053 | `error.code=agent_stopped` 映射为“已停止”。 |
| FR-054 | 用户停止与普通失败反馈不同。 |
| FR-055 | 停止后保留内容并解除输入锁定。 |
| FR-060 | 重进可恢复最近消息或明确新会话。 |
| FR-061 | 历史至少恢复 query、answer、agent_thoughts。 |
| FR-062 | 恢复失败不阻塞新会话。 |
| FR-063 | 提供明确的新会话操作。 |

## 9. 页面要求

### `/agents`

- Loading：骨架。
- Empty：说明暂无 Agent，提供创建入口。
- Success：显示名称、图标、描述/角色、配置状态、可用更新时间。
- Error：失败信息与重试。

### `/agents/{agentId}/configure`

保留“配置区 + 调试区”工作台，不重做布局。

配置区：模型、System Prompt、验证生效的 SDK 参数、保存状态。

调试区：空状态、消息、输入、发送/停止、响应/停止/错误状态。

能力不能影响本轮运行时，优先隐藏；必须保留时禁用并解释，禁止可编辑保存后静默不生效。

## 10. 状态机

### 配置

```text
loading → clean
loading → load_error → retry
clean → edit → dirty → save → saving
saving → success → clean
saving → failure → dirty/save_error
```

Dirty 不得显示为已生效；本轮要求保存后才可调试。

### 调试

```text
idle → starting → streaming → completed → idle
                  ├→ stopping → stopped → idle
                  └→ failed → idle
```

`starting`、`streaming`、`stopping` 禁止同 Conversation 再发送。所有终态必须回到可操作状态。

## 11. 数据与接口产品合同

### Agent 列表

至少返回 Agent ID、名称、图标、描述/角色、配置状态、更新时间、可编辑能力；后端以 tenant 和 RBAC 为边界。

### Agent 详情与绑定

详情必须让前端安全取得展示、配置和运行所需数据。不得让前端猜测 App ID 或提交任意绑定。

### 配置版本

用户发送时实际使用“最近一次成功保存、被 Console 合同标记为有效的配置”。草稿、snapshot、发布的内部实现由 TRD决定，但界面必须准确表达未保存和已生效。

### SSE 最小合同

| 事件 | 用途 |
|---|---|
| `message` | 追加文本，取得 message/conversation/task 标识。 |
| `reasoning_chunk` | 可选推理。 |
| `message_end` | 正常完成和 usage。 |
| `error` | 失败或停止。 |

P0 不依赖实时 tool events。

### Stop

Stop HTTP 成功仅表示请求登记；最终以 SSE `agent_stopped` error 确认。若正常结束先发生，以 `message_end` 为准。

## 12. 权限与非功能需求

- Agent、App、配置、Conversation、Message、Runtime Session tenant 一致。
- Conversation/task 属于当前用户和调用来源。
- 跨 tenant ID 不可解析或运行。
- 客户端不能覆盖 tenant、workspace、owner、credential。
- 生产禁止 `bypassPermissions`。
- 页面刷新不能因缺少客户端状态而 404。
- 创建、保存、发送防重复提交。
- 不改变 legacy Agent 或其他 Chat UI 行为。

## 13. 验收场景

A. 创建到首次回复：创建 → Configure → 保存模型与唯一 Prompt → 刷新 → 发送 → 流式完成，并证明 worker 读取新配置。

B. 列表重进：从 `/agents` 找到对象并进入；工作室默认列表不重复展示。

C. 多轮：第二条消息使用同一 Conversation，并引用上一轮上下文。

D. 停止：取得 task ID 后停止，最终显示已停止、保留内容、恢复输入。

E. 错误：保存、模型、Worker、SSE、历史恢复失败均退出 loading 并有动作。

F. 安全：tenant B 或无权限账号不能读取 tenant A 的 Agent、配置、会话、消息或 task。

## 14. 发布门槛

- 创建后无 404；
- `/agents` 可访问，新 Agent 可见且可重进；
- App/Agent 原子创建和绑定测试通过；
- 保存、刷新恢复和运行生效通过；
- 正常流式回复通过；
- 同会话两轮通过；
- 主动停止通过；
- 错误不锁死；
- RBAC 与 tenant 隔离通过；
- legacy Agent 与其他 Chat UI 回归通过。

## 15. 风险与留给 TRD 的决策

风险：路由未挂、Roster 合同无实现、Agent/App ID 不一致、保存不等于运行、SSE 工具事件未显式支持、stop 为软停止、部署环境差异。

TRD 决策：Roster controller/service、App Router 结构、唯一 ID 映射、快照保存与激活、Conversation ID 持久化、SSE adapter、非 P0 feature gate 和测试替身策略。
