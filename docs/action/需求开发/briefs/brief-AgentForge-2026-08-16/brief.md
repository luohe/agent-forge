---
title: AgentForge 复用 Dify 大模型配置
status: review
created: 2026-08-16
updated: 2026-08-16
---

# Product Brief: AgentForge 复用 Dify 大模型配置

> 状态: 评审中 | 日期: 2026-08-16

## 关联文档

- 总体规划: [AgentForge 开发路线图](../../00-总体规划/roadmap.md)
- PRD/TRD 输入清单: [addendum](./addendum.md)
- 后续 PRD: 待创建
- 后续 TRD: 待创建

## 简要结论

AgentForge 的本地 MVP 要先跑通官方 Anthropic / Claude 模型对接：Agent 配置页复用 Dify 工作区已有模型配置，后端运行时复用 Dify Anthropic Provider 中的凭证，不在 AgentForge 中新增一套模型凭证体系。

本阶段不承诺 OpenAI、Gemini、DeepSeek、通义等 Provider 可作为 Claude Agent SDK 主模型。前端模型列表在本地 MVP 阶段暂不隐藏非 Anthropic 模型，保留调试可见性；但后端运行时必须诚实表达能力边界：非支持 Provider 需要返回明确错误，而不是 500 或静默失败。

Anthropic-compatible proxy provider 已作为后续能力记录到总体规划。本次主线先把官方 Anthropic Provider 的模型选择、凭证解析和 Agent SDK 执行链路走通。

## 问题

Dify 工作区已经有模型供应商、API Key、模型列表和默认模型等配置能力。AgentForge 如果在 Agent Console 中重新配置模型凭证，会带来三类问题：

1. 用户需要重复配置同一份 Anthropic API Key。
2. Agent 配置、任务队列或日志存在误携带明文凭证的风险。
3. Agent 运行时与 Dify 工作区模型配置脱节，导致“页面看起来已配置，但运行时没有用到同一份配置”。

当前本地调试还暴露出一个入口前置问题：Agent 创建链路依赖本地可写 workspace。未配置 `AGENT_WORKSPACE_ROOT` 时，后端默认写入 `/data/workspaces`，在 macOS 本地会失败。这个问题不是模型对接本身，但会阻塞进入 Agent 配置页，需要作为 MVP 前置环境要求处理。

## 目标用户与场景

主要用户包括：

- 工作区管理员：在 Dify 模型供应商配置中配置 Anthropic Provider、API Key 和可选 API URL。
- Agent 创建者：在 Agent Console 中创建 Agent、选择模型、保存配置并调试运行。
- 后续 PRD/TRD 编写者：基于本 brief 明确产品边界和技术实现方向。

核心场景：管理员已在 Dify 中配置 Anthropic Provider；Agent 创建者创建 Agent 后进入配置页，选择 Claude 模型并保存；Debug / Preview / Run 时，后端根据 Agent 当前配置读取 Dify Anthropic credentials，并启动 Claude Agent SDK。用户不需要在 AgentForge 中再次输入 API Key。

## MVP 范围

### 包含

- 复用 Dify 现有模型供应商配置中的 Anthropic Provider。
- 复用 Dify 现有 LLM 模型列表和默认模型能力，供 Agent 配置页使用。
- Agent draft / snapshot 只保存模型引用与运行参数：`model_provider`、`model`、`plugin_id`、`model_settings`。
- 后端运行时按 `tenant_id + model_provider + model` 从 Dify ProviderManager 解析 Anthropic credentials。
- Claude Agent SDK 启动时注入 Anthropic API Key；如 Dify Anthropic credentials 配置了 API URL，也传递给 Claude SDK / CLI 所需的 base URL 环境变量。
- 本地开发环境配置可写 `AGENT_WORKSPACE_ROOT`，避免创建 Agent 时因 `/data/workspaces` 不可写失败。

### 不包含

- 不新增 AgentForge 独立模型凭证配置页。
- 不在 Agent draft、snapshot、queue payload 或日志中保存 API Key。
- 不在本阶段支持 OpenAI、Gemini、DeepSeek、通义等 Provider 作为 Claude Agent SDK 主模型。
- 不在本阶段实现 Anthropic-compatible proxy provider。
- 不重构 Dify 模型供应商配置页主流程。
- 不处理普通用户输入 `/v1` 导致 `/v1/v1/messages` 的配置体验问题；当前仅作为本地使用注意事项。

## 体验口径

本地 MVP 阶段，Agent 配置页不隐藏非 Anthropic 模型。这样做是为了保持调试可见性，不代表这些模型已经可以作为 Claude Agent SDK 主模型运行。

如果用户选择了当前运行时不支持的 Provider，后端需要返回可操作错误，例如：

> 当前 Agent SDK 运行时仅支持 Anthropic/Claude 模型。请配置并选择 Anthropic Provider 下的 Claude 模型。

未来如果要通过聚合服务访问其他模型，应以 Anthropic-compatible proxy provider 形式单独规划，而不是把 Dify 任意 LLM Provider 视为 Claude Agent SDK 原生可用。

## 技术方向摘要

后续 TRD 应重点展开：

- 将 `get_anthropic_api_key(tenant_id)` 升级为按 `tenant_id + provider + model` 解析完整 Anthropic runtime credentials。
- 通过 Dify ProviderManager / ProviderConfiguration 获取 provider/model 与 current credentials，而不是手动读表或只读取 provider 顶层字段。
- 扩展 `SdkExecutionConfig`，支持可选 API URL。
- Claude SDK / CLI 子进程启动时注入 `ANTHROPIC_API_KEY`，并在配置存在时注入 Anthropic base URL 环境变量。
- 确认 Debug / Preview / Run 是否共用同一套执行配置构造逻辑。

详细 PRD/TRD 输入项见 [addendum](./addendum.md)。

## 成功标准

1. 本地配置 `AGENT_WORKSPACE_ROOT` 后，`POST /console/api/agent` 能创建 Agent，并跳转配置页。
2. Dify 工作区配置 Anthropic Provider 后，Agent 配置页可选择 Claude 模型。
3. Agent draft / snapshot / queue payload 不包含明文 API Key。
4. Agent Debug / Preview / Run 时，后端从 Dify Anthropic Provider 读取 API Key。
5. Anthropic Provider 配置了 API URL 时，运行时能传递该 URL。
6. 缺少 Anthropic Provider、模型不存在、credentials 未配置等错误返回明确原因，不表现为 500 或静默失败。
7. 非 Anthropic 模型本地 MVP 阶段仍可见；运行时若不支持，返回明确错误。

## 后续需求

- Anthropic-compatible proxy provider：支持通过兼容 Anthropic API 的聚合服务访问非官方 Anthropic 模型，已记录到 [AgentForge 开发路线图](../../00-总体规划/roadmap.md)。
- 正式产品体验阶段再决定是否隐藏、禁用或标注非 Anthropic 模型。
- 模型供应商配置页的 API URL 输入规范化与错误翻译可后续处理；本地 MVP 不作为主线阻塞项。
