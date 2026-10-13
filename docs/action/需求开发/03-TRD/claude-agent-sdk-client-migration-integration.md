# Claude Agent SDK Client 迁移 — SDK 与外部集成 TRD

> 状态: 已完成 | 日期: 2026-08-18 | 完成口径: 2026-09-02（SDK 集成主体已交付、核心链路本地 E2E 验证；遗留已拆独立需求，见迁移测试验收文档结论）

> **本文已按 App 容器运行时方向重写，取代对象存储 SessionStore 方案。** 此前基于 `DifySessionStore`（Dify Storage/OSS + immutable chunk + compaction）、Redis Session Streams、跨 Worker owner fencing 与 `setting_sources=[]`/仅文件工具的集成方案已废弃。本文只描述“App 绑定节点、容器内 Agent Runner、Claude Code 托管本地会话文件”方向下的 SDK 集成边界。

## 关联文档

- 架构设计: [App 容器运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- 设计压测: [App 容器运行时压测](./claude-agent-sdk-client-migration-app-runtime-pressure-test.md)
- 术语: [CONTEXT](./CONTEXT.md)
- 接口契约: [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)
- 后端 TRD: [后端](./claude-agent-sdk-client-migration-backend.md)
- 数据 TRD: [数据与存储](./claude-agent-sdk-client-migration-data.md)
- 基础设施 TRD: [基础设施](./claude-agent-sdk-client-migration-infra.md)
- 前端 TRD: [前端](./claude-agent-sdk-client-migration-frontend.md)
- SDK 索引: `.claude/source/claude-agent-sdk/python-sdk-index.md`（精确签名回源 `docs/action/API文档/python.md`）

## 概述

本文件定义官方 `claude-agent-sdk==0.2.152`（bundled Claude Code runtime 2.1.259）与 AgentForge 的集成边界。集成运行在 **App 容器内的 Agent Runner** 中：每个 Session 独占一个 `ClaudeSDKClient`，Client 以持久挂载的 `workspace/`（cwd）与 `claude/`（`CLAUDE_CONFIG_DIR`）为文件事实来源。Claude 会话正文由 Claude Code 自己写入本地会话文件；平台**不自建 SessionStore、不做 chunk/compaction、不解析私有会话文件**，只通过 SDK 官方 Session API 读取并投影为前端消息视图。

集成层的职责收敛为四件事：构造受控 `ClaudeAgentOptions`、驱动 Streaming Input/Output、执行 Stop/interrupt、调用 Session 只读 API。凭证、路由、租户边界、容器与文件生命周期都在集成层之外（Node Agent / Console API）。

与旧方案的方向差异：

| 方面 | 旧集成方案（已废弃） | 本文方案 |
|---|---|---|
| Transcript 存储 | `DifySessionStore` 适配 Dify Storage/OSS + chunk | Claude Code 本地会话文件（`claude/`），SDK 官方 API 读取 |
| `session_store` Option | 传入 `DifySessionStore`、`session_store_flush="batched"` | **不传** `session_store`（默认 `None`） |
| Session 恢复 | Worker A 写、Worker B materialize/resume | 同 App 绑定节点本地文件 `resume` |
| 工具面 | 仅 Read/Write/Edit/Grep/Glob，`setting_sources=[]`、`strict_mcp_config=True` | 全量工具 preset，`setting_sources=["project","local","user"]`、`strict_mcp_config=False` |
| 运行进程 | 全局共享 Agent Worker + 专用 HOME | 每 App 容器内 Agent Runner，非 root，独立 HOME/TMPDIR/XDG_CACHE_HOME |
| `CLAUDE_CONFIG_DIR` | 临时目录（`/tmp`，重启即丢） | 持久挂载 `/app-data/claude`（`claude/` 不丢） |
| 凭证注入 | Adapter 内 `DifyCredentialResolver` 解析 tenant Provider | Node Agent 在建容器/建 Client 时注入容器环境 |

## 1. 模块结构与唯一 import 约束

集成层运行在容器内 Agent Runner 中，只依赖 SDK 类型、受控 `RuntimeRequest`、`workspace/`+`claude/` 目录与注入的环境变量。它**不查询 PostgreSQL、不访问 Redis、不读取 HTTP request、不做 tenant 权限判断**。

```text
Agent Runner（容器内 :8080）
  → Session 输入 Queue（asyncio.Queue，单 writer）
    → ClaudeAgentSdkRuntime（唯一可 import claude_agent_sdk 的模块）
        → ClaudeSDKClient            # 每 Session 一个
        → ClaudeAgentOptions         # 每次重建按最新 workspace 配置 + 注入凭证构造
        → list_sessions / get_session_messages   # 只读投影
```

**唯一 import 约束**：生产代码中只有容器内这一个 SDK adapter 模块允许 `import claude_agent_sdk`；其余任何模块不得直接引用 SDK 类型，只能经该模块暴露的受控接口交互。

现状与处置（对齐架构 §16.1）：

| 当前文件 | 现状 | 处置 |
|---|---|---|
| `api/pyproject.toml:11` | 已 `claude-agent-sdk==0.2.152` | 保留精确 pin；补 bundled runtime 说明 |
| `api/core/agent_sdk/adapters/dify_session_store.py` | 旧对象存储 SessionStore | 废弃（不再传 `session_store`） |
| `api/core/agent_sdk/adapters/redis_session_streams.py` | 旧 Redis Wakeup/Input/Event | 废弃（改容器内 Queue + SSE） |
| `api/core/agent_sdk/adapters/sqlalchemy_agent_session_repository.py` | 旧 CAS/cursor/owner fencing | 废弃（改 App→Node 绑定） |
| `api/core/agent_sdk/adapters/dify_credential_resolver.py` | 旧 Adapter 内解析凭证 | 废弃（改 Node Agent 注入容器环境） |
| `api/core/agent_sdk/worker.py` | 旧全局 Worker | 重构为容器内 Agent Runner（承载 Queue/SSE/Client 生命周期） |
| `api/tests/integration_tests/agent_sdk/test_sdk_contract_probe.py` | 当前唯一 SDK import 处 | 扩充为容器内 Probe（见 §11） |

> 旧模块按架构 §16.1 保留在分支历史、不立即回滚，随其他 legacy 在专门清理阶段处理；新 adapter 全新实现。

新增 SDK adapter 模块的最终路径由后端 TRD / 任务拆解确定（沿用 `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py` 命名，语义收敛为“容器内运行”）。

## 2. 依赖与版本

```text
claude-agent-sdk==0.2.152
Python >= 3.12                 # 基础镜像预装（架构 §9）
Bundled Claude Code runtime: 2.1.259
```

- 精确 pin，**禁止 `>=`、`~=`、latest 或运行时下载**。SDK wheel 与 bundled runtime（2.1.259）的实际安装/打包关系由容器 Probe 验证后冻结（见 §11）。
- bundled runtime 版本号 2.1.259 应在容器自检时可观测（例如 `get_server_info()` 或 init/system 信息回传的 capabilities）；**其精确暴露方式需 Probe 验证**，验证通过前不得据此断言运行时可独立于 wheel。
- 版本落地：`api/pyproject.toml` 保持精确 pin，提交 `api/uv.lock`；镜像层节点共享（架构 §9）。Python `mcp` 依赖仍锁定 1.29.0；本次 SDK 升级不等于采用 MCP2，文档与发布说明均不得作此宣称。

## 3. ClaudeAgentOptions 构造

每次新建或重建 Client 时，按“当前 workspace 配置文件 + Node Agent 注入的环境变量”构造 Options：

```python
# 示意，非最终代码；精确字段行为以 §11 Probe 冻结为准
ClaudeAgentOptions(
    cwd="/app-data/workspace",                       # 持久挂载，业务文件与项目级 .claude/、CLAUDE.md、.mcp.json
    include_partial_messages=True,                   # 打开 StreamEvent（在线文本唯一来源）
    setting_sources=["project", "local", "user"],    # 加载 workspace 内 .claude/settings、CLAUDE.md、.mcp.json 等
    tools={"type": "preset", "preset": "claude_code"},  # 第一期开放全部工具
    skills="all",                                    # 启用全部已发现 Skills（SDK 自动补 Skill 到 allowed_tools）
    strict_mcp_config=False,                          # 允许项目 .mcp.json / 插件 MCP 生效
    # 不传 session_store（默认 None）：会话正文由 Claude Code 本地文件托管
    # resume=<session_id>（重建已有 Session 时；当前平台 ID 与 SDK 创建/恢复 ID 为同一值）
)
```

关键点与精确性说明：

- `cwd` 是 `ClaudeAgentOptions` 字段（源文档约 843 行）。`CLAUDE_CONFIG_DIR`、`HOME`、`TMPDIR`、`XDG_CACHE_HOME` 是 **CLI 读取的环境变量**，不是 Options 字段：由 Node Agent 注入容器环境（架构 §5），必要时可经 `options.env` 再叠加加固。`env` 是**叠加在继承的进程环境之上**（源文档约 847 行），不是干净白名单，因此受控容器环境（§10）是防泄露的第一道保障。
- `setting_sources=["project","local","user"]`（`SettingSource = Literal["user","project","local"]`，源文档约 948 行）。这是对旧方案 `setting_sources=[]` 的**反转**——第一期要加载 workspace 内配置。**注意**：SDK 0.1.59 及更早把 `[]` 等同于省略；本项目 pin 0.2.152，显式列表按预期生效。`workspace/.claude`、`CLAUDE.md`、`.mcp.json` 的实际加载效果需 Probe 验证（§11 第 4 项）。
- **全量工具**（Read/Write/Edit/Grep/Glob/Bash/WebSearch/MCP/Agents/Skills/Plugins）通过 `tools={"type":"preset","preset":"claude_code"}` + `skills` + 项目配置源共同开放。
  - MCP：经 `setting_sources` 加载 `workspace/.mcp.json`；`strict_mcp_config=False`（默认）才不忽略项目/插件 MCP（对旧方案 `True` 的反转）。
  - Agents（子代理）：经 project setting source 从 `workspace/.claude/agents/` 加载；也可用 `agents` 字段编程注入，第一期以文件为准。
  - Plugins：架构以 workspace 文件管理；SDK 侧经 `plugins`（本地路径）或 settings 加载，**精确加载途径需 Probe 验证**（§11 第 5 项）。
- **非交互后端的权限自动批准（需 Probe 验证，重要）**：容器内无人应答权限 prompt，若工具调用落入 prompt 流会阻塞 Run。第一期“开放全部工具、接受被读取风险”要求所有工具调用**自动批准且不弹 prompt**。候选取值：`permission_mode="bypassPermissions"`，或 `allowed_tools` 全量 + `permission_mode="acceptEdits"`，或 `can_use_tool` 恒 `PermissionResultAllow`。注意 `allowed_tools` 只是“自动批准”不是“限制集合”（源文档约 826 行），且需要用户交互的调用仍可能触达 prompt。SDK 0.2.140 起 string prompt 已可与 `can_use_tool` 共用控制通道，但 AgentForge 产品 HITL 尚未实现；最终权限取值仍须由 Probe 验证“确不产生无人处理的阻塞式 prompt”后冻结。
- 凭证：Provider API Key、内部 Token、App ID、端口由 Node Agent 在建容器/建 Client 时注入容器环境（架构 §8），**不写入 workspace 配置文件、不在 Adapter 内解析 tenant Provider、生产禁用全局 `ANTHROPIC_API_KEY` fallback**。
- 不设置 `cli_path`、`extra_args`、业务侧 CLI fallback；不再传 `session_store` / `session_store_flush` / `load_timeout_ms`（旧 SessionStore 专属）。

## 4. Session 管理（SDK 官方只读 API）

平台以 SDK 官方 API 读取 Session，不解析私有会话文件格式：

```python
# 源文档约 245 / 293 行
list_sessions(directory=None, limit=None, offset=0, include_worktrees=True) -> list[SDKSessionInfo]
get_session_messages(session_id, directory=None, limit=None, offset=0) -> list[SessionMessage]
```

- `GET /sessions` → `list_sessions(directory="/app-data/workspace")` 投影为 `[{session_id, title, updated_at}]`；`title` 取 `SDKSessionInfo.summary`（自定义标题/自动摘要/首条 prompt），`updated_at` 取 `last_modified`（毫秒）。第一期标题用 Claude Code 默认。
- `GET /sessions/{session_id}/messages` → `get_session_messages(session_id, directory="/app-data/workspace")` 投影为 `SessionMessageView[]`：`SessionMessage.type→role`、`.uuid→id`、`.message`（raw）→ `content` 与 `tool_events`。`.message` 为 `Any`（raw 内容），其精确结构与工具事件抽取规则需用 fixture 冻结（§11 第 2 项）。
- **`directory` 语义需 Probe 验证**：`list_sessions`/`get_session_messages` 的 `directory` 是**项目工作目录**（= cwd = `/app-data/workspace`），而会话文件物理落在 `CLAUDE_CONFIG_DIR`（`/app-data/claude`）；两者的索引关系（传 workspace cwd 能否列出该项目会话、`CLAUDE_CONFIG_DIR` 如何影响检索）必须在容器内验证。两函数为同步、立即返回。
- **删除 / 重命名（第一期不做，但接口存在性说明）**：
  - `rename_session(session_id, title, directory=None)` 已在 SDK 文档确认存在（源文档约 369 行），可作为后续“重命名”能力基础。
  - `tag_session(session_id, tag, directory=None)`、`get_session_info(session_id, directory=None)` 亦已确认（源文档约 337 / 403 行）。
  - **`delete_session` 在 v0.2.152 源文档中未检索到（需 Probe 验证）**：不得臆造其存在;“Session 删除”属第一期非目标，若后续需要，须先 Probe 确认 SDK 是否提供官方删除 API，否则只能由 Node Agent 在文件层处置 `claude/`（属另一决策，不在本文承诺）。
- 权限：App 权限即 Session 权限，Runner 只服务本容器 app_id，不做 Session 级 owner 隔离（架构 §6.4）。

## 5. 会话文件持久化与 Probe #1（阻塞项）

- Claude Session 与内部状态由 Claude Code 写入 `CLAUDE_CONFIG_DIR=/app-data/claude`，对应宿主机 `/data/agent-apps/{app_id}/claude/`，以 `-v` 持久挂载；业务文件在 `cwd=/app-data/workspace`（同样持久挂载）。二者之外的 `runtime/`（HOME/TMPDIR/CACHE）与 pip/npm 依赖在容器默认可写层，重建即丢。
- 平台**不实现** SDK `SessionStore` 接口、不做 chunk/compaction、不镜像 transcript 到外部存储：`session_store` 保持 `None`，resume 完全依赖本地 `claude/`。
- **Probe #1（阻塞项）**：必须在容器内验证 **Claude 核心/Session 数据只写 `CLAUDE_CONFIG_DIR`（`claude/`）与 `workspace/`**，不写容器默认层其他位置。这是“`claude/` 不丢”承诺能否兑现的唯一验证点；若发现 Claude 还写默认层其他路径，须将该路径纳入持久挂载后方可实施。Probe #1 未过不得进入实现。

## 6. 实时消息映射（Streaming Output）

一个 Client 一个 Session，一个 output reader；文本增量只来自 `StreamEvent`。

```text
一个 ClaudeSDKClient
├─ 一个长期 AsyncIterable 输入生产者（§7）
└─ 一个 receive_response()/receive_messages() 输出消费者（禁止多 consumer 竞争同一消息流）
```

- **文本（`message` 事件）**：`include_partial_messages=True` 时产出 `StreamEvent`（源文档约 1695 行）。`StreamEvent.event` 是 **raw Claude API stream event dict**；在线文本增量取 `content_block_delta` 且 `delta.type == "text_delta"` 的 `text`。**该 raw event 的精确键路径需用 fixture 冻结**（§11 第 2 项）。按 `StreamEvent.uuid` + `session_id` + block 状态去重，为每个增量分配 AgentForge `sequence`。
- **`AssistantMessage` 只校验不重复**：完整 `AssistantMessage.TextBlock` 只用于校验/兜底，不与在线增量拼接；仅在整次运行无任何 partial 时才降级用完整文本输出一次。`ResultMessage.result` 不与增量 accumulator 拼接。
- **`ResultMessage` → `message_end`/`error`**（源文档约 179 行字段）。成功判定必须三者同时成立：

  ```text
  subtype == "success"
  is_error == False
  terminal_reason 非 aborted/error 类
  ```

  满足 → `message_end`（携带 `usage`/`model`/`stop_reason` 等 metadata），Session 不结束；否则（`error_*` subtype、`is_error`、`AssistantMessage.error`、尾部异常、缺失/非法 Result）→ `error` 安全失败结果。每个 Run 只输出一次成功、失败或中性 Stop 结果。
- **`ResultError`（0.2.140+）终态去重**：SDK 会先 yield 终态 `ResultMessage`，随后可能抛携带 `subtype`、`errors`、`result`、`api_error_status`、`terminal_reason`、`session_id` 的 `ResultError`。Adapter 从 `ResultMessage` 映射安全失败 terminal，并吞掉紧随其后的 `ResultError`，确保同一 Run 只发送一次 terminal。
- **不在收到 Result 时立即 `break` 迭代**：SDK 迭代中 `break` 提前退出会引发 asyncio cleanup 问题（源文档约 516 行）；用 flag 让 `receive_response()` 自然 drain 完，以处理结果后异常与后台任务状态。
- 其他消息类型处置（安全默认，未知类型只记录类型名、不 `assert_never`、不破坏 Runner）：

  | SDK 类型 | 本期处理 |
  |---|---|
  | `UserMessage` | 由前端输入/投影记录，不重复 SSE 回显 |
  | `SystemMessage` | subtype 白名单；未知不透传 data |
  | `ToolUseBlock`/`ToolResultBlock` | 映射为 `agent_thought`，关联 `tool_use_id`（第一期全量工具，含 Bash/MCP/子代理产生的工具事件） |
  | `ThinkingBlock` | 第一期可不展示（后续 reasoning_chunk） |
  | `RateLimitEvent` | 记录/后续 agent_log；`rejected` 不单独制造 terminal |
  | `TaskStarted/Progress/Updated/Notification` | 第一期开放子代理，工具事件映射见上；细粒度 task 事件后续 agent_log |
  | 未知类型 | 安全记录类型名，跳过 |

- 当前传输按接口契约 §3 分成两个请求：`POST .../messages` 只返回 JSON ACK，独立 `GET .../events` 承载 Session 级 SSE（`message_accepted`/`message`/`agent_thought`/`message_end`/`error`/`system`）。Agent Runner 产出后由 Node Agent、Console API 转发；浏览器断开不 interrupt，服务端不 replay 已错过事件。前端当前重连只重新订阅，并不会自动调用 §4 只读 API 补取历史，因此“重连靠历史恢复”仍是目标态。

## 7. Streaming Input 与 Stop

- 每个 Session 在 Runner 内一个内存 `asyncio.Queue`，消息与 Stop 按到达顺序入队，**单 writer 串行**驱动 SDK：普通消息经 `query()` / 长期 `AsyncIterable` 输入生产者转为 SDK user frame；支持 mid-turn 输入注入当前 Run（多条 mid-turn 消息可共享同一 `run_id`）。Queue 不持久化，容器崩溃时未处理输入丢失（第一期接受）。
- 输入生产者必须捕获全部异常，避免 SDK 仅记 debug 日志后 Session 卡死。
- **Stop = `interrupt()` + drain**（源文档约 465 / 603-644 行）：`interrupt()` 发送停止信号但**不清空消息缓冲**——被中断 Run 已产出的消息（含其 `ResultMessage`）仍在流中，必须用 `receive_response()` drain 完再处理下一条 `query()`；否则新 query 后只调用一次 `receive_response()` 会读到被中断 Run 的消息而非新响应。被中断 Run 的 `ResultMessage.terminal_reason` 为 `aborted_streaming` 或 `aborted_tools`，映射为中性 Stop（接口契约中 `error`，`status=499`/`agent_stopped`）。Stop 后 Session 保留可继续。
- 若容器内 Probe 显示 Streaming Input 与 0.2.152/runtime 组合无法稳定双向运行，Adapter 内部可降级为 Result 边界串行 `query()`；**不得改变对外 SSE/HTTP 语义与前端契约**。

## 8. 配置热更新与 Client 重建

- **不主动重启现有 Client**。配置更新即改 workspace 内文件（CLAUDE.md、`.claude/*`、`.mcp.json`、Skills、Agents、Commands、Plugins）+ 平台注入凭证。
- 当前 `SessionRegistry` 已能计算 Actor 空闲时长并关闭指定 Session，但尚未接入“空闲 5 分钟自动 `disconnect()`”的周期 sweep；前端也没有已接线的主动 `close` surface。因此现阶段不能依赖这两种动作触发配置热更新。
- App 容器空闲 30 分钟停删由配置与运行时设计承载，实际目标环境行为仍受发布门禁约束。发生 Client/容器重建时，运行时重新加载 workspace 配置、注入凭证，并用同一个平台 `session_id` 执行 SDK `resume`。配置保存后的即时生效由当前容器 refresh/recreate 链负责；自动空闲回收仍是后续目标。

## 9. 受控运行环境

- 容器**非 root**，drop ALL capabilities、no-new-privileges、不挂 Docker Socket（架构 §9）。
- 独立 `HOME=/app-data/runtime/home`、`TMPDIR=/app-data/runtime/tmp`、`XDG_CACHE_HOME=/app-data/runtime/cache`，均在容器**默认可写层**（不持久，重建即丢）。
- **无个人 `~/.claude`**：容器不继承开发者本地 Claude 配置/OAuth token/默认模型/本地代理变量。
- `CLAUDE_CONFIG_DIR=/app-data/claude`（持久挂载），**取代旧方案将其指向临时目录（`/tmp`，重启即丢）的做法**——这是“`claude/` 不丢”的落点，与 Probe #1 强绑定。
- pip/npm/PATH/cache 指向可控位置（架构 §9），保证 Bash 安装的依赖可执行；系统级依赖由基础镜像预装（Python 3.12+uv/pip、Node.js 22+npm/pnpm、Git、ripgrep、jq、gcc/g++/make、Claude Code runtime）。
- 说明：`env` 叠加继承环境而非白名单，`cwd` 非安全沙箱；第一期开放 Bash 与任意执行、API Key 注入容器，**显式接受被 Bash/MCP/插件读取或外传的风险**（架构 §17）。真正的隔离由容器 + 本地目录挂载 + 默认层限容 + 网络层限定提供，不由 SDK Options 提供。

## 10. Contract Probe 矩阵（实施前，容器内执行）

所有 Probe 在 App 容器镜像内跑真实 0.2.152 wheel + bundled runtime，不得用 mock 替代。

| # | Probe | 通过标准 | 级别 |
|---|---|---|---|
| 1 | **claude/ 唯一写入点** | Claude 核心/Session 只写 `CLAUDE_CONFIG_DIR`(claude/) 与 workspace/，默认层无其他写入 | **阻塞** |
| 2 | Wheel 与 runtime 版本 | 0.2.152 wheel 可运行；bundled runtime 2.1.259 可观测（`get_server_info()`/init 信息，暴露方式待验） | 阻塞 |
| 3 | 全量工具可见 | init/system 信息证明 Read/Write/Edit/Grep/Glob/Bash/WebSearch/MCP/Agents/Skills/Plugins 均加载 | P0 |
| 4 | 权限不阻塞 | 选定的自动批准策略下工具调用不产生阻塞式 prompt（§3） | P0 |
| 5 | Session 只读 API | 新建 Session 后 `list_sessions(directory=workspace)`、`get_session_messages` 可返回；`directory` 与 `CLAUDE_CONFIG_DIR` 索引关系确认 | P0 |
| 6 | 重建 resume | 容器删除重建、挂载原 `claude/` 后 `resume` 原 Session 可续 | P0 |
| 7 | setting_sources 生效 | `["project","local","user"]` 实际加载 `workspace/.claude`、`CLAUDE.md`、`.mcp.json` | P0 |
| 8 | Plugins/MCP/Agents/Skills | 四者可加载且可用；确认 Plugins 精确加载途径（`plugins` vs settings） | P0 |
| 9 | Bash 依赖可执行 | Bash 及装到默认层的 pip/npm 依赖可执行，PATH/cache 指向可控位置 | P0 |
| 10 | Message shape fixture | `StreamEvent.event` text_delta 键路径、`ResultMessage` 判定字段、`ResultError` 字段与单 terminal 去重、`get_session_messages().message` 结构、工具事件抽取有 fixture | P0 |
| 11 | Stop drain | `interrupt()` 后 `receive_response()` drain 到 `ResultMessage`（terminal_reason=aborted_*），新消息可继续 | P0 |
| 12 | 断开无残留 | `disconnect()` / 容器停止后无残留 Claude 子进程 | P0 |
| 13 | 受控环境 | 无个人 HOME/全局 secret；`cwd`/`CLAUDE_CONFIG_DIR`/`HOME`/`TMPDIR`/`XDG_CACHE_HOME` 生效；注入的 Provider key 生效、无全局 fallback | P0 |
| 14 | 非 root 运行 | 非 root、非只读 rootfs 下 Claude 正常运行 | P1 |
| 15 | 限额可观测 | 默认层写满上限、OOM/PID 限制下的失败可观测 | P1 |
| 16 | `delete_session` 存在性 | 确认 v0.2.152 是否提供官方删除 Session API（当前源文档未检索到）；仅为后续能力探明，不阻塞第一期 | P2 |

**历史构建阻塞已解除**：旧 Dockerfile 曾引用仓库中缺失的 `dify-agent/`；当前 `api/Dockerfile` 已提供独立 `agent-runner` target，并从 `api/pyproject.toml` 的 runner dependency group 安装依赖。容器内 Probe 仍需实际执行，但不再把缺失目录列为当前前置。

## 修改清单

| 文件 | 变更 | 原因 |
|---|---|---|
| `api/pyproject.toml` | 保持 `claude-agent-sdk==0.2.152` 精确 pin，补注 bundled runtime 2.1.259 | 禁止范围版本 |
| `api/uv.lock` | 锁定 transitive 与 runtime 产物并提交 | 复现构建 |
| `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py`（新） | 唯一可 import `claude_agent_sdk` 的容器内 adapter：Options 构造、Streaming I/O、消息映射、Stop、Session 只读 API | 集中 SDK 依赖 |
| `api/core/agent_sdk/worker.py` | 重构为容器内 Agent Runner（Queue/SSE/Client 生命周期），不访问 PG/Redis | 运行进程改为容器内 |
| `api/core/agent_sdk/adapters/dify_session_store.py` | 废弃（不再传 `session_store`） | 改本地会话文件 |
| `api/core/agent_sdk/adapters/redis_session_streams.py` | 废弃 | 改容器内 Queue + SSE |
| `api/core/agent_sdk/adapters/sqlalchemy_agent_session_repository.py` | 废弃 | 改 App→Node 绑定，无跨 Worker fencing |
| `api/core/agent_sdk/adapters/dify_credential_resolver.py` | 废弃 | 凭证改 Node Agent 注入容器环境 |
| `api/tests/integration_tests/agent_sdk/test_sdk_contract_probe.py` | 扩充为容器内 Probe 矩阵（§10） | 真实容器验证 |
| `api/Dockerfile` | 独立 `agent-runner` target 与 runner dependency group 已落地；继续按 Probe 冻结 wheel/runtime 行为 | 镜像构建链已不依赖旧 `dify-agent/` |

> 废弃模块按架构 §16.1 保留分支历史、清理阶段统一处理，不在本文回滚。

## 配置变更

集成层不新增业务环境变量；以下为 Node Agent 注入容器的运行时环境（架构 §5/§8）：

```text
CLAUDE_CONFIG_DIR=/app-data/claude          # 持久，Session 落点（取代旧 /tmp）
HOME=/app-data/runtime/home                 # 默认层，重建即丢
TMPDIR=/app-data/runtime/tmp                # 默认层
XDG_CACHE_HOME=/app-data/runtime/cache      # 默认层
ANTHROPIC_API_KEY / 内部 Token / App ID / 端口   # Node Agent 注入，不写 workspace，生产禁用全局 fallback
```

超时与 Stop 相关（经 `options.env` 传给 CLI 子进程，精确变量名与默认值需 Probe 冻结，禁止无限 retry watchdog）：

```text
API_TIMEOUT_MS≈120000
CLAUDE_CODE_MAX_RETRIES=2
```

不再使用：`session_store`、`session_store_flush`、`load_timeout_ms`、`setting_sources=[]`、`strict_mcp_config=True`、`cli_path`、`extra_args`。

## 验证方式

- 单元测试：以 fake query/message iterator 驱动 adapter，覆盖 text_delta 去重与 sequence、AssistantMessage 只校验、ResultMessage 成功/失败/中性 Stop 三分支、紧随失败 Result 的 `ResultError` 不重复发 terminal、未知消息安全跳过。
- 消息 shape 测试：用 custom/fake Transport + fixture 固定 `StreamEvent.event`、`ResultMessage`、`get_session_messages().message` 结构。
- 容器内 contract tests：真实 0.2.152 wheel + bundled runtime 2.1.259 跑 §10 全部 Probe；Probe #1 与当前 `agent-runner` 镜像构建链优先。
- 集成测试：注入 Provider key/无全局 fallback、`CLAUDE_CONFIG_DIR`/HOME 隔离、`resume`、Stop drain、`disconnect` 无残留子进程。
- **不得把真实 SDK/容器 Probe 替换成 mock。** 文档中所有“需 Probe 验证”项在对应 Probe 通过前不得当作既定事实写进实现。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| Claude 写默认层其他路径（Probe #1 不过） | `claude/` 承诺失效，重建丢会话 | Probe #1 阻塞；若发现则把该路径纳入持久挂载 |
| 历史 `dify-agent/` 构建依赖 | 旧 Dockerfile 方案无法构建 | 当前已由独立 `agent-runner` target 取代；保留为历史风险，不再阻塞 |
| bundled runtime 2.1.259 暴露方式未知 | 版本不可观测 | Probe #2 确认暴露途径后冻结 |
| 非交互后端权限 prompt 阻塞 | Run 挂死 | Probe #4 冻结自动批准策略（bypass/allowed+acceptEdits/can_use_tool 恒 allow） |
| `directory` 与 `CLAUDE_CONFIG_DIR` 索引关系不明 | list/get 拿不到会话 | Probe #5 验证并冻结调用参数 |
| raw `StreamEvent`/`ResultMessage` shape 漂移 | 文本/结果解析错 | 固定版本 + fixture + adapter 隔离 |
| `delete_session` 未确认存在 | 后续删除能力落空 | 不臆造；Probe #16 探明官方 API，否则走文件层另议 |
| Streaming Input 双向不稳 | Session 卡住 | adapter 内降级为 Result 边界串行 `query()`，不改对外契约 |
| API Key 注入容器被读取 | 凭证外泄 | 第一期显式接受（架构 §17），靠容器/网络层与后续安全阶段处理 |
| SDK 升级引入新消息类型 | 未知分支破坏 Runner | 安全未知分支、只记类型名、版本升级回归 |
