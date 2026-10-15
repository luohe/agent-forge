# Claude Agent SDK Client 迁移 — App 容器运行时架构决策

> 状态: 已完成 | 日期: 2026-09-06

> 口径说明：ADR 记录当时的目标选择，不自动代表全部落地。每项下新增的“当前实现（2026-09-06）”是代码事实；原决策中尚未落地的部分仍是目标态或历史快照。

## 关联文档

- 架构设计: [App 容器运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- 设计压测: [App 容器运行时压测](../03-TRD/claude-agent-sdk-client-migration-app-runtime-pressure-test.md)
- 接口契约: [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)
- 任务拆解: [实施计划](../07-任务拆解与排期/claude-agent-sdk-client-migration.md)
- 已归档前序决策: [Session Runtime 架构决策](../99-归档/claude-agent-sdk-client-migration-session-runtime-decisions.md)

本文只记录 2026-08-18 方向变更后的关键架构取舍。逐字段设计、状态机、Probe 清单见架构文档与各端 TRD，不在此复制。压测 G-1~G-16 的完整问答见压测文档。

---

## ADR-1：会话持久化从对象存储 SessionStore 转为节点本地文件

### 背景

前序方向（已归档）用 SDK `SessionStore` 适配 Dify Storage/OSS 保存 Transcript，并做 immutable chunk + compaction。实现中在 Task 5 反复触发一致性缺口：对象存储无原子 append，跨 Worker 并发 append 会丢数据；引入 chunk 后又带来对象无界增长、恢复请求无上界，且现有 Storage facade 缺 CAS/原子 manifest/reader epoch，无法同时保证「不丢 Transcript + 恢复有界 + 并发安全清理」。

### 决策

放弃平台自建 SessionStore/chunk。Claude 会话完全由 Claude Code 写本地会话文件（`CLAUDE_CONFIG_DIR=/app-data/claude`），平台通过 SDK 只读 Session API（list_sessions/get_session_messages）投影为前端视图，不解析私有格式。`session_store` 保持 `None`，resume 依赖本地 `claude/`。

### 后果

- 正面：消除对象存储原子性与压缩难题；贴合 Claude Code 「基于文件」的原生形态；无需 chunk/compaction/manifest。
- 负面：会话正文成为节点本地状态，天然要求 App 绑定节点（见 ADR-2）；第一期本地是唯一副本，节点磁盘损坏不可恢复。
- 前置：Probe #1（阻塞）验证 Claude 核心/会话只写 `claude/` 与 `workspace/`，否则扩大持久挂载范围。

---

## ADR-2：App 绑定节点、每 App 一个容器，替代全局共享 Worker + 跨 Worker 恢复

### 背景

前序方向用全局 Agent Worker 消费 Redis Streams，任意 Worker 可从对象存储恢复任意 Session，用 owner-generation 做跨 Worker fencing。会话正文本地化后，跨 Worker 恢复失去存储基础。

### 决策

App 是运行单元：初始化时绑定一台 Node，其后所有 Session 路由到该节点上的一个独立 Docker 容器；容器内每个 Session 独占一个 `ClaudeSDKClient`。节点不可用时该 App 不可用（409），等待原节点恢复，不自动迁移（G-1/G-10）。

### 后果

- 正面：避免本地↔对象存储频繁双向同步；文件、进程、Session 天然按 App 隔离；调度模型简单。
- 负面：单点绑定，节点故障期间 App 不可用；跨节点迁移与多副本留待第二期（NAS 同步）。
- 目标语义把 `generation` 从「跨 Worker owner fencing」改为「容器代次」。
- **当前实现（2026-09-06）：generation fencing 尚未实现**；不能假设旧容器/旧进程迟到回写已被代次校验拦截。

---

## ADR-3：输入与实时输出改用容器内内存 Queue + 三段流式 SSE，去除 Redis Streams

### 背景

前序方向用 Redis Wakeup/Input/Event 三类 Stream 承载唤醒、输入与在线事件。App 绑定单节点单容器后，跨进程可靠队列不再必要。

### 决策

输入走容器内每 Session 一个内存队列/actor，单 writer 串行执行。**当前传输契约是消息 `POST` 返回 JSON ACK，独立 `GET /sessions/{session_id}/events` 提供 Session SSE**；不经 Redis、不持久化事件日志。

**当前实现（2026-09-06）：** 没有 replay、`Last-Event-ID` 或自动 history hydration；`sequence` 仅为当前 actor epoch 的局部顺序，actor 重建后可重置，不能作为持久断点游标。

### 后果

- 正面：链路简单，无 Redis Streams 运维；SSE 中间层不解析正文。
- 负面：Queue 不持久化，容器崩溃丢未处理输入与未完成 Run（第一期接受）；重连靠读历史恢复视图。
- Console API 复用现有 gevent WSGI，不引入 asyncio 事件循环（G-5）。

---

## ADR-4：Preview 使用独立消息 ACK + Session SSE surface，不复用旧 chat-messages

### 背景

旧 `chat-messages` 承载 conversation 语义与旧 parser 的过渡字段（contract_version/owner_generation/task_id）。新契约以 session_id/sdk_session_id/sequence 为核心。

### 决策

新建独立 `preview/sessions` surface（G-6）：消息 POST、Session events GET、Stop、list/get sessions、创建、文件上传。前端使用独立 Session 状态，不复用旧 `useChat` 管理 Session（G-14）。

**当前实现（2026-09-06）：**

- 消息 POST 返回 JSON ACK；events GET 返回 Session SSE。
- 平台 `session_id` 直接作为 SDK 新会话 `session_id` 与后续 `resume` 值；没有已落地的独立 `sdk_session_id` 回填/双 ID 映射。
- events 建连/重连不会自动 hydration 历史。

### 后果

- 正面：新旧语义隔离，不静默切换 Build/Debug、app-id Chat、Service API；契约清晰。
- 负面：前端需新建 hook 与 Session 列表 UI；旧过渡字段整体作废。
- 附件：上传与消息模型已存在，但**当前附件尚未传给 runtime**；该能力仍是目标态缺口。
- 上传：**当前一次请求单文件、Console 整文件读取后代理**，没有已实现的 10 MB/10 文件门禁；历史限制不能作为当前保障。

---

## ADR-5：数据分层——PostgreSQL 存低频绑定/状态，Redis 存高频易变

### 背景

运行实例的心跳、磁盘、活跃计数等高频变化，若写产品邻近关系表会污染并增加死元组。

### 决策

新建 `nodes`（node_id/internal_url/status）与 `agent_app_instances`（与 App 1:1，app_id 唯一；status/generation/container_id/local_data_path 等低频字段），二者不改 `apps` 表（G-1/G-2）。心跳、资源水位、last_active_at、runtime_url、storage_bytes 等高频易变字段写 Redis，带 TTL，丢失按「待重新心跳」降级（G-4）。

### 后果

- 正面：产品聚合与运行实例聚合分离；高频写不落关系表。
- 负面：调度视图依赖 Redis，Redis 丢失时只调度已重新心跳的节点。
- **当前实现（2026-09-06）：** 后台 idle sweep 尚未实现；软配额配置默认值为 **5 GB**。历史设计中的 10 GB/12 GB 分段阈值不是当前默认契约。

---

## ADR-6：容器隔离用普通 Docker + 宿主机 systemd Node Agent；本期接受内核共享风险

### 背景

第一期开放全部工具（含 Bash、任意执行、MCP、Plugins），存在不可信代码执行；但要求运维简单、节点少（≤10）、不引入 K8s。

### 决策

宿主机 rootful Docker daemon，仅 Node Agent（宿主机 systemd，独立 entrypoint，持 Docker Socket）访问；容器内非 root 固定 UID、drop ALL caps、no-new-privileges、不挂 docker.sock（G-8/G-9）。不使用只读 rootfs；只把 `workspace/`、`claude/` 以 `-v` 挂持久盘，`runtime/` 与依赖在容器默认可写层并配写满上限（G-11）。App 节点与控制面/DB/Redis 节点物理分离，App 节点不跑 Console API；控制面→Node Agent 内网无应用层认证，靠网络层限定仅控制面 IP（G-10/G-12）。运行时经 `AppRuntime` 端口抽象，第一期 `DockerAppRuntime`，保留后续替换 OpenSandbox/gVisor/Kata 的空间。

### 后果

- 正面：运维复杂度中等，无需 K8s；接口抽象保证后续可平滑升级隔离强度或换 OpenSandbox。
- 负面：普通 Docker 与宿主机共享内核，开放任意执行下存在逃逸风险；API Key 注入容器可能被读取；均为第一期显式接受项，安全增强阶段再处理（gVisor/Kata）。
- 历史前置已解除：旧构建方案曾依赖缺失的 `dify-agent/`；当前 `api/Dockerfile` 已提供独立 `agent-runner` target，并使用 `api/pyproject.toml` 的 runner dependency group。镜像能否满足目标环境规格仍由 release gate 验证。

---

## ADR-7：扩容以增加 Node 为单位，不在同一节点地址后挂多个 worker

### 背景

2026-10-14 核对知识检索的 actor 反查时确认：Node 上有一份进程内状态，打开会话和容器回调必须打到同一个进程。入口 `MODE=agent_node` 执行 `python -m entrypoints.agent_node`，`main()` 只 `asyncio.run` 一次，控制面只 `TCPSite.start()` 一次。配置里没有 worker 数量。Console API 的 gunicorn worker 不跑这段代码。

进程内至少包括：`_SESSION_ACTOR_KEY`、events 中继计数、`RunnerTokenStore`，以及模型代理的容器身份缓存。一个 App 实例绑定一台 node。Host 按 `nodes.internal_url` 访问它，容器的 `AGENT_NODE_CALLBACK_URL` 也是创建它的这一台。

### 决策

1. 扩容单位是一台 Node：新的 `AGENT_NODE_ID` 和 `AGENT_NODE_INTERNAL_URL`。新应用落到哪一台，由创建时的指定决定，见 [节点投放](./agent-node-placement-decisions.md)。已绑定的 App 留在原节点，进行中的会话不拆到另一台。
2. 一个 `AGENT_NODE_INTERNAL_URL` 后面只跑一个 Node Agent 进程。不在该地址后挂多个 worker，也不做多进程轮询。当前功能没有这个开关。
3. 若以后要让一个节点地址后面跑多个进程，先把上述进程内状态移出进程。那是新的设计，不是把现有进程复制几份。

### 后果

- 正面：打开会话、发消息和容器内检索回调落在同一进程，内存反查成立。多台 Node 不会把同一次会话拆开。
- 负面：单台 Node 的并发上限就是这一个进程。不能靠在同一地址后加 worker 来扩。
- 知识检索缺陷单不再把「多 worker 反查落空」当作当前缺陷，见 [身份来源不一致](../11-系统缺陷/agent-rag-retrieval-actor-provenance-inconsistent.md)。
