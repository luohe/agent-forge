# Claude Agent SDK Client 迁移 — App 容器运行时架构设计

> 状态: 已完成 | 日期: 2026-08-18 | 完成口径: 2026-09-02（架构已落地实现、核心链路本地 E2E 验证；遗留已拆独立需求，见迁移测试验收文档结论）

## 关联文档

- 前序架构（已归档）: [Session Runtime 架构设计](../99-归档/claude-agent-sdk-client-migration-session-runtime-architecture.md)
- 初版架构（已归档）: [初版迁移架构设计](../99-归档/claude-agent-sdk-client-migration-architecture.md)
- 设计压测: [App 容器运行时压测](../03-TRD/claude-agent-sdk-client-migration-app-runtime-pressure-test.md)
- 决策记录: [App 容器运行时架构决策](../10-决策记录/claude-agent-sdk-client-migration-app-runtime-decisions.md)
- 决策记录（已归档）: [Session Runtime 架构决策](../99-归档/claude-agent-sdk-client-migration-session-runtime-decisions.md)
- TRD: [分端 TRD](../03-TRD/)
- 接口契约: [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)

## 0. 本文定位与状态

本文件记录 2026-08-18 架构讨论的结论，用一个**基于文件、App 绑定机器的容器化运行时**替代此前“对象存储 SessionStore + immutable chunk + 跨 Worker 恢复”的方向。

以下前序设计中的对应部分被本文替代：

- SessionStore 以 Dify Storage/OSS 保存 Transcript 并做 chunk/compaction；
- 每条 Session 可在任意 Worker 恢复；
- 全局共享 Agent Worker 消费所有 App 的输入。

本文所述 App 容器化运行时方向已经设计压测（见上方"设计压测"链接）并在第一期实现中经真实浏览器 E2E 验证（核心链路：冷启动 / 多轮 / Stop / 刷新恢复 / 会话 resume / 删除回收，见 [08-测试验收/claude-agent-sdk-client-migration.md](../08-测试验收/claude-agent-sdk-client-migration.md)）。实现细节以当前代码 `api/core/agent_sdk/`（`node/`、`runner/`、`adapters/claude_agent_sdk_runtime.py`）为准；旧 subprocess Worker 链（`worker.py` / `adapter.py`）尚未退役，仍是主聊天链路，Preview 链路才走本文所述新运行时。

## 1. 结论

- App 是文件与运行时的基本单元。一个 App 初始化时绑定一台节点，其后所有 Session 都路由到该节点。
- 每个 App 在绑定节点上运行一个独立 Docker 容器，容器内运行 Agent Runner 与 Claude Code。
- App 的全部文件（业务文件、上传文件、Claude 配置、Claude Session）保存在该节点本地目录，第一期为唯一事实来源，不做 OSS/NAS 同步和跨节点迁移。
- Claude Session 完全由 Claude Code 通过其本地会话文件管理；平台通过 SDK Session API 读取并投影为前端消息视图，不解析私有文件格式，也不再自建 SessionStore chunk。
- 每个 Session 对应一个 `ClaudeSDKClient`；同一 App 容器内多个 Session 可并行。
- 节点不可用时该 App 不可用，等待原节点恢复，不自动迁移。

## 2. 设计目标与非目标

### 目标

1. 让 Claude Code 以其原生的“基于本地文件”的方式运行，避免频繁本地↔对象存储双向同步。
2. 用容器实现 App 之间的文件与进程隔离。
3. 复用 Dify 的 PostgreSQL、Console API、鉴权与多租户边界。
4. 保持运行时后端可替换（Docker → 后续 OpenSandbox / gVisor / Kata）。

### 目标补充：App 与 Agent 的关系

- App 是运行单元（容器 + 一套本地文件空间）；Agent 是 App 的配置（模型、提示词、工具、Skills、MCP、Plugins 等）。
- Preview 与正式运行是同一运行时的两个访问入口，访问同一 App、同一文件、同一容器；Preview 只是带调试上下文的访问。
- 配置更新即改 Agent 配置（workspace 内文件 + 平台注入凭证），下次 Client 重建生效。

