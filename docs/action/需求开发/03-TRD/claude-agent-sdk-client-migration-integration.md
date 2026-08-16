# Claude Agent SDK Client 迁移 — SDK 与外部集成 TRD

> 状态: 草稿 | 日期: 2026-08-16

## 关联文档

- PRD: [Claude Agent SDK Client 迁移](../02-PRD/claude-agent-sdk-client-migration/prd.md)
- 架构设计: [Claude Agent SDK Client 迁移架构设计](../04-架构设计/claude-agent-sdk-client-migration-session-runtime-architecture.md)
- 架构决策: [Claude Agent SDK Client 迁移架构决策](../10-决策记录/claude-agent-sdk-client-migration-session-runtime-decisions.md)
- 术语: [CONTEXT](./CONTEXT.md)
- 后端 TRD: [后端](./claude-agent-sdk-client-migration-backend.md)
- 数据 TRD: [数据与存储](./claude-agent-sdk-client-migration-data.md)
- 前端 TRD: [前端](./claude-agent-sdk-client-migration-frontend.md)
- 基础设施 TRD: [基础设施](./claude-agent-sdk-client-migration-infra.md)
- 接口契约: [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)

## 概述

本文件定义官方 `claude-agent-sdk==0.2.139` 与 AgentForge 的集成边界。业务代码不再自行启动 Claude CLI、拼装 CLI 参数或解析 stream-json；SDK Adapter 通过 `ClaudeSDKClient`、受控 Options、Dify SessionStore 和 Dify Provider 凭证运行长期交互 Session。

## 依赖与版本

```text
claude-agent-sdk==0.2.139
Python >= 3.10
Bundled Claude Code runtime: 2.1.233
```

实现必须在 `api/pyproject.toml` 精确 pin，并更新/提交 `api/uv.lock`。禁止 `>=`、`~=` 或运行时下载 latest。SDK wheel 与 bundled runtime 的实际安装方式由容器 Contract Probe 验证后冻结；验证通过前不得删除 Node/npm 相关镜像依赖或假设 wheel 可以独立运行。

## Adapter 边界

```text
Application SessionRunner
  → AgentRuntime Port
       ← ClaudeAgentSdkRuntime
            → ClaudeSDKClient
            → ClaudeAgentOptions
            → DifySessionStore
            → DifyCredentialResolver
```

`ClaudeAgentSdkRuntime` 只能依赖 SDK 类型、受控 RuntimeRequest、SessionStore 与安全运行环境。它不得查询数据库、调用 Redis、读取 HTTP request 或决定 tenant 权限。

## ClaudeAgentOptions

每次新建或恢复 Client 使用当前 Agent active config 构造 Options：

```python
ClaudeAgentOptions(
    model=current_model,
    system_prompt=current_system_prompt,
    cwd=validated_workspace,
    env=runtime_env_overrides,
    include_partial_messages=True,
    session_store=dify_session_store,
    session_store_flush="batched",
    setting_sources=[],
    tools=["Read", "Write", "Edit", "Grep", "Glob"],
    mcp_servers={},
    strict_mcp_config=True,
    skills=[],
    agents=None,
    plugins=[],
    allowed_tools=["Read", "Write", "Edit", "Grep", "Glob"],
    disallowed_tools=[],
    fallback_model=None,
)
```

不设置 `cli_path`、`extra_args`、tools preset、`resume` CLI 参数或业务侧 CLI fallback。

`env` 是叠加父进程环境，不是干净白名单。基础设施必须通过受控 Worker 容器环境和 HOME 防止跨租户/个人 secret 继承。每次运行从可信 tenant owner chain 解析 Dify Anthropic Provider 凭证；生产禁用全局 `ANTHROPIC_API_KEY` fallback。

## Streaming Input 与 Output

v0.2.139 的目标用法是：

```text
一个 ClaudeSDKClient
├─ 一个长期 AsyncIterable 输入生产者
└─ 一个 receive_messages() 输出消费者
```

- Input Producer 从 Session Input Stream 读取普通消息、文件引用和 Stop；
- 普通消息转换为 SDK user frame 后 yield；
- mid-turn 消息由 SDK 注入当前运行；平台不创建 per-turn Result 状态；
- 一个 Client 只允许一个 Output Reader；
- Stop 调用 `interrupt()`；后端 drain 到中断 Result 后才恢复正常输出；
- `receive_messages()` 持续消费，不能多个 consumer 竞争同一 SDK 消息流；
- 输入 generator 捕获全部异常，避免 SDK 只记录 debug 日志后 Session 卡住。

若 Contract Probe 显示 Streaming Input 与当前 SDK/runtime 组合无法稳定双向运行，Adapter 内部可降级为 Result 边界串行 `query()`；不得改变 API、Redis 或前端语义。

## SDK 消息算法

### 文本

- `StreamEvent` 的 text delta 是在线文本唯一来源；
- 按 SDK UUID、session 和 block 状态去重；
- 为 Event Stream 分配 AgentForge sequence；
- 完整 AssistantMessage.TextBlock 只校验；整次无 partial 时才降级输出；
- `ResultMessage.result` 不与 accumulator 拼接。

### Result

Adapter 不在收到 Result 时立即结束迭代；必须自然 drain，以处理 v0.2.139 结果后异常和后台任务状态。仅当：

```text
subtype == success
is_error == false
terminal_reason 非 aborted/error 类
```

才产出成功结果。`error_*` subtype、`is_error`、AssistantMessage.error、尾部异常、非法/缺失 Result 都产生安全失败结果。每个 Run 只能输出一次成功、失败或中性 Stop 结果。

### 其他消息

