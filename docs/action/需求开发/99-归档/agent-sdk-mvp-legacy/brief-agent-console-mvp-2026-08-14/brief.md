---
title: Agent Console MVP 前端闭环
type: product-brief
status: 已废弃
created: 2026-08-14
updated: 2026-08-14
source: ../../02-PRD/agent-sdk-mvp.md
---

# Product Brief：Agent Console MVP 前端闭环

> 状态: 已废弃 | 日期: 2026-09-02
>
> **本文档属 agent-sdk-mvp 旧方案（Claude session 走数据库 + 全局 Worker + CLI subprocess），已于 2026-09-02 整族废弃归档。** 设计方向已被 app-runtime 容器化方案取代；但对应旧运行时代码（`api/core/agent_sdk/worker.py`、`adapter.py`、`event_translator.py` 等）仍部分存在于仓库且仍是主聊天链路，退役见活跃需求 [remove-legacy-agent-runtime](../../../01-需求池/remove-legacy-agent-runtime.md)。取代方案见活跃目录 `04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md`，本族索引见 [README](../README.md)。

## 1. 执行摘要

Agent SDK MVP 已具备 Agent App 创建、配置模型、Console 对话、流式响应、停止执行及会话持久化等基础代码，但用户当前无法完成最小产品旅程：从工作室创建 Agent V2 后，系统跳转至 `/agents/{agentId}/configure`，由于 Agent V2 的页面与接口挂载不完整，页面直接返回 404；同时，承接该对象的独立 Agent 列表也未形成可访问、可管理的闭环。

本简报定义原 Agent SDK MVP 中的 **Agent Console 前端闭环子范围**，不替代或修改原 PRD 对 Knowledge/MCP、预算和 Service API 的总体要求。本子范围不重做 Agent Studio，也不扩展新的 Agent 能力；目标是在现有实现基础上完成必要装配和契约对齐，使用户能够：

> 从工作室创建 Agent V2，在独立 Agent 列表中找到并重新进入，保存一份真实生效的最小配置，然后在控制台完成一次成功的流式调试对话。

保存配置后在 Console 调试成功，即视为本轮 MVP 跑通；不要求发布后运行，也不要求 Service API 接入。

## 2. 产品入口与对象关系

当前存在两类 Agent：

- legacy `agent-chat`：传统 Dify Agent，继续归属工作室应用列表。
- Agent V2 `agent`：AgentForge 方向的新 Agent App，本需求目标对象。

工作室“创建空白应用”中的 Agent V2 卡片是统一创建入口。选择后系统通过 App 创建链路同时建立：

1. 一个 `mode=agent` 的 App shell，用于承载会话、Web App、Service API 等应用能力；
2. 一个 `scope=roster, source=agent_app` 的 Agent，用于承载 Agent 身份和配置；
3. 初始配置记录与 Agent workspace。

对于本轮从工作室创建的 Agent App，两条记录共同构成一个可运行对象，绑定方向为 `Agent.app_id → App.id`。该结论不泛化到 workflow-only、纯 roster 或 imported Agent。

产品入口规则：

- 工作室保留 Agent V2 创建入口；
- 独立 `/agents` 是 Agent V2 主列表和管理入口；
- Agent V2 不重复展示在工作室默认应用列表；
- 创建成功后进入 `/agents/{agentId}/configure`；
- legacy Agent 继续由工作室管理。

## 3. 当前主要断点

1. Agent Configure 功能组件存在，但 Next.js `/agents` 路由未挂载，创建后直接 404。
2. Roster 页面和生成合同存在，但真实前端路由及后端列表资源未完整接通。
3. 配置 UI 已暴露 Files、Knowledge、MCP、Skills 等能力，但当前运行链未证明全部生效。
4. 页面路由使用 `agentId`，稳定 Console Chat API 使用 `appId`，合同未统一。
5. 表单保存与运行时读取的配置快照缺少可验收关系。
6. stop 最终以 `error(code=agent_stopped,status=499)` 结束，不能作为普通系统错误展示。

## 4. 目标

- 建立可访问的独立 Agent 列表与 Configure 路由。
- 跑通“创建—列表可见—进入配置—保存—Console 调试”闭环。
- 只展示或启用运行链真实生效的配置。
- 对齐 Console API、SSE、停止与会话语义。
- 提供加载、空状态和可恢复错误反馈。
- 保持 Agent V2 与 legacy Agent 分离。

## 5. 非目标与上位 PRD 关系

原 Agent SDK MVP 对 Knowledge/MCP、预算和 Service API 的总体要求继续有效。本 Console 子范围不新增这些能力，且不允许尚未打通的能力伪装成可用。

本轮不包含：