### 非目标（第一期）

- 本地文件与 NAS/对象存储的双向同步（第二期）。
- 跨节点自动迁移与自动故障转移。
- 节点级备份与灾备。
- 强内核级沙箱（gVisor/Kata/Firecracker）。
- Session 删除、重命名与分享 UI。
- 每 App 独立宿主 UID、独立 Docker 网络等更强隔离形态。
- **多终端用户对外访问与每用户独立实例**：第一期只做 Preview / 单一使用者，一个 App 共享单一文件空间，不在文件空间内做多访问者隔离。
- 前端独立 Workspace 文件管理面板（浏览/编辑/删除文件树）；第一期前端只做对话，仅保留消息输入框的文件上传。
- 指标平台与审计表；第一期可观测性只做结构化日志。

## 3. 领域术语

| 术语 | 含义 |
|---|---|
| App | 产品聚合，稳定的 Agent 定义，对应一套本地文件空间。 |
| AppInstance | App 的运行实例，记录 App→Node 绑定与运行状态，可反复重建。 |
| Node | 一台运行 Node Agent 与 App 容器的机器。 |
| Node Agent | 每节点一个的宿主机 systemd 服务，管理 Docker、本地目录、路由与心跳。 |
| Agent Runner | App 容器内的服务，管理 Session、`ClaudeSDKClient`、Queue 与 SSE。 |
| Session | 一段 Claude 会话，对应一个 `ClaudeSDKClient` 与 Claude Code 本地会话文件。 |
| Run | Session 内一次从输入到 `ResultMessage` 的运行。 |

## 4. 组件与调用链

```text
浏览器
  → Console API（鉴权、租户边界、按 app_id 查 AppInstance.node_id）
    → Node Agent（内网 HTTP，宿主机 systemd）
      → App 容器（Docker，非 root）
        → Agent Runner（容器内 HTTP :8080，随机绑定 127.0.0.1）
          → ClaudeSDKClient（每 Session 一个）
            → Claude Code Runtime
              → 挂载卷 + 容器默认可写层
```

- Preview 消息走独立 `preview/sessions` surface（见 4.2），不复用旧 `chat-messages`。
- 控制面到 Node Agent 走内网 HTTP，第一期不做应用层认证，靠网络层限定仅控制面 IP 可访问，端口不得暴露公网。
- Node Agent 到容器 Runner 走 `127.0.0.1:{随机端口}`，携带 per-container 随机 Bearer Token。
- 控制面与 App 容器不直接连通；localhost 只用于 Node Agent 到本机容器这一跳。

### 4.1 鉴权与租户边界（各跳）

- 最终 RBAC / 租户鉴权只在 Console API 完成：按 app_id 校验 tenant/owner chain，解析 node_id。
- Console API → Node Agent：内网无认证，只传已校验的最小上下文（app_id、session_id 等）。
- Node Agent：负责路径归属（限定在该 App 目录内、防穿越与符号链接逃逸）和容器归属校验，不重做 RBAC。
- Node Agent → Runner：Bearer Token 校验，Runner 只服务本容器的 app_id，不重做 RBAC。

### 4.2 Node Agent ↔ Runner 最小 HTTP 契约

容器 Runner（容器内 :8080，Bearer Token）：

```text
GET  /health
POST /sessions/{session_id}/messages     # 消息入队并返回 SSE，首事件 message_accepted
POST /sessions/{session_id}/stop         # interrupt 当前 Run
GET  /sessions                            # list_sessions 投影
GET  /sessions/{session_id}/messages      # get_session_messages 投影
POST /sessions/{session_id}/close         # disconnect Client，不删文件
```

字段级定义：

