# Agent SDK MVP — Design Pressure Test

> 状态: 已废弃 | 日期: 2026-09-02
>
> **本文档属 agent-sdk-mvp 旧方案（Claude session 走数据库 + 全局 Worker + CLI subprocess），已于 2026-09-02 整族废弃归档。** 设计方向已被 app-runtime 容器化方案取代；但对应旧运行时代码（`api/core/agent_sdk/worker.py`、`adapter.py`、`event_translator.py` 等）仍部分存在于仓库且仍是主聊天链路，退役见活跃需求 [remove-legacy-agent-runtime](../../01-需求池/remove-legacy-agent-runtime.md)。取代方案见活跃目录 `04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md`，本族索引见 [README](./README.md)。
>
> （原状态行：状态: 已完成 | 日期: 2026-08-09）

## 关联文档

- Spec (TRD): [agent-sdk-mvp](./03-TRD-agent-sdk-mvp.md)
- ADR: [agent-sdk-mvp-architecture-decisions](./10-agent-sdk-mvp-architecture-decisions.md)
- ADR: [agent-sdk-mvp-credential-management](./10-agent-sdk-mvp-credential-management.md)（G-18 凭证管理）

---

## A. 涉及端

| 端 | 涉及 | 题数 |
|----|------|------|
| backend | ✅ | 10 |
| frontend | ❌（仅加创建卡片，无独立设计） | 0 |
| infra | ✅ | 5 |
| data | ✅ | 4 |

---

## B.1 决策记录

### Backend

#### G-1 [P0] Claude CLI 路径获取

**问题：** adapter.py 如何获取 Claude CLI 路径？SDK 通过 `asyncio.create_subprocess_exec("claude", ...)` 启动，但容器内 node global bin 路径可能不在 PATH 中。是固定写死安装路径（如 /usr/local/bin/claude），还是通过环境变量 CLAUDE_CLI_PATH 注入，还是运行时 `which claude` 检测？

**结论：** 环境变量 `CLAUDE_CLI_PATH`，默认 fallback 到 PATH 中的 `claude`。灵活性最好，不同环境可配不同路径。

---

#### G-2 [P0] subprocess 生命周期管理策略

**问题：** 每次用户发送消息时，是启动一个新 CLI 进程（短命，用完即毁），还是维护一个长命进程池（复用 session）？短命模式简单但冷启动慢（~1-3s），长命模式复杂但省去启动开销。

**结论：** 混合模式。第一次对话新启，后续对话尝试复用存活进程，超时后回退到新启。平衡性能和复杂度。

---

#### G-3 [P0] 停止任务时终止 CLI 子进程方式

**问题：** 检测到 `generate_task_stopped` key 后，对 subprocess 的终止操作是 SIGTERM、SIGKILL、还是向 stdin 写入停止指令？需要确保资源清理（临时文件、子子进程等）。

**结论：** SIGTERM + 5s 超时后 SIGKILL。SIGTERM 给 CLI 进程机会清理子子进程和临时文件。

---

#### G-4 [P1] SDK 事件到 SSE 事件的映射粒度

**问题：** SDK 可能产生大量细粒度事件（比如每个 token 一个 assistant_message delta）。是 1:1 透传，还是按时间窗口聚合，还是透传原始事件让前端自己处理？

**结论：** 1:1 映射后按需合并。前端 `handleStream` 已逐帧解析、`useChat` 中对 `agent_message` 做增量拼接渲染，无需 backend 额外聚合。

---

#### G-5 [P0] 多轮对话 session resume 的触发时机

**问题：** 前端发送第 2 条消息时，后端如何确定要 resume 哪个 SDK session？是服务层自动查 AgentRuntimeSession 表，还是前端携带 session_id，还是每次都启动新 session？

**结论：** 服务层查 `AgentRuntimeSession(conversation_id=x, status=ACTIVE)` 获取 `backend_run_id`，传入 payload 作为 `resume_session_id`。后端自包含，前端无需感知 SDK session 概念。

---

#### G-10 [P0] 跨端依赖：创建 Agent App 的前后端契约

**问题：** 截图中是「创建空白应用」弹窗，现有「工作流」「Chatflow」两个类型。新增 Agent 类型后，前端调用哪个后端接口创建？创建后跳转到哪个页面？

**结论：** 在现有弹窗加 Agent 卡片 → `POST /apps(mode="agent")` → 跳转 `/agents/{id}/configure`。

**补充条件：**
1. 后端 `CreateAppPayload.mode` Literal 需加 `"agent"`
2. `/agents/{id}/configure` 页面必须先建好，否则创建后跳转 404
3. 如果 M1 先做 Worker 骨架，前端创建入口可以延到 M3

---

#### G-13 [P0] Flask 订阅 BroadcastChannel 与 Worker 发事件的时序竞态

**问题：** 如果 Flask 先 lpush 任务再 subscribe topic，Worker 可能在 Flask subscribe 完成前就开始 publish 事件，导致前几个事件丢失。如何保证时序？

