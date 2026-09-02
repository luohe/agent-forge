# Claude Agent SDK Client 迁移 — 前端 TRD

> 状态: 已完成 | 日期: 2026-08-18 | 完成口径: 2026-09-02（前端主体已交付；`session-transport.ts` 仍手写待契约生成后迁 consoleClient，已拆 [contracts-regeneration-fix](../01-需求池/contracts-regeneration-fix.md)）

> 本文已按 **App 容器运行时 + preview/sessions surface** 重写。此前基于旧 SSE envelope（`contract_version`/`owner_generation`/`task_id` 过渡字段）与对象存储 SessionStore 方向的前端方案整篇作废。第一期前端**只做对话**，不做独立文件管理面板。

## 关联文档

- 架构设计: [App 容器运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- 设计压测: [App 容器运行时压测](./claude-agent-sdk-client-migration-app-runtime-pressure-test.md)
- 术语: [CONTEXT](./CONTEXT.md)
- 接口契约（**字段唯一权威**）: [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)
- 后端 TRD: [后端](./claude-agent-sdk-client-migration-backend.md)
- 数据 TRD: [数据与存储](./claude-agent-sdk-client-migration-data.md)
- 基础设施 TRD: [基础设施](./claude-agent-sdk-client-migration-infra.md)
- 集成 TRD: [SDK 与外部集成](./claude-agent-sdk-client-migration-integration.md)

> 本文所有代码路径为规划位置，**最终以实施为准**；所有接口字段不复制，以 [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md) 第 3、6 节为准。

## 概述

本文件定义 Agent Console Configure **Preview** 面板的 Session 对话前端：Session 列表、历史消息、发送消息（SSE 流式）、Stop、App 实例状态展示，以及消息输入框内的文件上传。

新方向下 Preview 访问的是「App 绑定节点的容器化运行时」，前端面对的是一个独立的 **preview/sessions surface**（契约第 3 节），**不复用旧 `chat-messages`**。前端不解析 Claude 私有会话文件；历史与刷新恢复都来自后端 `get_session_messages` 投影出的 `SessionMessageView[]`（契约第 6 节）。

第一期范围（对齐架构 14.2 与压测 G-14/G-15/G-16）：

- **做**：Session 列表（`list_sessions` 投影）、点击加载历史（`get_session_messages` 投影）、发送消息 SSE（首事件 `message_accepted`，乐观插入用户消息 + 生成中态）、Stop、App 实例状态（`initializing`/`ready`/`running`/`unavailable`/`maintenance`）进页查一次 + SSE 驱动。
- **不做**：独立 Workspace 文件树浏览/编辑/删除面板（延后第二期）、Session 删除/重命名/分享 UI、SSE 断点续传、实例状态轮询、多访问者隔离。

**Build 路径（`build-*`、`AgentBuildChat`）保持不变；Preview 是独立的 Session surface**，两条路径在 `right-panel-chat.tsx` 的 mode 分支处继续分流，互不复用运行时状态。

## 组件结构

新增文件集中在 preview 目录下、统一 `session-` / `use-agent-session` 前缀，与既有 `build-*`、`chat-*`（Build 复用）文件物理隔离，避免污染 Build 路径（路径最终以实施为准）：

```text
web/features/agent-v2/agent-detail/configure/components/preview/
├── use-agent-session.ts          # G-14：Session 原生 hook（列表/当前会话/消息/发送/流式/Stop/实例状态）
├── session-api.ts                # 基于 consoleClient/consoleQuery 的 Session 命令封装（create/list/get/stop/upload）
├── session-stream-adapter.ts     # SSE 协议适配唯一入口：event-stream → 类型化 Session 事件
├── session-command-state.ts      # client_message_id、pending 输入、当前 Run 生成态与去重水位
├── session-message-view.ts       # SessionMessageView 类型 + → Chat tree 映射（不复用 chat-history.ts）
├── session-list.tsx              # Session 列表 UI（进页 list_sessions 一次 + 手动刷新）
├── session-conversation.tsx      # 发送、Stop、文件引用，渲染既有 <Chat> 展示组件
├── session-instance-status.ts    # 实例状态归一 + 409/维护态 → UI 语义
├── session-error.ts              # error 事件（含 agent_stopped 中性停止）→ UI 语义映射
└── __tests__/                    # 组件与适配器测试（frontend-testing / docs/test.md 政策）
```

规则（web/AGENTS.md、`.claude/rules/web-frontend.md`）：

- **HTTP 一律走生成的 `consoleClient` / `consoleQuery`（`@/service/client`）**：create session、`list_sessions`、`get_session_messages`、`stop`、文件上传都是普通 JSON 请求，必须用生成客户端；**不新增手写 REST helper、不镜像 DTO、不直接改 generated contracts**。
- **SSE 是唯一协议适配例外**：发送消息返回 `text/event-stream`，无法经 JSON 化的 `consoleClient` 承接，因此**集中在 `session-stream-adapter.ts`**，不散落到页面组件，也不复用 `service/base.ts` 里为旧 workflow 事件写的 `handleStream` 分支。
- **不复用 `useChat` 管理 Session（G-14）**：`use-agent-session.ts` 自持 Session/消息/Run 状态；`<Chat>` 仅作为展示组件复用，输入为 `session-message-view.ts` 映射出的 Chat tree。

## 核心设计

### useAgentSession（G-14）

Session 管理不复用 `useChat`：`useChat` 的会话语义绑定旧 `conversation_id` / `parent_message_id` / Message 表与 workflow 回调，与 Session（平台 `session_id` 为主键、正文来自 SDK 投影、Run 不落库）语义不一致。新建 `use-agent-session.ts` 承载 Session 原生状态：

- 输入：`agentId`、当前 `sessionId`（可空，首发时创建）。
- 暴露（深接口，隐藏内部去重/流式细节）：
  - `sessions`：Session 列表（`session_id`、`title`、`updated_at`，字段见契约 3.3）。
  - `messages`：当前 Session 的 Chat tree（由 `SessionMessageView[]` 映射）。
  - `instanceStatus`：App 实例状态。
  - `send(text, files)`：发送并接管 SSE 流。
  - `stop()`：发送 Stop。
  - `selectSession(sessionId)` / `refreshSessions()`。
  - `runState`：`idle | pending | streaming | stopped | failed`。
- 生命周期数据流：
  1. **进页调 `list_sessions` 一次**（`consoleQuery ...preview.sessions.get`），得到列表；不轮询。
  2. **点击某 Session 调 `get_session_messages`**（`consoleQuery ...preview.sessions.bySessionId.get`），返回 `instance_status + SessionMessageView[]`（契约 3.3），映射为 Chat tree 展示。
  3. 发送消息见下节。
  4. 刷新/重进页：重复 1、2 从后端投影恢复历史，**不依赖浏览器内存、不做断点续传**。

### 发送消息与 SSE

发送时（对齐契约 3.1 / 3.4、架构 6.3、压测 G-16）：

1. 首发若无 `session_id`，先 `POST preview/sessions` 创建（经 `consoleClient`），拿到平台 UUID `session_id`。
2. 前端为每条消息与每次 Stop 生成 `client_message_id`（UUID），随请求发送，仅用于关联与诊断（**不承诺去重**）。
3. `text` 客户端可预校验 UTF-8 ≤ 65536 字节，但**后端 413 为权威**；空文本且无文件 422。
4. `POST preview/sessions/{session_id}/messages` **直接返回 SSE**；首事件 `message_accepted`。
5. **乐观插入**（G-16）：请求发起即在 Chat tree 追加本地用户消息，并进入「生成中」态；`message_accepted` 到达确认入队；普通消息不建立 per-turn 持久记录。
6. 输入框在生成过程中保持可用，支持 mid-turn 追加消息到同一 Session。

SSE 适配（`session-stream-adapter.ts` 唯一入口）：

- 沿用 Dify 单行 `data: {json}\n\n`，**不使用 SSE `event:` 行**；`: ping`（每 15s）心跳注释忽略。
- 保留并透传公共字段：`session_id`、`sdk_session_id`、`run_id`、`sequence`、`sdk_uuid`（字段以契约 3.4 为准；**不再有** `contract_version` / `owner_generation` / `task_id` 等旧过渡字段）。
- 事件处理：

  | 事件 | 前端动作 |
  |---|---|
  | `message_accepted` | 首事件，确认入队；用户消息由 pending 转 submitted，进入生成中态 |
  | `message` | 追加 `answer` **增量**（只来自 `StreamEvent` 的 `text_delta`，非累计；不与完整 `AssistantMessage.TextBlock`/`ResultMessage.result` 重复拼接） |
  | `agent_thought` | 工具调用/结果，关联键 `tool_use_id`；映射到 Chat tree 的 thought |
  | `message_end` | **当前 Run 成功结束**，结束生成中态，**不清空 Session**，输入框保持可用 |
  | `error` | 失败或中性 Stop；保留 `session_id`/`run_id`/诊断字段，交 `session-error.ts` 判定 |

- **按 `sequence` 去重与旧输出过滤**（新方向不再用 `owner_generation`）：`session-command-state.ts` 维护单 Session 单调水位，丢弃重复/乱序/旧 Run 迟到文本；Stop 后旧 Run 的迟到 `message` 一律忽略。
- **未知事件安全忽略**：仅记录安全类型名，不中断 Session、不抛错。
- **浏览器断开不 `interrupt`**：Run 在后端继续；重连后调 `get_session_messages` 恢复历史，不做 SSE 断点续传；每个 Run 的实时事件只绑定发起该消息的 SSE，其他页面靠刷新查看。

### SessionMessageView 与 Chat tree 映射

`session-message-view.ts` **新建独立类型，不复用 `MessageDetailResponse`，不复用 `chat-history.ts`，不从旧 Message 表重建正文**。正文唯一来源是后端 `get_session_messages` 投影（契约第 6 节：`id`/`role`/`content`/`created_at`/`run_id`/`tool_events`）。

映射职责：

- `role: user|assistant` → Chat tree 的问答节点（`isAnswer`）。
- `content` → 节点文本。
- `tool_events` → thought（关联 `tool_use_id`），与实时 `agent_thought` 表达一致。
- `id`（`sdk_uuid` 或平台消息 id）用于与 SSE 增量按 `sdk_uuid`/`sequence` 对齐去重。
- 生成结果复用既有展示组件 `<Chat>`（`ChatItemInTree[]`），**仅复用展示，不复用 `useChat` 的会话管理**。

SDK 可视化边界：`ThinkingBlock`、后台 Task 消息本期不启用；`ConversationResetMessage` 本期不开放 `/clear` UI。

### Stop

用户点击 Stop（契约 3.2、架构 6.2）：

1. `POST preview/sessions/{session_id}/stop`（`consoleClient`，带 `client_message_id`）→ `{ accepted: true }`；后端调 SDK `interrupt()` 并 drain 到 `ResultMessage`。
2. 当前显示回答立即停止视觉增量，**保留已显示文本**。
3. 收到 `error(code=agent_stopped, status=499)` 按**中性停止**处理：不显示失败 toast、不置错误态（`session-error.ts` 将其与真实失败区分）。
4. 输入框保持可用；下一条消息仍发往原 Session。Session 保留可继续，前端不实现 paused 队列/继续按钮。

### App 实例状态

状态取值：`initializing | ready | running | unavailable | maintenance`（契约 3.3）。呈现与获取（G-15）：

- **进页查一次**：`get_session_messages` / 列表响应携带 `instance_status`，进入页面读取一次。
- **SSE 驱动**：`message_end` / `error` / 请求 4xx 更新状态；**不轮询**。
- **不可用（409 `app_instance_unavailable`）**：绑定节点/容器不可用。前端展示明确「实例不可用，稍后重试」提示与**重试**动作（重试即重新发起原请求），不缓存、不排队、不转存（架构 18.1）。
- **维护态（409 `app_instance_maintenance`）**：超配额维护模式，提示仅可删文件（本期前端不做文件面板，仅文案说明）；禁用上传与发送。
- `initializing`（冷启动，G-13）：展示「启动中」态，接受首条消息冷启动延迟；就绪后正常发送。
- 其它错误码：`session_incompatible`（409）提示会话不兼容需新建；`access_revoked`（404）按访问失效处理。

### 文件上传（消息输入框内）

保留消息输入框上传按钮；**不做独立 Workspace 文件树面板**（架构 2 非目标、14.2）。流程（契约 3.5、架构 7）：

1. 选择文件 → `POST preview/sessions/files`（经 `consoleClient`，Console API 校验后流式代理到绑定 Node Agent；**不经 Dify Storage/OSS**）。
2. 约束：单文件 ≤ 10 MB、单次 ≤ 10 个、不限扩展名；客户端预校验数量/大小，后端为权威。
3. 成功返回结构化 `{ path, name, size }`（`path` 位于 workspace，如 `uploads/report.pdf`）。
4. 发送消息时把成功文件作为结构化 `files: [{ path, name }]` 随 `text` 一起提交（契约 3.1）；后端 Runner 校验路径属于 workspace 后把路径追加到用户文本末尾，Claude 用 Read 等工具自行读取。前端**不拼接路径进正文**。
5. 节点不可用时上传返回 409 `app_instance_unavailable`，同上给出重试提示；维护态禁用上传。

> 上传端点最终以 `05` 契约与生成 OpenAPI 为准；生成前不手写上传 helper，复用生成客户端的上传 mutation。

## 状态模型

浏览器仅持临时展示态；完整会话事实在节点本地 Claude 会话文件，Session 元数据在 PostgreSQL（易变字段在 Redis）。

```text
Session 列表:   loading | ready | empty | unavailable
当前 Session:   idle | loading-history | ready | unavailable
Run/输入:       idle | pending | streaming | stopped | failed
App 实例:       initializing | ready | running | unavailable | maintenance
```

- `pending`：乐观插入后、`message_accepted` 前。
- `streaming`：收到 `message` 增量中。
- `stopped`：`agent_stopped` 中性停止（非失败）。
- `failed`：真实 `error`（保留定位字段）。

## 修改清单

| 文件/区域 | 变更 | 原因 |
|---|---|---|
| `preview/use-agent-session.ts` | 新建：Session 原生 hook（列表/消息/发送/流式/Stop/实例状态） | G-14 不复用 useChat |
| `preview/session-api.ts` | 新建：基于 `consoleClient`/`consoleQuery` 的 Session 命令封装 | 走生成客户端，禁手写 helper |
| `preview/session-stream-adapter.ts` | 新建：SSE 唯一适配入口，保留公共字段、按 sequence 去重 | 协议适配例外集中 |
| `preview/session-command-state.ts` | 新建：`client_message_id`、pending 输入、Run 去重水位 | 乐观插入 + 旧输出过滤 |
| `preview/session-message-view.ts` | 新建：`SessionMessageView` 类型 + → Chat tree 映射 | 不复用 MessageDetailResponse |
| `preview/session-list.tsx` | 新建：Session 列表 UI | list_sessions 呈现 |
| `preview/session-conversation.tsx` | 新建：发送/Stop/文件引用，渲染 `<Chat>` | Preview 独立 surface |
| `preview/session-instance-status.ts` | 新建：实例状态归一 + 409/维护态语义 | G-15 状态展示 |
| `preview/session-error.ts` | 新建：`error`/`agent_stopped`/访问失效映射 | 中性停止 vs 真实失败 |
| `preview/right-panel-chat.tsx` | Preview 分支切到 Session surface，Build 分支不变 | Build 独立、Preview 独立 |
| `i18n/en-US/agent-v-2.json` + 全部 locale | 新增 Session 列表/实例状态/上传/停止/不可用文案 key，并同步 22 个 locale | i18n 全 locale 规范 |
| `packages/contracts` 生成产物 | 由后端 OpenAPI 生成 `preview/sessions` 系列端点与 `SessionMessageView` 类型 | 强类型契约，前端不手写 |

> `build-*`、`chat-conversation.tsx`、`chat-history.ts`、`chat-error.ts`、`service/base.ts` 等 Build 复用文件**不改**；Preview 仅在 `right-panel-chat.tsx` 的 mode 分支切换到新 Session surface。

## 配置 / i18n

- 无新增前端环境变量；端点前缀 `/console/api/agent/{agent_id}/preview/...` 由生成客户端携带。
- 用户可见文案必须使用 `web/i18n/en-US/` key（namespace `agentV2`，文件 `agent-v-2.json`）。新增/重命名 key 时**同步全部 22 个 locale**（`ar-TN … zh-Hant`），值需正确本地化。
- 需覆盖文案：实例状态（initializing/unavailable/maintenance）、不可用重试、Session 列表空态/加载、Stop、上传（数量/大小超限、成功、失败、节点不可用）、会话不兼容/访问失效。

## 验证方式

### 前端单元/组件测试（Vitest + RTL，政策见 `web/docs/test.md`）

- `message_accepted` 前乐观插入用户消息与生成中态。
- `message` 按 `sequence` 去重、丢弃乱序/旧 Run 迟到文本；`answer` 增量不重复拼接。
- `message_end` 结束当前 Run 但不清空 Session、输入框保持可用。
- `error(agent_stopped)` 中性停止：无失败 toast、保留已显示文本；真实 `error` 保留 `session_id`/`run_id`/诊断字段。
- 未知事件被安全忽略、不中断 Session。
- 进页 `list_sessions` 只调一次、点击 Session 触发 `get_session_messages`；刷新从投影恢复历史（不依赖内存）。
- 实例状态：进页读取 + SSE/409 驱动更新，无轮询；409 `app_instance_unavailable` 显示重试、`maintenance` 禁用上传/发送。
- 上传：数量>10 / 单文件>10MB 客户端预校验；成功后作为 `files:[{path,name}]` 随消息发送、正文不含路径。
- 64 KiB 文本边界与 413 展示。
- Preview 与 Build surface 状态隔离（切 mode 不串状态）。

### 浏览器 E2E（Cucumber/Playwright，`@agent-v2` + Preview 标签）

- Preview 首条消息流式增长；mid-turn 追加消息到同一 Session。
- Stop 后不再展示旧输出、随后继续原 Session。
- 刷新后从 `get_session_messages` 完整恢复历史。
- 节点不可用（409）展示可理解错误与重试；恢复后可继续。
- Session 列表加载与切换。

建议命令：

```bash
pnpm -C web typecheck
pnpm -C web test -- features/agent-v2/agent-detail/configure/components/preview
E2E_START_AGENT_BACKEND=1 pnpm -C e2e e2e -- --tags "@agent-v2 and @preview-session"
```

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 生成契约（`preview/sessions`）未就绪 | 前端无法接线 | 先按 05 契约 mock 类型开发适配器，契约生成后切生成客户端；不手写 helper 长期化 |
| SDK 输出新增事件类型 | 前端崩溃 | 未知事件安全忽略，仅记类型名 |
| 完整/增量文本重复 | 正文重复 | 只取 `text_delta` 增量，按 `sdk_uuid`/`sequence` 去重，不拼 `ResultMessage.result` |
| 冷启动 `initializing` 首条延迟 | 用户以为卡死 | 明确启动中态 + 文案，接受冷启动（G-13） |
| 节点不可用 409 频发 | 发送/上传失败 | 明确 unavailable 态 + 重试动作，不缓存不排队 |
| 复用 `useChat` 惯性 | 会话语义错配 Session | 强约束新建 `use-agent-session`，`<Chat>` 仅作展示复用 |
| 浏览器断开后误判失败 | 误报错误 | 断开不 interrupt、不报错；重连调 `get_session_messages` 恢复 |
