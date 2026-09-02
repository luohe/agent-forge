# Agent Session 持久化路线规划

> 状态: 已废弃 | 日期: 2026-09-03
>
> **本路线图已废弃并归档（2026-09-03）。** 本文原 §1–3 通篇按迁移早期方向②（Dify Storage Shared Session Store + Redis Wakeup/Input/Event Streams + 跨 Worker Resume）编写，该方向已被 [App 容器运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)（每 App 绑定节点 + 容器内本地文件 Session）取代，与本文前提冲突，不再作为活跃规划维护。
> - **最小多轮 Session + 同节点 resume** 已由第一期迁移落地，见活跃文档 [migration-roadmap](../00-总体规划/claude-agent-sdk-client-migration-roadmap.md) 与架构文档。
> - **§4–7「后续完整 Session 管理」（列表/标题/删除 UI/TTL/过期清理/分享/分支/审计）** 与架构方向无关、仍有价值，但需在 app-runtime 基础上**重新立项为独立需求**时再采用，不在本废弃文档中继续维护。
> - 旧方向②的历史设计见 [session-runtime-architecture](./claude-agent-sdk-client-migration-session-runtime-architecture.md)（同归档目录）。
>
> 本文仅作历史参考，不代表当前架构或待办。

## 关联文档

- 总体路线图: [AgentForge 开发路线图](../00-总体规划/roadmap.md)
- 前置迁移: [Claude Agent SDK Client 迁移](../00-总体规划/claude-agent-sdk-client-migration-roadmap.md)
- 当前 PRD: [Claude Agent SDK Client 迁移 PRD](../02-PRD/claude-agent-sdk-client-migration/prd.md)
- 当前架构: [App 运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- 当前决策: [App 运行时架构决策](../10-决策记录/claude-agent-sdk-client-migration-app-runtime-decisions.md)
- 分端 TRD: [Claude Agent SDK Client 迁移](../03-TRD/)
- 接口契约: [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)

## 1. 定位

最小多轮 Session Runtime 已由当前 Claude Agent SDK Client 迁移（app-runtime 容器化方案）落地，不再是“单轮 MVP 完成后的后续事项”。

Claude Session 由 Claude Code 通过其**容器内本地会话文件**管理；平台经 SDK Session API 读取并投影为前端消息视图，不解析私有格式。每个 App 绑定一个节点，Session 路由到该节点的容器，**不做跨节点/跨 Worker 迁移**。PostgreSQL 仅保存每个 Session 的权限索引、运行状态、标题与有限诊断，不保存完整 Transcript、每轮输入输出、工具结果、文件内容或内容哈希。用户删除 Session 后完整内容丢弃属于正常产品语义。

本文件后续跟踪**完整 Session 管理**：列表、标题编辑、删除 UI、TTL、过期清理、分享、分支和审计保留策略；它不重复当前迁移已覆盖的最小多轮 Runtime。

## 2. 当前迁移已覆盖范围（app-runtime）

- `claude-agent-sdk==0.2.139` 的 `ClaudeSDKClient`（每 Session 一个）；
- 每 App 一个绑定节点上的独立 Docker 容器，容器内 Agent Runner 管理 Session；
- Session 与 Transcript 走**容器内本地文件**（挂载持久目录 `claude/`），非对象存储 SessionStore；
- 刷新恢复经 SDK Session API（`list_sessions`/`get_session_messages`）读取容器内会话；
- 一个活跃 Session 一个容器内 asyncio Session Runner + 内存 Queue；
- mid-turn 追加消息的 SDK Streaming Input；
- Stop → interrupt → 静默 drain；
- 5 分钟 idle disconnect，下次请求在**同一绑定节点**重建并 resume；
- AgentSession Index（PG）、tenant/owner/Agent 隔离；
- Session 不固定配置快照，每次运行使用当前 active config；
- 用户可控短标题字段；
- 文本、文件引用、Stop 和双租户核心链路 E2E 已验证。

## 3. 数据职责

| 数据 | 事实来源 |
|---|---|
| 完整 Claude 交互、工具记录和 Resume 上下文 | Claude Code **容器内本地会话文件**（`claude/`，节点本地持久目录）|
| 用户/Agent 文件 | 容器内 Workspace（节点本地持久目录 `workspace/`）|
| 在线文本和运行事件 | 容器 Runner → Node Agent → Console API 的 SSE（短期，不落库）|
| Session 归属、标题、状态、节点绑定和有限诊断 | PostgreSQL AgentSession / AppInstance |
| 完整 per-turn 执行记录 | 不保存；只在容器内 Transcript/SSE/前端临时存在 |
| 审计摘要 | 后续独立审计需求定义；允许有损 |

## 4. 后续完整 Session 管理（待实现）

### 4.1 用户体验

- Session 列表、分页和搜索；
- 标题编辑；
- 用户删除与恢复策略；
- TTL、自动过期和存储生命周期；
- Session 分享、分支、导出；
- 已删除/过期/不兼容 Session 的展示；
- Session 级配额与用量。

### 4.2 数据与生命周期

- AgentSession 的 deleted/expired 状态机；
- 删除时 PostgreSQL Index、节点本地会话目录（`claude/`）与容器内 SSE 缓冲的一致清理；
- 未引用文件与过期节点本地目录清理；
- 审计投影的保留期、访问边界和脱敏规则；
- SDK 升级前的 Transcript/SessionStore 兼容验证。

### 4.3 安全

- 所有 Session 读取、继续、删除和分享前重新校验 tenant/owner/Agent；
- Session ID、SDK session ID 和 Storage key 不作为授权依据；
- 节点本地会话文件不保存 Provider 明文凭证；
- 不让业务代码解析 Claude 私有 JSONL/Transcript 格式；
- 不将 Session Store 误用为 Workspace 或文件存储替代物。

## 5. 验证要求

- 用户只能列出、读取、继续和删除自己的 Session；
- 删除/过期后不可 resume，完整内容按策略清理；
- Storage 故障、Session 损坏和 SDK 不兼容均有明确错误；
- 同节点容器重建后 resume 续接持续通过（App 绑定单节点，不做跨节点恢复）；
- 完整 Transcript 不进入 PostgreSQL Message 表；
- 工具/MCP/外部副作用启用后重新评估消息严格幂等与审计策略。

## 6. 明确不做

- 第一期接受 App 绑定单节点 + 节点本地文件 Session（节点不可用则该 App 不可用，不做跨节点自动迁移/故障转移，第二期再评估 NAS/对象存储同步）；
- 不用 PostgreSQL 有损片段重建完整 Claude 上下文；
- 不承诺用户已删除、已过期或存储损坏的 Session 可恢复；
- 不在当前文本 Runtime 中实现 Session 分享、分支或企业审计平台。

## 7. 完成定义

当前 Runtime 完成后，本路线的后续阶段仍需满足：

- [ ] Session 列表、搜索和标题编辑需求已形成独立 PRD；
- [ ] 删除、TTL 与 Storage 生命周期有可执行数据清理方案；
- [ ] Session 分享/分支的 tenant 和 owner 边界已明确；
- [ ] 审计投影的内容、保留期、权限和脱敏策略已确认；
- [ ] 完整 Session 管理 E2E 通过。
