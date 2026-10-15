# Agent Node 内嵌模型代理

> 状态: 已完成 | 优先级: P0 | 日期: 2026-10-14 | 口径: 第一阶段已验收

## 关联文档

- 总体规划: [AgentForge 开发路线图](../00-总体规划/roadmap.md)
- PRD: [Agent Node 内嵌模型代理](../02-PRD/agent-model-gateway.md)
- 架构设计: [Node 内嵌模型代理架构](../04-架构设计/agent-model-gateway-architecture.md)
- 测试验收: [模型代理测试验收](../08-测试验收/agent-model-gateway.md)
- 决策记录: [模型代理决策](../10-决策记录/agent-model-gateway-decisions.md)
- 已知缺陷: [模型凭据环境变量泄漏](../11-系统缺陷/agent-runtime-model-credential-env-leak.md)

## 一句话需求

在 Agent Node 进程内增加不发布公网端口的模型代理 listener，由 Node 按专用 network 来源身份、容器物理身份、租户、当前配置 Snapshot 和其中固化的完整 `credential_ref` 解析 Provider 凭据并调用模型，使 Agent 容器保持零 Provider secret。

## 背景与问题

现有配置注入曾把 `ANTHROPIC_API_KEY`、真实 auth token 和上游 endpoint 放进 Agent 容器。容器内 Bash、插件或被提示词注入的 Agent 可直接读取并外带，突破租户模型凭据边界。旧设计提出独立 Gateway、独立 LiteLLM 服务和 Runtime 短 token，但增加部署面、第二套认证和集中故障域，现已否决。

## P0 范围

- Agent Node 同进程、独立 internal listener 提供 Anthropic Messages `/v1/messages`。
- LiteLLM 仅作为 Node 内 Python SDK adapter，不运行独立服务。
- 以真实 socket peer IP 和 Docker 标签识别 instance、role、generation；拒绝转发身份头。
- 从当前 active snapshot 读取模型与完整 `credential_ref`，精确按 tenant/provider/ref 查询并解密；保存输入可省略 ref，由后端从当前有效凭据指针固化到新 Snapshot。
- Provider 调用采用可扩展 adapter 边界。当前 capability registry 只登记 Aihubmix 的 canonical name 和短名称；其他 Provider 以三段 canonical id 保存，运行时未接入 LiteLLM 则拒绝。
- 容器只得到代理地址、逻辑模型名和非秘密占位认证值，不得到 Provider secret 或上游 URL。
- 保存输入可省略 `credential_ref`，后端必须从当前有效的 model/provider credential 指针解析并固化；持久化 Snapshot、发布和运行时均要求 ref 完整，旧的不完整 Snapshot 不在运行时猜测。
- 专用 internal Docker bridge、请求体上限、数据库查询并发限制、流式 idle timeout 与断连清理。

## 非目标

- 不建设独立 Agent Model Gateway 或 LiteLLM 服务。
- 不签发第二套 Gateway/Runtime token；身份来自受限网络和容器物理绑定。
- 不承诺未经 adapter 验证的任意 Provider 兼容；不同协议通过独立 Provider adapter 扩展，不能伪装成 Anthropic Messages。
- 不在本需求建设通用 secret store、预算计费或自动 fallback。

## 安全硬约束

1. Agent 容器及其 inspect、日志、workspace 中不得出现 Provider secret。
2. `AGENT_NODE_CONTROL_TOKEN` 仅用于控制面到 Node，禁止注入容器。
3. Runner Bearer token 仅用于 Node 到容器 Runner，由 Node 按 instance/generation 生成并撤销；不能充当 control token 或模型凭据，也不提供部署级配置。
4. shared bridge 上不同容器即使可互访，也不能仅凭网络位置冒充他人；每次模型请求必须绑定 peer IP、容器标签和数据库当前 owner chain。
5. Node 解密 tenant 凭据所需 RSA private key：本地存储部署只读挂载 `privkeys/`；远程对象存储部署通过受控 storage 配置读取，不复制进 Agent 容器。
6. 生产数据库使用 Node 专用最小权限 role；如职责无法安全合并，则拆分控制面连接与模型代理只读连接。

## 当前实施事实

代码已包含 Node 内嵌 listener、专用 identity network、Docker peer identity、当前快照 JOIN 校验、精确凭据仓储、只接 Aihubmix 的 LiteLLM、容器 Provider env 拒绝和 Snapshot/发布 `credential_ref` 门禁。LiteLLM 是 Node 内嵌直接依赖，不存在独立 Gateway/LiteLLM 服务，也不接入 Dify 模型沙箱。

## 后续环境项

第一阶段已于 2026-10-14 验收并关单。下列项不阻塞本需求完成：

- [ ] 真实 Aihubmix 流式工具任务通过。非 Aihubmix Provider 被模型代理拒绝。
- [ ] 真实容器负向验证 env、`/proc`、inspect、日志和 workspace 均无 Provider secret。
- [ ] shared bridge 跨容器冒充、旧 generation、跨租户 credential_ref 均被拒绝。
- [ ] stream idle timeout、客户端断连、响应字节限制和并发释放完成实测；timeout、非流式响应、单事件及累计流量限制已实现，仍需真实场景验收。
- [ ] Node 专用数据库权限与 tenant RSA private key 部署方式完成生产验证。
- [ ] completion callback 使用独立、最小权限的反向凭据安全恢复；当前 callback 关闭。