**结论：** Agent Worker 场景固定使用 Redis Streams（非 pubsub），且每个 task_id 独占一个 stream key。将 subscriber 的初始 `last_id` 从 `"$"` 改为 `"0"`，即可回放该 task 的所有已发布事件，彻底消除竞态。

**前提：** 确保 Agent 事件走独立的 Streams 通道（不依赖全局 `PUBSUB_REDIS_CHANNEL_TYPE` 配置）。无需 `on_subscribe` 回调也无需 ready-flag。

---

#### G-15 [P0] Agent 事件通道独立性

**问题：** G-13 确认 Agent 场景固定用 Streams + last_id="0" 消除竞态。这意味着不能依赖全局 PUBSUB_REDIS_CHANNEL_TYPE，需要 Agent 层自己初始化一个 Streams BroadcastChannel 实例。确认这个设计方向？

**结论：** 确认。Agent Worker 初始化独立的 Streams BroadcastChannel 实例，topic key 格式 `agent:stream:{task_id}`。Flask 端对应初始化同一实例做 subscribe。

---

#### G-17 [P1] 创建 Agent App 的后端接口路由

**问题：** 前端「创建空白应用」弹窗选择 Agent 类型后，调用哪个接口？是复用现有的 POST /console/api/apps（加 mode="agent"），还是新建独立接口？

**结论：** 复用现有 `POST /console/api/apps`，payload 中 `mode: "agent"`。创建逻辑走分支：创建 Agent 记录 + 初始 ConfigSnapshot + workspace 目录。前端无需新接口。

---

#### G-18 [P2] ANTHROPIC_API_KEY 的管理方式

> **决策记录：** [agent-sdk-mvp-credential-management](./10-agent-sdk-mvp-credential-management.md)

**问题：** Worker 启动 Claude CLI 时需要 API key。POC 阶段是全局环境变量，后续多租户时如何扩展？

**结论：** 复用 Dify model provider 凭证体系。

**详细理由：**
- **Leverage：** 用户已配过 Anthropic API key（前端 UI 全通），Worker 只需薄适配器读取
- **Locality：** 凭证变更只在一处（现有 provider 配置页），不会出现"环境变量改了但 DB 没改"的不一致
- **Tenant 隔离天然具备：** 每个 tenant 用自己的 key，未来多租户零额外成本
- **安全：** 加密存储 + 权限控制已有，比裸环境变量安全

**MVP 实现路径（~10 行）：**
```python
def get_anthropic_credentials(tenant_id: str) -> dict:
    """从现有 provider 凭证体系读取 Anthropic API key"""
    provider_manager = ProviderManager()
    configs = provider_manager.get_configurations(tenant_id)
    anthropic_config = configs.get("langgenius/anthropic/anthropic")
    return anthropic_config.credentials  # {"anthropic_api_key": "sk-...", ...}
```

**Fallback 策略：** 先查 tenant 凭证，没有则 fallback 到 `ANTHROPIC_API_KEY` 环境变量（hosting 模式，平台统一付费）。

---

### Data

#### G-6 [P0] AgentSoulConfig 新增 sdk 子配置后的向后兼容

**问题：** 已有的 agent_config_snapshots 记录 JSON 中没有 `sdk` 字段。是依赖 Pydantic default_factory 自动填充默认值（无需 migration），还是需要写数据 migration 更新已有记录？

**结论：** 无 migration。`AgentSoulConfig` 是 JSON 字段，Pydantic `default_factory` 在反序列化时自动填充缺失字段的默认值。已有记录读取时自动获得 `sdk: AgentSoulSdkConfig()` 默认值。

---

#### G-8 [P0] Agent 的工具调用记录持久化

**问题：** 一次 agent 回复可能包含多次工具调用。是存在 Message.message_metadata JSON 中，还是新建关联表，还是每个事件都是独立 Message 记录？

**结论：** 复用现有 `message_agent_thoughts` 表（每个 tool call 一行）。

**补充措施：** 对 `tool_result` 的 `observation` 字段做 **32KB 截断**。本地 Claude 实测单个 tool_result 最大 689KB，88% 存储被 tool 输出占据。截断后单 session 从 2-4MB 降到 200-400KB。`message_metadata` 只存 usage 元数据（<1KB），与现有模式一致。

---

#### G-12 [P1] message_metadata JSON 的内部结构设计

**问题：** 一次 Agent 回复可能包含 10+ 次工具调用 + thinking + 最终回复。这些全部压入 message_metadata JSON，还是拆分字段存储，还是元数据只存摘要、原始数据写文件？考虑到单次回复可能生成 100KB+ 的工具调用数据。

**结论：** 统一存 `message_agent_thoughts` 表（G-8 已确认）。`message_metadata` 只存 usage 元数据（<1KB），不塞大数据。前端 `agent_thought` 渲染逻辑已对接该表。

---

