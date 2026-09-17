# Agent Node 内嵌模型代理 — 集成 TRD

> 状态: 进行中 | 日期: 2026-09-17

## 关联文档

- PRD: [Agent Node 内嵌模型代理](../02-PRD/agent-model-gateway.md)
- 后端 TRD: [模型代理后端](./agent-model-gateway-backend.md)
- 接口契约: [模型代理接口与数据契约](../05-接口与数据契约/agent-model-gateway-api.md)
- 测试验收: [模型代理测试验收](../08-测试验收/agent-model-gateway.md)
- 决策记录: [模型代理决策](../10-决策记录/agent-model-gateway-decisions.md)

## 集成目标

保持 Claude Agent SDK/CLI 的 Anthropic Messages 调用方式不变，由容器把 `ANTHROPIC_BASE_URL` 指向 Node internal listener；Node 使用 LiteLLM Python SDK 调官方 Anthropic。P0 不引入 LiteLLM Proxy Server。

## 客户端契约

容器环境仅包含：代理 base URL、逻辑模型名和固定非秘密占位 auth。Node 忽略/覆盖 payload 中的 model，并拒绝客户端提交 api key、api base、provider 或未知字段。占位 auth 不是授权凭证，泄漏不产生 Provider 权限。

## LiteLLM Adapter

- 调用 `await litellm.anthropic_messages(...)`。
- 强制 `custom_llm_provider="anthropic"`、snapshot model、服务端解密 api_key、校验后的 api_base。
- 关闭 LiteLLM telemetry/debug info，避免敏感内容外发或日志泄漏。
- allowlist：messages、max_tokens、stream、system、tools/tool_choice、thinking、temperature、top_k/top_p、stop_sequences、metadata。
- 非流式要求可序列化 object；流式统一输出 Anthropic SSE framing。

## Provider 范围

P0 只允许 `langgenius/anthropic/anthropic`，兼容历史 `anthropic` alias。官方 Anthropic 真实任务是发布门禁。自定义 Anthropic-compatible endpoint 即使字段可用，也不能自动获得“官方兼容”状态，需单独安全/协议验收。

Codex/OpenAI Responses 后移：未来应新增独立协议 adapter 和契约，不把 Responses 强塞进 Anthropic Messages，也不在本期预留对外 `/v1/responses` 假接口。

## 错误与超时

输入错误返回稳定 4xx；身份/配置/凭据不可用按不泄露细节的错误码返回；Provider 超时/失败返回 5xx。不得把 Provider 原始异常、URL、credential id 或响应 body直接透给容器。

流式必须以“无数据到达”的 idle timeout 计时，而非固定总时长；客户端断连后关闭 LiteLLM upstream iterator并释放 semaphore。当前代码配置了 timeout 值但实际流迭代包裹仍需核实/补齐。

## 响应限制

除请求体上限外，需增加非流式 JSON 字节上限、单 event 上限、累计 stream 上限。超过时中止上游并返回/结束稳定错误；具体默认值需压测后锁定。当前实现未证明该项完成。

## 验证矩阵

- 官方 Anthropic：stream/non-stream、system、tool use/tool result、thinking（若模型支持）、客户端取消。
- 非法输入：未知字段、错误 JSON、缺 messages/max_tokens、客户端伪造 model/provider。
- 失败：401/429/5xx、连接超时、idle stream、超大响应。
- 安全：LiteLLM 日志/telemetry无 secret、跨租户 ref 不可用。

## 当前状态

Adapter 与基础单元测试已存在；真实官方 Anthropic、工具任务、超时/断连和响应限制尚未形成验收证据，状态保持“进行中”。