```text
POST /sessions/{session_id}/messages
Body: { "client_message_id": uuid, "text": str, "files": [{"path","name"}] }
返回 SSE，事件 message_accepted / message / agent_thought / message_end / error
事件公共字段: session_id, run_id, sequence, sdk_uuid

POST /sessions/{session_id}/stop
Body: { "client_message_id": uuid } → { "accepted": true }

GET  /sessions → [{ "session_id", "title", "updated_at" }]
GET  /sessions/{session_id}/messages → SessionMessageView[]
POST /sessions/{session_id}/close → { "closed": true }
```

标识约定：

- `session_id` 为平台生成的 UUID，是路由与前端主键。
- `sdk_session_id` 由 Claude SDK 回传，两者都持久化在 AgentSession 元数据中；平台以 UUID 为主键，SDK ID 用于 resume 与诊断。

文件管理不经 Runner：由 Node Agent 直接读写宿主机 `/data/agent-apps/{app_id}`，不依赖容器运行，维护模式下仍可用。

## 5. 本地目录与挂载

宿主机每 App 持久目录（只含需跨容器重建保留的部分）：

```text
/data/agent-apps/{app_id}/
├── workspace/   # 业务文件、uploads、项目级 .claude/、CLAUDE.md、.mcp.json，前端与 Claude 全读写
└── claude/      # Claude Code 托管的 Session 与内部状态，前端与 Claude 全读写
```

挂载与运行时环境：

```text
挂载（仅这两项 -v 挂宿主持久盘，rw）：
  /data/agent-apps/{app_id}/workspace → /app-data/workspace
  /data/agent-apps/{app_id}/claude    → /app-data/claude

runtime/、pip/npm 依赖等其余内容留在容器默认可写层（不持久，重建即丢）：
  /app-data/runtime/{home,tmp,cache}

cwd=/app-data/workspace
CLAUDE_CONFIG_DIR=/app-data/claude
HOME=/app-data/runtime/home
TMPDIR=/app-data/runtime/tmp
XDG_CACHE_HOME=/app-data/runtime/cache
```

规则：

- 不使用只读 rootfs；容器默认层可写，坏了重建。
- 只有 `workspace/` 与 `claude/` 持久化；`runtime/` 与依赖在默认层，容器删除重建后丢失（依赖需重装），第一期接受。
- 容器默认可写层必须配置写满上限（storage-opt/quota），防止 Bash/依赖写爆影响宿主机与其他 App。
- App 容器删除或重建不删除 `workspace/`、`claude/`。
- App 被删除时，容器与整个 `/data/agent-apps/{app_id}` 一并删除。
- **Probe #1（阻塞项）**：实施前必须验证 Claude 核心/Session 数据只写 `CLAUDE_CONFIG_DIR`（claude/），这是“claude/ 不丢”承诺能否兑现的唯一验证点；若 Claude 还写默认层其他位置，需将该位置纳入持久挂载。

## 6. Session 与消息

### 6.1 Session 与 Client

- 每个 Session 独占一个 `ClaudeSDKClient`（依据官方源码：一个 Client 一个 transport、一个子进程、一个 output reader、一份 resume 上下文）。
- 同一 App 容器内多个 Session 可并行创建 Client，共享 workspace 与 claude 目录。
- Session Client 空闲 5 分钟 disconnect；下次请求重建并 resume。
- Client、Run 状态仅存在 Agent Runner 内存；容器重启后按请求重建，崩溃时未完成 Run 视为中断。

### 6.2 输入与 Stop

- 每个 Session 使用内存 `asyncio.Queue`，消息与 Stop 按到达顺序入队，单 writer 串行调用 `query()`/`interrupt()`，支持 mid-turn 输入。
- Queue 不持久化，容器崩溃时未处理输入丢失（第一期接受）。
- Stop：调用 `interrupt()`，停止向前端展示后续文本，后端 drain 到 `ResultMessage`；Session 保留，可继续。

### 6.3 实时消息与 SSE