#### G-16 [P1] Redis Streams key 的生命周期管理

**问题：** 每个 task 创建一个 stream key。如果不清理，大量完成的 task stream 会占用 Redis 内存。是完成后立即删除、设 TTL 自动过期、还是不管？

**结论：** EXPIRE TTL 10 分钟自动过期。Worker 发送 `message_end` 后对 stream key 设置 `EXPIRE 600`。保留 10 分钟窗口允许前端断线重连回放，之后自动清理。

---

### Infra

#### G-7 [P0] Agent Worker 进程的优雅停止策略

**问题：** Docker/K8s 发 SIGTERM 时，Worker 可能正在执行多个 agent task。是等待当前 task 完成后退出（graceful），还是立即强制停止，还是依赖容器编排的默认 SIGTERM → SIGKILL 超时？

**结论：** Graceful shutdown。SIGTERM → 停止 brpop（不再接收新任务）→ 等待在飞 task 完成（最多 graceful_timeout=60s）→ 超时后 SIGKILL 残余子进程 → 退出。满足 K8s rolling update。

---

#### G-9 [P1] Worker crash 后任务恢复策略

**问题：** 如果 Worker 进程在执行 task 过程中崩溃（OOM / panic），已从 Redis list 取出但未完成的 task 如何处理？是丢失由用户重发，还是需要 reliable queue 机制？

**结论：** 不做恢复，用户重发即可。

**理由：** Claude SDK session 状态保存在 Anthropic 侧（通过 session_id resume），Worker crash 只丢当前 turn 的执行，不丢对话历史。用户重发消息后 Worker 用 `resume=session_id` 接上即可。POC 阶段无需额外恢复机制。

---

#### G-11 [P0] 工作空间目录在 Flask 和 Worker 之间如何共享

**问题：** Flask 需要能处理文件上传到工作空间，Worker 需要读写工作空间中的文件。两个容器如何访问同一目录？

**结论：** Host bind mount，与现有 api/worker 的 `./volumes/app/storage` 模式保持一致。

**具体方案：**
- Agent Worker 新增挂载 `./volumes/workspaces:/data/workspaces`（或合并到 `./volumes/app/storage/workspaces`）
- `init_permissions` service 同步处理权限
- 避免引入 named volume 打破现有部署约定

---

#### G-14 [P1] Agent Worker 启动前的依赖检查策略

**问题：** Worker 依赖：Claude CLI 可用、Redis 可达、DB 可连、工作空间目录可写。如果某个依赖不满足，是启动时即失败（fast fail）还是延迟到第一个 task 时才报错？

**结论：** 三层保障：

1. **启动预检（fast-fail）：** Worker 启动时检查所有依赖，任一失败 exit 1 + 明确日志。防配置错误
2. **心跳 key：** 每 30s 写 Redis TTL key。定时触发器投递 task 前先检查心跳 key 是否存活。防 Worker 死亡
3. **task 级校验：** `run_agent` 开头检查 CLI 可执行 + workspace 可写。失败时推送 error event 而不是 crash Worker。防运行时退化

---

#### G-19 [P2] Agent Worker 的 Docker 镜像策略

**问题：** Claude CLI 需要 Node.js 运行时（npm install -g @anthropic-ai/claude-code）。是在现有 API Dockerfile 中统一安装（所有 MODE 共享镜像），还是新建独立的 Dockerfile.agent-worker？

**结论：** 共享镜像 + MODE 分支。Claude CLI 安装在同一 Dockerfile 中（仅占几十 MB），对 API 容器无影响。通过 `MODE=agent_worker` 切换入口。

---

## B.2 假设（有条件实现时列出）

无。全部 P0/P1 已回答。

---

## C. 评分

| 端 | P0 回答 | P0 跳过 | P1 回答 | P1 跳过 | 得分 | 结论 |
|----|---------|---------|---------|---------|------|------|
| backend | 7/7 | 0 | 2/2 | 0 | 100 | **可实现** |
| data | 2/2 | 0 | 2/2 | 0 | 100 | **可实现** |
| infra | 2/2 | 0 | 2/2 | 0 | 100 | **可实现** |

---

## D. 结论

**全端可实现。** 可进入 writing-plans。

关键决策对 TRD 的修订点：
1. Agent 事件通道 → 独立 Redis Streams 实例（非全局配置），last_id="0" 消除竞态
2. 工具调用持久化 → message_agent_thoughts 表 + 32KB 截断（非 message_metadata）
3. API Key → 复用 model provider 凭证 + 环境变量 fallback
4. 工作空间共享 → Host bind mount（./volumes/workspaces）
5. subprocess 生命周期 → 混合模式（短命 + 复用）
6. 创建入口 → 复用 POST /apps(mode="agent")，前端加卡片
7. 停止进程 → SIGTERM + 5s SIGKILL
8. Worker 优雅停止 → graceful_timeout=60s
9. 依赖检查 → 三层保障（启动预检 + 心跳 + task 级）
