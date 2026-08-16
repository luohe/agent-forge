# Claude Agent SDK Client 迁移规划

> 状态: 已确认 | 优先级: P0 | 日期: 2026-08-16

## 关联文档

- 总体路线图: [roadmap](./roadmap.md)
- Agent Runtime 沙箱路线: [agent-runtime-sandbox-roadmap](./agent-runtime-sandbox-roadmap.md)
- Agent SDK MVP PRD: [agent-sdk-mvp](../02-PRD/agent-sdk-mvp.md)
- Agent SDK MVP TRD: [agent-sdk-mvp](../03-TRD/agent-sdk-mvp.md)
- Agent SDK Python 索引: [python-sdk-index](../../../../.claude/source/claude-agent-sdk/python-sdk-index.md)

---

## 1. 决策与优先级

本迁移为 **P0**。

当前 Agent runtime 虽位于 `core/agent_sdk`，但执行层仍由平台直接创建 Claude CLI subprocess、拼装 CLI 参数并解析 `stream-json`。目标是将平台集成边界迁移到官方 Python Claude Agent SDK：

```text
ClaudeSDKClient + ClaudeAgentOptions
```

迁移后，AgentWorker 不再直接依赖 `claude --print` 命令行协议；Claude Code runtime 的内部进程与 transport 生命周期由 Claude Agent SDK 管理。

Docker / 每任务容器沙箱不在本规划实施范围内，后续按独立沙箱路线推进。但本迁移必须先建立可被未来 `LocalSubprocessRunner`、`DockerSandboxRunner` 共同复用的运行配置与事件契约。

---

## 2. 当前实现与问题

当前链路：

```text
AgentWorker
  → ClaudeAdapter
  → asyncio.create_subprocess_exec("claude", "--print", ...)
  → 平台逐行解析 stream-json
  → AgentEvent
```

主要问题：

1. 平台代码直接依赖 Claude CLI 参数和 JSON 行协议，没有使用官方 Python SDK 的稳定类型边界。
2. interrupt、resume、message streaming、permission、MCP、hooks 等能力需要平台重复实现。
3. Adapter 使用 `os.environ.copy()`，导致本地 `ANTHROPIC_AUTH_TOKEN`、`ANTHROPIC_BASE_URL`、默认模型映射和用户级 Claude settings 污染租户任务。
4. 平台难以准确区分 SDK message、result、process error、permission denial 和 terminal reason。
5. 当前命名会让维护者误以为已经完成 Claude Agent SDK 接入。

已验证的具体场景：Dify Agent snapshot 正确保存模型，ProviderManager 也正确解析租户 API key 与 API URL，但本地 Claude 环境仍可能参与底层运行。因此迁移不能只是把 subprocess 包装成另一个类，必须同时落实 SDK options 与最小运行环境。

---

## 3. 目标执行链路

```text
Web / Service API
  → Redis agent_tasks
  → AgentWorker
      → 重建可信 tenant/App/Agent/Snapshot owner chain
      → ProviderManager 解析模型凭据
      → 构造 AgentSdkExecutionRequest
  → ClaudeAgentSdkClientAdapter
      → ClaudeAgentOptions
      → ClaudeSDKClient
      → client.query(...)
      → client.receive_response()
  → SDK Message Translator
  → Redis Streams / SSE
  → Message、Thought、AgentRuntimeSession 持久化
```

平台业务代码只依赖 SDK 客户端及 SDK message 类型，不再：

- 手工拼接 `claude --print` 参数；
- 手工读取 stdout/stderr；
- 手工解析 Claude CLI JSON 行；
- 直接管理 Claude CLI subprocess 生命周期。

说明：Python Claude Agent SDK 底层仍可能使用 Claude Code runtime/CLI transport，这是 SDK 的内部实现。该内部依赖不等同于平台直接调用 CLI。

---

## 4. 范围

### 4.1 本期包含

