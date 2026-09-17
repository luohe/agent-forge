# Agent 多模型统一网关 PRD

> 状态: 草稿 | 日期: 2026-09-17

## 关联文档

- 需求来源: [Agent 多模型统一网关](../01-需求池/agent-model-gateway.md)
- 总体规划: [AgentForge 开发路线图](../00-总体规划/roadmap.md)
- 架构设计: [Agent 多模型统一网关架构](../04-架构设计/agent-model-gateway-architecture.md)
- 决策记录: [Agent 多模型统一网关决策](../10-决策记录/agent-model-gateway-decisions.md)
- 接口契约: [Agent 多模型统一网关 API](../05-接口与数据契约/agent-model-gateway-api.md)
- 测试验收: [Agent 多模型统一网关测试验收](../08-测试验收/agent-model-gateway.md)
- 已知缺陷: [模型凭据环境变量泄漏](../11-系统缺陷/agent-runtime-model-credential-env-leak.md)

## 1. 背景

AgentForge 当前通过 Dify Model Provider 解析租户模型凭据，再把长期 API Key、endpoint 和模型名注入 App 容器。该方式完成了 per-tenant/per-App 配置接线，却把长期凭据暴露给拥有 Bash、MCP 和插件执行能力的 Agent。

平台后续还需要支持 Codex 等其他 Agent Runtime。每个 Runtime 单独实现 Provider 适配、凭据注入和路由，会造成重复能力和扩大凭据暴露面。

## 2. 产品目标

建设统一模型访问能力，使：

1. Claude Agent SDK、Codex 和后续 Runtime 使用各自原生协议接入同一模型数据面；
2. Agent 容器只持有短期、最小权限的平台令牌；
3. Dify Model 继续承担 Provider、模型和凭据控制面；
4. LiteLLM 承担协议转换、Provider 路由及模型流量治理；
5. AgentForge 掌握租户授权、逻辑模型、审计归属和发布门禁；
6. 非原生模型按验证结果分级开放，不作无条件兼容承诺。

## 3. 用户角色与故事

- **平台管理员**：统一管理多 Provider 路由、版本、预算和故障切换，不向 Runtime 分发上游密钥。
- **Workspace 管理员**：继续在模型供应商页面管理本租户模型与凭据，并明确看到哪些模型可用于哪类 Agent Runtime。
- **Agent 发布者**：选择经验证的逻辑模型，发布前获得明确兼容性校验，而不是运行后才失败。
- **Runtime**：使用短期令牌和稳定 endpoint 调用模型，不感知 Provider 长期凭据和物理部署。
- **运维与安全人员**：可按 tenant/app/session/runtime 追踪调用、成本、fallback 和错误，且日志不含明文密钥。

## 4. 功能需求

### 4.1 双原生协议入口

| Runtime | 入口协议 | 首期接口 |
|---|---|---|
| Claude Agent SDK | Anthropic Messages | `POST /v1/messages` |
| Codex | OpenAI Responses | `POST /v1/responses` |

要求：

- 两个入口共享模型授权、逻辑模型和用量治理；
- 不强制 Codex 经 Anthropic 协议，也不强制 Claude 经 Chat Completions；
- Streaming 不得聚合为完整响应后再返回；
- Gateway 不自行实现复杂 Provider 翻译，交由 LiteLLM adapter。

### 4.2 Runtime 短期令牌

每个 Runtime 实例取得独立短期令牌，至少绑定：

- tenant ID；
- app/agent ID；
- runtime role 和 runtime type；
- 允许的逻辑模型；
- 到期时间；
- 策略版本；
- 可选 session/instance/generation；
- 可选预算和速率限制。

令牌不得允许访问管理 API，不得用于换取或读取长期 Provider key。

### 4.3 逻辑模型与授权

- Runtime 只看到稳定逻辑模型 ID，不看到上游 deployment、区域和 credential ID。
- 保存与发布时校验所选模型是否支持目标 Runtime。
- `/v1/models` 如启用，必须按 Runtime token 过滤，不返回全局目录。
- 模型禁用、Provider 卸载、凭据失效后，新请求必须及时拒绝。

### 4.4 Provider 凭据

- Dify 凭据库继续作为租户 Provider 凭据事实源。
- 仅受信的 Gateway/LiteLLM 配置同步组件能解密长期凭据。
- 长期凭据不得进入 Agent 容器、workspace、transcript、请求 payload、日志或镜像。
- 凭据轮换后不要求重建 Agent 容器。
- 禁止回退到 node 级共享 Provider key。

### 4.5 路由与可靠性

- 同一逻辑模型可映射多个物理部署。
- 支持有界 timeout、retry、cooldown、负载均衡和 fallback。
- fallback 必须再次执行模型 ACL，不得调用 Runtime token 未授权的模型。
- 默认优先同模型跨渠道 fallback；跨模型家族 fallback 必须显式配置并通过兼容性验证。
- 审计记录 requested model、served model、deployment 和 fallback 原因。

### 4.6 兼容等级

兼容性按以下组合记录：

```text
Runtime 类型及版本 + Gateway/LiteLLM 版本 + Provider + Model
```

| 等级 | 定义 |
|---|---|
| `FULL` | 长会话、工具、流式工具、reasoning/thinking、缓存和错误语义全部通过 |
| `STANDARD` | 多轮、SSE 和基础工具调用稳定，高级能力可能关闭 |
| `BASIC` | 仅文本或有限工具能力，不允许作为默认 Agent 模型 |
| `UNSUPPORTED` | 无法稳定驱动该 Runtime |

未验证组合默认 `UNSUPPORTED`，不得仅凭 Provider 标记为 LLM 自动开放。