- Agent Studio 整体重构；
- 发布后运行；
- Service API 或嵌入页验收；
- 完整 Conversation 管理中心；
- Runtime Cockpit；
- 实时 `tool_call` / `tool_result` 新交互；
- 新增 Knowledge、MCP、Files、Skills、Rules、Memory；
- Logs、Monitoring、Access 深度建设；
- 将 Agent V2 重复展示到工作室默认应用列表；
- 改造 legacy `agent-chat`。

## 6. 核心用户旅程

1. 用户在工作室选择 Agent V2 并创建。
2. 系统原子创建 App shell、绑定 Agent、初始配置记录和 workspace。
3. 系统进入 `/agents/{agentId}/configure`，不再 404。
4. 新 Agent 在 `/agents` 列表可见。
5. 用户选择模型、填写 System Prompt 并显式保存。
6. 保存生成 Console 可运行的有效配置；未保存修改不生效。
7. 用户在 Configure 页面发送测试消息。
8. 页面展示流式文本和可选 Reasoning。
9. 正常结束后可继续第二轮；响应期间可停止。
10. 用户离开后可从列表重新进入并恢复配置和最小会话状态。

## 7. MVP 功能范围

### 7.1 Agent 列表与路由

- 主导航按 feature flag 和权限展示 Agents。
- `/agents`、`/agents/{agentId}`、`/agents/{agentId}/configure` 可直接访问和刷新。
- 列表只展示当前 tenant、有权查看的 roster Agent。
- 新 Agent 无需发布即可出现。
- 列表有 loading、empty、error 状态。
- P0 只开放 Configure；不可用详情分区隐藏。

### 7.2 创建

- 保留工作室 Agent V2 创建入口。
- App、Agent、初始配置记录和 workspace 原子创建。
- 创建成功使用绑定 Agent ID 跳转。
- 创建失败不跳转且不留下半成品。
- Roster 内未确认语义的第二创建入口隐藏、禁用或复用工作室链路。

### 7.3 最小配置

启用：

- 模型；
- System Prompt；
- 已验证被 worker 消费的安全 SDK 参数。

隐藏或禁用：

- Files、Knowledge、MCP、Skills；
- 未被 adapter 消费的预算字段；
- 其他可保存但不能影响运行的字段。

初始配置记录允许“待配置”；缺少模型时不可运行。用户首次成功保存模型与 System Prompt 后，才形成 Console 可运行配置。

### 7.4 Console 调试

- 页面身份使用 `agentId`，运行身份使用授权详情返回的 `Agent.app_id`。
- Chat、Stop、Conversation、History 使用唯一 Agent App Console API。
- 首轮建立 `conversation_id`，后续复用形成多轮。
- 实时处理 `message`、`reasoning_chunk`、`message_end`、`error`。
- 保存 SSE 返回的 `task_id` 用于停止。
- 同一 Conversation 运行时禁止并发发送。
- 异常断线、空流、解析失败必须解除 loading。

### 7.5 停止与恢复

- 点击停止进入“正在停止”，禁止重复提交。
- 最终 `agent_stopped` 展示为“已停止”，不是系统故障。
- 保留已收到内容并恢复输入。
- 可恢复当前/最近会话的已落库消息，或明确开始新会话。

## 8. 权限与多租户

- Agent、App、配置快照、Conversation、Message、Runtime Session 的 tenant 必须一致。
- Conversation 与 task 还必须属于当前用户和调用来源。
- 前端隐藏入口不能替代后端权限校验。
- 客户端不能覆盖 tenant、owner、workspace、凭据或任意绑定 App。
- 不存在和无权限响应不得泄露资源信息。

## 9. 验收标准

1. 工作室创建 Agent V2 后进入有效 Configure，不再 404。
2. 创建成功时 App 与 Agent 均存在、tenant 一致、`Agent.app_id` 正确；失败无半成品。
3. `/agents` 可访问，新 Agent 可见，工作室默认列表不重复展示。
4. 保存模型与 Prompt 后刷新仍存在，且实际调试读取该保存配置。
5. 未接入能力隐藏或明确禁用。
6. 首轮流式回复正常，`message_end` 后恢复输入。
7. 第二轮复用同一 Conversation 并保留上下文。
8. stop 最终展示“已停止”，之后可继续操作。
9. 模型、Worker、API、SSE 错误均不会让页面永久 loading。
10. 跨 tenant、同 tenant 不同用户和无权限访问均被拒绝。

## 10. 成功指标与发布门槛

全部通过才算本子范围完成：

- 创建后 404 消失；
- 新 Agent 在独立列表可见；
- 配置保存、刷新恢复且运行生效；
- 正常流式对话通过；
- 同会话两轮通过；
- 主动停止通过；
- 关键错误不锁死界面；
- 权限和 tenant 隔离通过。

建议观测创建成功率、Configure 加载率、保存成功率、首次调试成功率、创建到首次回复耗时、正常完成/停止/错误比例。