- 在 `api` 增加并锁定官方 Python `claude-agent-sdk` 依赖。
- 使用 `ClaudeSDKClient` 实现交互式 Agent 执行。
- 使用 `ClaudeAgentOptions` 传递模型、system prompt、cwd、权限、工具、预算、effort、resume/session 和最小环境。
- 将 Dify Agent snapshot 中的模型显式传给 SDK。
- 将 ProviderManager 按可信 tenant 解析出的 API key/API URL 显式传入 SDK options。
- 建立 SDK Message → 现有 `AgentEvent` / SSE 事件的强类型翻译层。
- 使用 SDK lifecycle API 实现 interrupt、stop、disconnect 和异常清理。
- 保持现有 Redis task、Redis Streams、SSE、数据库消息和 runtime session 契约不变。
- 为未来外部 session store → PostgreSQL 降级保留边界。
- 删除生产路径对手写 Claude CLI Adapter 的依赖。

### 4.2 本期不包含

- Docker、Kubernetes、gVisor、microVM 或每任务容器。
- 修改现有前端 Agent 模型选择交互。
- 新增 AgentForge 独立模型凭据页面。
- 支持非 Anthropic Provider 作为 Claude Agent SDK 主模型。
- 大规模重构 Redis/SSE/Conversation/Message 数据模型。
- 将 `bypassPermissions` 引入生产配置。
- 在本期一次性接入完整 MCP、Hooks、Skills、Agent Teams 功能。

---

## 5. 核心设计约束

### 5.1 SDK 客户端选择

交互式 Agent 会话统一使用 `ClaudeSDKClient`，不以顶层 `query()` 作为主要运行入口，原因包括：

- 支持连续会话；
- 支持 interrupt；
- 支持显式 connect/disconnect 生命周期；
- 支持 receive response/message；
- 支持后续 permission、MCP 与动态配置扩展。

一次性内部任务未来可以单独评估顶层 `query()`，不得与交互式聊天主链路混用。

### 5.2 依赖方向

```text
AgentWorker/use case
  → AgentRuntimeClient（平台拥有的端口）
      ← ClaudeAgentSdkClientAdapter（外层实现）
```

- Worker 负责可信 owner chain、模型选择、凭据解析和持久化。
- SDK Adapter 只负责 options 映射、SDK 生命周期和 message 翻译。
- Worker 不导入 transport、subprocess 或 CLI 协议细节。
- SDK Adapter 不直接查询数据库，也不信任 TaskPayload 中的 tenant 字段。

### 5.3 最小运行环境

禁止把 `os.environ.copy()` 直接交给 `ClaudeAgentOptions.env`。

SDK 环境必须由 allowlist 构造，至少显式处理：

- `PATH`；
- 受控 `HOME`；
- `TMPDIR`；
- `ANTHROPIC_API_KEY`；
- 可选 `ANTHROPIC_BASE_URL`；
- SDK/CLI 运行确实需要且经过审查的其他字段。

不得隐式继承：

- `ANTHROPIC_AUTH_TOKEN`；
- 本地 `ANTHROPIC_BASE_URL`；
- `ANTHROPIC_DEFAULT_*_MODEL`；
- `ANTHROPIC_MODEL` / `ANTHROPIC_SMALL_FAST_MODEL`；
- Claude OAuth token、API key helper；
- Bedrock、Vertex、Foundry、Gateway 路由变量；
- 开发者个人 Claude Code session/auth 配置。

ProviderManager 返回 API URL 时，SDK 请求必须使用该地址。例如 Provider URL 为 `https://api.vectorengine.cn` 时，不得访问本地 `127.0.0.1:8787`。

### 5.4 Settings 与 HOME

本期不实现容器，但必须避免读取开发者真实用户级 Claude settings：

- 使用受控 runtime HOME；
- 明确 SDK 支持的 settings sources；
- 仅允许平台管理的 project/local 配置进入任务；
- 不挂载或复用宿主用户 `~/.claude/settings.json`；
- session 持久化目录与普通用户配置目录分离。

### 5.5 Session

- 继续以 Dify `AgentRuntimeSession` 保存 SDK session ID。
- resume 使用 SDK 官方 options/client 能力，不自行拼接 `--resume`。
- 同一 Dify runtime session 必须关联同一可信 tenant、App、Agent 和 config snapshot。
- session store 不能存储明文 Provider credential。
- 后续需支持 session store 不可用或被清理时从 PostgreSQL 消息上下文恢复。

