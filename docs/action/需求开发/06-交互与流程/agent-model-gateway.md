# Agent Node 模型访问与凭据切换流程

> 状态: 草稿 | 日期: 2026-09-17

## 关联文档

- PRD: [Agent Node 内嵌模型代理](../02-PRD/agent-model-gateway.md)
- 接口契约: [模型代理接口与数据契约](../05-接口与数据契约/agent-model-gateway-api.md)
- 数据 TRD: [数据与凭据解析](../03-TRD/agent-model-gateway-data.md)
- 决策记录: [模型代理决策](../10-决策记录/agent-model-gateway-decisions.md)

## 保存配置

```text
用户选择 provider/model（可选提交 credential_ref）
  → 后端在 ref 省略时解析当前有效 credential 指针
  → 后端校验并固化完整 ref，确保 provider 匹配
  → 创建 immutable snapshot，更新 active pointer
  → reconcile 比较 desired 与 instance applied id/fingerprint
  → 不一致则重建 Preview；Published 在再次发布时重建
```

失败：后端无法从当前有效指针固化 ref，或显式 ref 不完整/不匹配时保存阻断，不创建半成品 Snapshot。

## 旧 Snapshot 迁移

```text
加载旧 snapshot（model 有值，credential_ref 缺失）
  → UI 提示需重新保存以固化凭据
  → Preview 模型请求 fail closed；发布阻断
  → 管理员保存；无法解析时再重新选择凭据
  → 新 snapshot 生效，历史 snapshot 保持不变
```

该流程是显式迁移，不提供后台猜测/批量回填。

## Published 发布

发布服务锁定 agent，读取 active snapshot，验证 model/ref/provider，再设置发布状态并触发 Published runtime 对齐。若保存后 active snapshot 已变化，即使 published flag 原本为 true，也必须按新 snapshot 重建。Published resolver还会在每次模型请求校验 published flag 和 applied fingerprint。

## 模型请求时序

```text
Agent container → Node model listener: POST /v1/messages
Node → transport: 读取真实 peer IP，拒绝代理身份头
Node → Docker: peer IP 映射唯一 running container + labels
Node → PostgreSQL: 校验 node/instance/app/agent/snapshot/applied 状态
Node → credential tables/storage: 精确 ref 查询 + tenant RSA 解密
Node → LiteLLM SDK: 服务端覆盖 model/provider/api_base/api_key
Provider adapter → upstream Provider（当前 Anthropic adapter 内嵌调用 LiteLLM）
Provider → Node → container: JSON 或 SSE
Node: 完成/断连/超时后关闭 upstream 并释放限制
```

## Shared Bridge 攻击流

容器 A 连接同一 listener 并伪造 B 的 app/header：header 被忽略/拒绝；peer IP 只能解析为 A 的 Docker endpoint；数据库校验只得到 A 当前 snapshot。A 无法指定 tenant、credential_ref 或 model。若 A 使用旧 generation/IP 缓存，endpoint 复核或 owner-chain generation 校验拒绝。

## 凭据切换与删除

切换 ref → 新 snapshot → 实例漂移 → 重建。删除当前 ref 后，下一次精确查询失败；不得 fallback 到租户默认或同名 credential。产品侧应提示重新选择并保存。

## 超时与断连

- 请求体超限在调用 Provider 前拒绝。
- 上游超过 idle timeout 时中止并返回稳定错误；流已开始后按 SSE 终止策略处理。
- 客户端断连传播取消并 `aclose` upstream。
- 响应/事件/累计字节超限中止。

后两类在当前实现中的完整行为尚未真实验收，属于发布阻断项。

## Token 流程

控制面使用 control token 调 Node；Node 使用 Runner token 调目标容器；模型请求不签发 Gateway token。completion callback 等容器反向控制必须使用未来的 per-instance、generation-bound token，不能注入 control token，当前保持关闭。
