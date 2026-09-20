> 状态: 进行中 | 日期: 2026-09-17

# Agent Node 内嵌模型代理决策记录

## 关联文档

- PRD: [Agent Node 内嵌模型代理](../02-PRD/agent-model-gateway.md)
- 架构设计: [Node 内嵌模型代理架构](../04-架构设计/agent-model-gateway-architecture.md)
- 接口契约: [模型代理接口与数据契约](../05-接口与数据契约/agent-model-gateway-api.md)
- 发布运维: [模型代理发布运维](../09-发布运维/agent-model-gateway.md)

## ADR-1：模型代理内嵌 Agent Node

**背景**：独立 Gateway 增加部署、发现、认证和集中故障域，而每个运行容器已归属唯一 Node。

**决策**：模型代理与 Node control surface 同进程、不同 listener。model listener 不发布到宿主或公网；Compose 可绑定 `0.0.0.0`，来源身份由专用 network 的 peer IP、Docker 标签和数据库 owner chain 校验。

**后果**：减少服务数并把故障域限制到 Node；每个 Node 必须具备 DB、storage、Docker 与 Provider 出站能力。

## ADR-2：LiteLLM 作为 SDK，不部署服务

**决策**：P0 通过 `litellm.anthropic_messages` adapter 调 Provider，不运行 LiteLLM Proxy Server。

**后果**：租户、snapshot、credential_ref 和授权始终由 AgentForge 掌握；LiteLLM 类型不得渗入内层 contract。

## ADR-3：不引入 Gateway/Runtime 第二套 token

**决策**：model listener 用真实 socket peer IP、Docker endpoint/labels 和数据库 owner chain授权。拒绝 forwarded identity headers。

**后果**：没有 token 签发/轮换系统；shared bridge 不是信任边界，必须持续验证跨容器冒充。占位 Anthropic auth 是非秘密值。

## ADR-4：三类 token/凭据严格分界

**决策**：control token 只用于控制面→Node；Runner token 由 Node 按 instance/generation 生成，只用于 Node→Runner；Provider secret 只在 Node→Provider。completion callback 不得复用 control token，专用反向凭据就绪前关闭。

**后果**：Runner token 无部署级配置；后续只需为 completion callback 建立独立、最小权限的反向凭据，不能用它阻塞零 Provider secret 主链。

## ADR-5：Provider 通过 adapter 扩展

**决策**：网关核心支持多 Provider adapter；共享纯 policy capability registry 当前仅注册 Anthropic、OpenAI、Azure OpenAI、Gemini、DeepSeek 的 canonical name 与真实短名称 aliases，保存、发布与凭据 adapter 共用该范围。没有仓库历史值证据的 plugin alias 与 `:latest` alias 不兼容，未注册 Provider 稳定拒绝。新原生协议（如 OpenAI Responses）仍必须提供独立协议 adapter、凭据解析和兼容矩阵。

**后果**：身份、Snapshot、`credential_ref` 和资源限制可复用；已注册 Provider 可使用当前 Anthropic Messages 兼容调用面，但不得据此宣称其原生协议已经开放或完成真实 Provider 验收。

## ADR-6：保存可省略 credential_ref，Snapshot 必须完整

**决策**：保存输入可省略 ref，由后端按共享纯 policy Provider capability registry 中 `credential_scopes` 的声明顺序解析并固化；Anthropic/OpenAI 为 model→provider，Azure OpenAI 仅 model，Gemini/DeepSeek 仅 provider。显式 ref 与发布时 ref 都必须属于该 Provider 支持的 scope。Snapshot 必须保存 ref type/id/provider；发布和运行按 tenant/provider/ref 精确查询，不枚举、不 fallback。

**后果**：保存服务不依赖具体 Provider adapter，但与运行 adapter 共用同一 capability/scope 策略；凭据切换产生新 snapshot并触发实例漂移重建，scope 不支持、无受支持的当前指针或凭据删除均 fail closed。

## ADR-7：旧 snapshot 不自动迁移

**决策**：缺少 ref 的旧 Snapshot 由管理员重新保存，后端尝试固化当前有效指针；无法解析时再重新选择凭据。历史 Snapshot 不改写。

**后果**：迁移期部分 Agent 暂不可运行/发布，但避免多凭据场景下不可审计的自动授权。

## ADR-8：复用 tenant RSA 加密，Node 获得受控 private-key storage

**决策**：本地 storage 将 `privkeys/` 只读挂载给 Node；远程 storage 通过受控配置/工作负载身份读取。Agent 容器永不获得 private key或 storage credential。

**后果**：Node 成为受信解密边界；必须做备份恢复、扩容、轮换和 Redis 短缓存安全验证。

## ADR-9：数据库权限最小化

**决策**：优先拆分 model proxy 只读连接与 Node control/heartbeat 写连接；若暂不能拆，使用明确表级最小读写 role，禁止全库 owner。

**后果**：生产权限是发布门禁，不以“同进程”作为放宽理由。

## ADR-10：Shared bridge 只解决可达性

**决策**：P0 可共享 internal bridge，但每请求必须按 peer IP定位唯一容器并校验 generation、owner chain、active/applied snapshot。

**后果**：需要跨容器攻击测试和 identity cache 失效；未来 per-instance network只能加强，不能替代授权。

## ADR-11：所有输入输出与生命周期必须有界

**决策**：请求体、字段、全局/实例/DB 并发、stream idle、非流式响应、单事件、累计流量和断连清理均为硬约束。

**后果**：请求体/并发、首响应与 stream idle timeout、非流式响应/单事件/累计流量限制均已实现；真实断连和压力验收未完成，因此整体状态保持“进行中”。

## ADR-12：禁止不安全回滚

**决策**：代理不可用时 fail closed，不回退 Provider env；发布回滚也不能恢复独立 Gateway 双 token 或容器 secret 注入。

**后果**：故障时宁可暂停受影响 Agent，也不扩大凭据泄漏面。