- 发送消息接口直接返回 SSE，首事件为 `message_accepted`。
- 文本只从 `StreamEvent` 的 `text_delta` 推送；`ResultMessage` 映射为 `message_end`/`error`。
- 链路：Agent Runner 输出 SSE → Node Agent 原样转发 → Console API 原样转发 → 浏览器；中间层不重复解析正文。
- 每 15 秒发送 `: ping` 心跳。
- 每个 Run 的实时事件只绑定发起该消息的 SSE，其他页面靠刷新历史查看。
- 浏览器断开不 interrupt，Run 继续；重连后通过 `list_sessions()` / `get_session_messages()` 恢复历史，不做 SSE 断点续传。

### 6.4 Session 管理

- 第一期：列出全部 Session、读取消息、继续、关闭 Client。
- 第一期不提供删除、重命名；标题使用 Claude Code 默认。
- Session 列表在进入页面或手动刷新时调用 `list_sessions()`。
- App 权限即 Session 权限，不做 Session 级 owner 隔离；App 成员可操作任意 Session。

## 7. 文件

- 上传经 Console API 代理到绑定节点，由 Node Agent 校验 tenant/owner/App 后写入 `workspace/uploads/`。
- 命名 `uploads/{安全原文件名}`，重名追加 `-v1`、`-v2`；单文件最大 10 MB，单次最多 10 个，不限扩展名，权限 0755。
- 发送消息用结构化 `files` 字段；Runner 校验路径属于 workspace 后，把路径追加到用户文本末尾，Claude 用 Read 等工具自行读取。
- 前端可浏览、上传、下载、编辑、重命名、删除 workspace 与 claude；runtime 不展示。
- 文件 API 与 Claude 并发修改均采用最后写入生效，不做锁与冲突检测。

## 8. 配置与凭证

- CLAUDE.md、Skills、Agents、Commands、Plugins、MCP、Settings 以 workspace 内文件管理（持久），重建 Client 时通过 `setting_sources=["project","local","user"]` 加载。
- Provider API Key、内部 Token、App ID、端口等由 Node Agent 在创建容器/创建 Client 时注入，不写入 workspace 配置文件。
- 第一期开放全部工具（Read/Write/Edit/Grep/Glob/Bash/WebSearch/MCP/Agents/Skills/Plugins），API Key 直接注入容器环境，接受被读取风险。
- 配置更新不主动重启现有 Client；Client 空闲释放或前端主动关闭后，下次重建加载最新配置与凭证。

## 9. 容器与资源

- 宿主机 rootful Docker daemon，仅 Node Agent 访问 Docker Socket；容器内非 root、drop ALL capabilities、no-new-privileges、不挂载 Docker Socket。
- 不使用只读 rootfs（见第 5 节）；容器默认可写层必须配置写满上限（storage-opt/quota 等），防止写爆宿主机。
- 每 App 容器默认：2 GB 内存、1 CPU、256 PID；多 Session 不排队，超限由 Docker OOM/节流/拒绝进程。
- 第一期普通 Docker，共享宿主机内核，接受逃逸风险（因已开放 Bash 与任意执行）。
- 依赖装到容器默认层（不持久，重建即丢，第一期接受）；系统级依赖由基础镜像预装。pip/npm/PATH/cache 由容器统一指向可控位置，保证 Bash 安装的依赖可执行。
- 基础镜像预装：Claude Code runtime、Python 3.12 + uv/pip、Node.js 22 + npm/pnpm、Git、curl/wget、ripgrep、jq、gcc/g++/make。镜像层节点共享。
- 容器允许全部外网访问（第一期不做出站 allowlist）。
- 日志 json-file，单文件 10 MB、保留 3 个，仅节点本地。
- Runner 健康检查 `GET /health`，Docker 每 30 秒检查，连续 3 次失败标记 unhealthy，不自动重启，下次请求重建。

## 10. 生命周期

