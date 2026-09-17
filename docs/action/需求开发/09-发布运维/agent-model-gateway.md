# Agent 多模型统一网关发布运维

> 状态: 草稿 | 日期: 2026-09-17

## 关联文档

- PRD: [Agent 多模型统一网关](../02-PRD/agent-model-gateway.md)
- 架构设计: [Agent 多模型统一网关架构](../04-架构设计/agent-model-gateway-architecture.md)
- Infra TRD: [模型网关基础设施](../03-TRD/agent-model-gateway-infra.md)
- 测试验收: [Agent 多模型统一网关测试验收](../08-测试验收/agent-model-gateway.md)

## 1. 发布前提

- LiteLLM、Claude Agent SDK/CLI、Codex CLI 均锁定精确版本。
- PostgreSQL、Redis、Secret Manager 和内部 TLS 已就绪。
- Gateway 推理面与 LiteLLM 管理面网络隔离。
- 双协议真实链路、凭据隔离和租户边界测试通过。
- 无 `latest` 镜像或浮动依赖。

## 2. 上线顺序

1. 部署数据库 migration Job。
2. 部署 LiteLLM 与依赖，但不接生产 Runtime。
3. 导入少量内部测试 Provider 配置。
4. 部署 AgentForge Model Gateway。
5. 验证健康、授权、流式和审计。
6. 灰度内部 Claude Preview。
7. 灰度 Claude Published。
8. 接入并灰度 Codex。
9. 确认所有目标 Runtime 已切换后，关闭旧 Provider key env 注入和 node fallback。

## 3. 灰度策略

灰度键建议使用 tenant/app/runtime，而不是随机逐请求切换，避免同一 Session 在新旧链之间摆动。

灰度期间：

- 新链只注入 Gateway token；
- 旧链仅用于尚未迁移的显式白名单 App；
- 禁止同一容器同时拥有 Gateway token 和长期 Provider key；
- 对比成功率、TTFT、总耗时、工具调用、token 和成本。

## 4. 回滚

回滚顺序：

1. 停止扩大灰度；
2. 将受影响 App 固定到最近已验证 Gateway/LiteLLM 版本；
3. 回滚配置投影和服务版本；
4. 保留短期 token 模型；
5. 不恢复 node 共享 key，也不把长期 Provider key 重新注入容器。

如新网关完全不可用，应暂停相关 Runtime 并返回明确故障，而不是绕过安全边界。

## 5. 配置与密钥轮换

- Provider credential：在受信控制面更新并投影，排空旧 deployment。
- LiteLLM master/admin credential：仅管理面轮换，Runtime 不感知。
- Gateway token signing key：支持当前/前一密钥短暂重叠，按 `kid` 验证。
- Runtime token：短 TTL 自动续签；App 删除或策略撤销时阻止续签并拒绝新请求。
- 加密 salt/key 的轮换必须配套数据迁移，禁止直接替换导致历史凭据不可解密。

## 6. 监控与告警

告警至少覆盖：

- Gateway/LiteLLM 可用性和错误率；
-流中断、TTFT 和总耗时异常；
- Provider 429、5xx、timeout 激增；
-fallback/cooldown 激增；
-授权拒绝或无效 token 激增；
-预算和限流触发；
-配置投影失败或长时间不一致；
- PostgreSQL/Redis 连接和延迟；
-密钥疑似出现在日志或 trace。

## 7. 备份与恢复

- Dify Model 配置和凭据事实源按现有数据库备份策略保护。
- LiteLLM deployment 投影应可重建；其预算、spend 和 affinity 数据按业务恢复目标备份。
- Gateway 本身保持无状态。
- 灾备恢复后先校验 ACL 和 secret 可解密，再恢复流量。

## 8. 日常升级

每次升级：

1. 阅读 LiteLLM、Claude SDK/CLI、Codex 变更说明；
2.执行双协议兼容矩阵；
3.确认未知 Anthropic header/body 未被过滤；
4.验证 Responses SSE 和 reasoning；
5.灰度内部租户；
6.观察至少一个完整长会话窗口；
7.再扩大生产流量。

## 9. 应急处置

怀疑 Provider key 泄漏时：

1. 立即禁用对应 deployment；
2.撤销并轮换 Provider key；
3.吊销相关 Runtime token/policy version；
4.审计 tenant/app/session 请求范围；
5.检查日志、trace、容器、workspace 和镜像；
6.恢复前重跑凭据隔离测试。

## 10. 发布门禁

- 无长期 Provider key 进入 Agent 容器。
- Runtime token 无管理权限且有明确有效期。
- fallback ACL 强制开启并通过负向测试。
-所有代理层关闭流式缓冲，超时满足业务 deadline。
-双副本故障演练和回滚演练通过。
-兼容矩阵与实际部署版本一致。
