# Agent Node 内嵌模型代理 — 集成 TRD

> 状态: 进行中 | 日期: 2026-09-17

## 关联文档

- PRD: [Agent Node 内嵌模型代理](../02-PRD/agent-model-gateway.md)
- 后端 TRD: [模型代理后端](./agent-model-gateway-backend.md)
- 接口契约: [模型代理接口与数据契约](../05-接口与数据契约/agent-model-gateway-api.md)
- 测试验收: [模型代理测试验收](../08-测试验收/agent-model-gateway.md)
- 决策记录: [模型代理决策](../10-决策记录/agent-model-gateway-decisions.md)

## 集成目标

保持 Claude Agent SDK/CLI 的 Anthropic Messages 调用方式不变，由容器把 `ANTHROPIC_BASE_URL` 指向 Node internal listener。Node 只把 Aihubmix 交给进程内 LiteLLM，不引入 LiteLLM Proxy Server、独立服务或 Dify 模型沙箱。

## 客户端契约

容器环境仅包含：代理 base URL、逻辑模型名和固定非秘密占位 auth。Node 忽略/覆盖 payload 中的 model，并拒绝客户端提交 api key、api base、provider 或未知字段。占位 auth 不是授权凭证，泄漏不产生 Provider 权限。

## LiteLLM Adapter

- Aihubmix 只调用 `litellm.anthropic_messages`。协议转换和不受支持参数的丢弃由 LiteLLM 完成；OpenAI 兼容地址通过 `use_chat_completions_url_for_anthropic_messages` 走 Chat Completions。
- 强制使用 Snapshot model、Aihubmix 凭据映射出的 `custom_llm_provider`、服务端解密 api_key 和校验后的 api_base。
- 抑制 LiteLLM debug 输出，并打开 `redact_messages_in_exceptions`。请求固定 `num_retries=0`。进程在导入 LiteLLM 前使用本地模型价格表和本地 Anthropic beta header 映射，不拉取这两份远程配置。
- Node 只校验 `messages` 与 `max_tokens`，并拒绝服务端路由字段。Messages 协议形状由 LiteLLM 校验。
- 非流式要求可序列化 object；流式统一输出 Anthropic SSE framing。

## Provider 范围

集成边界共享物理身份、Snapshot、`credential_ref`、限流和错误契约。平台模型与 Provider 是动态配置；Composer 保存与发布不以 LiteLLM adapter 作为白名单。只有 Aihubmix 走 LiteLLM，并且只读它自己的 `api_key` / `api_url` / `api_url_custom`。模型名仍决定供应商和基址：`claude*` 用裸域名和 `anthropic`，`gemini*`（排除 `-nothink` / `-search`）用 `{host}/gemini`，其余用 `{host}/v1` 和 `openai`。这里的 `openai` 是 Chat Completions 协议，基址是 Aihubmix 的 `{host}/v1`，不是 OpenAI 官方端点。`anthropic` 和 `gemini` 把 SSRF handler 作为 `client` 传给 LiteLLM。`openai` 由 LiteLLM 内部的 OpenAI SDK 发请求，SSRF 的 httpx 客户端通过 `litellm.aclient_session` 传入。其余 Provider 在模型代理里返回 `model_provider_unsupported`，不进入 Dify 模型沙箱。

协议转换不再由模型代理按前缀选择内部 handler。这不表示其他插件的凭据字段已经接到 LiteLLM。

## 错误与超时

输入错误返回稳定 4xx；身份/配置/凭据不可用按不泄露细节的错误码返回；Provider 超时/失败返回 5xx。不得把 Provider 原始异常、URL、credential id 或响应 body直接透给容器。

流式必须以“无数据到达”的 idle timeout 计时，而非固定总时长；客户端断连后关闭 LiteLLM upstream iterator并释放 semaphore。当前代码已用首响应 timeout 包裹上游调用，并对每次流迭代应用 idle timeout；客户端断连释放仍需真实验证。

## 响应限制

除请求体上限外，当前已实现非流式 JSON 字节上限、单 event 上限和累计 stream 上限；超过时中止并在 finally 关闭上游。默认值已进入部署配置，仍需压力测试验证。

## 验证矩阵

- Aihubmix：stream/non-stream、system、tool use/tool result、thinking（若模型支持）、客户端取消。非 Aihubmix 返回 `model_provider_unsupported`。
- 非法输入：未知字段、错误 JSON、缺 messages/max_tokens、客户端伪造 model/provider。
- 失败：401/429/5xx、连接超时、idle stream、超大响应。
- 安全：LiteLLM 异常不附带消息正文，日志无 secret，跨租户 ref 不可用。

## 当前状态

Adapter、timeout、响应限制与基础单元测试已存在；真实 Provider、工具任务、断连和限制压力测试尚未形成完整验收证据，状态保持“进行中”。
