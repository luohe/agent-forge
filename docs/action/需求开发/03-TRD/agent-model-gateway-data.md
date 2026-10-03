# Agent Node 内嵌模型代理 — 数据 TRD

> 状态: 进行中 | 日期: 2026-09-17

## 关联文档

- PRD: [Agent Node 内嵌模型代理](../02-PRD/agent-model-gateway.md)
- 后端 TRD: [模型代理后端](./agent-model-gateway-backend.md)
- 接口契约: [模型代理接口与数据契约](../05-接口与数据契约/agent-model-gateway-api.md)
- 决策记录: [模型代理决策](../10-决策记录/agent-model-gateway-decisions.md)

## 数据目标

不新建 Gateway token、route 或 secret 表。复用 Agent immutable snapshot、instance applied state、Dify Provider credential 表和 tenant RSA 加密体系，以最少数据面完成当前配置授权。

## Snapshot 契约

`AgentSoulModelConfig` 保存：

```text
plugin_id
model_provider
model
credential_ref: { type, id, provider }
model_settings
```

`credential_ref` 只保存定位信息，不含 secret。保存请求可以省略该字段；后端必须从当前有效的 model/provider credential 指针解析并在写入前固化。Snapshot、发布与运行时要求 `type`、`id`、`provider` 全部非空，且 `provider` 等于 `model_provider`。切换 ref 创建新 snapshot，不原地修改旧 snapshot。

## 运行时一致性

模型请求必须同时满足：

- instance 的 tenant/app/node/role/generation 与 Docker 物理身份一致；
- instance 状态为 READY/RUNNING，Node ONLINE；
- App 为 NORMAL/AGENT；roster agent 为 APP_BACKED/ACTIVE；
- snapshot 是 agent 当前 active snapshot；
- instance `applied_config_source_id` 与 snapshot id 相同；
- `applied_config_fingerprint` 等于 snapshot 当前稳定指纹；
- Published role 额外要求 active config 已发布。

任何不一致均视为 stale/unavailable，不做降级。

## 凭据查询

- provider credential：按 `id + tenant_id + provider_name` 精确查 `ProviderCredential`。
- model credential：额外按 `model_name + ModelType.LLM` 精确查 `ProviderModelCredential`。
- Provider 查询由共享纯 policy 的 capability registry 与统一 ref 契约约束，Composer service 不依赖具体 adapter。Registry 只登记 Aihubmix 的 canonical name 与短名称 `aihubmix`。其他 Provider 必须以三段 canonical id 保存，并同时接受 model 与 provider 两类凭据。
- LiteLLM 只适配 Aihubmix。凭据只读 `api_key`、`api_url`、`api_url_custom`。模型名决定 provider 和 api_base：`claude*` 为 `anthropic` 加裸域名，`gemini*`（排除 `-nothink`/`-search`）为 `gemini` 加 `{host}/gemini`，其余为 `openai` 加 `{host}/v1`。协议转换由 `litellm.anthropic_messages` 完成。其他 Provider 不进入 LiteLLM，模型代理直接拒绝。
- 禁止枚举租户全部凭据、按名称猜测、读取默认凭据或跨 provider fallback。

## 旧 Snapshot 迁移

旧 Snapshot 缺少 `credential_ref` 时，运行和发布不自动推导。迁移流程是：配置页加载旧模型 → 用户保存 → 后端从当前有效的 model/provider credential 指针固化 ref；无法解析时提示重新选择 → 新 Snapshot → Preview 重建 → 再发布。历史 Snapshot 不改写，批量回填不在本期。

## Tenant RSA Private Key

现有加密调用最终读取 `privkeys/{tenant_id}/private.pem`，并可能在 Redis 短缓存。Node 解密凭据必须具备同一 storage 视图：

- 本地 storage：只读挂载 private-key 根目录到 Node；禁止挂载到 Agent 容器。
- 远程 storage：Node 使用受控 storage 配置/工作负载身份读取；禁止将对象存储密钥注入 Agent 容器。
- Redis 如用于现有 120 秒 key cache，需最小 ACL、传输保护和日志脱敏；不得另建 Provider 明文缓存。

## 数据库权限

建议拆分 `node_control` 与 `node_model_proxy_ro` 两个连接。后者仅 SELECT owner chain、snapshot、ProviderCredential/ProviderModelCredential。若当前同进程连接暂不能拆分，生产 role 只能包含 heartbeat/注册必需写表与上述读取表，禁止全库 owner 权限，并把拆连接列为发布门禁债务。

## Migration

当前模型结构已支持 `credential_ref`，本期不新增 schema migration。需要的是数据兼容门禁和管理员显式重存，不是改写历史 Snapshot 的隐式数据回填。

## 验证

覆盖跨租户 ref、删除 ref、model/provider/type 不匹配、旧 snapshot、stale fingerprint、Published 未发布，以及本地/远程 private-key storage 两种部署。
