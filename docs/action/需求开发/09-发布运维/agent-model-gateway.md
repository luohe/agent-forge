# Agent Node 内嵌模型代理发布运维

> 状态: 草稿 | 日期: 2026-09-17

## 关联文档

- PRD: [Agent Node 内嵌模型代理](../02-PRD/agent-model-gateway.md)
- 基础设施 TRD: [模型代理基础设施](../03-TRD/agent-model-gateway-infra.md)
- 测试验收: [模型代理测试验收](../08-测试验收/agent-model-gateway.md)
- 决策记录: [模型代理决策](../10-决策记录/agent-model-gateway-decisions.md)

## 发布单元

发布现有 Agent Node 镜像/进程，不部署独立 Gateway、LiteLLM server、sidecar 或 Gateway token issuer。Node 同进程启动 control listener 与 internal model listener。

## 上线前检查

- 独立 Gateway entrypoint、配置和环境文件已移除，不存在残留端口/健康检查。
- LiteLLM 仅为 Node 进程内嵌、由当前 Anthropic adapter 直接调用的 Python 依赖，不部署独立服务；每个已注册 Provider adapter 均须锁定依赖并完成回归。
- model proxy 配置开启；internal bridge 为 `internal=true`、`bridge`。
- Agent 容器创建在该 bridge，且无 Provider key/auth/上游 URL、无 tenant private-key mount。
- Node control token 与 Runner token 不同；control token 未注入容器。
- production DB role/连接拆分完成权限核对；Redis ACL 最小化。
- 本地 storage private key 只读挂载，或远程 storage 配置/身份可用。
- Compose `agent_node` 与 systemd unit/env 均配置可达的 `PLUGIN_DAEMON_URL`、匹配 daemon `SERVER_KEY` 的 `PLUGIN_DAEMON_KEY` 以及 `PLUGIN_DAEMON_TIMEOUT`；不得将插件凭据写入 Redis 或 Agent 容器。
- 旧 Snapshot 审计完成，受影响 Agent 已通知重新保存；后端无法固化时再重新选择凭据。
- 测试验收文档中的真实门禁全部通过。

## 灰度步骤

1. 备份并核对 tenant private-key storage，不导出到 Agent 容器。
2. 为灰度 Node 配置 DB/Redis/storage 最小权限与 internal bridge。
3. 开启 model proxy，仅调度测试租户/测试 App。
4. 执行官方 Anthropic stream/tool task 与零 secret 负向测试。
5. 观察 4xx/5xx、Provider latency、active streams、timeout/cancel、DB pool、FD/内存。
6. 逐 Node 扩大调度；每批检查旧 snapshot 阻断与实例重建率。

## 监控与告警

指标不得含 credential id/secret/payload。至少记录：请求数、稳定错误码、Provider 状态分类、首 token/总耗时、active stream、global/identity limit rejection、idle timeout、client cancel、response-limit abort、credential/storage 解密失败、DB 查询耗时。Node model listener不可对公网暴露。

## 旧配置迁移

生成只包含 agent/app/snapshot 标识的缺失-ref清单；管理员在 UI 重新保存，由后端从当前有效指针固化，无法解析时再重新选择凭据，然后发布。禁止脚本改写历史 Snapshot。迁移期间旧实例请求 fail closed 是预期行为，需给出明确产品提示。

## 回滚

不能回滚到 Provider secret 注入容器或独立 Gateway 双 token 方案。若灰度失败：停止向故障 Node 调度、销毁其 Agent 容器、回滚 Node 代码到仍保持零 secret 的安全版本，或暂停 Agent 服务。回滚后不得绕过 `credential_ref`/published/applied 门禁。

## 灾备与密钥

验证 private-key storage 备份恢复、远程 storage 不可用、Redis key cache 丢失、多 Node 扩容和 tenant key rotation。缓存丢失应回源 storage，storage 不可用应 fail closed并告警。

## 未完成发布门禁

生产 DB role、两类 storage、真实 idle/断连与响应限制压力测试和真实 Provider 验收仍未完成。完成前不允许把需求或缺陷标记已完成。
