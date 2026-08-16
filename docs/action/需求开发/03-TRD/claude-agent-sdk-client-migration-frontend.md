# Claude Agent SDK Client 迁移 — 前端 TRD

> 状态: 草稿 | 日期: 2026-08-16

## 关联文档

- PRD: [Claude Agent SDK Client 迁移](../02-PRD/claude-agent-sdk-client-migration/prd.md)
- 架构设计: [Claude Agent SDK Client 迁移架构设计](../04-架构设计/claude-agent-sdk-client-migration-session-runtime-architecture.md)
- 架构决策: [Claude Agent SDK Client 迁移架构决策](../10-决策记录/claude-agent-sdk-client-migration-session-runtime-decisions.md)
- 术语: [CONTEXT](./CONTEXT.md)
- 后端 TRD: [后端](./claude-agent-sdk-client-migration-backend.md)
- 数据 TRD: [数据与存储](./claude-agent-sdk-client-migration-data.md)
- 集成 TRD: [SDK 与外部集成](./claude-agent-sdk-client-migration-integration.md)
- 基础设施 TRD: [基础设施](./claude-agent-sdk-client-migration-infra.md)
- 接口契约: [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)

## 概述

本文件定义 Agent Console Configure Preview 的 Session UI 和 SSE 适配。前端不解析 Claude 私有 Transcript；刷新时调用后端 Session Reader 获取已转换的 Preview Message View。当前 MVP 支持一条 Session 内持续输入、mid-turn 补充消息、Stop、刷新恢复和最小多轮；不实现 Session 列表、标题编辑、删除/TTL UI、分支或分享。

## 组件结构

```text
web/features/agent-v2/agent-detail/configure/components/preview/
├── preview-session-api.ts            # 生成 client 的 Preview Session 命令封装
├── session-runtime.ts                # Session pointer、刷新加载、Runner 状态
├── session-command-state.ts          # 本地 client_message_id、pending 输入
├── session-stream-adapter.ts         # 新 SSE envelope → useChat callbacks
├── chat-conversation.tsx             # 发送、Stop、文件引用
├── chat-history.ts                   # Session Reader Message View → Chat tree
├── chat-error.ts                     # 安全错误和 Stop 中性处理
└── __tests__/
```

禁止为新 API 新增手写 REST helper；所有 HTTP 调用通过生成的 `consoleClient` / `consoleQuery`。SSE 是协议适配例外，集中在 `session-stream-adapter.ts`，不散落到页面组件。

## 核心设计

### Preview Session 初始化与刷新

Agent Detail 增加 Preview Session pointer，不能复用 Build 的 `debug_conversation_id`。Configure Preview 初始化：

1. 读取 tenant-scoped Agent Detail 的 `preview_session_id`；
2. 若存在，调用 Session Reader；
3. 后端返回 Shared Session Store 转换的 Preview Message View；
4. 追加尚未进入 Transcript 的 pending Input；
5. 按 SDK UUID、client_message_id、sequence 去重；
6. 若 Session active，重新订阅 Event Stream；若 idle，仅展示历史，下一次发送自动 Wakeup。

Session Reader 返回 unavailable/deleted/incompatible 时显示安全状态，不从旧 Message 表重建完整正文。

### 发送消息

- 输入框在 Claude 生成中保持可用；
- 前端为每次普通消息和 Stop 创建 `client_message_id` UUID；
- 文本按 UTF-8 限制 64 KiB；客户端可预校验，但后端 413 是权威；
- 发送成功立即插入本地用户消息，状态为 pending；
- 普通消息不建立 per-turn 持久记录；
- 文件先走现有上传 API，目标路径为 Agent Workspace；命令提交 file 元数据含 `workspace_path`；
- Session Runner 自动在消息文本尾部注入文件路径；Claude 通过 Read 工具自行读取；
- 偶发重复语义可接受，前端不得因相同文本强行折叠。

### Stop

用户点击 Stop 后：

1. 发送同一 Session 的 Stop 命令；
2. 当前显示中的回答立即停止视觉增量；
3. 保留已经显示文本；
4. 收到 `error(code=agent_stopped)` 时按现有中性停止处理，不显示失败 toast；
5. 输入框保持可用；下一条消息仍发送到原 Session。

前端不实现 paused 队列、继续按钮或 Restart 强制逻辑。Restart 仅表示创建新的 Session 上下文，使用当前配置。

### SSE 适配

继续使用 JSON `data:` 行内的 `event` 字段；当前 parser 不使用 SSE `event:` 行。最小事件：