- 创建：控制面选健康节点写 `AppInstance(status=initializing, node_id)` → Node Agent 创建持久目录 `workspace/`（含 `.claude`、`uploads`）与 `claude/` → **启动容器做一次自检**（Runner /health、`claude-agent-sdk` 可导入且版本正确、cwd/CLAUDE_CONFIG_DIR 可写、Claude Runtime 可初始化）→ 通过则停止并删除容器、`status=ready`；失败则回滚目录与记录，创建失败。
- 空闲：Session Client 5 分钟 disconnect；App 容器整体空闲 30 分钟后停止并删除，目录保留。
- 冷启动：请求到达时在原节点按最新镜像重建容器并挂载原目录，Client 按需 resume。
- 崩溃/unhealthy：不自动重启，标记异常，下次请求重建。
- Node Agent 重启：扫描 `label=agentforge-app` 容器全部删除并保留目录，清理端口与失效 Token，按需重建。
- 容器创建并发：Node Agent 按 app_id 加 `asyncio.Lock`，创建前再查 Docker label，保证一个 App 一个容器。

## 11. 存储配额

- 配额统计对象为 App 持久目录（`workspace/` + `claude/`）；容器默认层由 Docker 写满上限单独兜底（见第 9 节），不计入 App 配额。
- 节点剩余空间低于总量 10% 或低于 20 GB：进入保护状态，不分配新 App、不接受上传。
- 单 App 软上限 10 GB。10–12 GB：拒绝上传，容器继续运行，用户可删文件。
- 超过 12 GB：停止并删除运行容器，启动受限维护容器，仅允许浏览、下载、删除（workspace 与 claude 均可删），禁止上传/编辑/新建；降到 10 GB 以下后恢复正常。

## 12. 数据模型

新建独立表，不改 `apps`（`apps.status` 是产品状态，与运行状态语义不同；运行实例频繁更新不应污染产品聚合）。

### 12.1 nodes 节点注册表

```text
nodes
- node_id            # PK，部署时固定配置
- internal_url       # 内网地址，Node Agent 启动注册，可变
- status             # online/offline
- created_at
- updated_at
```

心跳、资源水位（disk/cpu/mem、active_apps）等高频易变数据写 Redis，不落 nodes 表；控制面重启后从 nodes 表 + Redis 恢复调度视图，Redis 丢失时按“节点待重新心跳”降级。

### 12.2 agent_app_instances 运行实例表

```text
agent_app_instances
- id                 # PK
- app_id             # 唯一（1:1），FK -> apps.id
- tenant_id          # 租户边界
- node_id            # FK -> nodes.node_id，绑定永久，直到 App 删除
- status             # initializing/ready/running/stopped/unavailable/maintenance/deleting
- generation         # 容器代次，每次重建递增，丢弃旧容器/旧 Node Agent 进程迟到的状态回写
- container_id       # nullable
- local_data_path    # /data/agent-apps/{app_id}
- created_at
- updated_at
```

高频易变字段（heartbeat_at、storage_bytes、last_active_at、runtime_url 等）不入主表，写 Redis，避免频繁 UPDATE 关系表。

约束与不保存项：

- app_id 唯一，一个 App 一条有效实例；建议 (tenant_id, node_id) 复合索引。
- 不保存 Session 正文、Provider Key、内部 Token；container_id 不作为业务契约。

## 13. 部署与节点管理

- Node Agent：Python，代码位于现有 api 工程，新增独立 entrypoint（`api/entrypoints/agent_node.py`），共享 contracts 与领域代码，与现有 `agent_worker` 同构。
- **部署为独立单元**：Node Agent 作为专用 App 节点上的宿主机 systemd 服务运行（需 Docker Socket + 宿主机目录）。App 节点与控制面/DB/Redis 节点**物理分离**，App 节点不跑 Console API —— Node Agent 持 Docker Socket ≈ 宿主机 root，与对外 Console API 同机会击穿多租户边界。
- 控制面/DB/Redis 沿用现有 compose 部署；App 节点用 systemd，不进 compose。
- Agent Runner：由现有全局 Agent Worker 重构而来，运行在 App 容器内，不访问 PostgreSQL/Redis。
- node_id 部署时固定配置；Node Agent 启动向控制面注册 internal_url，每 10 秒心跳，连续 3 次丢失（约 30 秒）判定不可用。
- 节点恢复后按需恢复：只校验本地目录，请求到达时重建容器；目录缺失或损坏标记 unavailable。
- 创建 App 时从健康节点按磁盘剩余、活跃 App 数、资源水位综合选择；绑定后不因负载变化迁移。
- 配置示例：

