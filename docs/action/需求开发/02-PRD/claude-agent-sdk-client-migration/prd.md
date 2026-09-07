---
title: Claude Agent SDK Client 迁移 PRD
status: final
created: 2026-08-16
updated: 2026-08-16
---

# PRD: Claude Agent SDK Client 迁移

> 状态: 已完成 | 日期: 2026-08-16 | 完成口径: 2026-09-02（主体已交付、核心链路本地 E2E 验证；遗留=目标环境发布门禁 + 旧链退役 + 契约生成，已拆独立需求）
>
> **⚠️ 当前态 / 目标态 / 历史边界（2026-09-06）：本 PRD 正文按迁移早期方向②「Dify Storage Shared Session Store + Redis Wakeup/Input/Event Streams + 跨 Worker Resume + owner generation」编写，该机制仅为历史快照，已被 [App 容器运行时架构](../../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md) 取代。当前 Session 契约见 [Session 接口与数据契约](../../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)：消息 `POST` 返回 JSON ack，事件由独立 `GET .../events` SSE 长连接推送；平台 `session_id` 直接作为 SDK session/resume ID；Composer 附件入口仍禁用；5 分钟 idle disconnect 仅是目标态，周期 sweep 尚未接线。** 阅读正文时，Shared Session Store、任意 Worker 恢复、Redis Input/Event/Wakeup Stream、双 Session ID 与已落地 idle 回收等表述均不得视为当前事实。用户可见目标（流式、mid-turn、Stop 后续、刷新恢复、租户隔离、PG 不保存正文）仍有效。术语以 [CONTEXT](../../03-TRD/CONTEXT.md) 为准。

## 关联文档