### 4.7 可观测性

每次模型请求至少关联：

- tenant/app/agent/runtime；
- session/run；
- 逻辑模型和实际 deployment；
- token、成本、首 token 延迟和总耗时；
- retry/fallback/限流；
-稳定错误分类。

默认不保存完整 prompt、response、tool 参数和文件内容。

## 5. Claude 兼容要求

- 原样转发 `anthropic-version`、`anthropic-beta` 及后续新增 `anthropic-*` 字段。
- 保持 `system` block、thinking block/signature、tool block、`cache_control`、`context_management`、`output_config` 的结构与顺序。
- 保持 SSE 实时输出和长 thinking 期间的 keep-alive。
- 尽量原样透传上游错误体，避免破坏 Claude Code 的自动恢复判断。
- P1 提供 `/v1/messages/count_tokens`。
- 模型发现必须在 3 秒内直接响应且不得重定向。

## 6. Codex 兼容要求

- 必须提供 Responses API，不以 Chat Completions 作为验收替代。
- 保持 response lifecycle、text delta、tool/function arguments 和 terminal 事件顺序。
- 若启用 `previous_response_id`，必须维持原 deployment/credential affinity，并限制在原租户和 Runtime 身份内。
- 跨 API Key 路由 reasoning item 时必须验证 encrypted content affinity。

## 7. 非功能要求

### 安全

- LiteLLM master key 和 Provider key 仅存在于受信服务端或 Secret Manager。
- 管理入口与推理入口隔离。
- 所有日志、trace、异常和 metrics 脱敏。
- Runtime token 短期、可撤销、最小权限，默认 fail-closed。
- tenant/app/model 身份由可信 owner chain 得出，不信任容器声明。

### 可用性

- Gateway/LiteLLM 支持多副本；共享限流、路由和 affinity 状态不得依赖单 Pod 内存。
- 长流不得被反向代理缓冲。
- 每个外部调用有明确 timeout、重试上限和熔断。
- 网关不可用时返回明确错误，不允许偷偷使用容器内或 node 级长期 key 绕过。

### 版本治理

固定 LiteLLM、Claude Agent SDK/CLI、Codex CLI 版本。升级任一组件均运行双协议兼容矩阵。

## 8. 非目标

- 不重构 Claude/Codex 自身 Agent loop。
- 不提供 claude.ai 订阅或 OAuth 额度转售。
- 不承诺非 Claude 模型对 Claude Runtime 的全部高级能力。
- 不在首期支持 Responses background/WebSocket 全集。
- 不在本需求中迁移 Embedding、Rerank、STT、TTS 等辅助模型调用。
- 本期不实现 Moderation/内容安全策略执行，但保留统一 Guardrail 扩展边界；后续可接 Dify Moderation 插件、LiteLLM Guardrails、第三方审核服务或企业自定义规则。
- 不实现完整 Agent 业务密钥库。

## 9. Guardrail 扩展边界

本期不执行内容安全审核，但架构和接口必须允许后续在以下位置接入：

- 用户输入进入 Agent Runtime 前；
- Agent 输出返回调用方前；
- 工具调用前后（可选）。

后续审核实现统一依赖中性 `ContentSafetyPort`，不得让 Agent use case 直接依赖 Dify Moderation、LiteLLM 或某个第三方 SDK。中性结果至少预留：`allow | block | redact | replace`、原因、规则 ID 和审计 ID。

流式接口本期可继续实时透传，但契约不得保证“所有 chunk 永远无条件直接发送”。后续可按策略选择逐块审核、句段缓冲审核或完整响应审核，并应以独立事件/终态表达阻断或替换。

## 10. 验收标准

1. Claude Agent SDK 经 Gateway 完成真实多轮、SSE 和工具调用。
2. Codex 经 Gateway/Responses API 完成文件读取、修改和测试任务。
3. Agent 容器内无法取得任何长期 Provider key。
4. Tenant A 的 Runtime token 无法调用 Tenant B 的模型或查询其配置。
5. token 过期、撤销、模型越权、管理接口访问均稳定拒绝。
6. fallback 不突破授权模型集合。
7. Provider 凭据轮换后新请求使用新凭据，容器无需重建。
8. 未通过兼容矩阵的模型不能保存为默认生产模型或发布。
9. 日志可关联 tenant/app/session/run/requested model/served model，但不记录任何密钥明文。
10. LiteLLM 或 Provider 故障不会触发旧环境变量凭据回退。

## 11. 公开依据

- [Anthropic Gateway Compatibility Guide](https://code.claude.com/docs/en/llm-gateway-protocol)
- [Anthropic Other LLM Gateways](https://code.claude.com/docs/en/llm-gateway)
- [Claude Agent SDK Overview](https://code.claude.com/docs/en/agent-sdk/overview)
- [OpenAI Codex Advanced Configuration](https://learn.chatgpt.com/docs/config-file/config-advanced)
- [OpenAI Codex Configuration Reference](https://learn.chatgpt.com/docs/config-file/config-reference)
- [OpenAI Codex Responses API Proxy](https://github.com/openai/codex/blob/main/codex-rs/responses-api-proxy/README.md)
- [LiteLLM Claude Code with Non-Anthropic Models](https://docs.litellm.ai/docs/tutorials/claude_non_anthropic_models)
- [LiteLLM Responses API](https://docs.litellm.ai/docs/response_api)
- [LiteLLM Virtual Keys](https://docs.litellm.ai/docs/proxy/virtual_keys)
- [LiteLLM Production Deployment](https://docs.litellm.ai/docs/proxy/prod)
