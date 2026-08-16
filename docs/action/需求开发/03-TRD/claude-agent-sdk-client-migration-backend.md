# Claude Agent SDK Client 迁移 — 后端 TRD

> 状态: 草稿 | 日期: 2026-08-16

## 关联文档

- PRD: [Claude Agent SDK Client 迁移](../02-PRD/claude-agent-sdk-client-migration/prd.md)
- 架构设计: [Claude Agent SDK Client 迁移架构设计](../04-架构设计/claude-agent-sdk-client-migration-session-runtime-architecture.md)
- 架构决策: [Claude Agent SDK Client 迁移架构决策](../10-决策记录/claude-agent-sdk-client-migration-session-runtime-decisions.md)
- 术语: [CONTEXT](./CONTEXT.md)
- 数据 TRD: [数据与存储](./claude-agent-sdk-client-migration-data.md)
- 前端 TRD: [前端](./claude-agent-sdk-client-migration-frontend.md)
- 集成 TRD: [SDK 与外部集成](./claude-agent-sdk-client-migration-integration.md)
- 基础设施 TRD: [基础设施](./claude-agent-sdk-client-migration-infra.md)
- 接口契约: [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)

## 概述

本文件定义 Configure Preview 的后端运行路径。它以 `claude-agent-sdk==0.2.139` 的 `ClaudeSDKClient` 实现长连接 Streaming Input：一个活跃 Agent Session 对应一个按需创建的 Session Runner；用户在生成中继续发送的消息直接进入 SDK 输入流，Stop 通过 `interrupt()` 中断当前运行。运行完整交互由 Shared Session Store 保存，PostgreSQL 仅保存 Session 元数据和有限诊断，不建立 per-turn 执行记录。

本期只迁移 Agent Console Preview。Console Build/Debug、Console app-id chat 和 Service API 不因共用已有模块而自动切换到新 Runtime。

## 模块结构

```text
api/
├── core/agent_sdk/
│   ├── application/
│   │   ├── session_commands.py          # Preview 发送、Stop、Restart 命令
│   │   ├── session_runner.py            # 单 Session Actor 和状态机
│   │   ├── session_owner.py             # owner generation 接管规则
│   │   ├── session_reconciliation.py    # 可被 Celery 调用的补偿用例
│   │   ├── contracts.py                 # 端口、命令、运行事件
│   │   └── ports.py
│   ├── adapters/
│   │   ├── claude_agent_sdk_runtime.py
│   │   ├── redis_session_streams.py
│   │   ├── sqlalchemy_agent_session_repository.py
│   │   ├── dify_session_store.py
│   │   ├── dify_credential_resolver.py
│   │   └── filesystem_workspace_provider.py
│   ├── worker.py                         # 缩减为 asyncio wakeup consumer
│   └── exceptions.py
├── controllers/console/agent/chat.py     # Preview 独立命令入口
├── entrypoints/agent_worker.py            # composition root
└── tasks/agent_session_maintenance.py     # Celery 低频维护任务
```

现有 `adapter.py`、`event_translator.py`、TaskPayload Redis List 和 CLI 专属异常只能在 Preview 新路径通过完整验证后删除。不得在同一类中并存自管 CLI 和 SDK 两套执行分支。

## 核心设计

### Preview 命令入口

`POST /console/api/agent/{agent_id}/chat-messages` 在 Preview surface 下调用 `PreviewSessionCommandService.send_message()`；该服务：

1. 由当前登录态解析 tenant-scoped Agent/App；
2. 校验 Agent 当前 active config、模型和提示词；
3. 创建或加载当前用户的 Preview Agent Session；
4. 每次发送读取当前 active config、当前 Provider 凭证和当前安全策略；
5. 验证文本 UTF-8 字节数不超过 64 KiB；
6. 如携带 `files`，验证每个 `upload_file_id` 的 tenant、owner、Agent 归属，并确认文件已成功写入 Workspace；
7. 以一次 Redis Lua/事务原子写入 Session Input Stream 和 Session Wakeup Stream；
8. 返回 Session 标识和流式订阅所需信息。

普通文本直接写 Input Stream。文件通过现有 Dify 文件上传 API 上传到 Agent Workspace（cwd），命令中携带 `files` 数组（含 `workspace_path`）。Session Runner 在将消息交给 SDK Streaming Input 前，自动在用户文本尾部注入文件路径提示，使 Claude 通过内置 Read 工具自行读取；平台不需要把文件内容嵌入 SDK 消息。

### Session Runner

一个 Runner 是一个 asyncio actor，且同一时刻一个 Agent Session 只能有一个有效 `owner_generation`。Runner 的职责：

```text
Wakeup → 数据库 CAS 接管 Session → 加载 SessionStore/当前配置
       → 建立 ClaudeSDKClient → 启动长期 AsyncIterable 输入和单一输出 Reader
       → 消费 Input Stream → 发送 SDK 消息或 interrupt
       → 转换 SDK 输出 → 发布 Event Stream
       → 5 分钟空闲 → disconnect 并释放 owner
```