### 5.6 权限与工具

- `permission_mode` 保持闭集，生产禁止 `bypassPermissions`。
- `allowed_tools` 不能被误认为完整安全边界；平台限制与 Agent 配置必须求交集。
- 需要拦截全部工具调用时使用 SDK `PreToolUse` hook 或平台执行策略，不能仅依赖 `can_use_tool`。
- 本期保持当前 allowed/disallowed tools 行为兼容，并为后续权限确认 UI 留出事件契约。

---

## 6. 目标接口草案

平台内部请求模型应表达 SDK 语义，而不是 CLI 参数：

```python
class AgentSdkExecutionRequest(BaseModel):
    task_id: str
    prompt: str
    model: str
    system_prompt: str
    workspace: Path
    resume_session_id: str | None
    max_turns: int
    max_budget_tokens: int | None
    effort: Literal["low", "medium", "high"]
    permission_mode: PermissionMode
    allowed_tools: list[str]
    disallowed_tools: list[str]
    runtime_environment: RuntimeEnvironment
```

平台拥有的端口：

```python
class AgentRuntimeClient(Protocol):
    @property
    def session_id(self) -> str | None: ...

    async def execute(
        self,
        request: AgentSdkExecutionRequest,
    ) -> AsyncIterator[AgentEvent]: ...

    async def interrupt(self) -> None: ...
    async def close(self) -> None: ...
```

SDK Adapter 内部映射：

```python
options = ClaudeAgentOptions(
    model=request.model,
    system_prompt=request.system_prompt,
    cwd=str(request.workspace),
    env=request.runtime_environment.values,
    max_turns=request.max_turns,
    effort=request.effort,
    permission_mode=request.permission_mode,
    allowed_tools=request.allowed_tools,
    disallowed_tools=request.disallowed_tools,
    resume=request.resume_session_id,
)
```

精确字段和类型必须以仓库锁定版本的 SDK 源文档和实际类型签名为准，不能只依据规划示例编码。

---

## 7. 分阶段实施

### M0：依赖与 SDK 行为确认

**目标：** 在改生产代码前锁定 SDK 版本和精确契约。

任务：

- 增加并锁定 `claude-agent-sdk` Python 依赖。
- 验证目标版本的 `ClaudeSDKClient`、`ClaudeAgentOptions`、message 类型和 error 类型。
- 验证 `env`、`cwd`、`model`、`resume`、`effort`、预算字段的实际行为。
- 验证 `ANTHROPIC_BASE_URL` 通过 SDK 内部 transport 生效。
- 验证空白/受控 HOME 下 SDK 可以启动。
- 记录 SDK 与内部 Claude Code runtime 的版本兼容策略。

验收：

- 最小 SDK probe 可以使用指定模型和 Provider URL返回响应。
- 网络观测证明请求未发送到本地代理。
- SDK 版本进入 lockfile，CI 与本地安装一致。

### M1：SDK Adapter 与消息翻译

**目标：** 用官方 SDK 替换直接 CLI 协议依赖，但暂不切换 Worker 主路径。

任务：

- 定义 `AgentRuntimeClient` 端口和执行请求模型。
- 实现 `ClaudeAgentSdkClientAdapter`。
- 使用 `ClaudeSDKClient` 管理 connect/query/receive/disconnect。
- 将 `AssistantMessage`、`ResultMessage`、`StreamEvent`、tool content block、error 映射为现有 `AgentEvent`。
- 提取 session ID、usage、stop reason、terminal reason、permission denial。
- 实现 interrupt 和异常清理，避免提前退出 async iterator 导致资源泄漏。

验收：

- Adapter 测试不 mock `asyncio.create_subprocess_exec`，而是在 SDK 客户端边界使用 fake/mock。
- 所有现有 SSE 所需事件均有确定映射。
- SDK error 不以不透明裸 500 泄漏到 Controller。

### M2：最小环境与 Dify Provider 接入

