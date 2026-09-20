# Agent Node 内嵌模型代理架构

> 状态: 进行中 | 日期: 2026-09-17

## 关联文档

- 需求: [Agent Node 内嵌模型代理](../01-需求池/agent-model-gateway.md)
- PRD: [Agent Node 内嵌模型代理](../02-PRD/agent-model-gateway.md)
- 后端 TRD: [模型代理后端](../03-TRD/agent-model-gateway-backend.md)
- 基础设施 TRD: [模型代理基础设施](../03-TRD/agent-model-gateway-infra.md)
- 决策记录: [模型代理决策](../10-决策记录/agent-model-gateway-decisions.md)

## 架构结论

模型代理是 Agent Node 的一个 runtime-facing adapter，不是平台独立服务。它与 Node control surface 同进程但使用不同 listener、不同网络可达面和不同认证方式。LiteLLM 是当前 Anthropic Provider adapter 在 Node 进程内直接使用的依赖，不是独立服务；网关内层通过中性 Provider adapter contract 支持扩展多个 Provider。

```text
Control/API ── control token ──> Node control listener
                                      │ 管理容器/Runner
                                      │
Agent container ─ internal bridge ─> Node model listener
  (placeholder auth)                   │ peer IP → Docker labels
                                       │ owner-chain + snapshot JOIN
                                       │ exact credential_ref lookup
                                       │ tenant RSA decrypt
                                       v
                              Provider adapter（当前 Anthropic 直接依赖 LiteLLM）
                                       │ Provider secret only here
                                       v
                                  Upstream Provider
```

## 模块边界与依赖

- HTTP surface 只处理传输、限制、错误映射。
- identity adapter 依赖 Docker detail，输出中性 physical identity。
- runtime model resolver 依赖数据库，输出当前授权模型，不接收客户端 tenant/app 参数。
- credential repository 由运行时模型中的 tenant/provider/ref 精确解析；动态插件凭据走 `ProviderConfiguration` 受信路径。
- 内置 Provider adapter 依赖 LiteLLM SDK；动态 Provider adapter 依赖 `PluginModelRuntime`，内层 contract 不依赖任一实现类型。
- 容器运行时 adapter 只注入代理连接信息并阻止 Provider secret fallback。

依赖方向是 HTTP/DB/Docker/LiteLLM 细节指向 model-proxy contract；业务授权不进入容器或 Provider SDK。

## 信任边界

### 控制面

control token 允许控制面操作 Node，权限高，不可进入容器。Node 注册/heartbeat 与容器生命周期属于该边界。

### Runner 面

Runner token 允许 Node 调用某个容器内 Runner，由 Node 按 instance/generation 生成并在销毁时撤销，不提供部署级配置。completion callback 不得借用 control token。

### 模型面

没有第二套 token。internal bridge 只缩小可达面，授权由真实 peer IP、唯一 running container、标签和当前数据库状态共同完成。伪造转发 header无效。

### 凭据面

Provider secret 只在 Node 解密后的短生命周期内存与上游调用参数中出现。tenant RSA private key 由 Node storage 访问，本地只读挂载或远程受控配置；永不挂载进 Agent 容器。

## 多租户与 Shared Bridge

shared bridge 不等于每实例网络隔离。容器可能看到同网段其他地址，因此服务端必须拒绝任何 self-asserted tenant/app/instance，并基于连接源 IP反查。缓存命中时重新校验 endpoint/container 状态；销毁实例时清理 identity cache。未来可评估 per-instance network，但不是替代数据库授权的理由。

## 一致性模型

active snapshot 是模型选择事实源，instance applied source/fingerprint 证明容器已应用该配置。两者不一致时拒绝请求并由 provision/reconcile 重建，而不是让旧容器继续调用。Published 使用最新 active config 的既定语义，但必须已发布。

## 可用性与资源治理

全局与物理 identity 并发限制覆盖完整响应生命周期。DB 查询有独立 semaphore。请求、响应与 idle timeout 已实现有界控制，断连必须关闭上游并释放资源。代理故障只影响本 Node 上实例；避免了中央独立 Gateway 的全局故障域，但要求每 Node 都具备 DB、storage 和 Provider 出站能力。

## 被否决架构

- 独立 AgentForge Gateway + 独立 LiteLLM 数据面：部署和故障域过重。
- Runtime/Gateway 短 token：形成第二认证体系且仍需 owner-chain 校验。
- Provider secret 注入容器后 unset：无法覆盖进程、inspect、子进程和工具泄漏面。
- 自动选择租户默认 credential：破坏 snapshot 可审计性。

## 演进

新增 Provider 或 Codex/OpenAI Responses 时，以新 adapter 和协议契约扩展；新增协议必须复用 physical identity、current snapshot、credential repository 和资源限制，不改变容器零 secret 原则。
