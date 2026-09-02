# 删除旧 Agent 运行时代码（agent-sdk-mvp 旧链退役）

> 状态: 已完成（代码删除）| 优先级: P1 | 日期: 2026-09-02（更新: 2026-09-03）

> **2026-09-03 执行说明**：按"先删旧链代码、不影响新链 Preview 功能、主聊天接入生产后续单独推进"的口径完成代码删除。**与本文原计划的差异**：原计划前置为"依赖 release-gate 通过 + 主聊天切到 app-runtime"，实际执行将**代码删除**与**主链路切换/release-gate**解耦——旧链运行时代码已全部移除，但主聊天切换到 app-runtime 与 release-gate 验证**未做**，留待后续需求。执行记录见 [99-归档/remove-legacy-agent-runtime-execution](../99-归档/remove-legacy-agent-runtime-execution.md)。

## 一句话

删除 agent-sdk-mvp 旧方案遗留的运行时代码（全局 asyncio Worker + Redis 任务队列 + Claude CLI subprocess + 写 Conversation/Message 表），将主聊天链路统一收敛到新的 app-runtime 容器方案。

## 关联文档

- 总体规划: [roadmap](../00-总体规划/roadmap.md)
- 当前主线规划: [claude-agent-sdk-client-migration-roadmap](../00-总体规划/claude-agent-sdk-client-migration-roadmap.md)（M5 CLI 遗留清理 / M6 归档的落地承接）
- 旧方案归档族: [agent-sdk-mvp-legacy](../99-归档/agent-sdk-mvp-legacy/README.md)
- 取代方案架构: [app-runtime-architecture](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- 迁移验收（收尾更新已点名"旧全局 Worker 链待独立退役"）: [claude-agent-sdk-client-migration 测试验收](../08-测试验收/claude-agent-sdk-client-migration.md)
- 相关背景债务: [post-deletion-debt](./post-deletion-debt.md)

## 背景（代码查实基线，2026-09-02）

平台存在**两套并行 agent 运行时**：

- **旧链（本需求要删除的对象）**：`console/agent/chat.py` 等 chat controller → `AgentAppService`（`lpush` 到 Redis `agent_tasks` 队列）→ 全局 `agent_worker` 进程 `brpop` 消费 → `ClaudeAdapter` 起 `claude` CLI subprocess → 结果通过 `asyncio.to_thread` 同步写 `Conversation` / `Message` / `MessageAgentThought` 表。这是 agent-sdk-mvp「Claude session 走数据库」方案的实现，**目前仍是主聊天链路**。
- **新链（保留）**：Console Preview API → Node Agent → 每 App 一个 Docker 容器内的 Runner → 官方 `claude-agent-sdk`（`claude_agent_sdk_runtime.py`）→ session 走容器内文件、PG 只存权限/状态索引。目前只有 Preview 链路在用。

设计层面旧方案已被 app-runtime 取代并整族归档（见上方链接），但**运行时代码尚未退役**。本需求负责代码层面的删除与主链路切换。

## 待删 / 待处置清单（代码事实）

| 文件 / 位置 | 处置 | 说明 |
|---|---|---|
| `api/core/agent_sdk/worker.py`（451 行） | 删除 | 旧全局 Worker：`brpop` `agent_tasks`、调 `ClaudeAdapter`、`_save_results` 写 `Conversation`/`Message`/`MessageAgentThought` |
| `api/core/agent_sdk/adapter.py`（244 行） | 删除 | `ClaudeAdapter`：`asyncio.create_subprocess_exec` 起 `claude` CLI（`CLAUDE_CLI_PATH`），解析 stream-json |
| `api/core/agent_sdk/event_translator.py`（178 行） | 删除 | 仅被 `worker.py` 使用 |
| `api/entrypoints/agent_worker.py`（126 行） | 删除，但先抽出 `build_redis_url` | **牵连点**：`agent_node.py:130` 仍 `from entrypoints.agent_worker import build_redis_url`；删前需把该工具函数移到共享位置（如 `core/agent_sdk` 或 redis 工具模块）或在 `agent_node` 内联，否则新链 node 入口断裂 |
| `api/services/agent_app_service.py:28,121` | 改造或删除 | `AGENT_TASK_QUEUE = "agent_tasks"` 常量 + `lpush` 生产者；随主链路切换到新 Preview/app-runtime 后移除 |
| `api/controllers/console/agent/chat.py`、`console/agent_app/chat.py`、`service_api/agent/chat.py` | 改造 | 三个 chat controller 是 `AgentAppService` 的调用方（**主聊天链路**）；需切换到新 app-runtime 入口，或明确下线旧 chat 端点 |
| `api/docker/entrypoint.sh:66-67` | 删除 | `MODE=agent_worker` 分派 `exec python -m entrypoints.agent_worker` |
| `docker/docker-compose.yaml:313-319+` | 删除 | `agent_worker` service 定义 |

## 边界与风险

- **主链路切换是前置**：`worker.py`/`agent_app_service` 服务的是当前**主聊天链路**（非 Preview）。直接删会导致主聊天不可用。必须先确认主聊天已能走新 app-runtime，或产品上确认旧 chat 端点下线，才能删生产者与消费者。删除顺序应「先切流量 → 再删消费者 → 后删生产者与 entrypoint/compose」。
- **`build_redis_url` 牵连新链**：见上表，删 `agent_worker.py` 前必须先安置该函数。
- **数据模型影响**：旧链写 `Conversation`/`Message`/`MessageAgentThought`。若这些表在新链已不写入，需单独评估表本身与历史数据的去留（可能属另一需求，不在本需求删代码范围内）。
- **凭证解析差异**：`get_anthropic_runtime_credentials`（按租户/App 解析真凭证）当前只被旧链调用；切换主链路时需确认新链的凭证注入已覆盖等价能力（参见 agent-config-injection）。
- 删除前必须按引用图重新扫描一次（本清单以 2026-09-02 代码为准，可能过期）。

## 验收标准（草稿）

- 主聊天链路走新 app-runtime，旧 `agent_tasks` 队列无生产者、无消费者。
- 上述待删文件从仓库移除，`grep` 无残留引用（`ClaudeAdapter` / `AGENT_TASK_QUEUE` / `agent_worker` / `event_translator` 全 0 命中，测试目录除外）。
- `build_redis_url` 已安置，新链 node 入口正常启动。
- `entrypoint.sh` 与 `docker-compose.yaml` 不再有 `agent_worker` 分派 / service。
- 相关旧测试同步清理。
