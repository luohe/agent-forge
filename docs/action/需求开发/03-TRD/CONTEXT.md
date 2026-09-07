# Claude Agent SDK Client 迁移术语

> 状态: 已完成 | 日期: 2026-09-06

> 当前术语以 [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md) 和当前代码为准。本表明确区分当前实现与历史设计：此前“对象存储 SessionStore + Redis Streams + 跨 Worker 恢复”方向，以及 App Runtime 初稿中的“双 Session ID 回填”方案，均仅作历史术语，不代表当前实现。

**App** — 产品聚合，稳定的 Agent 定义所对应的运行单元。一个 App = 一个 Docker 容器 + 一套本地文件空间。初始化时绑定一台 Node，其后所有 Session 路由到该 Node。Not to be confused with: Agent（App 的配置）、AppInstance（运行实例记录）。

**Agent** — App 的配置：模型、系统提示词、工具、Skills、MCP、Plugins 等。以 workspace 内文件 + 平台注入凭证表达；配置更新后下次 Client 重建生效。Preview 与正式运行访问同一 App、同一文件、同一容器，Preview 只是带调试上下文的访问。

**AppInstance** — App 的运行实例记录（PostgreSQL 表 `agent_app_instances`），与 App 1:1。保存 app_id、tenant_id、node_id、status、generation、container_id、local_data_path。心跳/磁盘/活跃等易变字段写 Redis，不入主表。Not to be confused with: App、Session。

**Node** — 一台运行 Node Agent 与 App 容器的机器。注册在 PostgreSQL `nodes` 表（node_id、internal_url、status），心跳与资源水位在 Redis。App 节点与控制面/DB/Redis 节点物理分离，App 节点不跑 Console API。

**Node Agent** — 每个 App 节点上的宿主机 systemd 服务（Python，代码在 api 工程，独立 entrypoint）。管理 Docker 容器生命周期、本地目录、文件读写、路由代理与心跳。持有 Docker Socket。不重做 RBAC，只做路径与容器归属校验。Not to be confused with: Agent Runner（容器内）、Agent Worker（旧全局 Worker）。

**Agent Runner** — App 容器内的 HTTP 服务（容器内 :8080，随机绑定宿主 127.0.0.1，Bearer Token）。由旧全局 Agent Worker 重构而来，管理 Session、`ClaudeSDKClient`、输入 Queue 与 SSE。不访问 PostgreSQL/Redis。Not to be confused with: Node Agent。

**Session** — 一段 Claude 会话，对应一个 `ClaudeSDKClient` 与 Claude Code 本地会话文件。同一 App 容器内多个 Session 可并行，各自独立 `session_id`/resume/interrupt。平台不解析 Claude 私有会话文件，通过 SDK Session API（list_sessions/get_session_messages）读取并投影。Not to be confused with: Run。

**session_id（当前实现）** — 平台生成的 UUID，同时直接传给 Claude Agent SDK：首次打开作为 SDK `session_id` 创建会话，本地记录已存在时以同一个值作为 `resume`。它也是路由与前端 Session 主键；当前不存在需要持久化映射的第二个 SDK Session ID。

**sdk_session_id（历史术语）** — App Runtime 初稿曾设想由 SDK 首次回传后另行回填、仅供 resume/诊断的第二个标识。当前实现已收敛为平台 `session_id` 直接用作 SDK session/resume；wire/event 中为兼容与诊断保留的 `sdk_session_id` 字段不得解释为独立平台身份或路由主键。

**Run** — Session 内从处理输入到相应 `ResultMessage` 的输出阶段。多条 mid-turn 用户消息可属同一 Run；Run 不创建 PostgreSQL 记录。

**Session 输入 Queue** — 每个 Session 在 Agent Runner 内的内存 `asyncio.Queue`，消息与 Stop 按到达顺序入队，单 writer 串行调用 `query()`/`interrupt()`，支持 mid-turn 输入。不持久化，容器崩溃时未处理输入丢失。Not to be confused with: 旧 Redis Input Stream。

**SSE 事件流** — 发送消息接口直接返回的 SSE 流：Agent Runner 输出 → Node Agent 原样转发 → Console API 原样转发 → 浏览器。首事件 `message_accepted`，随后 `message`/`agent_thought`/`message_end`/`error`，每 15 秒 `: ping`。不经 Redis、不持久化、不做断点续传。Not to be confused with: 旧 Redis Event Stream。

**generation** — AppInstance 的容器代次，每次重建容器递增，用于丢弃旧容器/旧 Node Agent 进程迟到的状态回写。Not to be confused with: 旧“跨 Worker owner fencing”语义（已取代）。

**持久目录** — 宿主机 `/data/agent-apps/{app_id}/` 下 `workspace/`（业务文件、uploads、项目级 .claude/、CLAUDE.md）与 `claude/`（Claude Code 托管 Session 与内部状态），以 `-v` 挂入容器。`runtime/` 与 pip/npm 依赖在容器默认可写层，重建即丢。Not to be confused with: 旧 Shared Session Store（对象存储）。

**Claude Agent SDK Runtime** — 基于 `claude-agent-sdk==0.2.152`（bundled Claude Code runtime 2.1.259）的容器内 Adapter，管理 Streaming Input、消息映射、Stop/interrupt、Session API 与 SDK 生命周期。生产代码只有它可 import `claude_agent_sdk`。SDK 0.2.140 起 `ClaudeSDKClient` 的 string prompt 路径可与 `can_use_tool` 共用控制通道，但 AgentForge 产品 HITL 尚未实现；0.2.140 起新增的 `ResultError` 已纳入终态错误适配。Python `mcp` 依赖仍锁在 1.29.0，不宣称已采用 MCP2。
