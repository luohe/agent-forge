# agent-sdk-mvp 旧方案归档族（Legacy）

> 状态: 已归档 | 日期: 2026-09-02

本目录是 **agent-sdk-mvp / agent-console-mvp 旧方案**的完整归档族，2026-09-02 由活跃目录整族移入。仅作历史追溯，不代表当前待办或架构事实。

## 方案本质

agent-sdk-mvp 是 AgentForge 第一期的最小闭环方案，核心特征：

- **Claude session 走数据库**：对话历史复用 Dify 现有的 `Conversation` / `Message` / `MessageAgentThought` 表持久化，另加 `AgentRuntimeSession` 表存运行时状态。
- **全局 asyncio Worker + Redis 队列**：chat controller 通过 `AgentAppService` `lpush` 到 Redis `agent_tasks` 队列，独立 `agent_worker` 进程 `brpop` 消费。
- **Claude CLI subprocess**：`ClaudeAdapter` 起 `claude` CLI 子进程执行，解析 stream-json。

## 为何废弃

被 **app-runtime 容器化方案**取代（Claude Agent SDK Client 迁移）。两代方案的核心差异：

| 维度 | agent-sdk-mvp（本族，旧） | app-runtime（现行） |
|---|---|---|
| Session / 历史存储 | PostgreSQL（Conversation/Message 表） | 容器内文件，PG 只存权限/状态索引 |
| 执行层 | 全局 asyncio Worker + Redis 队列 | 每 App 一容器 + Node Agent + 容器内 Runner |
| 调用方式 | Claude CLI subprocess | 官方 `claude-agent-sdk` |

取代方案见活跃目录：
- 架构：`../../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md`
- 规划：`../../00-总体规划/claude-agent-sdk-client-migration-roadmap.md`
- 验收：`../../08-测试验收/claude-agent-sdk-client-migration.md`

## 代码现状（重要）

**设计方向已废弃，但旧运行时代码尚未从仓库删除，且仍是当前主聊天链路。** 只有 Preview 链路走新的 app-runtime 容器方案。旧代码（`api/core/agent_sdk/worker.py`、`adapter.py`、`event_translator.py`、`entrypoints/agent_worker.py` 等）的退役由活跃需求 [remove-legacy-agent-runtime](../../01-需求池/remove-legacy-agent-runtime.md) 承接。

因此：**读本族文档时，不要据此判断代码已删；也不要把它当作当前架构参考。**

## 文件清单

文件名保留了归档前的阶段号前缀（`02-PRD` / `03-TRD` / `04` / `05` / `07` / `08` / `10`），便于对照原始阶段归属。

| 文件 | 原阶段 | 说明 |
|---|---|---|
| [02-PRD-agent-sdk-mvp.md](./02-PRD-agent-sdk-mvp.md) | 02-PRD | Agent SDK MVP 产品需求（根需求） |
| [02-PRD-agent-console-mvp.md](./02-PRD-agent-console-mvp.md) | 02-PRD | Agent Console 前端闭环 PRD（sdk-mvp 下位子需求） |
| [03-TRD-agent-sdk-mvp.md](./03-TRD-agent-sdk-mvp.md) | 03-TRD | Agent SDK MVP 技术方案 |
| [03-TRD-agent-sdk-mvp-pressure-test.md](./03-TRD-agent-sdk-mvp-pressure-test.md) | 03-TRD | 设计压测 |
| [03-TRD-agent-console-mvp.md](./03-TRD-agent-console-mvp.md) | 03-TRD | Console 前端闭环技术方案 |
| [03-TRD-agent-console-mvp-pressure-test.md](./03-TRD-agent-console-mvp-pressure-test.md) | 03-TRD | Console 设计压测 |
| [04-agent-sdk-mvp-domain-model.md](./04-agent-sdk-mvp-domain-model.md) | 04-架构设计 | 领域建模（限界上下文/聚合/状态机/时序） |
| [04-agent-sdk-mvp-codebase-design.md](./04-agent-sdk-mvp-codebase-design.md) | 04-架构设计 | 代码架构设计 |
| [05-agent-session-api.md](./05-agent-session-api.md) | 05-接口与数据契约 | 旧 Chat API / TaskPayload 契约（对应代码仍是主链路） |
| [07-agent-sdk-mvp.md](./07-agent-sdk-mvp.md) | 07-任务拆解与排期 | 实施计划 |
| [07-agent-console-mvp.md](./07-agent-console-mvp.md) | 07-任务拆解与排期 | Console 实施计划 |
| [08-agent-sdk-mvp.md](./08-agent-sdk-mvp.md) | 08-测试验收 | 测试验收 |
| [10-agent-sdk-mvp-architecture-decisions.md](./10-agent-sdk-mvp-architecture-decisions.md) | 10-决策记录 | 架构决策（后端 Python / SSE 等） |
| [10-agent-sdk-mvp-async-worker-tech.md](./10-agent-sdk-mvp-async-worker-tech.md) | 10-决策记录 | 异步执行层技术选型 |
| [10-agent-sdk-mvp-credential-management.md](./10-agent-sdk-mvp-credential-management.md) | 10-决策记录 | 凭证管理决策 |
| [brief-agent-console-mvp-2026-08-14/](./brief-agent-console-mvp-2026-08-14/) | 01-需求池 | Console MVP 产品简报（superpowers 产出） |
