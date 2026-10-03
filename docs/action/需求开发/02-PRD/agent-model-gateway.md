# Agent Node 内嵌模型代理 PRD

> 状态: 进行中 | 日期: 2026-09-17

## 关联文档

- 需求来源: [Agent Node 内嵌模型代理](../01-需求池/agent-model-gateway.md)
- 架构设计: [Node 内嵌模型代理架构](../04-架构设计/agent-model-gateway-architecture.md)
- 接口契约: [模型代理接口与数据契约](../05-接口与数据契约/agent-model-gateway-api.md)
- 流程: [模型访问与凭据切换流程](../06-交互与流程/agent-model-gateway.md)
- 决策记录: [模型代理决策](../10-决策记录/agent-model-gateway-decisions.md)

## 产品问题

Agent 需要调用租户选择的模型，但拥有 Bash、MCP、插件和文件能力的容器不能持有长期 Provider secret。平台还必须保证 Preview/Published 使用当前合法配置、凭据切换可追踪、旧配置不会静默落到租户默认凭据。

## 用户故事

1. 作为 Agent 编辑者，我选择模型并保存后，Preview 使用后端固化到 Snapshot 的凭据及对应 Provider adapter，但我和 Agent 都看不到密钥明文。
2. 作为发布者，若已保存 Snapshot 没有完整 `credential_ref`，发布必须失败并提示重新保存配置；保存请求可以省略 ref，由后端从当前有效凭据指针固化，而运行时不得猜测。
3. 作为租户管理员，我切换或删除凭据后，旧容器不能继续使用过期配置或其他租户凭据。
4. 作为运维人员，我只部署 Agent Node，不再维护独立 Gateway/LiteLLM 服务，并能通过独立 listener、限流和超时隔离模型流量。

## 功能需求

### FR-1 凭据选择与保存

- 模型配置持久化 `credential_ref = {type,id,provider}`，不保存 secret。
- 保存请求可省略 ref；后端从当前有效的 model credential 或 provider credential 指针解析并固化。调用方显式传入 ref 时仍校验完整性和 provider 一致性；无法固化时返回 422 类业务错误。
- 切换凭据产生新 immutable snapshot；已运行 Preview/Published 实例通过 applied snapshot/fingerprint 漂移检测重建。
- 旧的不完整 Snapshot 不在运行或发布时猜测凭据。管理员重新保存时由后端按当前有效指针固化；无法唯一解析时重新选择凭据。

### FR-2 发布阻断

- Published 只接受已发布且包含有效显式 `credential_ref` 的 active snapshot。
- 保存新 snapshot 后，即使发布标志已存在，发布动作仍触发 Published 实例对新 snapshot 的重建/对齐。
- ref 不存在、跨租户、类型不支持或模型不匹配时 fail closed。

### FR-3 运行时模型访问

- 容器按 Anthropic Messages 协议请求 Node 内嵌代理。
- 网关只把 Aihubmix 接到 LiteLLM，并只使用它的 `api_key`、`api_url`、`api_url_custom`。模型名决定 provider 和 api_base，协议转换由 LiteLLM 完成。其他 Provider 由模型代理拒绝，不再接入 Dify 模型沙箱。Node 覆盖客户端提交的 model、provider、api_base、api_key。
- 支持 JSON 与 SSE；容器侧保持 Anthropic Messages。只有 Aihubmix 进入 LiteLLM，统一调用 `litellm.anthropic_messages`，由 LiteLLM 转换协议并丢掉目标接口不支持的参数。
- 其他 Provider 不另接原生协议，也不进入 Dify 模型沙箱。身份、Snapshot 和资源限制不变。

### FR-4 身份与隔离

- 不引入 Gateway token。代理以专用 internal bridge 的真实 peer IP 定位唯一运行容器，再校验标签和数据库当前状态。
- shared bridge 上其他实例不得通过伪造 header、app id、instance id 或 generation 获得访问。
- `AGENT_NODE_CONTROL_TOKEN` 与 Runner token 保持不同信任边界；Provider 凭据不属于任何一个 token。

## 非功能需求

- 请求体硬限制；未知字段拒绝；流式 idle timeout；全局及物理实例并发限制。
- 已实现响应体、单事件和累计流量限制，避免 Provider 或转换层无界输出；上线前仍需真实压测验证。
- 客户端断连必须关闭上游流并释放 semaphore。
- 日志只记录错误码和非敏感定位信息，不记录 payload、secret 或完整响应。
- Node 生产数据库身份最小权限，至少只能读取 owner chain、snapshot 和目标凭据记录；需要 heartbeat/注册写入时使用拆分连接或经评审的最小读写 role。
- tenant RSA private key 在 Node 可读取但 Agent 容器不可读取：本地存储只读挂载，远程存储使用受控配置与凭据。

## 验收标准

- AC-1: 真实容器通过 Aihubmix 调用成功，容器内查不到 Provider secret/真实上游 URL。非 Aihubmix Provider 被模型代理拒绝。
- AC-2: 跨 tenant/ref/model、旧 generation、停止实例、未发布 Published 请求均拒绝。
- AC-3: 旧 Snapshot 的运行/发布被阻断；重新保存时后端固化当前有效凭据，无法解析时提示重新选择；切换 ref 后实例使用新 Snapshot。
- AC-4: 不存在独立 Gateway/LiteLLM 进程、端口、镜像或第二套 token。
- AC-5: 断连、idle timeout、请求和响应限制、并发释放经真实/集成测试证明。
- AC-6: 本地与远程 private-key storage 部署各有验证记录；生产 DB role 权限清单通过。

## 当前状态说明

核心代码在实现中，单元测试不能替代真实 Provider、Docker 网络、存储挂载和生产权限验收。上述 AC 尚未全部完成，因此本文不得标记“已完成”。