| 事件 | 前端动作 |
|---|---|
| `message` | 追加 `answer` delta |
| `message_end` | 当前 SDK Run 完成，结束本次生成状态，Session 保持可输入 |
| `error` | 失败或中性 Stop；保留定位字段 |
| `reasoning_chunk` | 当前 MVP 默认不展示，保留 hook |
| `agent_thought` | 本期文件工具（Read/Write/Edit/Grep/Glob）映射为 thought；关联键为 tool_use_id |
| `agent_log` | 后续背景任务/限流信息 |

公共字段：`contract_version`、`session_id`、`sdk_session_id`、`run_id`、`sequence`、`sdk_uuid`。为兼容当前 parser，后端同时提供 `task_id`、`conversation_id`、`id` 过渡字段；字段定义以接口契约为准。

适配器必须：

- 按 `session_id + owner_generation + sequence` 丢弃旧 owner/重复/乱序输出；
- Stop 后忽略旧 Run 的迟到文本；
- 错误分支保留 session/run/diagnostic 定位，不能像当前 parser 一样置空；
- 未知事件只记录安全类型名，不中断 Session；
- `message_end` 表示 Run 结束，不清空 Session。

### SDK 消息可视化边界

- `StreamEvent` 文本 delta → `message`；
- `AssistantMessage.TextBlock` 不重复追加；没有 partial 时才降级输出；
- `ResultMessage.result` 不拼接到已显示文本；
- `ThinkingBlock`、工具、后台 Task 消息本期不启用；
- 后续工具统一映射 `agent_thought`，不使用当前前端不支持的 `tool_call/tool_result`；
- `ConversationResetMessage` 本期只诊断，不开放 `/clear` UI。

## 状态模型

```text
Session view: loading | ready | active | unavailable
Input view: pending | submitted | interrupted | failed
Output view: streaming | completed | stopped | failed
```

这些状态仅是浏览器临时展示；完整会话事实在 Shared Session Store，长期 Session 元数据在 PostgreSQL。

## 修改清单

| 文件/区域 | 变更 | 原因 |
|---|---|---|
| `web/service/base.ts` | 支持 Session envelope、保留 error 定位、回调扩展 | 新 SSE 契约 |
| `preview/chat-conversation.tsx` | Session 命令、持续输入、Stop | 交互语义 |
| `preview/chat-runtime.tsx` | Agent Detail pointer + Session Reader | 刷新恢复 |
| `preview/chat-history.ts` | Session Message View 映射 | 不依赖 Message 正文 |
| `preview/chat-error.ts` | `agent_stopped` 与安全错误映射 | Run/Session 状态 |
| `composer-session.tsx` | Preview Session state 初始化 | 不再只用内存 conversation |
| `agent-v-2.json` 及全 locale | unavailable/size/streaming 文案 | i18n 规范 |
| `packages/contracts` 生成产物 | Session API/SSE 类型 | 强类型契约 |

## 验证方式

### 前端单元/组件测试

- 64 KiB 边界和 413 显示；
- 发送中输入仍可用；
- `message` sequence 去重；
- `message_end` 结束 Run 不清 Session；
- Stop 后旧 delta 被忽略，`agent_stopped` 无失败 toast；
- `error` 保留 session/run/diagnostic；
- 刷新合并 Transcript 与 pending Input；
- Preview 与 Build pointer 隔离。

### Browser E2E

- Preview 第一条消息流式增长；
- mid-turn 发送补充消息；
- Stop 后不再展示旧输出、随后继续原 Session；
- 刷新后完整 Transcript 恢复；
- Worker A idle 后 Worker B 恢复；
- 更新 Agent 配置后旧 Session 使用最新配置；
- 文件引用、64 KiB 拒绝、双租户隔离；
- Session Store unavailable 的可理解错误。

建议命令：

```bash
E2E_START_AGENT_BACKEND=1 pnpm -C e2e e2e -- --tags "@agent-v2 and @preview-runtime"
pnpm -C web typecheck
```

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 当前 parser 错误事件丢 ID | 刷新/错误错位 | 新适配器保留 envelope |
| SDK 输出新增类型 | 前端崩溃 | 未知事件安全忽略 |
| 完整/partial 文本重复 | 文本重复 | partial 优先、SDK UUID/sequence 去重 |
| Session Store 读慢 | Preview 首屏延迟 | loading 态、明确 unavailable、后续分页 |
| Stop 后缓冲输出 | 用户仍看到旧回答 | run watermark 与 owner generation 过滤 |