| SDK 类型 | 本期处理 |
|---|---|
| UserMessage | 由 SessionStore/前端输入记录；不重复 SSE 回显 |
| AssistantMessage | 文本、错误和元数据来源 |
| SystemMessage | subtype 白名单；未知不透传 data |
| RateLimitEvent | 指标或后续 agent_log；rejected 不单独制造 terminal |
| ConversationResetMessage | 记录诊断，本期不支持 `/clear` UI |
| ThinkingBlock | 后续 reasoning_chunk，本期可不展示 |
| ToolUse/ToolResult | 本期启用文件基础工具（Read/Write/Edit/Grep/Glob）；映射为 `agent_thought` |
| TaskStarted/Progress/Updated/Notification | 本期不启用子代理；后续 agent_log |

未知 v0.2.139 或后续 SDK 类型必须安全记录类型名，不得破坏 Runner 或用 `assert_never` 使 Session 崩溃。

## SessionStore Adapter

`DifySessionStore` 将 SDK SessionStore 接口适配 Dify Storage。完整 Transcript 由 SDK 管理，业务代码不读取私有 JSONL。Adapter：

- 按 `project_key + session_id + 可选 subpath` 读写 Transcript entries；
- `project_key` 由服务端基于 tenant + agent + app 稳定生成（精确规则由 SDK Contract Probe 冻结）；
- 子 Agent 的 Transcript 作为 `subpath` 保存和恢复，不需要额外 ClaudeSDKClient；
- 主 Session 和子 Agent 共享同一个 Workspace（cwd）；
- 不保存 Provider 密钥；
- 支持 SDK 所需的 `append`、`load`、`list_sessions`、`list_subkeys` 精确接口；
- 映射 Storage 超时、损坏、删除和不可用错误；
- 使用 batched flush，接受最后少量 frame 丢失；
- 支持 Worker A 写入、Worker B materialize/resume。

精确 SessionStore 方法、文件/对象粒度和 UUID 幂等要求必须由 v0.2.139 Probe 的实际签名冻结。

## 受控运行环境

- Worker 不继承开发者 `~/.claude`；使用专用 HOME；
- 移除全局 Anthropic Key、OAuth token、默认模型和本地代理变量；
- 只注入当前 Provider 的 API key、可选 base URL、timeout/retry 控制；
- 本期开放文件基础工具 Read/Write/Edit/Grep/Glob；不开放 Bash、MCP、Skills、Agents、Plugins；
- `setting_sources=[]` 只关闭文件系统配置，endpoint/server-managed policy 仍需环境 Probe；
- Workspace cwd 不是安全沙箱。

## Timeout 与 Stop

建议默认：

```text
API_TIMEOUT_MS=120000
CLAUDE_CODE_MAX_RETRIES=2
CLAUDE_ENABLE_STREAM_WATCHDOG=1
```

禁止无限 retry watchdog。Runner 5 分钟 idle timeout 与单请求/SDK 超时不同。Stop 使用 `interrupt()`；`aborted_streaming` / `aborted_tools` 映射为 `agent_stopped` 中性事件。Contract Probe 必须验证 disconnect/worker shutdown 后 bundled runtime 的回收行为。

## Contract Probe 矩阵

| Probe | 通过标准 |
|---|---|
| Wheel 与 runtime | 0.2.139 wheel 在镜像可运行，runtime 版本可观测 |
| Streaming Input | 输入流与 receive_messages 并行，mid-turn 消息进入当前 Session |
| Single output consumer | 多消费被阻止/不使用，单 reader 不丢消息 |
| Stop | interrupt 后 drain 到 Result，新消息可继续 |
| Session Store | A 写 B 恢复，batched flush 可观测 |
| Message shape | text delta、Result、Reset、TaskUpdated 字段有 fixture |
| Controlled env | 无个人 HOME/全局 secret，Provider key/base URL 生效 |
| Disabled features | init/system 信息证明 Bash/MCP/skills/agents/plugins 未加载；Read/Write/Edit/Grep/Glob 已启用 |
| Dynamic config | 最新模型/提示词配置在后续运行的实际行为 |
| Cleanup | disconnect 和 Worker shutdown 无残留 runtime |

## 修改清单

| 文件 | 变更 |
|---|---|
| `api/pyproject.toml` | 精确 SDK pin |
| `api/uv.lock` | 锁定 transitive/runtime 产物 |
| `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py` | 新 SDK Adapter |
| `api/core/agent_sdk/adapters/dify_session_store.py` | SessionStore Adapter |
| `api/core/agent_sdk/adapters/dify_credential_resolver.py` | tenant 凭证适配 |
| `api/core/agent_sdk/adapter.py` | 删除自管 CLI 逻辑 |
| `api/Dockerfile` | 依据 Probe 调整 npm/CLI 安装 |

## 验证方式

- Fake query/message iterator 的 Adapter 单元测试；
- custom/fake Transport 的 SDK 消息 shape 测试；
- 真实 v0.2.139 wheel + bundled runtime contract tests；
- Provider URL/Key、HOME、SessionStore、Stop 和 Shutdown integration tests；
- 不得把真实 SDK Probe 替换成 mock。

## 风险与缓解

| 风险 | 缓解 |
|---|---|
| wheel/runtime 打包关系不明确 | 先 Probe，再决定 Docker 删除项 |
| raw StreamEvent shape 漂移 | 固定版本、fixture、Adapter 隔离 |
| SessionStore API 变更 | 精确 pin、contract test、Adapter 集中 |
| env 继承泄露 | 严格容器环境、进程级测试 |
| SDK 新消息类型 | 安全未知分支、版本升级测试 |
