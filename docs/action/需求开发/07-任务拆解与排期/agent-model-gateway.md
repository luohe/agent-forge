# Agent 多模型统一网关任务拆解

> 状态: 草稿 | 日期: 2026-09-17

## 关联文档

- PRD: [Agent 多模型统一网关](../02-PRD/agent-model-gateway.md)
- 架构设计: [Agent 多模型统一网关架构](../04-架构设计/agent-model-gateway-architecture.md)
- 后端 TRD: [模型网关后端](../03-TRD/agent-model-gateway-backend.md)
- Integration TRD: [模型协议集成](../03-TRD/agent-model-gateway-integration.md)
- Infra TRD: [模型网关基础设施](../03-TRD/agent-model-gateway-infra.md)
- Data TRD: [模型网关数据](../03-TRD/agent-model-gateway-data.md)
- 前端 TRD: [模型网关前端](../03-TRD/agent-model-gateway-frontend.md)
- 接口契约: [Agent 多模型统一网关 API](../05-接口与数据契约/agent-model-gateway-api.md)
- 测试验收: [Agent 多模型统一网关测试验收](../08-测试验收/agent-model-gateway.md)

## 阶段 0：技术与许可证 Probe

- [ ] 锁定候选 LiteLLM 版本和许可证使用边界。
- [ ] 搭建不接生产凭据的本地/测试实例。
- [ ] Claude SDK → `/v1/messages` → Claude 模型真实验证。
- [ ] Claude SDK → 非 Claude 候选模型实验验证并记录兼容等级。
- [ ] Codex → `/v1/responses` → OpenAI 模型真实验证。
- [ ] 验证 SSE、tool、thinking/reasoning、错误和长静默。
- [ ] 决定 P0 是否包含 Responses server-side state。

退出标准：关键不确定项有真实证据，ADR 从草稿进入评审。

## 阶段 1：领域模型与 Gateway 核心

- [x] 定义 RuntimeIdentity、LogicalModel、CompatibilityResult。
- [x] 定义 token issuer/verifier ports。
- [x] 实现 `AuthorizeInference` 与 `ResolveLogicalModel`。
- [x] 定义稳定错误和审计上下文。
- [x] 先写跨租户、跨 App、跨 Runtime 和模型越权失败测试。

退出标准：核心业务规则不依赖 Flask、DB、LiteLLM 或网络即可测试。

完成证据（2026-09-17）：核心策略、JWT adapter 与配置测试共 56 项通过；定向 Ruff、Pyrefly 和 `git diff --check` 通过。PyJWT 仅存在于 adapter，核心策略不依赖 JWT、Flask、DB、LiteLLM 或网络。

## 阶段 1.5：中央 Claude transport 与 LiteLLM HTTP adapter

- [x] 新增独立 aiohttp Gateway entrypoint、`GET /health` 与 `POST /v1/messages`。
- [x] 使用阶段 1 token codec、可信当前身份快照和模型 ACL，失配 fail-closed。
- [x] 使用预配置 LiteLLM alias/token，完成 header 清洗、有界请求体、授权后仅重写 JSON `model` 字段，并原样流式返回下游 JSON/SSE 响应字节。
- [x] 保留 input no-op Guardrail hook；输出 SSE 不解析、不缓冲，output hook 后移到 Guardrail 阶段。
- [x] 增加 auth、ACL/stale identity、header、body limit、SSE/ping、断连、错误与日志脱敏单测。
- [x] 增加独立进程配置与 `MODE=agent_model_gateway`；Docker Compose 编排后移到 Infra 阶段。

完成边界（2026-09-17）：仅 Claude Anthropic Messages transport 和预配置 LiteLLM HTTP adapter；P0 为单逻辑模型到单下游 alias 映射，请求 JSON 会安全重编码而非逐字节透传；未实现 Node Proxy、Runtime 注入、Codex、UI、Dify credential/projection 或 Docker Compose 服务。

## 阶段 2：LiteLLM 基础设施与配置投影

- [ ] 添加精确锁版的 LiteLLM 部署。
- [ ] 配置 PostgreSQL、Redis、Secret Manager 和管理面隔离。
- [ ] 建立 Dify Model catalog/credential adapter。
- [ ] 建立幂等 deployment projection 和对账任务。
- [ ] 启用 fallback access enforcement。
- [ ] 覆盖凭据轮换、禁用、删除和投影失败。

退出标准：不启动 Agent 容器即可完成租户模型配置投影和受限测试调用。

## 阶段 3：Anthropic Messages 接入

- [ ] 实现 Gateway Anthropic transport。
- [ ] 保持开放 header/body、SSE、ping 和错误语义。
- [ ] 改造 Claude Runtime 配置，只注入 Gateway URL、短期 token 和逻辑模型。
- [ ] 删除 Provider key 的容器 env 和 node fallback。
- [ ] 执行凭据隔离负向测试。

退出标准：Claude Agent SDK 真实任务通过，Agent 容器无法读取长期 key。

## 阶段 4：OpenAI Responses/Codex 接入

- [ ] 实现 Gateway Responses transport。
- [ ] 添加 Codex Runtime provider 配置 adapter。
- [ ] 验证 Responses SSE 与工具事件。
- [ ] 根据阶段 0 决策实现或后移 response state/affinity。
- [ ] 完成 Codex 文件修改与测试真实任务。

退出标准：Codex 通过同一授权和模型目录调用，未复制凭据逻辑。

## 阶段 5：控制面与前端

- [ ] 增加逻辑模型和兼容结果 API。
- [ ] Model Provider 页面展示 Runtime 兼容性和投影状态。
- [ ] Agent ModelSelector 按 Runtime 和门禁过滤。
- [ ] 发布时校验模型兼容性、授权和 projection readiness。
- [ ] 更新 generated client 和组件测试。

退出标准：用户无法发布不兼容模型，状态和失败原因清晰。

## 阶段 6：路由、预算和可观测性

- [ ] 同模型多 deployment 路由。
- [ ] retry/cooldown/fallback 总预算。
- [ ] tenant/app/runtime/model 级预算与限流。
- [ ] requested/served model、token、成本和延迟审计。
- [ ] P1 模型发现与 token count。

退出标准：fallback 不越权，计费与审计可追溯。

## 阶段 6.5：Guardrail 扩展边界

- [ ] 定义中性 `ContentSafetyPort` 和 `ContentSafetyDecision` 契约。
- [ ] 提供本期 no-op allow adapter，不接真实 Moderation 服务。
- [ ] 在输入、输出和可选工具边界留出 use-case hook。
- [ ] 事件模型允许后续安全事件，客户端对未知事件前向兼容。
- [ ] 验证 no-op 路径不改变现有流式性能和行为。

退出标准：后续接 Dify Moderation、LiteLLM Guardrails 或第三方服务无需重构 Agent/Gateway 核心链。

## 阶段 7：生产验收与迁移

- [ ] 双副本和依赖故障演练。
- [ ] 长流、长 thinking 和并发压测。
- [ ] 灰度内部 Preview，再灰度 Published。
- [ ] 关闭旧 Provider credential env 注入。
- [ ] 验证回滚不会恢复 node 共享 key。
- [ ] 更新缺陷状态、文档状态和发布证据。

退出标准：测试验收与发布运维文档全部通过后，需求状态转为已完成。

## 提交建议

每阶段验证后独立提交且不 push：

1. 文档、ADR 和 Probe；
2. Gateway core；
3. LiteLLM infra/projection；
4. Claude 接入与凭据隔离；
5. Codex 接入；
6. 控制面/前端；
7. 路由、观测与生产验收。
