# Agent Node 内嵌模型代理 — 后端 TRD

> 状态: 进行中 | 日期: 2026-09-17

## 关联文档

- PRD: [Agent Node 内嵌模型代理](../02-PRD/agent-model-gateway.md)
- 架构设计: [Node 内嵌模型代理架构](../04-架构设计/agent-model-gateway-architecture.md)
- 数据 TRD: [数据与凭据解析](./agent-model-gateway-data.md)
- 集成 TRD: [LiteLLM 与 Anthropic 集成](./agent-model-gateway-integration.md)
- 接口契约: [模型代理接口与数据契约](../05-接口与数据契约/agent-model-gateway-api.md)
- 决策记录: [模型代理决策](../10-决策记录/agent-model-gateway-decisions.md)

## 概述

后端采用 Node 内嵌方案：`api/entrypoints/agent_node.py` 同一进程启动控制面 listener 与不发布公网端口的模型 listener。业务边界位于 `api/core/agent_sdk/node/model_proxy/`，不再保留独立 `core/agent_model_gateway` 或独立 entrypoint。

## 模块与职责

| 模块 | 职责 |
|---|---|
| Identity adapter | 用真实 socket peer IP 查询 Docker，校验 running、network endpoint 和不可变标签 |
| Runtime model adapter | 单条受限 JOIN 重建 tenant/app/agent/instance/Snapshot 权威关系 |
| Provider capability policy | 共享 canonical/alias 与 `credential_scopes`；保存/发布和运行 adapter 共用，service 不依赖具体 adapter |
| Credential adapter/repository | 内置 Provider 精确查询一个 `credential_ref` 并按固定 schema 解密；动态 Provider 同样精确查询 Snapshot 绑定的 Provider/Model credential，并仅按插件 `ProviderEntity` credential schema 解密 secret 字段，不依赖 current 指针、不猜字段 |
| Provider adapter | 内置五类通过进程内 LiteLLM；其他 Provider 通过 `PluginModelRuntime` fallback，并在调用前校验 Agent 所需能力 |
| `http_surface.py` | `/v1/messages`、请求体限制、错误映射、JSON/SSE 生命周期 |
| `docker_app_runtime.py` | 容器接入 internal bridge，注入代理 URL/逻辑模型/占位 token，拒绝 Provider env |

## 请求主链

1. 拒绝 `Forwarded`、`X-Forwarded-For`、`X-Real-IP`。
2. 从 transport peername 取得源 IP，映射到唯一 running container。
3. 从标签取得 app、role、instance、generation，并固定本 Node id。
4. SQL 校验 Node ONLINE、instance READY/RUNNING、App NORMAL/AGENT、roster agent ACTIVE、active snapshot、applied id/fingerprint；Published 还需 published flag。
5. Snapshot 必须含完整且 provider 匹配的 `credential_ref`；保存输入可省略，由后端仅按共享 capability 的 scope 顺序在写 Snapshot 前固化（Anthropic/OpenAI：model→provider；Azure OpenAI：model；Gemini/DeepSeek：provider）。显式 ref 与发布也执行同一 scope 校验。
6. 精确读取 tenant/provider/ref（model credential 再加 model/type），按注册 Provider 的固定 schema 解密 key、读取 endpoint/options 并校验 endpoint。
7. 按内置 registry 选择路径：Anthropic、OpenAI、Azure OpenAI、Gemini、DeepSeek 通过 Node 进程内 LiteLLM；未知 Provider 使用 Snapshot 的 canonical provider/plugin id/model/ref，精确加载该 ref 后经 `PluginModelRuntime` 动态调用。管理员切换 current 不影响旧有效 Snapshot。Plugin schema 缺少工具或流式工具能力，或请求 `thinking`/非 auto `tool_choice` 时，在调用前明确失败。同步插件流由专用有界线程池、每流单 worker 与 bounded queue 桥接，完整 stream 生命周期占用 semaphore；tool call 按 id/index 聚合并去重。

## Token 边界

- control token：控制面/API 到 Node control listener，绝不进入 Agent 容器。
- Runner token：Node 到容器 Runner listener，由 Node 按 instance/generation 生成并在销毁时撤销；不能复用 control token，也不提供部署级示例值。
- 模型 listener：不接受 bearer 身份，不创建第二套 token；物理 peer + owner chain 是授权依据。容器中的 `ANTHROPIC_AUTH_TOKEN` 只是 Claude 客户端要求的非秘密占位值。
- completion callback 在安全 token 交付前保持关闭。

## 限制与清理

- 已有：请求体字节上限、字段 allowlist、全局/identity semaphore、Provider 调用错误归一化、首响应/stream idle timeout、非流式响应/单 SSE event/累计流字节限制，以及 finally 中关闭 upstream。
- 待真实验证：客户端断连传播、各限制触发后的错误表现与 semaphore/连接释放。
- semaphore 必须覆盖完整 stream 生命周期，并在成功、超时、断连、序列化失败时释放。

## 配置与失败策略

代理关闭、internal network 不合规、逻辑模型缺失或 runtime env 含 Provider 认证/endpoint 均拒绝创建容器。不得回退到 host env、tenant 默认 credential 或客户端 model。

## 当前实现与缺口

已实现主要模块、timeout、响应限制和单元测试；仍需验证断连路径，生产 DB role 与完整部署验收尚未落地。真实验收前状态保持“进行中”。

## 验证

运行 model proxy、Docker runtime、entrypoint、roster save/publish 与 provision 相关单元测试；随后按测试验收文档执行真实 Docker/Provider 场景。
