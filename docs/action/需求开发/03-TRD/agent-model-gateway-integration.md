# Agent 多模型统一网关 — 协议集成 TRD

> 状态: 草稿 | 日期: 2026-09-17

## 关联文档

- PRD: [Agent 多模型统一网关](../02-PRD/agent-model-gateway.md)
- 架构设计: [Agent 多模型统一网关架构](../04-架构设计/agent-model-gateway-architecture.md)
- 后端 TRD: [模型网关后端](./agent-model-gateway-backend.md)
- Infra TRD: [模型网关基础设施](./agent-model-gateway-infra.md)
- 接口契约: [Agent 多模型统一网关 API](../05-接口与数据契约/agent-model-gateway-api.md)

## 概述

本文定义 Claude Agent SDK、Codex、AgentForge Gateway 与 LiteLLM 之间的协议适配边界。原则是 Runtime 使用其原生 wire API，Gateway 只做鉴权和路由上下文，LiteLLM 负责跨 Provider 转换。

## Claude Agent SDK

### 接入

```text
ANTHROPIC_BASE_URL=https://<agentforge-gateway>
ANTHROPIC_AUTH_TOKEN=<runtime-short-token>
ANTHROPIC_API_KEY=""
AGENT_RUNNER_MODEL=<logical-model-id>
```

P0 必须支持：

- `POST /v1/messages`；
- Anthropic SSE；
- `x-api-key`/Bearer 入口归一化；
- tool use/tool result；
- usage 和错误体。

P1 支持：

- `POST /v1/messages/count_tokens`；
- `GET /v1/models?limit=1000`。

### 保真规则

- `anthropic-version`、`anthropic-beta` 按开放集合转发，不使用固定 allowlist。
- `system` 数组不合并、不重排。
- thinking block/signature、tool block、`cache_control`、`context_management` 和 `output_config` 不被 Gateway 改写。
- SSE 不缓冲；长 thinking 期间保留或生成兼容 ping。
- 上游错误正文尽量原样返回，外层错误分类通过 header/日志记录，不替换恢复逻辑依赖的信息。
- 对非原生上游不支持的 capability，要么配置期禁用，要么明确返回 capability 错误，不静默伪造。

### 模型发现

启用时：

- 3 秒内响应；
- 不重定向；
- 只返回 token 可访问模型；
- Claude Code 的自动发现会过滤 ID，逻辑 ID 应包含 `claude` 或 `anthropic`，否则由配置显式指定。

## Codex

### 接入

Codex 配置独立 Provider：

```toml
model = "<logical-model-id>"
model_provider = "agentforge"

[model_providers.agentforge]
name = "AgentForge"
base_url = "https://<agentforge-gateway>/v1"
env_key = "MODEL_GATEWAY_TOKEN"
wire_api = "responses"
```

P0 必须支持 `POST /v1/responses` 和 Responses SSE。Chat Completions 通过不代表 Codex 验收通过。

### 保真规则

- 保持 response lifecycle、output item、text delta、function call arguments、completed/failed/incomplete 和 usage 事件顺序。
- 不将 Responses 流降级为纯文本 token 流。
- 工具副作用由 Agent Runtime 管理；Gateway 重试只能作用于模型请求，不重放已执行工具。

### 状态与亲和性

若 P1 支持 `previous_response_id`：

- Response ID 限定到原 tenant/app/runtime token；
- 请求路由回原 deployment/credential；
- 多副本共享 affinity；
- 对 reasoning encrypted content 使用 LiteLLM 对应 affinity 能力；
- retrieve/delete 接口必须执行相同 owner 和模型授权。

## LiteLLM 配置原则

- 固定镜像精确版本。
- 启用 fallback model access enforcement。
- Runtime 使用 scoped virtual key 或 Gateway 服务身份，不使用 master key。
- 每个逻辑模型映射一个或多个 deployment。
- P0 不启用未经验证的跨模型 fallback。
- 所有 beta/协议新字段按开放结构处理。

## 兼容矩阵

测试对象：

```text
(runtime_name, runtime_version,
 gateway_version, litellm_version,
 provider, model, capability)
```

能力维度：

- basic message；
- streaming；
- tool call；
- parallel/streaming tool call；
- reasoning/thinking；
- preserved signature；
- prompt cache；
- context management；
- structured output；
- token count；
-长上下文/自动压缩；
-错误与重试；
- session/response affinity。

兼容结果必须来自真实 probe，不能从 Provider 声明自动推导。

## 版本升级门禁

升级 Claude Agent SDK/CLI、Codex、LiteLLM 或 Provider API 版本时：

1. 部署影子版本；
2.运行双协议兼容矩阵；
3.比较事件序列、工具调用和 usage；
4.灰度少量内部 App；
5.确认无回归后扩大；
6.失败则回滚整个版本组合，而不是只回滚单个 adapter。

## 已知边界

- Anthropic 官方支持网关接入，但不支持经第三方网关把 Claude Code 路由到非 Claude 模型。
- LiteLLM 的 Provider 支持列表表示协议适配范围，不表示对应模型具备 Agent 所需行为质量。
- 自定义 `ANTHROPIC_BASE_URL` 下部分 Claude 功能默认行为不同，必须在测试环境显式验证。
- Codex 的正式契约是 Responses API；非 OpenAI 上游由 LiteLLM 转换时仍需单独验证 reasoning 和工具行为。

## 验证方式

- 使用真实 Claude Agent SDK/CLI 和 Codex CLI 进行黑盒协议测试。
- 捕获但脱敏请求 header/body shape 与 SSE event sequence。
- 覆盖长静默、断流、429、5xx、超时、fallback 和 capability rejection。
- 对每个生产模型形成可追溯兼容记录。

## 官方依据

- [Anthropic Gateway Compatibility Guide](https://code.claude.com/docs/en/llm-gateway-protocol)
- [Anthropic Other LLM Gateways](https://code.claude.com/docs/en/llm-gateway)
- [OpenAI Codex Responses API Proxy](https://github.com/openai/codex/blob/main/codex-rs/responses-api-proxy/README.md)
- [LiteLLM Claude Code with Non-Anthropic Models](https://docs.litellm.ai/docs/tutorials/claude_non_anthropic_models)
- [LiteLLM Responses API](https://docs.litellm.ai/docs/response_api)
