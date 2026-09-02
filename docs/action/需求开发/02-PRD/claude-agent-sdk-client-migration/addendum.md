# Addendum: Claude Agent SDK Client 迁移技术输入

> 状态: 已完成 | 日期: 2026-08-16 | 完成口径: 2026-09-02（主体已交付；遗留已拆独立需求，见 [prd](./prd.md)）

## 目的

本补充材料保存讨论中已经识别、但属于后续 TRD、架构设计或测试方案的技术问题。它不替代 PRD，也不预先决定具体实现。

## 已核验的迁移前基线

当前 Agent Console Preview 主链路为：

1. Configure 页切换到 Preview 模式；发送前确保 Agent draft 已持久化，仅在 dirty 或模型有效变化时产生实际保存请求，clean draft 为 no-op。
2. 前端调用 Console Agent chat message API。
3. Web 后端校验租户和 Agent readiness，创建 Conversation/Message 与任务。
4. 任务进入内部任务通道，由独立 Agent Worker 消费。
5. Worker 校验资源 owner chain，解析租户凭证和 workspace。
6. 当前 Adapter 通过 subprocess 启动 Claude CLI，并解析 stream-json。
7. Worker 将文本、结束或错误事件写入事件流，Web 后端转为 SSE。
8. 成功时持久化最终回答、usage、thought 和 Runtime Session；失败时保存部分回答和错误状态。

当前代码已有前后端单元与组件测试，但尚未发现直接覆盖 Configure Preview 真实生成流程的浏览器 E2E。

## TRD 必须定义

### 1. SDK Client 边界

- 官方 Claude Agent SDK 的具体 Client API 与版本。
- Client 的创建、复用和关闭生命周期。
- Worker 并发模型与 Client 是否共享。
- SDK 认证、模型、base URL 和运行参数的构造方式。
- 如何保证生产代码和镜像不再依赖 Claude CLI。

### 2. 事件适配

- SDK 原始事件到内部文本、成功终止和错误终止语义的映射。
- 流式文本去重、排序和聚合规则。
- 唯一终止事件的保障机制。
- SDK 未知事件的处理原则。
- 内部事件版本及前后端稳定字段。

### 3. 错误模型

至少定义以下错误类别及用户/诊断信息边界：

- Agent 配置未就绪；
- Provider 或凭证缺失；
- 认证失败；
- 模型不受支持；
- SDK Runtime 不可用；
- SDK Client 创建失败；
- 调用失败；
- 流式中断；
- 内部持久化失败；
- 未分类内部错误。

### 4. 状态与持久化

- 执行中、完成、失败状态的转换规则。
- 成功回答和失败部分文本的提交边界。
- SSE 已展示内容与数据库持久化内容的一致性策略。
- SDK Session 字段如何与旧 CLI Session 数据隔离。
- 历史数据保留、隐藏或清理是否需要 schema/data migration。

### 5. 租户与凭证安全

- 如何从可信资源归属关系解析 tenant，而不是信任任务载荷。
- 如何按 Agent 当前配置解析 Dify Anthropic Provider 的模型凭证。
- 凭证在内存、日志、错误、事件和任务通道中的防泄漏约束。
- 双租户验收所覆盖的资源集合与测试夹具。

### 6. 生命周期替换

- SDK 调用取消、超时和 Worker 关闭机制如何替代 CLI SIGTERM/SIGKILL。
- 文本 MVP 虽不提供用户停止能力，仍需保证异常任务最终进入失败终止状态。
- Worker 重启、事件通道关闭和持久化失败时的最小收口行为。

### 7. 影响面与遗留清理

- 扫描 `agent_sdk` 模块中所有 CLI 参数、stream-json、subprocess、可执行路径、preflight 和 Session 假设。
- 移除 Runtime 镜像中的 Claude CLI 与仅为 CLI 服务的 Node.js 依赖。
- 删除或废弃 CLI Adapter、CLI 配置项和环境变量。
- 明确遗留清理发生在文本 MVP 内还是后续收尾阶段；无论顺序如何，MVP 验收路径不能回退到 CLI。

## 测试与联调输入

### 自动化测试

- SDK Client Adapter 使用 Fake Client 验证文本流、错误和终止语义。
- Worker 验证 answer/status 持久化、失败部分文本及唯一终止事件。
- Controller/Service 验证发送前 readiness、租户资源解析和错误映射。
- 前端验证发送前保存、流式累积、成功/错误完成及刷新恢复。
- 防回归测试验证业务代码不会调用自管 Claude CLI subprocess、拼接 CLI 参数、解析 stream-json 或回退旧 Adapter。

### 真实完整链路联调

必须使用：

- 真实 Agent Console Preview；
- 真实 Web 后端和任务通道；
- 真实独立 Worker；
- 官方 Claude Agent SDK 及其受支持 Claude Code Runtime，且无业务侧自管 CLI；
- 真实 Dify Anthropic Provider 凭证；
- 真实 Claude Agent SDK 与 Claude 模型；
- 真实 SSE 展示和数据库持久化。

至少覆盖：

1. 成功流式文本；
2. 刷新后结果读取；
3. 运行前配置失败；
4. 凭证或认证失败；
5. 流式运行中失败；
6. 无独立系统级 Claude CLI、自管 subprocess 和旧 Adapter fallback 的环境运行；
7. 两租户隔离。

## Runtime 所有权与服务边界

后续 TRD/架构设计必须明确：

- Web 后端、Runtime、Redis 与数据库分别拥有和更新哪些状态；
- Web 后端到 Runtime 的服务协议、鉴权、租户身份、幂等和版本边界；
- Runtime 是否继续直接访问 Dify 数据库，还是通过稳定端口读写业务状态；
- 任务通道与事件通道的交付语义、失败责任和恢复边界；
- 首阶段复用现有内部通道时，哪些耦合被接受为临时约束，何时需要重新评估独立服务边界。

## 后续阶段顺序

1. 新 SDK 多轮会话；
2. 用户停止、超时和失败状态完善；
3. 工具调用与工具结果；
4. 后台长任务与断线恢复；
5. 审计、可观测性、并发治理和独立扩缩容；
6. 遗留清理：CLI Adapter、镜像依赖、配置和不再使用的数据路径；
7. Console 正式对话及 Service API 扩展。