**目标：** 保证 SDK 仅使用当前租户在 Dify 中配置的模型和凭据。

任务：

- 从可信 config snapshot 读取 provider/model。
- 从 ProviderManager 按 tenant/provider/model 读取 API key/API URL。
- 构造最小 `RuntimeEnvironment`，不继承 Worker 完整环境。
- 创建受控 runtime HOME/settings 目录策略。
- 将模型和环境显式映射到 `ClaudeAgentOptions`。
- 对缺少 Provider、模型、Key、URL 不合法等情况返回明确 domain error。

验收：

- 父进程配置 `127.0.0.1:8787` 和本地 Auth Token 时，SDK 仍请求 Dify Provider URL。
- Agent A/B 使用不同 tenant credentials，互不串用。
- TaskPayload、snapshot、日志、Redis 和数据库 metadata 均无明文 key。

### M3：Worker 主路径切换

**目标：** AgentWorker 的生产执行链路完全切换到 SDK Adapter。

任务：

- 通过构造注入让 Worker 依赖 `AgentRuntimeClient`。
- 将 stop/shutdown 调整为 SDK interrupt/close 生命周期。
- 保持 Redis queue、broadcast、SSE、Message/Thought 持久化契约不变。
- 保持 `resume_session_id` 与 config snapshot owner 校验。
- 增加 feature flag 或受控切换点，支持迁移期回滚。

验收：

- 生产主路径不再调用 `asyncio.create_subprocess_exec("claude", ...)`。
- 现有 Console、Agent App、Service API 三条聊天链路均通过 SDK Adapter。
- stop、timeout、worker shutdown 不留下活动 SDK client/session。

### M4：旧 CLI Adapter 退出与文档校准

**目标：** 删除双实现和错误认知。

任务：

- 删除旧 `ClaudeAdapter` 的 CLI 参数、stdout/stderr、stream-json 解析代码。
- 删除仅保护手写 CLI 协议的测试。
- 更新 PRD、TRD、架构设计、ADR、测试验收和总体路线图中的“CLI adapter”表述。
- 明确 SDK 内部 runtime 依赖与平台直接 CLI 调用的区别。
- 将本规划状态更新为已完成，并记录实际 SDK 版本和验证结果。

验收：

- 生产代码不存在手工 `claude --print` 调用。
- 文档不再把直接 CLI subprocess 描述为目标架构。
- 代码、测试和文档对运行边界的描述一致。

---

## 8. 测试与验收矩阵

### 8.1 单元测试

- `ClaudeAgentOptions` 字段映射。
- Dify snapshot 模型传给 SDK。
- tenant/provider/model 凭据解析。
- API URL 显式传入且不被父环境覆盖。
- 最小环境 allowlist。
- Assistant、Result、Stream、tool、error message 翻译。
- usage、session ID、stop/terminal reason 提取。
- interrupt、timeout、disconnect 幂等性。
- 非 Anthropic Provider 明确拒绝。
- TaskPayload 拒绝 secret 字段。

### 8.2 组件测试

- Fake SDK client 驱动 Worker 完成一次消息持久化与 SSE 广播。
- resume session 使用 SDK options/client 能力。
- Worker shutdown 中断进行中的 SDK execution。
- SDK 返回 permission denial 时生成稳定事件。
- SDK 返回 error result 后继续完成 iterator 清理。

### 8.3 集成 / Smoke

使用授权测试凭据验证：

1. Dify 配置模型为指定 Claude 模型；
2. Dify Provider URL 配置为测试代理；
3. Worker 父环境故意设置 `ANTHROPIC_BASE_URL=http://127.0.0.1:8787`；
4. 发起 Agent Preview/Chat；
5. 目标代理收到请求，本地代理无请求；
6. 响应通过 SSE 返回并持久化；
7. 第二轮通过 SDK session resume 连续对话；
8. stop 能中断执行且无残余 client。

### 8.4 回归范围

- Console Agent chat；
- Agent App chat；
- Service API Agent chat；
- roster/composer 保存与 active snapshot；
- Redis Streams broadcast；
- Message/AgentRuntimeSession/Thought 持久化；
- 多租户 owner chain；
- Worker startup/shutdown。

