# Agent Session 持久化路线规划

> 状态: 进行中 | 优先级: P0 | 日期: 2026-08-16

## 关联文档

- 总体路线图: [AgentForge 开发路线图](./roadmap.md)
- 前置迁移: [Claude Agent SDK Client 迁移](./claude-agent-sdk-client-migration-roadmap.md)
- 当前 PRD: [Claude Agent SDK Client 迁移 PRD](../02-PRD/claude-agent-sdk-client-migration/prd.md)
- 当前架构: [Session Runtime 架构](../04-架构设计/claude-agent-sdk-client-migration-session-runtime-architecture.md)
- 当前决策: [Session Runtime 架构决策](../10-决策记录/claude-agent-sdk-client-migration-session-runtime-decisions.md)
- 分端 TRD: [Claude Agent SDK Client 迁移](../03-TRD/)
- 接口契约: [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)

## 1. 定位

Shared Session Store、最小多轮、跨 Worker Resume 与 Session Runtime 已纳入当前 Claude Agent SDK Client 迁移实施范围，不再是“单轮 MVP 完成后的后续事项”。

完整 Claude Session/Transcript 是用户交互和 Resume 上下文的事实来源。PostgreSQL 仅保存每个 Session 的权限索引、运行状态、标题与有限诊断，不保存完整 Transcript、每轮输入输出、工具结果、文件内容或内容哈希。用户删除 Session 后完整内容丢弃属于正常产品语义。

本文件后续跟踪**完整 Session 管理**：列表、标题编辑、删除 UI、TTL、过期清理、分享、分支和审计保留策略；它不重复当前迁移已覆盖的最小多轮 Runtime。

## 2. 当前迁移已覆盖范围

- `claude-agent-sdk==0.2.139` 的 `ClaudeSDKClient`；
- Dify Storage `SessionStore` Adapter；
- Shared Session Store 的最小读写和刷新读取；
- 一个活跃 Session 一个 asyncio Session Runner；
- Redis Wakeup/Input/Event Streams；
- mid-turn 追加消息的 SDK Streaming Input；
- Stop → interrupt → 静默 drain；
- 5 分钟 idle disconnect；
- Worker A/Worker B Shared Store Resume；
- AgentSession Index、tenant/owner/Agent 隔离；
- Session 不固定配置快照，每次运行使用当前 active config；
- 用户可控短标题字段；
- 文本、文件引用、Session Store、Stop 和双租户 E2E。

## 3. 数据职责

| 数据 | 事实来源 |
|---|---|
| 完整 Claude 交互、工具记录和 Resume 上下文 | SDK Shared Session Store |
| 用户/Agent 文件 | Workspace / Dify Storage |
| 在线文本和运行事件 | Redis Event Stream（短期） |
| Session 归属、标题、状态、存储引用和有限诊断 | PostgreSQL AgentSession |
| 完整 per-turn 执行记录 | 不保存；文本阶段只在 SDK Transcript/Redis/前端临时存在 |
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
- 删除时 PostgreSQL Index、Storage prefix、Input/Event Stream 的一致清理；
- 未引用文件与过期 Store prefix 清理；
- 审计投影的保留期、访问边界和脱敏规则；
- SDK 升级前的 Transcript/SessionStore 兼容验证。

### 4.3 安全

- 所有 Session 读取、继续、删除和分享前重新校验 tenant/owner/Agent；
- Session ID、SDK session ID 和 Storage key 不作为授权依据；
- Shared Store 不保存 Provider 明文凭证；
- 不让业务代码解析 Claude 私有 JSONL/Transcript 格式；
- 不将 Session Store 误用为 Workspace 或文件存储替代物。

## 5. 验证要求

- 用户只能列出、读取、继续和删除自己的 Session；
- 删除/过期后不可 resume，完整内容按策略清理；
- Storage 故障、Session 损坏和 SDK 不兼容均有明确错误；
- 多 Worker Resume、容器重建和对象存储恢复持续通过；
- 完整 Transcript 不进入 PostgreSQL Message 表；
- 工具/MCP/外部副作用启用后重新评估消息严格幂等与审计策略。

## 6. 明确不做

- 不以 Worker 本地磁盘 + Sticky Session 作为生产方案；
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