Runner 不跨 Session 共享 `ClaudeSDKClient`。一个 Client 只允许一个 Output Reader；所有 `query()`、`receive_messages()`、`interrupt()` 和 `disconnect()` 均由 Runner owner 串行协调。

### Streaming Input 与 Stop

Input Stream 命令统一按 `sequence` 排序：

```text
user_message: client_message_id, text 或 file_refs
stop:         client_message_id
```

普通消息到达后优先送入 v0.2.139 Streaming Input 的长期 AsyncIterable。SDK 原生将 mid-turn 消息作为当前运行的补充输入；平台不建立 per-turn 状态机，也不要求每条输入对应 ResultMessage。

`stop` 到达后：

1. Runner 记录当前输出水位；
2. 调用 `client.interrupt()`；
3. 立即停止向前端转发该 Stop 之前的旧输出；
4. 后端继续读取并丢弃旧缓冲，直到该运行的 ResultMessage；
5. 将 `aborted_streaming` / `aborted_tools` 映射为中性 `agent_stopped`；
6. 此后消息继续同一 Session，不创建新 Session。

若 SDK Contract Probe 发现长期 AsyncIterable 与并行输出存在版本缺陷，Runner 可以在内部按 Result 边界串行调用 `query()`；该兼容退化不得改变前端与 Redis 命令契约。

### 当前配置与 Session

Session 不冻结 `config_snapshot_id`。每次准备新的 SDK 运行时读取 Agent 当前 active config：模型、system prompt、受控 SDK Options 和当前 Provider 凭证均取最新值。配置更新不使旧 Session 失效。

如当前代码已提供 config snapshot ID，则在 Session 元数据记录最近一次使用的 ID；它只用于诊断，不是 Resume 授权或兼容约束。每次执行仍要重新校验 tenant、owner、Agent、Provider 和平台安全策略。

### Session Owner CAS

Repository 提供下列最小操作：

```python
claim_session(session_id, worker_id, generation) -> SessionLease | None
renew_owner(session_id, generation) -> bool
release_owner(session_id, generation) -> bool
load_session_context(session_id, generation) -> TrustedSessionContext
mark_runner_state(session_id, generation, state, diagnostics) -> bool
```

`claim_session` 仅在 owner 缺失、心跳过期或 Session idle 时成功，并将 `owner_generation` 原子递增。Runner 更新状态必须包含 generation 条件；旧 Worker/旧 Runner 的迟到写入影响行数为零，且不得继续发布前端事件。

### Redis Streams

| Stream | 用途 | Consumer Group |
|---|---|---|
| `agent:session:wakeup:v1` | 全局唤醒；只携带 session_id | `agent-session-workers-v1` |
| `agent:session:input:{session_id}` | Session 内有序普通消息与 Stop | Runner owner 独占消费 |
| `stream:agent:session:{session_id}` | 实时 SDK 输出给 Flask SSE | BroadcastChannel/订阅者 |

Input + Wakeup 必须原子写入。Wakeup 允许重复；已有健康 owner 时直接确认。Input 在成功交给 SDK 输入流后 XACK；Worker 在 XACK 前崩溃造成的偶发重复输入在文本 MVP 中允许，不承诺业务去重。`client_message_id` 只用于前端关联、日志诊断和未来升级。

### SDK Runtime Adapter

`ClaudeAgentSdkRuntime` 是唯一允许 import `claude_agent_sdk` 的 Adapter。它：

- 用 `ClaudeSDKClient` 管理 connect/query/receive_messages/interrupt/disconnect；
- 构造 `ClaudeAgentOptions`；
- 使用 Dify SessionStore；
- 将 SDK dataclass 转成应用 `RuntimeEvent`；
- 不读取 ORM、Redis 或 HTTP request；
- 不传递 SDK 原始对象到 Controller、Repository 或前端。

消息映射的权威字段定义放在接口契约。本端实现遵循：

| SDK 输入 | Runtime/SSE 行为 |
|---|---|
| `StreamEvent` text delta | `message.answer` 增量 |
| `AssistantMessage.TextBlock` | 只校验；无 partial 时降级发文本 |
| `ThinkingBlock` | 后续 `reasoning_chunk`；文本 MVP 可诊断不展示 |
| `ToolUseBlock` / `ToolResultBlock` | 映射为 `agent_thought`；关联键为 SDK `tool_use_id` |
| 成功 `ResultMessage` | `message_end`，只结束当前 Run，不结束 Session |
| 失败 Result / SDK exception | `error` |
| interrupt Result | `error(status=499, code=agent_stopped)` |
| 未知/新增消息 | 记录类型名和安全元数据，不中断 Session |

文本只从 partial StreamEvent 输出；完整 AssistantMessage 和 ResultMessage.result 不能重复追加。SDK iterator 必须自然消费结束，避免提前 `break` 引发资源清理问题。

