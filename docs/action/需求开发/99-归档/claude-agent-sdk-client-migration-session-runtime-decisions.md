# Claude Agent SDK Client 迁移 — Session Runtime 架构决策（已归档）

> 状态: 已归档 | 日期: 2026-08-16
> 本决策记录服务于旧「对象存储 SessionStore + Redis Streams + 跨 Worker 恢复」方向，已于 2026-08-18 被 App 容器运行时方向取代。现行架构与压测见 `../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md` 与 `../03-TRD/claude-agent-sdk-client-migration-app-runtime-pressure-test.md`。本文仅作历史追溯。

## 关联文档

- PRD: [Claude Agent SDK Client 迁移](../02-PRD/claude-agent-sdk-client-migration/prd.md)
- Session Runtime 架构: [Session Runtime 架构设计](../04-架构设计/claude-agent-sdk-client-migration-session-runtime-architecture.md)
- 分端 TRD: [Claude Agent SDK Client 迁移](../03-TRD/)
- 接口契约: [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)
- 被替代 ADR: [初版迁移架构决策](./claude-agent-sdk-client-migration-architecture-decisions.md)

## 决策总览

| # | 决策 | 结论 |
|---|---|---|
| D1 | 执行单元 | 长期 Agent Session，而不是每条消息的持久执行记录 |
| D2 | SDK 版本 | `claude-agent-sdk==0.2.139`，ClaudeSDKClient Streaming Input |
| D3 | 数据事实 | Shared Session Store 保存完整交互；PostgreSQL 每 Session 一条元数据 |
| D4 | 路由 | Redis Wakeup Stream + 每 Session Input Stream + owner generation |
| D5 | 输入 | 允许 mid-turn 消息；由 SDK 内部调度；不建平台 per-turn 队列状态机 |
| D6 | Stop | interrupt 当前运行、静默 drain 旧输出、Session 保持可继续 |
| D7 | 配置 | 每次运行读取当前 active config，不冻结 Session snapshot |
| D8 | 可靠性取舍 | 文本阶段接受偶发重复，不引入 Outbox/Temporal/Taskiq/AgentExecution |

## D1 — Session 是持久执行单元

PostgreSQL 只建立 `AgentSession` 元数据，不建立 per-turn `AgentExecution`。完整用户输入、Claude 输出、工具记录和 Resume 上下文由 SDK Shared Session Store 保存。Turn/client message ID 仅存在于 Redis、SDK Transcript 和前端临时关联。

**理由：** 避免数据库随完整对话、文件和工具结果膨胀；用户删除 Session 后完整内容丢弃符合产品语义。

## D2 — 锁定 SDK v0.2.139

固定 `claude-agent-sdk==0.2.139`，使用 `ClaudeSDKClient` 和 Streaming Input。该版本 bundled Claude Code runtime 为 2.1.233。SDK runtime 必须经镜像 Contract Probe 验证；业务代码不再自管 CLI subprocess、参数、stream-json 或 OS signal。

## D3 — Shared Session Store 首期接入

首期即通过 SDK SessionStore Adapter 接入 Dify Storage。Local/OpenDAL 用于本地/单机；多 Worker生产部署必须使用共享 Dify Storage。Controller、Service 和前端不得直接解析 Claude 私有 Transcript/JSONL。

PostgreSQL 保存 Session owner、title、storage prefix、状态、SDK Session ID、模型、当前 owner generation 和有限诊断；不保存完整正文、内容哈希、工具结果或文件内容。

## D4 — Redis Streams 路由

- 全局 `agent:session:wakeup:v1` 只携带 session ID；
- 每 Session `agent:session:input:{session_id}` 保存短文本、文件引用和 Stop；
- `stream:agent:session:{session_id}` 保存短期输出事件；
- Input 和 Wakeup 原子写入；
- Consumer Group + PostgreSQL owner generation 决定 Runner 接管；
- Wakeup 重复合法；Input 在交给 SDK 后 XACK。

## D5 — Mid-turn 消息交给 SDK

前端在生成中仍可发送。Session Runner 将用户输入持续 yield 给 v0.2.139 的 Streaming Input；SDK 负责将中途消息注入当前运行。平台不以每条输入为一个 Result 或数据库状态机。

若 Contract Probe 发现当前版本的双向 Streaming Input 组合不稳定，Adapter 在内部按 Result 边界串行提交消息，外部 API 不变。

## D6 — Stop 不关闭 Session

Stop 是 Input Stream 中有序控制命令。Runner 调用 `interrupt()`，前端立即停止展示旧输出，后端继续 drain 到中断 Result。使用 `error(status=499, code=agent_stopped)` 保持当前前端中性停止兼容。Stop 后新消息继续原 Session。

## D7 — 动态配置

Session 不绑定创建时 config snapshot。每次 SDK 运行读取 Agent 当前 active config、当前 Provider 凭证和当前安全策略。模型和可用 snapshot ID 只作为 Session 最近运行的有损诊断元数据。SDK 不支持热更新的配置由 Runner 在安全边界重建 Client，具体由 Contract Probe 决定。

## D8 — 文本 MVP 的可靠性边界

本期不引入 Temporal、Taskiq、通用 Outbox、per-turn AgentExecution、严格消息幂等或跨系统事务。接受 Redis 重投可能造成的偶发重复文本输入；必须保留 Input+Wakeup 原子写、owner generation fencing、Consumer Group Pending reclaim、受控错误和文件 TTL 清理。

工具、文件修改、MCP、外部 API 或不可逆副作用启用前，必须重新评估并加入严格幂等和更强执行持久化。

## 替代关系

本 ADR 替代 [初版迁移架构决策](./claude-agent-sdk-client-migration-architecture-decisions.md) 中的：

- AgentExecution + Task/Terminal Outbox + lease/fencing/sweeper；
- Redis List 任务模型；
- 单轮 `query()` 为文本 MVP 主路径；
- config snapshot 固定 Session；
- Session busy 返回 409；
- SessionStore 后移到单轮 MVP 之后的决定。

初版关于“移除业务侧自管 CLI”“严格 tenant 凭证”“受控环境”和“应用 Ports”的原则仍然有效，除非本 ADR 明确替代。
