# Claude Agent SDK Client 迁移 — Writing Plans 启动指南

> 状态: 已归档 | 日期: 2026-09-02
>
> 本文档为历史归档（迁移计划 bootstrap（历史）），仅作追溯参考，不代表当前架构或待办。

> 本文件用于在新会话中快速启动 writing-plans skill，不需要重新讨论已确认的设计决策。

## 启动命令

在新会话中执行：

```
/superpowers:writing-plans 基于以下文件产出任务拆解计划，放到 docs/action/需求开发/07-任务拆解与排期/claude-agent-sdk-client-migration.md
```

## 必须读取的文件（按顺序）

1. **压测结果（门禁）**
   `docs/action/需求开发/03-TRD/claude-agent-sdk-client-migration-pressure-test.md`

2. **术语上下文**
   `docs/action/需求开发/03-TRD/CONTEXT.md`

3. **分端 TRD**
   - `docs/action/需求开发/03-TRD/claude-agent-sdk-client-migration-backend.md`
   - `docs/action/需求开发/03-TRD/claude-agent-sdk-client-migration-data.md`
   - `docs/action/需求开发/03-TRD/claude-agent-sdk-client-migration-frontend.md`
   - `docs/action/需求开发/03-TRD/claude-agent-sdk-client-migration-integration.md`
   - `docs/action/需求开发/03-TRD/claude-agent-sdk-client-migration-infra.md`

4. **接口契约**
   `docs/action/需求开发/05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md`

5. **Session Runtime 架构**
   `docs/action/需求开发/04-架构设计/claude-agent-sdk-client-migration-session-runtime-architecture.md`

6. **Session Runtime 决策**
   `docs/action/需求开发/10-决策记录/claude-agent-sdk-client-migration-session-runtime-decisions.md`

## 压测已闭合的 16 项决策（写入 Global Constraints）

| ID | 决策 |
|---|---|
| G-1 | sdk_session_id 由 SDK 回传，平台不预生成 |
| G-2 | project_key 使用 SDK 传来的值，平台不干预 |
| G-3 | owner generation CAS 统一条件 UPDATE |
| G-4 | Input Stream 用 MAXLEN 裁剪 |
| G-5 | 文件路径注入拼接在用户文本末尾 |
| G-6 | Input Stream 用 XREAD 独占，cursor 记 PostgreSQL |
| G-7 | 工具集用 tools=[显式列表] 限制 |
| G-8 | SDK 自动 materialize SessionStore |
| G-9 | 配置更新在 Session 重新打开时自然生效 |
| G-10 | SDK bundled runtime Probe 通过后删除 npm CLI |
| G-11 | CLAUDE_CONFIG_DIR=/tmp + Probe 确认 |
| G-12 | Runner disconnect 共用 Worker graceful timeout |
| G-13 | 文件上传复用现有 /files/upload API |
| G-14 | agent_thought 用 tool_use_id 作为 id |
| G-15 | 刷新消息新建 SessionMessageView 类型 |
| G-16 | 新建 useAgentSession hook |

## 关键约束摘要

- SDK 版本：`claude-agent-sdk==0.2.139`（bundled CLI 2.1.233）
- 工具集：`["Read", "Write", "Edit", "Grep", "Glob"]`
- 不开放：Bash、WebSearch、MCP、Agents、Skills、Plugins
- 一个 Session 一条 PostgreSQL 元数据，无 per-turn 记录
- 完整 Transcript 由 SDK SessionStore 存入 Dify Storage
- Redis Streams：全局 Wakeup + 每 Session Input（XREAD 独占）+ 每 Session Event
- asyncio Session Runner，5 分钟 idle disconnect
- SSE 事件：message、message_end、error、agent_thought
- 前端新建 useAgentSession hook 和 SessionMessageView
- 文件上传到 Workspace，Runner 注入路径到消息文本末尾
- Preview-only；不迁移 Service API、Build/Debug