### Session Store 与刷新

`DifySessionStore` 将官方 SessionStore 接口适配到 Dify Storage。完整 Transcript 是交互事实来源；后端和前端不得解析 Claude 私有 JSONL。刷新时 Session Reader：

1. 从 Agent Detail 读取当前 Preview Session pointer；
2. 校验 tenant/owner/Agent；
3. 通过 Session API/Store 读取 Transcript 并转成 Preview Message View；
4. 合并尚未进入 Transcript 的 Input Stream 消息；
5. 以 SDK UUID/client_message_id/sequence 去重；
6. Session 不可用时返回明确安全错误，不从 Message 表重建正文。

## 修改清单

| 文件/目录 | 变更 | 原因 |
|---|---|---|
| `api/controllers/console/agent/chat.py` | Preview 命令和 Session Reader 路由 | Preview-only 切换 |
| `api/core/agent_sdk/worker.py` | 改为 Wakeup Consumer + Runner registry | 替代 BRPOP task 模型 |
| `api/core/agent_sdk/adapter.py` | 删除/替换 | 取消自管 CLI |
| `api/core/agent_sdk/event_translator.py` | 重写为 SDK runtime translator | 使用 v0.2.139 dataclass |
| `api/core/agent_sdk/types.py` | 重写 contracts | 端口与 Session 事件 |
| `api/core/agent_sdk/credentials.py` | 去除全局 fallback | 严格 tenant 凭证 |
| `api/core/agent_sdk/workspace.py` | 经 WorkspaceProvider 使用 | 继续路径校验 |
| `api/entrypoints/agent_worker.py` | composition root + asyncio loops | 构造 Runner 依赖 |
| `api/tasks/agent_session_maintenance.py` | 新增 | Celery 补偿、清理 |
| `api/services/agent_app_service.py` | Preview 不再调用旧 `send_message()` | 避免 Service API 隐式迁移 |

## 配置变更

| 配置 | 默认 | 说明 |
|---|---:|---|
| `AGENT_SESSION_IDLE_SECONDS` | 300 | Runner 空闲后 disconnect |
| `AGENT_WORKER_MAX_ACTIVE_SESSIONS` | 10 | 单 Worker 活跃 Runner 上限 |
| `AGENT_TENANT_MAX_ACTIVE_SESSIONS` | 3 | 单租户活跃 Runner 上限 |
| `AGENT_SESSION_INLINE_TEXT_MAX_BYTES` | 65536 | Input Stream 内联文本上限 |
| `AGENT_SESSION_OWNER_HEARTBEAT_SECONDS` | 30 | owner 心跳频率 |
| `AGENT_SESSION_OWNER_STALE_SECONDS` | 90 | 接管前失联阈值 |
| `AGENT_SESSION_RECONCILE_INTERVAL_SECONDS` | 60 | Celery 定时维护频率 |

SDK 网络、受控 HOME、SessionStore 和容器配置参见 Integration/Infra TRD。

## 验证方式

### 后端单元测试

- tenant/owner/Agent 校验、64KiB 限制、文件引用校验；
- Input + Wakeup 原子写入；
- 重复 Wakeup、owner CAS、generation fencing；
- Input XACK 时机和 Worker crash 前重复容忍；
- Stop 顺序与旧输出过滤；
- 动态 active config/模型记录；
- SDK message → `message/message_end/error` 映射与唯一终态；
- Session Reader 的 Transcript 与 Pending Input 合并。

### 组件与真实验证

- v0.2.139 Streaming Input + receive_messages 并行；
- mid-turn 消息进入同一 SDK Session；
- interrupt 后 drain 与后续消息；
- Worker A idle/disconnect 后 Worker B 从 Store 恢复；
- Dify Provider 的 tenant Key/Base URL 生效；
- 不存在业务侧 CLI subprocess、CLI 参数或 stream-json 解析；
- Preview 真实全链路、双租户隔离。

后端单元命令以项目现有测试目录为准：

```bash
uv run --project api pytest api/tests/unit_tests/core/agent_sdk \
  api/tests/unit_tests/services/test_agent_app_service.py \
  api/tests/unit_tests/controllers/console
```

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| Streaming Input 版本语义差异 | mid-turn 输入卡住或错序 | 0.2.139 contract probe；内部串行降级 |
| SDK Client 长驻占用资源 | Worker 容量下降 | 5 分钟 idle disconnect、双层并发限制 |
| owner 接管竞争 | 两个 Runner 同时输出 | generation CAS、旧 generation 拒绝写入 |
| Redis Input 重投 | 偶发重复 Claude 输入 | 文本阶段接受；工具开放前补严格幂等 |
| Stop 缓冲未排空 | 新旧输出错归属 | interrupt 后静默 drain 到 Result |
| 当前 config 不能热更新 | 最新配置不生效 | contract test；必要时安全重建 Client |
| SessionStore 不可用 | 无法恢复完整内容 | 明确 session_store_unavailable，不伪造历史 |