```text
AGENT_NODE_ID=node-a
AGENT_CONTROL_PLANE_URL=http://control-plane:5001
AGENT_NODE_INTERNAL_URL=http://10.0.0.12:5002
AGENT_APPS_ROOT=/data/agent-apps
```

## 14. 请求超时

- 普通状态/Session API：30 秒
- 容器创建/启动：2 分钟
- 文件上传：5 分钟
- SSE：无总时长限制，使用连接超时 + 15 秒心跳

## 14.1 可观测性（第一期）

- 只做结构化日志，不接指标平台和审计表。
- Console API：请求、路由、错误；Node Agent：容器创建/删除/健康、心跳、文件操作；Runner：Session 生命周期、Run 开始/结束、错误。
- 均不记录 prompt 正文、完整 output、API Key、Session 正文、绝对对象路径。
- 节点资源来自心跳上报，容器状态按需用 Docker API 查询，第一期不单独开发监控查询接口。

## 14.2 前端范围（第一期）

- 只做对话：Session 列表（list_sessions）、历史消息（get_session_messages）、发送消息 SSE（首事件 message_accepted）、Stop、App 实例状态展示。
- 保留消息输入框的文件上传按钮，上传后作为结构化 `files` 附加发送。
- 不做独立 Workspace 文件树浏览/编辑/删除面板（延后）。

## 15. 运行时后端抽象

业务代码不直接调用 Docker SDK，统一经端口：

```text
AppRuntime
- ensure_instance(app_id, node_id, data_path) -> RuntimeRef
- start(runtime_id) -> None
- stop(runtime_id) -> None
- inspect(runtime_id) -> RuntimeStatus
- destroy(runtime_id) -> None
```

- 第一期实现 DockerAppRuntime。
- AppInstance 使用通用 `runtime_backend`、`runtime_id`，不保存 Docker 专属字段作为契约。
- 后续可实现 OpenSandboxAppRuntime，替换时保持 App→Node 绑定、目录布局、Session 路由与前端契约不变。

## 16. 与前序方案的差异

| 方面 | 前序方案 | 本文方案 |
|---|---|---|
| Transcript 存储 | Dify Storage + immutable chunk + compaction | Claude Code 本地会话文件 |
| Session 恢复 | 任意 Worker 从对象存储恢复 | 绑定节点本地文件 resume |
| 执行进程 | 全局共享 Agent Worker | 每 App 容器内 Agent Runner |
| 文件事实来源 | 对象存储 + 本地物化 | 节点本地目录 |
| 隔离 | 应用层 owner chain + 路径校验 | 容器 + 本地目录挂载 |
| 输入通道 | Redis Streams（Wakeup/Input/Event） | 内网 HTTP + 容器内 Queue + SSE |

已完成的 Task 1–5 代码中，SDK 版本锁定、AgentSession 元数据思路可部分复用；DifySessionStore chunk、Redis Session Streams、跨 Worker owner fencing 与本文方向不一致，需重新评估保留或废弃。

### 16.1 Task 1–5 代码处置

处置策略：保留在分支历史，不立即回滚；新计划重新实现，旧模块在专门的清理阶段随其他 legacy 一并清理。

