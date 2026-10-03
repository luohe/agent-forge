# Claude Agent SDK Client 迁移 — 后端 TRD

> 状态: 已完成 | 日期: 2026-09-07 | 完成口径: 后端主体已交付；2026-08-30 有绑定 commit 的本地核心 E2E 历史证据。旧链已于 2026-09-03 删除；目标环境发布门禁、主聊天 app-runtime 接入及本文明确标出的目标态缺口仍未完成。

> 本文按 **App 容器运行时**方向维护。阅读时必须区分：标为“当前态”的内容是当前代码事实；标为“目标态”的内容仍待实现，不得作为现有能力；旧对象存储 SessionStore、Redis Streams 与全局 Agent Worker 只用于历史追溯，不是当前或目标运行链路。

## 关联文档

- 架构设计: [App 容器运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- 设计压测: [App 容器运行时压测](./claude-agent-sdk-client-migration-app-runtime-pressure-test.md)
- 术语: [CONTEXT](./CONTEXT.md)
- 接口契约: [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)
- 数据 TRD: [数据与存储](./claude-agent-sdk-client-migration-data.md)
- 集成 TRD: [SDK 与外部集成](./claude-agent-sdk-client-migration-integration.md)
- 基础设施 TRD: [基础设施](./claude-agent-sdk-client-migration-infra.md)
- 前端 TRD: [前端](./claude-agent-sdk-client-migration-frontend.md)

## 概述

本文件定义 Agent Console **Preview** 的 Python 后端运行路径。运行单元是 **App**：一个 App 初始化时绑定一台 Node，其后所有 Session 都路由到该节点上运行的独立容器；容器内每个 Session 独占一个 `ClaudeSDKClient`，会话事实由 Claude Code 的本地会话文件承载，平台通过 SDK 只读 Session API 投影为前端视图。

后端跨越三段链路，本文覆盖其中的 Python 应用逻辑：

```text
浏览器 ↔ Console API        # Preview surface（Controller/Service，gevent WSGI）
Console API ↔ Node Agent    # 控制面到节点的内网 HTTP 客户端（gevent 流式代理）
Node Agent ↔ Agent Runner   # Node Agent（宿主机 systemd, asyncio）→ 容器内 Runner（asyncio :8080）
```

职责边界（避免与兄弟 TRD 重复）：

- **接口字段**一律引用 [05 接口契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)，本文不复制 Payload/Response 字段定义。
- **表结构、Redis key、迁移、配额阈值**见 [data TRD](./claude-agent-sdk-client-migration-data.md)。
- **SDK 构造、消息映射矩阵、Session 只读 API、Probe 矩阵**见 [integration TRD](./claude-agent-sdk-client-migration-integration.md)。
- **节点拓扑、systemd、容器规格、挂载、镜像、网络安全**见 [infra TRD](./claude-agent-sdk-client-migration-infra.md)。

本期只做 Preview；不迁移 Console Build/Debug、app-id Chat、Service API，不复用旧 `chat-messages`。

### 当前态 / 目标态 / 历史边界

- **当前态**：消息注入是 `POST .../messages` 返回 JSON ACK；实时事件由独立长连接 `GET .../events` 提供。Runner 内每个 Session 由一个 `SessionActor` 持有单 output reader、按到达顺序消费命令，并将事件广播给多个 subscriber。
- **当前态**：平台不保存 `session_id ↔ sdk_session_id` 双 ID 映射。平台创建的 `session_id` 同时作为 SDK `session_id`；Runner 重启后若本地会话存在，就以同一值直接 `resume`。
- **当前缺口**：配置保存触发 recreate 时 `generation` 没有递增；`idle_sessions()` 只有识别能力，尚未接入定时 sweep；上传请求携带的 `files[]` 尚未转换并注入 SDK runtime 文本。
- **当前权限态**：runtime 使用 `bypassPermissions`，并将同一工具集合同时传给 `tools` 与 `allowed_tools`；不存在工具审批保障。
- **目标态**：补齐 generation 递增、idle sweep 调度和文件引用注入；HITL 另行拆分模型可见工具、自动批准子集和禁止集合，并保持 POST ACK / GET events 与 SessionActor 并发模型不变。
- **历史**：全局 Agent Worker、对象存储 SessionStore、Redis Wakeup/Input/Event Streams 与跨 Worker fencing 已退出当前架构；相关代码与旧 chat 端点已于 2026-09-03 删除。

## 模块结构

以下为实现结构说明，以当前代码为准；命名沿用现有 `api/core/agent_sdk/` 与 `api/entrypoints/` 约定。

```text
api/
├── controllers/console/agent/
│   └── preview_sessions.py              # 新增：Preview surface（新建/发消息 SSE/Stop/list/get/上传）
│                                        # 不复用 chat.py（旧 chat-messages + Redis Streams）
├── services/
│   ├── agent_app_instance_service.py    # 新增：AppInstance 生命周期编排 + 状态机
│   ├── agent_node_scheduler.py          # 新增：选节点（nodes 表 + Redis 资源水位）
│   └── agent_roster_service.py          # 复用：resolve_runtime_app（tenant+agent_id → App）
├── core/agent_sdk/
│   ├── application/                     # 与运行时后端无关的应用逻辑与端口（Pydantic v2 DTO）
│   │   ├── app_runtime.py               # 新增：AppRuntime 端口 + RuntimeRef/RuntimeStatus
│   │   ├── contracts.py                 # 重写：命令/事件/DTO（SessionMessageView、SSE 事件模型）
│   │   ├── ports.py                     # 重写：端口协议
│   │   └── runner/                      # 容器内 Runner 的应用逻辑（不依赖 PG/Redis/Flask）
│   │       ├── session_actor.py         # 单 Session：Client + 输入 Queue + 单 output reader 状态机
│   │       ├── session_registry.py      # app 内 session_id → SessionActor
│   │       ├── sse_events.py            # 构造 message_accepted/message/agent_thought/message_end/error
│   │       └── message_projection.py    # list_sessions/get_session_messages → SessionMessageView
│   ├── adapters/
│   │   ├── claude_agent_sdk_runtime.py  # 唯一允许 import claude_agent_sdk 的模块（容器内）
│   │   ├── docker_app_runtime.py        # 新增：DockerAppRuntime 实现 AppRuntime 端口
│   │   └── node_agent_client.py         # 新增：控制面 → Node Agent 内网 HTTP 网关（gevent 流式）
│   ├── node/                            # Node Agent（宿主机侧）应用逻辑
│   │   ├── http_surface.py              # 内网 HTTP：/nodes/apps/{app_id}/...（asyncio）
│   │   ├── container_manager.py         # 容器生命周期 + 按 app_id 的 asyncio.Lock
│   │   ├── local_file_store.py          # 直读写宿主机目录 + 防穿越/符号链接 + 维护模式
│   │   ├── runner_proxy.py              # 到容器 Runner 的 SSE/上传流式转发
│   │   └── heartbeat.py                 # 心跳注册 + 资源水位上报
│   └── exceptions.py                    # 重写：领域异常（含 app_instance_unavailable 等）
└── entrypoints/
    ├── agent_node.py                    # 新增：Node Agent composition root（宿主机 systemd）
    └── agent_runner.py                  # 新增：容器内 Runner composition root（:8080）
```

旧文件（`worker.py`、`adapter.py`、`event_translator.py`、`adapters/{dify_session_store,redis_session_streams,sqlalchemy_agent_session_repository,dify_credential_resolver}.py`）与旧 `controllers/console/agent/chat.py` 的 Redis Streams 路径已于 2026-09-03 删除；这是历史处置结果，不代表主聊天生产入口已接入新链。

## 核心设计

### 1. Console API — Preview surface（Controller 层）

薄适配层：解析/校验 → 调用 Service → 序列化。路由前缀与方法见 [05 §3](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)（`/console/api/agent/{agent_id}/preview/sessions...`），本文只描述后端行为：

- 全部端点走现有 Console 鉴权装饰器（`setup_required`/`login_required`/`account_initialization_required`/`with_current_user`），登录态、tenant、Agent、App 归属不匹配统一 404（复用 `resolve_runtime_app` 的 owner chain 解析）。
- 请求/响应用 **Pydantic v2** model（`model_validate` 解析、`model_dump` 序列化），领域异常在 controller 边界翻译为 HTTP 码；错误码集合见 05 §3.3（`app_instance_unavailable`/`app_instance_maintenance`/`session_incompatible`/`access_revoked`）。
- **发送消息（当前态）**：`text` UTF-8 ≤ 65536（超限 413）、空文本且无文件 422；`POST .../messages` 只完成注入并返回 `{ accepted: true }` JSON ACK，不在该响应上承载 SSE。
- **事件订阅（当前态）**：浏览器另行建立 `GET .../events`；Console API 以 gevent `stream_with_context` 透传 Node Agent / Runner 的 session 级 `text/event-stream`。该连接覆盖后续所有 Run 与 system notice，多个订阅者各自收到广播；服务端不提供事件 replay。
- **会话标识（当前态）**：没有 SSE 旁路回填，也没有 `session_id↔sdk_session_id` 持久映射。平台 `session_id` 直接用于 SDK create/resume。
- **Stop / list / get / 文件上传**为普通请求，交由 Service，超时按第 4 节。

### 2. 控制面服务（Service 层）

`AgentAppInstanceService` 是 Preview 的用例编排入口，封装事务边界，不含传输细节：

**路由解析（每次请求前置）**

```text
agent_id + tenant_id --resolve_runtime_app--> App(app_id)   # owner chain 校验，失败 404
app_id --查 agent_app_instances--> AppInstance(node_id, status, generation)
node_id --查 nodes 表 + Redis 在线/水位--> Node.internal_url
状态不可服务（unavailable/离线/deleting）--> 409 app_instance_unavailable
状态 maintenance --> 409 app_instance_maintenance
```

**AppInstance 状态机**（表结构见 data TRD；本文定义迁移语义）

```text
                    创建(选节点, 写 initializing)
                            │
                            ▼
                     ┌─────────────┐  自检失败: 回滚目录+删记录(创建失败)
                     │ initializing │──────────────────────────────┐
                     └──────┬───────┘                               ▼
              自检通过(停并删自检容器)                            (无记录)
                            │
                            ▼
   请求到达,重建容器   ┌────────┐   容器空闲 30min(停并删容器,留目录)
        ┌────────────▶│ running │──────────────┐
        │             └───┬─────┘               ▼
   ┌────────┐            │  超配额>12GB     ┌─────────┐  请求到达,冷启动重建
   │ stopped │◀──────────┘  (受限维护容器)  │ stopped │──────────▶ running
   └────────┘                   │           └─────────┘
        ▲                       ▼
        │                 ┌─────────────┐  降到<10GB 恢复
   ┌────────┐             │ maintenance │──────────────▶ ready/running
   │  ready  │            └─────────────┘
   └────────┘
        │  节点心跳连续丢失(约30s)/目录损坏
        ▼
  ┌─────────────┐  节点恢复+请求(校验目录后重建)
  │ unavailable │──────────────────────────────▶ running
  └─────────────┘

  任意状态 --App删除--> deleting --(删容器+/data/agent-apps/{app_id}+记录+Redis)--> 终止
```

- `ready` = 目录就绪、自检通过、当前无运行容器；`running` = 有活跃容器；两者对前端均“可发消息”，差异仅在是否触发冷启动。
- **generation**：当前条件 UPDATE 已用 generation 过滤迟到回写，但配置保存的 `refresh_config` / recreate 路径仍沿用原 generation，**没有在重建前自增**。目标态是在每次容器代次变更前原子递增，再以新 generation 回写；在此补齐前不得宣称 recreate 已具备完整代次 fencing。
- **创建编排**：选节点 → 写 `AppInstance(initializing, node_id)` → 调 Node Agent 建目录并做一次自检（Runner /health、`claude-agent-sdk` 可导入、cwd/CLAUDE_CONFIG_DIR 可写、Runtime 可初始化）→ 通过则 `ready`（自检容器停删）；失败回滚目录与记录。
- **删除编排**：`deleting` → 调 Node Agent 删容器与 `/data/agent-apps/{app_id}` → 删 `agent_app_instances` 记录并清理 Redis 易变状态；随 App/tenant 删除流程触发（清理任务扩展见 data TRD 修改清单）。
- **写事务显式且有界**：状态跃迁与 generation 递增在关系表内完成；对 Node Agent 的外部 I/O 不在打开的事务内进行（先提交状态，再发内网请求，回写结果时带 generation 条件）。

`AgentNodeScheduler.pick_node()`：从 `nodes` 表取 `online` 节点，结合 Redis 上报的磁盘剩余、活跃 App 数、CPU/内存水位综合打分选择；剩余空间低于总量 10% 或低于 20 GB 的节点进入保护状态不参与分配（阈值见 data/infra）。绑定后不因负载变化迁移。Redis 丢失时按“节点待重新心跳”降级，仅调度已重新心跳的节点。当前创建路径仍使用 `PgNodeScheduler`（按 `updated_at` 取最近一台在线 node），与本段不符，见 [多 node 调度缺陷](../11-系统缺陷/agent-node-scheduler-picks-latest-node.md)。

### 3. Console API → Node Agent 内网 HTTP 客户端（网关）

`NodeAgentClient` 封装到 Node Agent 的出站协议（05 §4 端点），运行在 Console API 的 gevent WSGI 内：

- **SSE 流式代理**：以同步流式 HTTP（gevent monkeypatch 下协程化，逐块 `iter_content`/`iter_lines`）读取 Node Agent 返回的 `text/event-stream`，`yield` 给浏览器；中间层不建立或持久化 `sdk_session_id` 映射，事件中的同名字段仅随流用于诊断。
- **文件上传代理**：流式转发 multipart 到 `POST /nodes/apps/{app_id}/files`，不经 Dify Storage/OSS。
- **无应用层认证**：内网仅传已校验的最小上下文（app_id、session_id 等），靠网络层限定仅控制面 IP 可达 Node Agent 端口（见 infra）。
- **节点不可用**：连接失败/节点离线/维护映射为领域异常，controller 翻译为 409 `app_instance_unavailable` / `app_instance_maintenance`，前端提示重试，不缓存、不排队、不转存。

### 4. 请求超时

| 场景 | 超时 |
|---|---|
| 普通状态/Session API（Stop、list、get、创建记录） | 30s |
| 容器创建/启动（provision/ensure 重建） | 2min |
| 文件上传 | 5min |
| SSE | 无总时长限制；连接/读超时靠 15s `: ping` 心跳兜断 |

超时值经 `configs.dify_config` 读取（见配置变更），三段链路各层取一致语义。

### 5. Node Agent（宿主机 systemd，`entrypoints/agent_node.py`）

与现有 `agent_worker` 同构：代码在 `api/` 工程、共享 contracts 与领域代码，独立 entrypoint，asyncio 事件循环。差异在于它是**宿主机 systemd** 服务（持 Docker Socket + 宿主机目录），部署在不跑 Console API 的专用 App 节点（安全边界见 infra §节点拓扑）。**不重做 RBAC**，只做路径与容器归属校验。

- **内网 HTTP surface**（05 §4）：`ensure`/`sessions/*`/`files` 等；`sessions/*` 代理到容器 Runner 并原样透传 SSE，`files` 直接落宿主机目录。建议 HTTP server 用 asyncio 原生栈（如 aiohttp）；Docker 操作用异步 Docker 客户端或 `run_in_executor` 包裹 docker-py（实现细节，最终以代码为准）。
- **容器生命周期**（经 AppRuntime，见第 7 节）：创建/自检/启停/删除；容器按 `label=agentforge-app`、`app_id` 归属打标；**按 app_id 加 `asyncio.Lock`**，进入临界区后再查 Docker label，保证“一个 App 一个容器”，避免并发重复创建。启动后做 Runner `/health` 自检；连续 3 次（Docker healthcheck 每 30s）失败标记 unhealthy，不自动重启，下次请求重建。
- **文件读写（不经 Runner）**：直读写宿主机 `/data/agent-apps/{app_id}/{workspace,claude}`，因此**维护模式（无运行容器）下文件浏览/下载/删除仍可用**。校验路径必须落在该 App 目录内，**拒绝路径穿越与符号链接逃逸**（解析真实路径后再判定归属）。上传写 `workspace/uploads/{安全原文件名}`，重名追加 `-v1`/`-v2`，权限 0755。当前 Console 上传 surface 一次只接收一个文件并整文件读入内存；代码没有实现历史方案中的“单文件 ≤ 10 MB、单次 ≤ 10 个”后端门禁。文件 API 与 Claude 并发修改按最后写入生效，不做锁与冲突检测。
- **固定 UID + chown**：创建目录后 `chown` 到与容器内非 root 用户对齐的固定 UID，保证挂载卷容器内可写（G-9）。
- **心跳注册**：启动向控制面注册 `internal_url`（写 `nodes` 表），每 10s 上报心跳与资源水位到 Redis；控制面连续 3 次丢失（约 30s）判定不可用。
- **重启恢复**：扫描 `label=agentforge-app` 容器全部删除并保留目录，清理端口与失效 Bearer Token，按请求重建；不依赖任何持久化的内存状态。

### 6. Agent Runner（容器内，`entrypoints/agent_runner.py`）

由旧全局 Agent Worker 重构而来，运行在 App 容器内，**不访问 PostgreSQL/Redis**；只依赖注入的环境变量、`workspace/`+`claude/` 目录与 SDK adapter。容器内 HTTP :8080，随机绑定宿主 127.0.0.1，per-container 随机 Bearer Token，只服务本容器 app_id（端点见 05 §5）。

- **每 Session 一个 `ClaudeSDKClient`**：一个 Client 对应一个 transport、一个子进程、一份 resume 上下文；同一 App 容器内多个 Session 可并行，共享 workspace 与 claude 目录。Client/Run 状态仅存 Runner 内存，容器重启后按请求重建、崩溃时未完成 Run 视为中断。
- **输入 Queue + FIFO writer（当前态）**：每个 Session 一个内存 `asyncio.Queue`，消息与 Stop 按到达顺序由单 writer 消费；消息可在前一 Run 未结束时立即注入 SDK。每条消息分配独立 `run_id`，输出按 pending Run FIFO 头归属，不是“多条消息进入同一 Run”。Queue 不持久化。
- **单 output reader + multi-subscriber（当前态）**：一个 Client 的 `receive_messages()` 只允许一个长期 reader；每次 `events()` 注册独立订阅队列，Actor 将事件 fan-out 给所有 subscriber，避免多个 SSE 连接竞争同一队列。
- **Stop drain**：收到 Stop 记录当前输出水位 → `interrupt()` → 立即停止向前端展示后续文本 → 后端继续读并丢弃旧缓冲直到该 Run 的 `ResultMessage` → 映射为中性 `error(status=499, code=agent_stopped)`；Session 保留可继续。
- **5 分钟 idle disconnect（目标态，当前未调度）**：Actor 暴露 `idle_seconds`，Registry 可用 `idle_sessions(threshold)` 找出空闲 Session，但 Runner 当前没有周期任务调用并关闭这些 Actor。后续接入 sweep 后，下次请求以同一平台 `session_id` 直接 resume。
- **SSE 事件（当前态）**：`message_accepted`/`message`/`agent_thought`/`message_end`/`error`/`system`；每 15s `: ping`。独立 `GET .../events` 是 session 级广播流；浏览器断开不 interrupt，服务端不 replay 已错过事件。
- **只读投影**：`list_sessions` 与 `get_session_messages` 经 SDK API 读取；平台不解析 Claude 私有会话文件格式。当前平台 `session_id` 与 SDK Session ID 是同一个值，不维护双 ID 映射。
- **close**：`disconnect` Client，不删文件。

### 7. 运行时后端抽象 AppRuntime

业务代码不直接调用 Docker SDK，统一经端口（架构 §15）：

```text
AppRuntime（api/core/agent_sdk/application/app_runtime.py）
- ensure_instance(app_id, node_id, data_path) -> RuntimeRef
- start(runtime_id) -> None
- stop(runtime_id) -> None
- inspect(runtime_id) -> RuntimeStatus
- destroy(runtime_id) -> None
```

- 第一期实现 `DockerAppRuntime`（`adapters/docker_app_runtime.py`），封装镜像、挂载、资源限制、label、随机端口与 Bearer Token 注入（容器规格见 infra）。
- AppInstance 只保存通用 `runtime_backend`、`runtime_id`，不把 Docker 专属字段（如 container_id 细节）当业务契约。
- 后续可实现 `OpenSandboxAppRuntime` 替换，保持 App→Node 绑定、目录布局、Session 路由与前端契约不变。

### 8. 唯一 SDK import 约束

生产代码中**只有 `adapters/claude_agent_sdk_runtime.py` 允许 `import claude_agent_sdk`**；其余模块只能经该 adapter 暴露的受控接口交互，不得直接引用 SDK 类型，也不得把 SDK 原始 dataclass 透传到 Controller/Service/前端。该约束与 integration §1 一致，建议以单元测试（import 扫描）固化。凭证（Provider Key、内部 Token、端口）由 Node Agent 在创建容器/构造 Client 时注入环境，不写入 workspace 配置文件、不落库。

## 修改清单

| 文件/目录 | 变更 | 原因 |
|---|---|---|
| `api/controllers/console/agent/preview_sessions.py` | 新增 | Preview surface（新建/发消息 SSE/Stop/list/get/上传），不复用 chat-messages |
| `api/controllers/console/__init__.py` | 注册新 controller | 挂载 preview 路由 |
| `api/services/agent_app_instance_service.py` | 新增 | AppInstance 生命周期编排 + 状态机 + 路由解析 |
| `api/services/agent_node_scheduler.py` | 新增 | 选节点（nodes 表 + Redis 资源水位） |
| `api/services/agent_roster_service.py` | 复用/微调 | `resolve_runtime_app` 提供 tenant+agent_id→App owner chain |
| `api/core/agent_sdk/application/app_runtime.py` | 新增 | AppRuntime 端口 + RuntimeRef/RuntimeStatus |
| `api/core/agent_sdk/application/contracts.py` | 重写 | 命令/事件/DTO（SSE 事件、SessionMessageView 投影模型） |
| `api/core/agent_sdk/application/ports.py` | 重写 | 端口协议 |
| `api/core/agent_sdk/application/runner/*` | 新增 | 容器内 SessionActor/registry/sse_events/message_projection |
| `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py` | 新增（收敛旧 adapter 语义） | 唯一 SDK import；容器内 Client 生命周期 |
| `api/core/agent_sdk/adapters/docker_app_runtime.py` | 新增 | DockerAppRuntime 实现 |
| `api/core/agent_sdk/adapters/node_agent_client.py` | 新增 | 控制面→Node Agent gevent 流式网关 |
| `api/core/agent_sdk/node/*` | 新增 | Node Agent HTTP surface/容器管理/文件/代理/心跳 |
| `api/core/agent_sdk/exceptions.py` | 重写 | 领域异常（app_instance_unavailable/maintenance/session_incompatible 等） |
| `api/entrypoints/agent_node.py` | 新增 | Node Agent composition root（宿主机 systemd） |
| `api/entrypoints/agent_runner.py` | 新增 | 容器内 Runner composition root（:8080） |
| `api/core/agent_sdk/{worker,adapter,event_translator}.py`、旧 `adapters/*` | 已删除（2026-09-03） | 旧对象存储/Redis Streams/CAS 方向退出活代码 |
| `api/controllers/console/agent/chat.py` | 旧端点已删除（2026-09-03） | 旧 chat-messages 路径退出；主聊天新入口仍待另行接入 |

> ORM 模型（`agent_app_instances`、`nodes`、可选 session 映射）、migration、Redis key builder 的新增归属 data TRD 修改清单，本文只引用。

## 配置变更

配置必须按当前接线与目标项分开理解；只有标为“当前已接线”的键可作为部署环境变量依赖：

| 配置/常量 | 当前值 | 当前状态 |
|---|---:|---|
| `AGENT_APP_CONTAINER_IDLE_SECONDS` | 1800 | 配置模型已定义；自动停删仍缺少完整调度/目标环境验证。 |
| `AGENT_NODE_HEARTBEAT_INTERVAL_SECONDS` | 10 | 配置模型已定义。 |
| `AGENT_APP_SOFT_QUOTA_BYTES` | 5 GB | 配置模型已定义；目录统计、拒传与 maintenance 自动切换尚未完整接线。 |
| 普通请求/创建/上传 HTTP timeout | 30s / 120s / 300s | 当前由传输实现常量控制，不存在文档旧版所列的三个 `AGENT_NODE_HTTP_TIMEOUT_*` 配置键。 |
| SSE heartbeat | 15s | 当前 Runner 默认值硬编码；不存在已接线的 `AGENT_SSE_HEARTBEAT_SECONDS`。 |
| Session idle threshold | 300s（目标值） | 不存在已接线的 `AGENT_RUNNER_SESSION_IDLE_SECONDS`，且没有周期 sweep。 |
| heartbeat stale | 30s | 当前语义由实现/TTL 承载；不存在已接线的 `AGENT_NODE_HEARTBEAT_STALE_SECONDS`。 |

Node Agent 部署配置（`AGENT_NODE_ID`、`AGENT_CONTROL_PLANE_URL`、`AGENT_NODE_INTERNAL_URL`、`AGENT_APPS_ROOT`）、容器规格、镜像、网络安全见 infra TRD；SDK 版本 pin 与受控运行环境见 integration TRD。默认值最终以实施时 `configs` 定义为准。

## 验证方式

### 后端单元测试（不依赖真实容器/SDK）

- Preview surface：tenant/Agent/App owner chain 校验（不匹配 404）、64KiB 文本上限（413）、空文本无文件（422）、错误码翻译（409/404）。
- 控制面服务：状态机跃迁与 generation 条件回写（旧 generation 迟到写入影响 0 行）；创建自检失败回滚；删除编排幂等；对 Node Agent 的 I/O 不在打开事务内。
- 调度：节点保护线（<10%/<20GB 不分配）、Redis 丢失降级、心跳 TTL 过期判定。
- NodeAgentClient：消息 POST ACK 与独立 events SSE 代理互不混用；SSE 分块透传不破坏字节流；节点不可用映射 409。当前不验证历史设计中的 `sdk_session_id` 旁路回填。
- Runner 应用逻辑：Queue 顺序与 mid-turn、单 output reader、Stop drain 到 ResultMessage 并映射 `agent_stopped`、SSE 事件唯一终态、`list/get` 投影为 `SessionMessageView`。
- 唯一 import 约束：扫描生产代码仅 `claude_agent_sdk_runtime.py` 命中 `import claude_agent_sdk`。

建议命令（以现有测试目录为准）：

```bash
uv run --project api pytest \
  api/tests/unit_tests/core/agent_sdk \
  api/tests/unit_tests/services \
  api/tests/unit_tests/controllers/console
```

配套：`make lint`、`make type-check`。

### 组件与真实验证（容器内 Probe，见架构 §18.1 / integration §10）

- **Probe #1（阻塞项）**：Claude 核心/Session 数据只写 `CLAUDE_CONFIG_DIR`（claude/）与 workspace/，不写容器默认层其他位置 —— “claude/ 不丢”承诺唯一验证点。
- Session 新建后 `list_sessions`/`get_session_messages` 可用；容器删除重建后按同一个平台 `session_id` resume；`setting_sources=[project,local,user]` 实际加载 `workspace/.claude`、`CLAUDE.md`。
- mid-turn 进入同一 SDK Session；interrupt 后 drain 与后续消息；Stop/disconnect 后无残留子进程。
- 冷启动重建后首条消息端到端；双租户隔离；节点不可用返回 409 而非挂起。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| gevent 流式代理阻塞或泄漏连接 | SSE 卡死、worker 占满 | 逐块透传 + 15s 心跳兜断；连接超时；不引入 asyncio 混用 |
| 旧容器/旧 Node Agent 进程迟到回写 | 状态错乱、幽灵输出 | 当前只有按 generation 的条件 UPDATE，而 recreate/refresh 不递增 generation，完整 fencing 尚未成立；目标态需先原子递增并测试旧代写入被拒绝 |
| 并发创建同 App 多容器 | 资源浪费、文件竞争 | 按 app_id asyncio.Lock + 进入临界区再查 Docker label |
| 节点不可用/绑定不迁移 | 该 App 暂不可用 | 409 明确提示重试；节点恢复后按需重建；第一期不自动迁移 |
| 平台 `session_id` 对应的本地 SDK 会话不存在或损坏 | 直接 resume 失败 | `get_session_info(session_id)` 先探测；存在则 resume，不存在则按同一 ID create；失败显式上报 |
| Queue/Client 仅在内存，事件无 replay | 容器崩溃丢未处理输入，断线窗口可能丢实时事件 | 第一期显式接受；已完成历史可由只读投影重新获取，但当前前端重连不会自动 hydration |
| Node Agent 持 Docker Socket ≈ 宿主 root | 控制面被攻破即宿主沦陷 | App 节点与 Console API 物理分离，内网端口仅控制面 IP 可达 |
| 路径穿越/符号链接逃逸 | 越权读写宿主机 | 解析真实路径后判定归属，拒绝越界与软链 |
| 唯一 import 约束被绕过 | SDK 细节泄漏进业务层 | import 扫描单测；SDK dataclass 不透传上层 |
| Claude 写默认层其他位置 | 重建丢数据 | Probe #1 阻塞放行；若命中则将该路径纳入持久挂载 |
