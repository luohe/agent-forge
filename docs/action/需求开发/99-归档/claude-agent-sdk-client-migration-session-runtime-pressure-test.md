# Claude Agent SDK Client 迁移 — 设计压测（Session Runtime 方向，已归档）

> 状态: 已归档 | 日期: 2026-08-16
> 本压测针对旧「对象存储 SessionStore + Redis Wakeup/Input/Event Streams + 跨 Worker 恢复」方向，已于 2026-08-18 被 App 容器运行时方向取代。现行压测见 `../03-TRD/claude-agent-sdk-client-migration-app-runtime-pressure-test.md`，现行架构见 `../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md`。本文仅作历史追溯，不再作为实施依据。

## 关联文档

- Spec: `../03-TRD/claude-agent-sdk-client-migration-backend.md` 等 5 份分端 TRD
- 架构: `../04-架构设计/claude-agent-sdk-client-migration-session-runtime-architecture.md`
- ADR: `../10-决策记录/claude-agent-sdk-client-migration-session-runtime-decisions.md`
- 接口契约: `../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md`

## 摘要

| 字段 | 内容 |
|---|---|
| 涉及端 | data, backend, infra, frontend |
| 总题数 | 16（已回答 16 / 跳过 0） |
| 总体结论 | **可实现** |

### 各端结论

| 端 | 题数 | 得分 | P0 跳过 | 结论 |
|---|---|---|---|---|
| data | 4 | 100 | 0 | 可实现 |
| backend | 5 | 100 | 0 | 可实现 |
| infra | 3 | 100 | 0 | 可实现 |
| frontend | 4 | 100 | 0 | 可实现 |

---

## B.1 压测记录

### data

| ID | 级别 | 问题 | 推荐答案 | 用户结论 | 状态 |
|---|---|---|---|---|---|
| G-1 | P0 | `sdk_session_id` 由谁生成？SDK 回传还是平台预生成？ | SDK 回传 | SDK 回传 | 已回答 |
| G-2 | P0 | `project_key` 由平台生成 hash 还是使用 SDK 传来的值？ | 使用 SDK 传来的值 | 使用 SDK 传来的值 | 已回答 |
| G-3 | P1 | owner generation CAS 跨数据库统一实现还是 DB-specific？ | 统一条件 UPDATE | 统一条件 UPDATE | 已回答 |
| G-4 | P1 | Input Stream 保留策略：MAXLEN 还是 TTL？ | MAXLEN 裁剪 | MAXLEN 裁剪 | 已回答 |

### backend

| ID | 级别 | 问题 | 推荐答案 | 用户结论 | 状态 |
|---|---|---|---|---|---|
| G-5 | P0 [跨端→frontend] | 文件路径注入格式：拼接用户文本末尾还是独立 content block？ | 拼接末尾 | 拼接末尾 | 已回答 |
| G-6 | P0 | Input Stream 读取方式：XREADGROUP 还是 XREAD 独占？ | XREAD 独占 | XREAD 独占 | 已回答 |
| G-7 | P0 | 工具集限制：tools=[显式列表] 还是 disallowed_tools 排除？ | tools=[显式列表] | tools=[显式列表] | 已回答 |
| G-8 | P1 | Session resume 前是否需要手动 materialize？ | SDK 自动处理 | SDK 自动处理 | 已回答 |
| G-9 | P1 | 配置更新后是否需要 disconnect+reconnect？ | 下次 Session 打开时自然生效 | 重启 Session 时生效，不主动重连 | 已回答 |

### infra

| ID | 级别 | 问题 | 推荐答案 | 用户结论 | 状态 |
|---|---|---|---|---|---|
| G-10 | P0 | SDK bundled runtime 与 npm CLI 冲突处理 | Probe 先行，通过后删除 | Probe 先行，通过后删除 | 已回答 |
| G-11 | P1 | CLAUDE_CONFIG_DIR=/tmp 后 SDK 是否完全依赖外部 Store？ | 设临时目录 + Probe 确认 | 设临时目录 + Probe 确认 | 已回答 |
| G-12 | P1 | Runner disconnect 超时独立还是共用 graceful timeout？ | 共用 | 共用 | 已回答 |

### frontend

| ID | 级别 | 问题 | 推荐答案 | 用户结论 | 状态 |
|---|---|---|---|---|---|
| G-13 | P0 | 文件上传用现有 /files/upload 还是新增 Workspace endpoint？ | 复用现有 API | 复用现有 API | 已回答 |
| G-14 | P0 | agent_thought 的 id 用 tool_use_id 还是 position 关联？ | tool_use_id | tool_use_id | 已回答 |
| G-15 | P1 | 刷新消息格式复用 MessageDetailResponse 还是新建类型？ | 新建 SessionMessageView | 新建 SessionMessageView | 已回答 |
| G-16 | P1 | Preview Session 管理复用 useChat 还是新建 hook？ | 新建 useAgentSession | 新建 useAgentSession | 已回答 |

---

## B.2 实现假设（有条件实现时填写）

无。所有端结论为「可实现」。

以下为需在实现中通过 Contract Probe 验证的前提（非条件假设，但需标注追踪）：

- **G-1**: SDK connect 后首条消息或 ResultMessage 中确实包含 `session_id` 字段。
- **G-2**: SDK 传给 SessionStore.append() 的 `project_key` 是稳定的、可用于 Storage key 的值。
- **G-7**: `tools=["Read","Write","Edit","Grep","Glob"]` 确实使 Claude 只看到这五个工具，Bash 等不出现。
- **G-8**: SDK 传入 `session_store` 和 `continue_conversation` 后自动在 connect 前调用 `SessionStore.load()`。
- **G-10**: SDK 0.2.139 wheel bundled runtime 可在无独立 npm CLI 的镜像中独立运行。
- **G-11**: `CLAUDE_CONFIG_DIR=/tmp` 后 resume 完全依赖外部 SessionStore.load()。

---

## B.3 建议下一步

1. 进入 `superpowers:writing-plans`，将 G-1~G-16 决策写入 plan 的 Global Constraints。
2. 实施前先完成 SDK Contract Probe（G-1, G-2, G-7, G-8, G-10, G-11），验证 B.2 前提。
3. G-5 的文件路径注入文案模板在实现时确认英文/中文和换行规范。
4. G-9 的"重启 Session 时配置自然生效"逻辑确保 Session Runner 创建时始终读取最新 active config。

---

## 变更记录

| 版本 | 日期 | 摘要 |
|---|---|---|
| v1.0 | 2026-08-16 | 初次压测；data/backend/infra/frontend 四端；结论 可实现 |
