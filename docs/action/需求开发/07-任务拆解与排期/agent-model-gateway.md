# Agent Node 内嵌模型代理任务拆解

> 状态: 进行中 | 日期: 2026-09-17

## 关联文档

- PRD: [Agent Node 内嵌模型代理](../02-PRD/agent-model-gateway.md)
- TRD: [后端](../03-TRD/agent-model-gateway-backend.md)、[数据](../03-TRD/agent-model-gateway-data.md)、[前端](../03-TRD/agent-model-gateway-frontend.md)、[基础设施](../03-TRD/agent-model-gateway-infra.md)、[集成](../03-TRD/agent-model-gateway-integration.md)
- 测试验收: [模型代理测试验收](../08-测试验收/agent-model-gateway.md)
- 发布运维: [模型代理发布运维](../09-发布运维/agent-model-gateway.md)
- 决策记录: [模型代理决策](../10-决策记录/agent-model-gateway-decisions.md)

## 阶段 A：架构收敛

- [x] 否决独立 Gateway/LiteLLM 服务和双 token。
- [x] 将业务模块移入 Node `model_proxy` 边界并移除独立启动面。
- [x] Node 同进程双 listener；internal bridge fail closed。
- [x] 建立多 Provider adapter 边界；当前完成 Anthropic adapter，其他协议按独立 adapter 扩展。

## 阶段 B：配置与数据门禁

- [x] `AgentSoulModelConfig` 支持 `credential_ref`。
- [x] 保存输入省略 ref 时由后端固化当前有效指针；Snapshot/发布检查 ref 完整性与 provider 匹配。
- [x] runtime resolver 校验 active snapshot 与 applied id/fingerprint。
- [x] 精确按 tenant/provider/ref 查询 Provider credential。
- [ ] 前端完成旧 Snapshot“重新保存；无法固化时重新选择凭据”交互和错误定位。
- [ ] 形成现存旧 Snapshot 数量审计与重新保存 runbook；不改写历史 Snapshot。

## 阶段 C：Node 模型面

- [x] Docker peer identity resolver 与伪造转发头拒绝。
- [x] 单 JOIN owner-chain resolver，Published 增加发布状态门禁。
- [x] LiteLLM Anthropic adapter、字段 allowlist、JSON/SSE。
- [x] 请求体、全局/identity/DB 并发限制。
- [x] 把 stream idle timeout 应用到每次读取。
- [x] 实现非流式、单事件和累计 stream 响应限制。
- [ ] 验证断连取消、上游关闭和 semaphore 释放。
- [ ] 为 identity limiter 增加有界淘汰/生命周期策略。

## 阶段 D：凭据与基础设施

- [x] 容器拒绝 Provider key/auth/base URL，只有代理 URL、逻辑模型和占位 auth。
- [x] 专用 internal bridge 自动创建并校验 internal/bridge 属性。
- [ ] 建立 Node 模型代理专用只读 DB role；如 heartbeat 写权限冲突则拆连接。
- [ ] 验证本地 `privkeys/` 只读挂载，确认 Agent 容器无挂载。
- [ ] 验证远程 storage 配置/身份与 key rotation/扩容。
- [x] Runner token 按 instance/generation 生成并在销毁时撤销。
- [ ] 为 completion callback 建立独立、最小权限的反向凭据后恢复回调。

## 阶段 E：验收与发布

- [ ] 真实官方 Anthropic stream/non-stream/tool task。
- [ ] shared bridge 跨容器、跨租户、旧 generation 攻击测试。
- [ ] 容器 env、`/proc`、inspect、日志、workspace Provider secret 负向测试。
- [ ] timeout、断连、限流、超大请求/响应压力测试。
- [ ] 灰度、监控、回滚演练与旧配置迁移演练。

## 后续里程碑（非 P0）

- 其他 Provider（含 Codex/OpenAI Responses）adapter 与独立兼容矩阵。
- Provider 级预算、路由/fallback、成本审计。
- 更强网络隔离（如 per-instance network）评估。

## 完成口径

代码合并或单元测试通过不等于完成。只有阶段 E 和生产权限/storage 验证全部有证据后，才能把该需求与相关长期文档标记“已完成”。
