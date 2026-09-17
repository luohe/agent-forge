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

后端采用 Node 内嵌方案：`api/entrypoints/agent_node.py` 同一进程启动控制面 listener 与仅绑定 internal bridge gateway IP 的模型 listener。业务边界位于 `api/core/agent_sdk/node/model_proxy/`，不再保留独立 `core/agent_model_gateway` 或独立 entrypoint。

## 模块与职责

| 模块 | 职责 |
|---|---|
| `identity.py` | 用真实 socket peer IP 查询 Docker，校验 running、network endpoint 和不可变标签 |
| `runtime_model.py` | 单条受限 JOIN 重建 tenant/app/agent/instance/snapshot 权威关系 |
| `credentials.py` | 精确查询一个 `credential_ref`，解密官方 Anthropic 固定字段 |
| `litellm_adapter.py` | allowlist 请求字段、覆盖可信路由参数、调用 LiteLLM SDK、并发控制 |
| `http_surface.py` | `/v1/messages`、请求体限制、错误映射、JSON/SSE 生命周期 |
| `docker_app_runtime.py` | 容器接入 internal bridge，注入代理 URL/逻辑模型/占位 token，拒绝 Provider env |

## 请求主链

1. 拒绝 `Forwarded`、`X-Forwarded-For`、`X-Real-IP`。
2. 从 transport peername 取得源 IP，映射到唯一 running container。
3. 从标签取得 app、role、instance、generation，并固定本 Node id。
4. SQL 校验 Node ONLINE、instance READY/RUNNING、App NORMAL/AGENT、roster agent ACTIVE、active snapshot、applied id/fingerprint；Published 还需 published flag。
5. snapshot 必须含显式且 provider 匹配的 `credential_ref`。
6. 精确读取 tenant/provider/ref（model credential 再加 model/type），解密 `anthropic_api_key` 与校验 `anthropic_api_url`。
7. LiteLLM SDK 调官方 Anthropic并把结果返回容器。

## Token 边界

- control token：控制面/API 到 Node control listener，绝不进入 Agent 容器。
- Runner token：Node 到容器 Runner listener。当前构造仍由 Node 进程传入，目标必须改为 per-instance、generation-bound；不能复用 control token。
- 模型 listener：不接受 bearer 身份，不创建第二套 token；物理 peer + owner chain 是授权依据。容器中的 `ANTHROPIC_AUTH_TOKEN` 只是 Claude 客户端要求的非秘密占位值。
- completion callback 在安全 token 交付前保持关闭。

## 限制与清理

- 已有：请求体字节上限、字段 allowlist、全局/identity semaphore、Provider 调用错误归一化。
- 必须补齐：实际把 `stream_timeout_seconds` 应用于每次上游迭代；非流式响应、单 SSE event 和累计流的字节限制；断连时主动 `aclose` 上游。
- semaphore 必须覆盖完整 stream 生命周期，并在成功、超时、断连、序列化失败时释放。

## 配置与失败策略

代理关闭、internal network 不合规、逻辑模型缺失或 runtime env 含 Provider 认证/endpoint 均拒绝创建容器。不得回退到 host env、tenant 默认 credential 或客户端 model。

## 当前实现与缺口

已实现主要模块和单元测试；仍需核实 idle timeout 当前仅配置传入但未包住流迭代、响应限制尚未实现、identity semaphore map 生命周期可能增长、生产 DB role 与 per-instance Runner token 未落地。真实验收前状态保持“进行中”。

## 验证

运行 model proxy、Docker runtime、entrypoint、roster save/publish 与 provision 相关单元测试；随后按测试验收文档执行真实 Docker/Provider 场景。