- Product Brief: [Claude Agent SDK Client 迁移](../../00-总体规划/claude-agent-sdk-client-migration-brief.md)
- 需求路线图: [Claude Agent SDK Client Migration Roadmap](../../00-总体规划/claude-agent-sdk-client-migration-roadmap.md)
- Session 路线（旧方向②路线图已废弃归档，待 app-runtime 下重新立项）: [agent-session-persistence-roadmap](../../99-归档/agent-session-persistence-roadmap.md)
- 架构设计: [App 运行时架构](../../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- 架构决策: [App 运行时架构决策](../../10-决策记录/claude-agent-sdk-client-migration-app-runtime-decisions.md)
- 后端 TRD: [后端](../../03-TRD/claude-agent-sdk-client-migration-backend.md)
- 接口契约: [Session 接口与数据契约](../../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)

## 0. 文档目的

本 PRD 定义 Agent Console Configure Preview 的 Claude Agent SDK Session Runtime。它以长期 Claude Session 替换旧“每条消息启动自管 CLI subprocess”的执行模型：用户可持续向同一 Session 输入，Claude 负责 mid-turn 消息调度，完整交互由 Session Store 保存（按头部标注：app-runtime 下为**容器内本地会话文件**，非 Dify Storage）。

本文定义用户可见行为和验收结果；SDK Client 生命周期、Session 存储、容器运行时配置和数据库模型由分端 TRD 与接口契约定义（原文提及的 Redis Streams / Storage 适配按头部换算表理解）。

## 1. 愿景与背景

当前 Preview 已经能经 Web、Redis、独立 Worker 和 Claude CLI 返回文本，但业务代码仍直接创建 CLI subprocess、拼接 CLI 参数并解析 stream-json。会话正文和状态也不足以支持刷新、跨 Worker 恢复、执行中补充消息及长期 Session 交互。

迁移后的目标是：AgentForge 业务代码只通过官方 `claude-agent-sdk==0.2.152` 使用 Claude。SDK 管理其受支持的 Claude Code Runtime；业务代码不再自管 CLI subprocess、CLI 参数、stream-json、退出码或 OS 信号。Agent Console Preview 以长期 Session 交互：用户可以在 Claude 执行中继续发送消息，Stop 只中断当前运行，随后仍可继续同一 Session。

完整 Session Transcript、工具记录和 Resume 上下文由 Claude Code 保存在**容器内本地会话文件**（app-runtime；原文"SDK Shared Session Store 保存到 Dify Storage"为旧方向②，见头部换算）。PostgreSQL 每个 Session 仅保存 tenant/owner/Agent 权限索引、短标题、状态、节点绑定和有限诊断；不保存完整用户输入、Claude 输出、工具结果、文件内容、内容哈希或 per-turn 记录。

## 2. 用户与任务

### 2.1 用户

- **Agent 创建者**：在 Configure Preview 中调试 Agent，希望看到实时输出、执行中补充要求、Stop 后继续，以及刷新后完整会话恢复。
- **工作区管理员**：在 Dify 中配置 Anthropic Provider、模型和凭证，希望 Runtime 始终按租户使用当前配置而不使用用户机器 CLI 环境。
- **运维与开发团队**：需要查看 Session 可用性、错误分类、用量和租户边界，但不以数据库保存完整对话作为审计来源。

### 2.2 Jobs To Be Done

- 用户发送首条消息后，希望在结果完成前看到连续文本。
- Claude 执行时，用户希望能补充信息而不被 409 或必须新建对话阻断。
- 用户 Stop 后，希望旧输出立即不再增长，同时能继续原 Session。
- 用户刷新页面后，希望从 Session Store 恢复完整对话，而不是只看到截断数据库回答。
- 管理员希望每轮使用当前 Agent 配置和当前 tenant 凭证，但旧 Session 不会因配置更新而失效。

### 2.3 非用户

本期不覆盖 Service API、Console Build/Debug、已发布 Agent 的终端用户、第三方 Runtime 调用者及非 Anthropic Provider。

## 3. 用户旅程

### UJ-1：创建者在 Preview 中开始并持续补充任务

创建者在 Configure 中切换到 Preview，保存当前 Agent 配置后发送第一条消息。系统创建或恢复当前 Preview Session 并立即流式展示 Claude 输出。生成中，创建者继续发送补充消息；该消息被交给同一 Claude Session，Claude 在当前运行中处理它。一个 Run 完成后，Session 保持可继续输入。

### UJ-2：创建者 Stop 后继续同一 Session

Claude 正在生成时，创建者点击 Stop。界面立即停止旧文本增长，已经展示的文本保留。后端中断当前 SDK Run 并静默清理旧缓冲。创建者随后发送新消息，系统继续同一 Session，不要求 Restart。

### UJ-3：刷新和跨 Worker 恢复

创建者刷新 Configure Preview。系统按 tenant、owner 和 Agent 验证 Session，读取 Shared Session Store 并恢复完整会话；如果原 Runner 已空闲关闭或其他 Worker 接管，下一次消息仍进入同一 Session。

### UJ-4：管理员验证隔离

两个工作区使用各自 Anthropic Provider、Agent 和 Session。任何一个工作区都不能读取、继续、删除或使用另一个工作区的 Session、文件引用、Transcript 或凭证。

## 4. 术语

- **Agent Session**：一个用户与 Agent 的长期 Claude 会话；PostgreSQL 保存其最小元数据。
- **Shared Session Store**：由 SDK SessionStore Adapter 接入 Dify Storage 的完整 Transcript/Resume 存储。
- **Session Runner**：Worker 内按需创建的单 Session asyncio Actor，独占一个 ClaudeSDKClient。
- **Run**：从 SDK 开始处理到 ResultMessage 的输出阶段；多条 mid-turn 用户消息可以属于同一 Run。
- **Session Input Stream**：每 Session 的 Redis Stream，存放普通消息、文件引用和 Stop 命令。
- **Session Wakeup Stream**：全局 Redis Stream，通知 Worker 确保某 Session 存在健康 Runner。
- **Event Stream**：每 Session 的短期 Redis Stream，承载在线 SSE 事件。

完整词汇以 [CONTEXT](../../03-TRD/CONTEXT.md) 为准。

## 5. 功能需求

### 5.1 Preview Session 创建、恢复与输入

#### FR-1：确保当前配置可运行

用户发送前，系统必须确保当前 Agent 配置已持久化且当前模型、提示词和 tenant Provider 可用。

**可测试结果：**

- dirty draft 先保存成功再发送；clean draft 可直接发送；
- 缺少模型、提示词或凭证时不创建/唤醒 Session，并显示可操作提示；
- 每次新的 SDK Run 读取当前 active config；配置更新不使旧 Session 失效；
- 实际模型和可用 snapshot ID 仅作为 Session 最近运行诊断记录。

#### FR-2：创建或恢复 Preview Session

用户可在 Preview 创建或恢复属于当前 tenant、owner 和 Agent 的 Session。

**可测试结果：**

- 首次消息创建 Agent Session、SDK Session 和 Shared Session Store；
- 刷新后恢复完整 Transcript；
- **目标态（未实现）**：Session Client 空闲 5 分钟后自动 disconnect，下一条消息在绑定节点的容器运行时中按同一 `session_id` resume；当前代码已有 idle 判定但没有周期 sweep 接线，不得作为已交付验收项；
- Session 已删除、过期、Store 不可用或不兼容时给出明确错误，不静默创建替代 Session。

#### FR-3：发送普通消息和文件引用

用户可发送非空短文本和已上传文件引用。

**可测试结果：**

- 输入框在 Claude 运行中保持可发送；
- 普通文本 UTF-8 最大 64KiB；超过返回 413；
- **历史机制**：文件先保存到 Dify Storage、再向 Session Input Stream 写 file ID/ref；当前 app-runtime 后端改为上传到绑定节点 workspace，且 assistant-ui Composer 附件入口仍禁用，因此“用户已可从当前输入框发送附件”不是当前事实；
- **历史机制**：普通消息、文件消息和 Stop 走同一 Redis Session Input Stream；当前消息/Stop 由独立 HTTP 命令进入 Runner，事件通过独立 Session SSE 通道返回；
- 文本 MVP 接受偶发重复输入，不承诺按 client_message_id 去重；
- 不保存 per-turn PostgreSQL 记录。

### 5.2 Claude Streaming Input 与输出

#### FR-4：流式展示文本

系统应将 SDK partial 文本增量实时展示在 Preview。

**可测试结果：**

- 首个文本片段在当前 Run 完成前可见；
- StreamEvent text delta 是正文唯一在线来源；完整 AssistantMessage/Text Result 不重复追加；
- 事件按 Session、owner generation 和 sequence 去重，旧 Runner/Stop 前迟到文本不显示；
- SDK 未知消息不破坏 Session。

#### FR-5：执行中补充消息

用户在 Claude 运行中发送的消息必须进入同一 Session。

**可测试结果：**

- 新消息不返回 `session_busy` 或 409；
- v0.2.152 Streaming Input Probe 通过时，消息直接进入 SDK 当前运行；
- Probe 不通过时，Runner 内部可在 Result 边界串行输入，前端和 API 契约不变；
- 多条输入不要求各自有独立 ResultMessage 或数据库执行记录。

#### FR-6：当前 Run 结束

SDK 成功 Result 必须以 `message_end` 表达当前 Run 完成，Session 仍可继续输入。

**可测试结果：**

- `message_end` 包含用量、模型、耗时、Result/terminal reason 等安全元数据；
- 当前 Run 只产生一个成功终止或一个错误/中性 Stop；SDK 0.2.140 起可能先 yield 终态 `ResultMessage`、随后抛 `ResultError`，同一次失败不得生成两个 terminal；
- `message_end` 不清空、删除或关闭 Session。

### 5.3 Stop、错误与安全

#### FR-7：中性 Stop

用户 Stop 必须中断当前 SDK Run，但不得关闭 Session。

**可测试结果：**

- Stop 与普通消息使用相同 Input Stream；
- 前端立即停止显示 Stop 前旧输出；
- 后端调用 `interrupt()` 并 drain 到中断 Result；
- 使用 `error(status=499, code=agent_stopped)`，前端按中性完成保留已显示文本；
- Stop 后的新消息继续同一 Session。

#### FR-8：安全错误反馈

系统必须将配置、凭证、认证、模型、Store、SDK 和运行错误转换为安全错误类别。

**可测试结果：**

- 包含至少 `invalid_config`、`credential_missing`、`authentication_failed`、`model_unsupported`、`session_store_unavailable`、`session_deleted`、`session_incompatible`、`runtime_unavailable`、`runtime_start_failed`、`runtime_call_failed`、`stream_interrupted`、`timeout`、`internal_error`；
- 错误 SSE 保留 Session、Run 和 diagnostic 定位字段；
- 不暴露 API key、stack trace、stderr、环境或完整 Transcript；
- SDK 失败不回退旧 CLI Adapter。

### 5.4 Session 内容、刷新和删除语义

#### FR-9：Shared Session Store 为完整内容事实来源

系统必须从 SDK SessionStore 读取完整会话，而不是从 Message 表恢复完整正文。

**可测试结果：**

- Worker A 创建的 Session 可由 Worker B 读取和恢复；
- 刷新响应将 Transcript 转为 Preview Message View，并合并未确认 Input；
- PostgreSQL 不保存完整输入、输出、工具结果、文件内容或内容哈希；
- Session Title 是用户可控短标题，默认从首条输入提取，不调用模型；
- 用户删除 Session 后完整内容丢弃属于正常语义；完整删除 UI 后移。

#### FR-10：每轮动态安全与配置校验

每次 SDK Run 都重新校验当前 tenant、owner、Agent、Provider、模型、权限和平台安全策略。

**可测试结果：**

- Session 不能绕过后来失效的 owner 权限或 Provider 凭证；
- 当前 active config 可以影响下一 Run；
- Session、SDK Session ID、Storage key 和 Redis key 均不是授权依据；
- 生产路径不回退全局 `ANTHROPIC_API_KEY`。

## 6. 非目标

本期不建设：

- Service API、Build/Debug 或已发布 Agent SDK Session Runtime；
- MCP、Skills、Rules、Hooks、Plugins、Agents、Tools 及工具 UI；
- Session 列表、搜索、标题编辑 UI、删除 UI、TTL 管理、分享、分支和导出；
- 完整企业审计、正文/工具结果数据库镜像或内容哈希；
- 严格 per-message exactly-once；
- Temporal、Taskiq、新数据库、通用 Outbox 或旧 Dify Workflow Engine；
- 业务侧 CLI subprocess、CLI 参数、stream-json 解析或 CLI fallback。

## 7. 跨切非功能需求

- **SDK 边界**：官方 SDK 及其 bundled/runtime 作为受支持依赖；业务代码不自管 CLI。
- **安全**：凭证只在受控 Worker/SDK Options 使用；Shared Store 不保存 Provider 明文凭证。
- **租户隔离**：HTTP、Session Reader、Storage、Runner 和文件引用每次重建 owner chain。
- **并发**：一个活跃 Session 只有一个 owner generation；旧 generation 不得输出或写状态。
- **资源目标态（未实现）**：Runner 5 分钟 idle disconnect；当前仅有 idle 判定，周期 sweep 未接线。历史“单 Worker/tenant 活跃 Session 上限”不适用于当前绑定节点 App Runtime，后续资源治理另行定义。
- **兼容**：SSE 继续使用 `message`、`message_end`、`error`，以加法字段兼容现有 Preview parser。
- **可测试性**：SDK v0.2.152 Contract Probe、真实 Preview 联调和双 Worker Resume 不得被 Fake Client 替代。

## 8. 成功标准

1. Configure Preview 可使用 v0.2.152 Session Runtime 创建/恢复 Session，实时显示文本。
2. 用户可在生成中继续发送消息，SDK 或兼容 Runner 以稳定顺序处理。
3. Stop 中断当前 Run 且不关闭 Session；之后能继续输入。
4. 刷新和 Worker A→B 场景可从 Shared Session Store 恢复完整内容。
5. PostgreSQL 仅保存 Session 元数据，不保存完整交互正文。
6. 两个 tenant 的 Session、Transcript、文件引用和凭证互不串用。
7. 业务路径不存在自管 CLI subprocess、CLI 参数、stream-json 或旧 Adapter fallback。
8. 真实 Preview 前后端、Redis Streams、Storage、SDK Runtime 和多 Worker 验收通过。

## 9. 开放问题

1. 完整 Session 列表、删除、TTL、分享和审计待在 app-runtime 基础上重新立项定义（原 [Session 持久化路线](../../99-归档/agent-session-persistence-roadmap.md) 已废弃归档）。
2. 严格消息幂等在工具/MCP/外部副作用进入范围前重新评估。
3. SDK v0.2.152 的精确 SessionStore、动态配置和双向输入行为由实施前 Contract Probe 冻结；不通过时采用 Adapter 内部兼容降级。
