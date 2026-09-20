# Agent Node 内嵌模型代理 — 集成 TRD

> 状态: 进行中 | 日期: 2026-09-17

## 关联文档

- PRD: [Agent Node 内嵌模型代理](../02-PRD/agent-model-gateway.md)
- 后端 TRD: [模型代理后端](./agent-model-gateway-backend.md)
- 接口契约: [模型代理接口与数据契约](../05-接口与数据契约/agent-model-gateway-api.md)
- 测试验收: [模型代理测试验收](../08-测试验收/agent-model-gateway.md)
- 决策记录: [模型代理决策](../10-决策记录/agent-model-gateway-decisions.md)

## 集成目标

保持 Claude Agent SDK/CLI 的 Anthropic Messages 调用方式不变，由容器把 `ANTHROPIC_BASE_URL` 指向 Node internal listener；Node 通过 Provider adapter 调上游；当前 Anthropic adapter 直接调用 Node 进程内的 LiteLLM Python 依赖，不引入 LiteLLM Proxy Server 或独立服务。

## 客户端契约

容器环境仅包含：代理 base URL、逻辑模型名和固定非秘密占位 auth。Node 忽略/覆盖 payload 中的 model，并拒绝客户端提交 api key、api base、provider 或未知字段。占位 auth 不是授权凭证，泄漏不产生 Provider 权限。

## LiteLLM Adapter

- 当前 Messages adapter 调用 Node 进程内的 `await litellm.anthropic_messages(...)`。
- 强制使用 Snapshot model、Provider credential adapter 映射出的 `custom_llm_provider`、服务端解密 api_key、校验后的 api_base 和受控 Provider options。
- 关闭 LiteLLM telemetry/debug info，避免敏感内容外发或日志泄漏。
- allowlist：messages、max_tokens、stream、system、tools/tool_choice、thinking、temperature、top_k/top_p、stop_sequences、metadata。
- 非流式要求可序列化 object；流式统一输出 Anthropic SSE framing。

## Provider 范围

集成边界支持多个 Provider adapter，共享物理身份、Snapshot、`credential_ref`、限流和错误契约。平台模型与 Provider 是动态配置；Composer 保存与发布不以 adapter registry 作为白名单。Anthropic、OpenAI、Azure OpenAI、Gemini 与 DeepSeek 使用明确 schema 的 LiteLLM adapter；其余动态 Provider 通过现有 `ProviderConfiguration` 获取当前凭据，并由 `PluginModelRuntime` 调用插件，不猜测 credential 字段。

Plugin fallback 在运行前读取插件模型 schema。请求携带 tools 时要求 `tool-call`；流式工具调用还要求 `stream-tool-call`。能力不足返回 `model_capability_unsupported`，Provider/模型 schema 不可用返回 `model_provider_unsupported` 或稳定凭据错误。fallback 转换文本、tool use/tool result、stop、模型参数、usage 与 finish reason，但不宣称所有插件或所有 Anthropic 扩展块完全兼容。

这些内置 Provider 当前复用 LiteLLM 的 Anthropic Messages 兼容调用面，并分别使用显式凭据 schema adapter；这表示“已接入当前 Agent runtime 调用面”，不表示平台只支持这五类 Provider，也不表示其原生协议全部开放。OpenAI Responses 等不同协议仍须使用独立 adapter 和接口契约，不强塞进 Anthropic Messages。

## 错误与超时

输入错误返回稳定 4xx；身份/配置/凭据不可用按不泄露细节的错误码返回；Provider 超时/失败返回 5xx。不得把 Provider 原始异常、URL、credential id 或响应 body直接透给容器。

流式必须以“无数据到达”的 idle timeout 计时，而非固定总时长；客户端断连后关闭 LiteLLM upstream iterator并释放 semaphore。当前代码已用首响应 timeout 包裹上游调用，并对每次流迭代应用 idle timeout；客户端断连释放仍需真实验证。

## 响应限制

除请求体上限外，当前已实现非流式 JSON 字节上限、单 event 上限和累计 stream 上限；超过时中止并在 finally 关闭上游。默认值已进入部署配置，仍需压力测试验证。

## 验证矩阵

- 官方 Anthropic：stream/non-stream、system、tool use/tool result、thinking（若模型支持）、客户端取消。
- 非法输入：未知字段、错误 JSON、缺 messages/max_tokens、客户端伪造 model/provider。
- 失败：401/429/5xx、连接超时、idle stream、超大响应。
- 安全：LiteLLM 日志/telemetry无 secret、跨租户 ref 不可用。

## 当前状态

Adapter、timeout、响应限制与基础单元测试已存在；真实 Provider、工具任务、断连和限制压力测试尚未形成完整验收证据，状态保持“进行中”。
