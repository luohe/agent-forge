# Agent Node 内嵌模型代理 — 基础设施 TRD

> 状态: 进行中 | 日期: 2026-09-17

## 关联文档

- PRD: [Agent Node 内嵌模型代理](../02-PRD/agent-model-gateway.md)
- 架构设计: [Node 内嵌模型代理架构](../04-架构设计/agent-model-gateway-architecture.md)
- 发布运维: [模型代理发布运维](../09-发布运维/agent-model-gateway.md)
- 决策记录: [模型代理决策](../10-决策记录/agent-model-gateway-decisions.md)

## 部署拓扑

只部署现有 Agent Node 进程。该进程启动两个 aiohttp listener：control listener 绑定配置的 Node 地址；model listener 在 Compose 中可绑定 `0.0.0.0`，但不发布宿主/公网端口。LiteLLM 是安装在 Node 进程内并被直接调用的 Python 依赖，不是服务、容器或 sidecar。

## Internal Bridge

- 网络必须是 `driver=bridge` 且 `internal=true`，不符合即启动失败。
- Agent 容器在保留其正常运行网络和 Provider/MCP/tool 出网能力的同时加入该专用网络；模型 listener 不发布到宿主公网端口。
- shared bridge 只提供可达性，不提供租户信任。模型授权仍依据 peer IP → 唯一 running container → 标签 → DB owner chain。
- 验收必须证明容器 A 不能伪造容器 B 的身份；不得把可互相连通误判为已隔离。

## 配置项

`AGENT_NODE_MODEL_PROXY_ENABLED`、bind port、network、logical model、request body limit、stream timeout、global/identity/DB concurrency 均属于 Node 配置。生产必须开启代理；关闭时容器 provision fail closed，不回退 Provider env。

## 数据库与 Redis

Node 当前复用 SQLAlchemy/Redis 配置。生产方案要求：

- 优选模型代理只读 DB role，与 heartbeat/注册的读写连接拆分；
- 若暂时共用，则 role 仅授予明确表和操作，禁止 schema owner/superuser；
- Redis 只允许 heartbeat、运行态和现有 tenant private-key 短缓存所需 keyspace/命令；
- 凭据明文不写 Redis、不写磁盘、不写日志。

## Tenant Private Key Storage

- `STORAGE_TYPE=local`：将 `privkeys/` 以只读方式挂载给 Node，API 仍负责生成/写入；Agent 容器无该 mount。
- 远程 storage：Node 配置同一 bucket/prefix，并使用节点受控身份或只读凭据；Agent 容器无对象存储凭据。
- key rotation、备份恢复与 Node 扩容需验证各节点能解密同一租户现存 credential。

## Token 部署边界

- `AGENT_NODE_CONTROL_TOKEN` 只配置在控制面与 Node。
- Runner token 不与 control token 相同；由 Node 按 instance/generation 签发并仅给目标 Runner，不提供部署级配置。
- 模型代理不新增 Gateway token；容器的 Anthropic auth 值是固定非秘密占位值。
- completion callback 在专用 per-instance credential 上线前关闭。

## 容量与保护

请求体、并发、DB semaphore、响应大小、单 SSE 事件、累计流字节数和 stream idle timeout 已实现并有配置。上线前还需真实验证客户端断连回收、各限制触发行为、identity limiter 生命周期与 file descriptor 上限。

## 当前状态

compose/systemd 配置已出现 model proxy 参数，独立 Gateway 环境文件和启动面正在移除。生产最小权限 role、两类 storage 验证和容量压测尚未完成，本文保持“进行中”。
