# Agent Node 内嵌模型代理测试验收

> 状态: 进行中 | 日期: 2026-09-17

## 关联文档

- PRD: [Agent Node 内嵌模型代理](../02-PRD/agent-model-gateway.md)
- 接口契约: [模型代理接口与数据契约](../05-接口与数据契约/agent-model-gateway-api.md)
- 流程: [模型访问与凭据切换流程](../06-交互与流程/agent-model-gateway.md)
- 发布运维: [模型代理发布运维](../09-发布运维/agent-model-gateway.md)
- 已知缺陷: [模型凭据环境变量泄漏](../11-系统缺陷/agent-runtime-model-credential-env-leak.md)

## 自动化覆盖目标

### 单元测试

- physical identity：唯一 running container、network/endpoint 变化、标签缺失、旧 generation、伪造 forwarded headers。
- runtime resolver：Node/instance/App/Agent/snapshot 状态、Preview/Published 分支、applied id/fingerprint、缺失/错配 ref。
- credential repository：provider/model credential、tenant/provider/model/type 隔离、固定字段解密、非法 api_base、无 fallback。
- adapter：字段 allowlist、服务端覆盖 model/api key/base、stream/non-stream、并发生命周期、错误映射。
- 动态 Plugin fallback：未知 Provider 按 Snapshot `credential_ref` 精确加载 Provider/Model credential、仅解密 schema secret、current 切换不影响旧 Snapshot；覆盖非流式/流式文本、重复完整及增量 tool arguments 聚合去重、usage、finish reason、取消关闭、专用线程池/有界队列、thinking 与非 auto tool_choice 明确拒绝；已知五类仍选择 LiteLLM。
- Docker runtime：代理关闭 fail closed、Provider env 拒绝、control token 不进容器、internal bridge 属性。
- composer/publish：保存省略 ref 时后端固化、Snapshot 完整性、ref 切换创建新 Snapshot、发布再次校验并触发重建。

### 集成与真实验收

| 场景 | 预期 | 当前证据 |
|---|---|---|
| 官方 Anthropic 非流式 | 返回兼容 JSON | 未完成真实验收 |
| 官方 Anthropic 流式工具任务 | SSE 完整、工具链可用 | 未完成真实验收 |
| 容器查 env/`/proc`/inspect/log/workspace | 无 Provider secret/真实上游 URL | 未完成真实容器验收 |
| 容器 A 冒充 B（shared bridge） | 401/403 类稳定拒绝 | 未完成真实网络验收 |
| 跨租户 credential_ref | 不存在/拒绝且不泄露 | 需 DB 集成测试 |
| 旧 Snapshot 无 ref | 运行/发布阻断；重新保存时后端固化，无法解析才阻断 | 单元逻辑已有，UI/E2E 未完成 |
| 切换 ref | 新 snapshot，实例重建，新凭据生效 | 未完成端到端验收 |
| 客户端中途断连 | upstream 关闭，slot 释放 | 未完成 |
| stream idle timeout | 在 idle 阈值中止 | 已实现，待真实验收 |
| 超大响应/SSE event | 有界中止 | 已实现，待压力验证 |
| 本地 private-key mount | Node 可解密、容器不可读 | 未完成 |
| 远程 storage private key | 多 Node 可解密且最小权限 | 未完成 |
| 生产 DB role | 允许必要读/写，其他拒绝 | 未完成 |
| per-instance/generation Runner token | 每实例生成、销毁撤销，跨 instance/generation 拒绝 | 单元实现已有，待真实容器验收 |

## 安全验收命令原则

在真实 Agent 容器内执行 `env`、读取 `/proc/1/environ` 与自身 environ、扫描 workspace/`.claude`、检查 Docker inspect 和日志。搜索真实 key 的 canary 值以及 `ANTHROPIC_API_KEY`、真实 `ANTHROPIC_AUTH_TOKEN`、上游 base URL。固定占位 auth 可出现，但必须证明其对 Provider 无权限。

## 资源测试

- 请求体超过配置上限。
- 非流式响应、单 SSE event、累计流超过限制。
- 同一 identity 超并发、全局超并发、DB 查询并发饱和。
- 100 次连接取消/超时后无 semaphore、socket、task 泄漏。
- 长流持续有数据时不被 idle timeout 误杀；无数据时按阈值停止。

## 验收判定

发布必须全部满足：当前已注册 adapter 的真实 Provider 任务、零 secret 负向测试、shared bridge 隔离、ref 迁移/发布门禁、断连/idle/响应限制、最小 DB 权限、private-key storage。其他 Provider 在声明可用前执行同等兼容验收。

## 当前结论

当前只能确认代码与部分单元测试已存在，不能确认真实验收完成。需求状态保持“进行中”，凭据泄漏缺陷不得关闭。