---

## 9. 可观测性

迁移后应增加结构化日志与指标，但不得记录明文凭据：

- task_id、tenant_id、app_id、agent_id、conversation_id；
- config_snapshot_id；
- SDK/model/provider 标识；
- 脱敏后的 API host，例如 `api.vectorengine.cn`；
- SDK session ID；
- connect、first message、result、disconnect 耗时；
- input/output/total token；
- stop reason、terminal reason、error category；
- interrupt、timeout、cleanup 结果。

不得记录：

- API key；
- Auth Token；
- Authorization header；
- 完整子进程/SDK环境；
- 未脱敏 Provider credential。

---

## 10. 迁移与回滚

### 迁移策略

- 先以依赖注入方式并存 SDK Adapter 与旧 Adapter。
- 默认在开发/测试环境启用 SDK Adapter，完成 smoke 后切换生产默认。
- 切换点必须位于 composition root，不在业务逻辑中散布条件分支。
- 数据库与 SSE 契约保持兼容，避免前后端同步大切换。

### 回滚策略

- SDK 主路径切换初期保留短期 feature flag。
- 出现 SDK 兼容性或严重稳定性问题时，可以在不回滚数据库数据的情况下切回旧 Adapter。
- 旧 Adapter 仅在观察期保留；M4 完成后删除，不能长期形成双运行时。
- 回滚不得恢复完整环境继承；旧 Adapter 也必须使用同一最小 `RuntimeEnvironment`。

---

## 11. 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| SDK 底层仍依赖 Claude Code runtime | 部署镜像缺少兼容 runtime 时启动失败 | M0 锁定兼容版本并加入启动预检 |
| SDK message 与当前 SSE 事件不完全对应 | 前端流式展示或持久化回归 | 独立 translator + golden tests |
| resume 依赖本地 session 状态 | runtime HOME 清理后续聊失败 | session store 边界 + PostgreSQL 上下文降级规划 |
| 本地 settings/env 污染 | 请求走错 Provider/模型 | 最小环境、受控 HOME、settings source 测试 |
| SDK iterator 异常清理不当 | client/进程泄漏 | 自然消费 response、finally disconnect、shutdown 测试 |
| allowed_tools 被误当安全边界 | 未授权工具调用 | 平台策略求交集，后续 PreToolUse/permission 复核 |
| SDK 升级破坏行为 | 运行时不稳定 | 锁版本、contract tests、分阶段升级 |

---

## 12. 完成定义

以下条件全部满足后，本 P0 迁移才可标记完成：

- [ ] `api` 已锁定官方 Python `claude-agent-sdk` 版本。
- [ ] Agent 主链路使用 `ClaudeSDKClient + ClaudeAgentOptions`。
- [ ] 平台生产代码不再直接执行 `claude --print`。
- [ ] Dify snapshot 模型被明确传给 SDK。
- [ ] Dify Provider API key/API URL 被按可信 tenant 注入。
- [ ] Worker 本地代理、Auth Token、默认模型映射无法污染 SDK 任务。
- [ ] Console、Agent App、Service API 三条链路通过测试。
- [ ] streaming、usage、session resume、stop、timeout、shutdown 通过验证。
- [ ] 多租户凭据和 session 边界通过回归测试。
- [ ] 完整 smoke 证明目标 Provider 收到请求，本地 `127.0.0.1:8787` 未收到请求。
- [ ] 相关 PRD/TRD/架构/ADR/测试文档完成校准。

---

## 13. 后续事项

本 P0 完成后再推进：

1. 按 [Agent Runtime 沙箱路线](./agent-runtime-sandbox-roadmap.md) 引入 `SandboxRunner`。
2. 将 SDK runtime 移入每任务 Docker 容器。
3. 实现网络出口 allowlist、localhost/metadata 阻断和统一 egress proxy。
4. 完成 session store → PostgreSQL 降级恢复。
5. 扩展 MCP、Hooks、Skills、permission confirmation 和 Agent Teams。
