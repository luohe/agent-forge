---
title: Claude Agent SDK Client 迁移
status: draft
created: 2026-08-16
updated: 2026-08-16
---

# Product Brief: Claude Agent SDK Client 迁移

> 状态: 草稿 | 日期: 2026-08-16

## 关联文档

- 需求来源: [Claude Agent SDK Client Migration Roadmap](./claude-agent-sdk-client-migration-roadmap.md)
- 总体路线: [AgentForge 开发路线图](./roadmap.md)
- 历史一期参考（旧方案已废弃归档）: [Agent SDK MVP](../99-归档/agent-sdk-mvp-legacy/07-agent-sdk-mvp.md)
- PRD: [Claude Agent SDK Client 迁移](../02-PRD/claude-agent-sdk-client-migration/prd.md)
- 架构设计: [App 运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- 架构决策: [App 运行时架构决策](../10-决策记录/claude-agent-sdk-client-migration-app-runtime-decisions.md)
- TRD: [Claude Agent SDK Client 迁移分端 TRD](../03-TRD/)
- 接口契约: [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)

## 简要结论

AgentForge 将移除业务代码自管 Claude CLI 的执行方式，改由官方 Claude Agent SDK 直接驱动现有 Agent 执行链路。首个 MVP 采用文本优先策略，以当前已经调通的 Claude CLI Preview 行为作为迁移基线，必须完成 Agent Console Preview 的前端、Web 后端、Worker、Claude Agent SDK、流式事件和消息持久化完整链路联调。业务代码不再启动或控制 CLI subprocess，不再拼接 CLI 参数、解析 stream-json 或保留旧 CLI Adapter fallback；官方 SDK 管理的 Claude Code Runtime 属于 SDK 实现细节。

本需求不是重新建设面向第三方的通用 Agent 平台。Runtime 只供当前 Dify/AgentForge Web 后端调用；保持前端体验、Web API 入口和主要 SSE 文本事件兼容，允许 Worker、Redis 内部协议和 Session 数据模型按 SDK 行为重新设计。首个 MVP 验证通过后，再按运行可靠性优先的顺序迁移多轮会话、停止与超时、工具调用、后台恢复和生产级治理能力。

## 问题

当前 Agent 执行链路名义上位于 `agent_sdk` 模块，实际仍通过 subprocess 调用服务端 Claude CLI。这只是把 CLI 从用户本机搬进 Worker 容器，并没有消除以下问题：

1. Runtime 仍依赖 Node.js、Claude CLI 二进制、CLI 参数和输出格式。
2. CLI 进程、Session、停止和错误语义继续泄漏到服务端执行链路。
3. SDK 能力无法通过稳定的应用边界被直接使用和治理。
4. 后续多租户并发、后台任务、会话恢复、审计和独立扩缩容仍建立在 CLI 进程模型上。
5. 历史一期文档把“服务端托管 CLI”称为 Agent SDK MVP，容易让产品目标和技术事实发生偏差。

## 目标

建设一个供当前 Dify/AgentForge Web 后端调用的独立 Agent Runtime，使用户机器和 AgentForge 业务代码不再安装、配置、启动或直接控制独立 Claude CLI；SDK 所需运行时由官方 SDK 的受支持机制管理。

业务收益按优先级为：

1. 消除用户机器和服务端 Runtime 对 Claude CLI 的安装与配置依赖。
2. 集中管理模型凭证、租户权限和运行配置。
3. 支持多租户并发运行，并保持租户数据和配置隔离。
4. 为后台长任务与断线恢复建立稳定执行基础。
5. 统一会话、审计和可观测性。
6. 支持 Runtime 独立部署和扩缩容。
7. 为 Web 后端提供稳定的内部服务契约。

## 服务对象与核心场景

### 服务对象

- Agent 创建者：通过 Agent Console 配置和调试 Agent，不感知底层从 CLI 迁移到 SDK。
- 工作区管理员：集中配置模型凭证与权限，不在用户机器分散配置 Claude CLI。
- AgentForge 运维与开发团队：通过统一 Runtime 管理执行状态、错误、日志和资源。
- 后续 PRD/TRD 编写者：依据本 Brief 确定产品边界、验收口径和技术设计范围。

### 首个 MVP 场景

Agent 创建者从现有 Agent Console 的 Debug/Preview 入口发送一条文本消息。Web 后端将任务交给独立 Worker；Worker 使用租户集中管理的凭证直接调用 Claude Agent SDK，通过现有消息流程持续返回文本、结束或错误事件，并持久化最终回答和执行状态。整个过程不独立安装或调用系统级 Claude CLI，不使用业务侧自管 subprocess，也不回退旧 CLI Adapter。

## 产品原则

1. **SDK-only**：生产执行路径只允许 Claude Agent SDK，不保留 CLI fallback 或双轨运行。
2. **文本优先**：先证明最小 SDK 纵向链路，再扩展多轮、工具和生产化能力。
3. **外部兼容、内部重构**：尽量保持现有前端体验、Web API 入口和主要 SSE 事件；内部 Runtime 协议和 Session 模型不兼容旧 CLI。
4. **可靠性先于能力面**：文本链路之后，先补会话和执行生命周期，再迁移工具能力。
5. **不迁移历史包袱**：不迁移、不续接旧 CLI Session，历史数据不作为产品能力保留。
6. **按现有场景定优先级**：迁移范围由 AgentForge 当前消息流程和服务化底线决定，不按 SDK 能力清单堆功能。

## 首个文本 MVP

### 包含

- 仅覆盖 Agent Console Debug/Preview 入口。
- 独立 Worker 直接调用官方 Claude Agent SDK。
- 单轮用户文本输入和流式文本输出。
- 兼容现有主要文本、结束和错误 SSE 事件。
- SDK 原始事件由后端适配，不直接暴露给前端。
- 最终回答和执行状态进入现有消息查询与持久化链路。
- 按租户解析 Dify Anthropic Provider 中集中管理的 Claude Runtime 凭证。
- 仅支持现有 Dify Anthropic Provider 中可供 Claude Agent SDK 使用的 Claude 模型。
- 基本租户边界验证。
- SDK 启动失败、调用失败和流式中断可被诊断。
- Runtime 镜像和启动检查不再依赖业务侧独立安装的系统级 Claude CLI，也不执行 `claude --version` 预检；SDK 自身运行时依赖按官方受支持方式安装和验证。

### 不包含

- Console 正式对话入口和 Service API。
- 新 SDK 多轮会话。
- 工具调用和工具结果。
- 用户停止、超时治理和完整失败恢复。
- 浏览器断线后的事件续传。
- Worker 崩溃后的任务恢复。
- 历史 CLI Session 或历史消息迁移。
- 面向第三方的开放 API 或通用 Runtime 产品化。
- OpenAI、Gemini、DeepSeek、通义等其他 Dify Provider 作为主模型。
- Anthropic-compatible proxy 或聚合模型服务适配。
- MCP、Skills、Rules、Memory、子代理、Agent Teams 和动态工作流。
- 生产级水平扩容、租户公平调度和正式 SLA。

## 兼容边界

首个 MVP 保持：

- Agent Console Debug/Preview 的用户入口尽量不变。
- Web 后端现有 API 路径尽量不变。
- 前端继续消费文本、结束和错误类 SSE 事件。
- 最终回答继续通过现有 Conversation/Message 查询链路呈现。

首个 MVP 不保证：

- Redis TaskPayload、Worker 内部事件或 Runtime Session 数据结构兼容旧实现。
- CLI stream-json 原始字段、CLI Session ID 或 CLI 进程生命周期语义继续存在。
- 工具类 SSE 事件在文本阶段可用。
- 历史 CLI 对话能够继续执行。

## 历史数据策略

历史 CLI 会话和数据不作为迁移后的产品能力，不做迁移或续接。新 Runtime 必须忽略旧 CLI Session ID，SDK 上线后从新的 SDK 会话开始。

MVP 不为物理删除历史数据增加专项工作。如果旧记录不影响新 SDK 链路，可以保留在底层并隔离；如果影响查询、约束或新会话逻辑，可按实现便利隐藏、归档或清理。任何不可逆删除都必须在后续 PRD/TRD 中明确数据范围、执行时点和失败回滚。

## 能力迁移顺序

1. **文本主链路 MVP**：单轮流式文本、最终回答和执行状态持久化、租户凭证及基本隔离。
2. **新 SDK 多轮会话**：仅支持迁移后创建的 SDK Session。
3. **运行可靠性**：用户停止、执行超时和失败状态持久化。
4. **Agent 能力**：工具调用和工具结果兼容。
5. **后台能力**：长任务执行与断线恢复。
6. **生产化**：审计、可观测性、并发治理和独立扩缩容。
7. **遗留清理**：移除 CLI Adapter、Node.js/Claude CLI 镜像依赖、CLI 配置和不再使用的数据路径。
8. **入口扩展**：按验证结果将 SDK Runtime 扩展到 Console 正式对话和 Service API。

## 首个 MVP 成功标准

1. 以当前已经调通的 Claude CLI Preview 行为作为迁移前基线，记录文本请求、流式展示、结束状态和消息持久化的预期结果。
2. 替换 CLI 后，Agent 创建者能从现有 Agent Console Preview 发送真实文本消息并看到完整流式结果。
3. Preview 请求完整经过前端、Web 后端、任务通道、独立 Worker、Claude Agent SDK、流式事件适配和消息持久化；任一环节未联调都不能宣布 MVP 完成。
4. 独立 Worker 直接调用 Claude Agent SDK，业务代码不存在自管 Claude CLI subprocess、CLI 参数拼接或 stream-json 解析。
5. Runtime 不再独立安装和预检系统级 Claude CLI；官方 SDK 及其受支持的 Claude Code Runtime 安装完整并可用。
6. 生产路径不存在 CLI fallback；SDK 失败时返回明确错误，而不是切换旧路径。
7. 最终回答和执行状态正确持久化，并能在刷新或重新进入 Preview 后通过现有消息查询链路读取。
8. 运行凭证由服务端按租户集中解析，不进入前端、任务载荷或非必要日志。
9. 至少验证两个租户的凭证和消息数据不会串用。
10. SDK 启动、认证、流式中断和内部错误均可映射为可诊断的错误状态。
11. 现有文本、结束和错误事件的前端消费无需整体重写。
12. 自动化测试用于保护 SDK Adapter、事件映射、错误处理和租户边界，但不能替代真实 Preview 前后端联调验收。

## 后续 PRD/TRD 必须回答的问题

### PRD

- Debug 与 Preview 是否完全共用一套消息行为和验收标准。
- 文本、结束和错误事件的兼容字段与用户可见文案。
- SDK 调用失败、凭证缺失、模型不支持和 Runtime 不可用时的产品行为。
- 文本 MVP 验证完成后，进入正式对话与 Service API 的准入条件。
- 旧数据隐藏、保留或清理对用户界面的影响。

### TRD

- Claude Agent SDK Client 生命周期与 Worker 并发模型。
- SDK 事件到内部事件和 SSE 契约的适配边界。
- 凭证、模型、API URL 和 Runtime 配置的构造方式。
- 取消、超时和 Worker 关闭机制如何替代 CLI 信号处理。
- SDK Session 持久化与后续多轮恢复策略。
- Runtime 与 Dify 数据库、Redis 和 Web 后端之间的所有权边界。
- 如何通过依赖、镜像、启动检查和测试强制禁止 CLI 回退。

## 风险与未知项

- SDK 事件粒度可能无法与现有 CLI 事件一一对应，需要保持产品语义兼容而非字段机械复制。
- 现有模块虽命名为 `agent_sdk`，其中仍可能存在 CLI 专属假设，迁移前需扫描完整影响面。
- 文本 MVP 不包含停止和工具能力，只能证明 SDK 主链路可行，不能视为现有 Agent 能力已完全替换。
- 独立部署的最终服务边界尚未在本 Brief 中固化为 HTTP/gRPC；首阶段可复用现有 Web 后端到 Worker 的内部通道。
- 多租户安全不能只依赖 `tenant_id` 字段传递，后续设计需验证凭证、会话、消息、Workspace 和并发控制边界。