| 内容 | 与新方向 | 处置 |
|---|---|---|
| Task 1：SDK 版本锁定、Contract Probe | 一致 | 保留，Probe 扩充容器内验证 |
| Task 2：AgentSession 元数据模型、契约 | 部分一致 | 改造：去掉 storage_prefix、owner_generation 等对象存储/跨 Worker 字段，改为 App 绑定 + session_id/sdk_session_id |
| Task 3：Repository CAS、cursor、owner fencing | 不一致 | 废弃：改为 App→Node 绑定，不需要跨 Worker fencing |
| Task 4：Redis Session Streams | 不一致 | 废弃：改内网 HTTP + 容器内 Queue + SSE |
| Task 5：DifySessionStore chunk / Workspace / Credential | 大部分不一致 | 废弃 chunk/SessionStore；Workspace、Credential 思路部分参考 |

## 17. 第一期风险与取舍

- 本地文件是唯一副本，节点磁盘损坏不可恢复。
- 普通 Docker 共享内核，开放 Bash 与任意执行下存在逃逸风险。
- 容器默认层不持久：runtime 与依赖在重建后丢失，依赖需重装；须靠 Probe #1 确认 claude/ 不在默认层。
- 容器默认层需配写满上限，否则 Bash/依赖可能写爆宿主机。
- 镜像构建链路依赖当前缺失的 `dify-agent/`，未补齐前无法构建。
- API Key 注入容器，可能被 Bash/MCP/插件读取或外传。
- 内网无认证依赖网络层限定控制面 IP。
- 容器 OOM 可能中断多 Session 并行运行。
- 以上均为第一期显式接受项或前置阻塞项，第二期与安全增强阶段再处理。

## 18. 已敲定结论（原待决问题）

1. 上传直传节点、节点不可用：Console API 上传前查 AppInstance，节点不可用返回 409 `app_instance_unavailable`，前端提示重试，不缓存、不排队、不转存。
2. `setting_sources=["project", "local", "user"]`，第一期全加载，Probe 校验。
3. workspace 空目录由 Node Agent 在创建 App 时初始化持久目录：`workspace/`（含 `.claude`、`uploads`）与 `claude/`，不预置配置文件，owner/权限匹配容器内非 root 用户；`runtime/` 在容器默认层由启动时创建，不持久。
4. Node Agent ↔ Runner HTTP 契约与标识约定见 4.2；session_id 平台 UUID 为主键，sdk_session_id 一并持久化。
5. Task 1–5 代码处置见 16.1：保留历史、不回滚、清理阶段处理。
6. 实施前 Probe 清单见 18.1。

### 18.1 实施前真实 Probe 清单（容器内执行）

**Probe #1（阻塞项）**：Claude 核心/Session 数据只写 `CLAUDE_CONFIG_DIR`（claude/）与 workspace/，不写容器默认层其他位置 —— “claude/ 不丢”承诺的唯一验证点；若发现写到默认层其他路径，须将其纳入持久挂载。

其余：

2. Session 新建后可 `list_sessions`、`get_session_messages`。
3. 容器删除重建后 `claude/` 恢复原 Session 可 resume。
4. `setting_sources=[project,local,user]` 实际加载 `workspace/.claude`、`CLAUDE.md`。
5. Plugins、MCP、Agents、Skills 可加载并可用。
6. Bash 及安装到容器默认层的依赖可执行；pip/npm/PATH 指向可控位置。
7. Stop/disconnect 后无残留 Claude 子进程。
8. 非 root（非只读 rootfs）下 Claude 正常运行。
9. `cwd`、`CLAUDE_CONFIG_DIR`、`HOME`、`TMPDIR`、`XDG_CACHE_HOME` 生效。
10. 容器默认层写满上限与 OOM/PID 限制下的失败可观测。

**构建前置（阻塞项）**：Dockerfile 引用的 `dify-agent/`（本地包 + claude-agent-sdk 依赖）目录当前不在仓库，镜像可能构建不出；App 容器镜像与（如共享镜像的）Node Agent 镜像构建链路须先补齐。

## 19. 下一步

1. 评审本文（待决问题已全部敲定）。
2. 进入设计压力测试。
3. 通过后重写 `07-任务拆解与排期/claude-agent-sdk-client-migration.md`，替换旧的 SessionStore/Redis Streams 任务链。
