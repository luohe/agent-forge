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

1. 作为 Agent 编辑者，我选择一个明确的模型凭据并保存后，Preview 使用该凭据对应的官方 Anthropic 模型，但我和 Agent 都看不到密钥明文。
2. 作为发布者，若配置没有显式 `credential_ref`，发布必须失败并提示重新选择凭据，而不是猜测默认凭据。
3. 作为租户管理员，我切换或删除凭据后，旧容器不能继续使用过期配置或其他租户凭据。
4. 作为运维人员，我只部署 Agent Node，不再维护独立 Gateway/LiteLLM 服务，并能通过独立 listener、限流和超时隔离模型流量。

## 功能需求

### FR-1 凭据选择与保存

- 模型配置持久化 `credential_ref = {type,id,provider}`，不保存 secret。
- 保存时校验 ref 非空、provider 与 model provider 一致；缺失则 422 类业务错误。
- 切换凭据产生新 immutable snapshot；已运行 Preview/Published 实例通过 applied snapshot/fingerprint 漂移检测重建。
- 旧 snapshot 不批量猜测或回填默认凭据。管理员重新选择并保存是迁移路径。

### FR-2 发布阻断

- Published 只接受已发布且包含有效显式 `credential_ref` 的 active snapshot。
- 保存新 snapshot 后，即使发布标志已存在，发布动作仍触发 Published 实例对新 snapshot 的重建/对齐。
- ref 不存在、跨租户、类型不支持或模型不匹配时 fail closed。

### FR-3 运行时模型访问

- 容器按 Anthropic Messages 协议请求 Node 内嵌代理。
- P0 只支持官方 Anthropic；Node 覆盖客户端提交的 model、provider、api_base、api_key。
- 支持 JSON 与 SSE；工具调用事件保持 Anthropic 兼容。
- Codex/OpenAI Responses 后移到后续里程碑，不计入 P0 完成度。

### FR-4 身份与隔离

- 不引入 Gateway token。代理以专用 internal bridge 的真实 peer IP 定位唯一运行容器，再校验标签和数据库当前状态。
- shared bridge 上其他实例不得通过伪造 header、app id、instance id 或 generation 获得访问。
- `AGENT_NODE_CONTROL_TOKEN` 与 Runner token 保持不同信任边界；Provider 凭据不属于任何一个 token。

## 非功能需求

- 请求体硬限制；未知字段拒绝；流式 idle timeout；全局及物理实例并发限制。
- 必须补充响应体/单事件/累计流量限制，避免 Provider 或转换层无界输出。
- 客户端断连必须关闭上游流并释放 semaphore。
- 日志只记录错误码和非敏感定位信息，不记录 payload、secret 或完整响应。
- Node 生产数据库身份最小权限，至少只能读取 owner chain、snapshot 和目标凭据记录；需要 heartbeat/注册写入时使用拆分连接或经评审的最小读写 role。
- tenant RSA private key 在 Node 可读取但 Agent 容器不可读取：本地存储只读挂载，远程存储使用受控配置与凭据。

## 验收标准

- AC-1: 真实容器调用官方 Anthropic 成功，容器内查不到 Provider secret/真实上游 URL。
- AC-2: 跨 tenant/ref/model、旧 generation、停止实例、未发布 Published 请求均拒绝。
- AC-3: 旧 snapshot 保存和发布被阻断，重新选择凭据后成功；切换 ref 后实例使用新 snapshot。
- AC-4: 不存在独立 Gateway/LiteLLM 进程、端口、镜像或第二套 token。
- AC-5: 断连、idle timeout、请求和响应限制、并发释放经真实/集成测试证明。
- AC-6: 本地与远程 private-key storage 部署各有验证记录；生产 DB role 权限清单通过。

## 当前状态说明

核心代码在实现中，单元测试不能替代真实 Provider、Docker 网络、存储挂载和生产权限验收。上述 AC 尚未全部完成，因此本文不得标记“已完成”。
