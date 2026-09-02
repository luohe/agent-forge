# 执行记录：删除旧 Agent 运行时代码（agent-sdk-mvp 旧链退役）

> 状态: 已归档 | 日期: 2026-09-03 | 类型: 执行快照（一次性产出）

## 关联文档

- 需求来源: [remove-legacy-agent-runtime](../01-需求池/remove-legacy-agent-runtime.md)
- 总体规划: [roadmap](../00-总体规划/roadmap.md)（运行分区 · 迁移收尾）
- 取代方案架构: [app-runtime-architecture](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- 相关背景债务: [post-deletion-debt](../01-需求池/post-deletion-debt.md)

## 背景与执行口径

平台此前并存两套 agent 运行时：旧链（全局 asyncio Worker + Redis `agent_tasks` 队列 + Claude CLI subprocess + 直写 `Conversation`/`Message`/`MessageAgentThought` 表，仍是主聊天链路）与新链（Console Preview → Node Agent → 每 App 一个 Docker 容器内 Runner → 官方 `claude-agent-sdk`，仅 Preview 在用）。

本次执行口径：**删除旧链运行时代码，不影响新链 Preview 功能；主聊天接入生产（切到 app-runtime）后续单独推进**。因此代码删除与"主链路切换 / release-gate 验证"解耦——后两者本次不做。

## 删除范围（实际执行，2026-09-03）

共 33 个文件：删除 22 / 修改 9 / 新增 2。

### 删除的旧链运行时代码

| 文件 | 说明 |
|---|---|
| `api/core/agent_sdk/worker.py` | 全局 Worker（`brpop agent_tasks`、`_save_results` 写 DB）|
| `api/core/agent_sdk/adapter.py` | `ClaudeAdapter`，起 `claude` CLI subprocess |
| `api/core/agent_sdk/event_translator.py` | 仅被 worker.py 使用 |
| `api/core/agent_sdk/workspace.py` | `ensure_workspace`，确认死代码，新链不用 |
| `api/core/agent_sdk/types.py` | `TaskPayload`/`AgentEvent`/`TranslatedEvent`/`SdkExecutionConfig`/`TokenUsage`，全部仅旧链+旧测试引用 |
| `api/entrypoints/agent_worker.py` | 旧链进程入口（`build_redis_url` 迁出后删除）|
| `api/services/agent_app_service.py` | 旧链生产者（`lpush agent_tasks`）+ 前端读接口 |
| `api/controllers/console/agent/chat.py` | 旧链 chat controller |
| `api/controllers/console/agent_app/`（整目录）| 旧链 chat controller |
| `api/controllers/service_api/agent/`（整目录）| 旧链 chat controller |
| 10 个配套旧测试 | worker/adapter/event_translator/workspace/types/agent_worker_entrypoint + agent_app_service + 3 个 chat controller 测试 |

### 修改的保留文件

- `api/core/agent_sdk/__init__.py`：移除 `types` 导出，保留 `exceptions` 导出。
- `api/controllers/console/__init__.py`：删除 `agent_chat`/`agent_app_chat` 的 import 与 `__all__` 项（保留 `agent_preview_sessions`/`agent_roster`）。
- `api/controllers/service_api/__init__.py`：删除 `agent_chat` 的 import 与 `__all__` 项。
- `api/docker/entrypoint.sh`：删除 `MODE=agent_worker` 分派（保留 `agent_runner`/`agent_node`）。
- `docker/docker-compose.yaml`、`docker/docker-compose-template.yaml`：删除 `agent_worker` service（保留 profile 门控的 `agent_node`）。
- `api/core/agent_sdk/adapters/pg_node_registrar.py`、`redis_runtime_state.py`、`api/entrypoints/agent_node.py`：清理指向已删文件的历史类比注释。

### 新增（`build_redis_url` 安置）

- `api/core/agent_sdk/node/redis_url.py`：`build_redis_url` 从旧链 `agent_worker.py` 迁到此处，新链 `agent_node.py` 改用新位置（新链 node 入口依赖它，是删除旧 entrypoint 的前置）。
- `api/tests/unit_tests/core/agent_sdk/node/test_redis_url.py`：配套测试。

## 对原需求文档清单的修正

1. **`api/core/agent_sdk/credentials.py` 保留**（原文档"凭证解析当前只被旧链调用"已过期）：新链 `tasks/create_agent_app_instance_task.py` 也在调用 `get_anthropic_runtime_credentials`。
2. **补删 `docker/docker-compose-template.yaml`**：原清单只列了生产 `docker-compose.yaml`，遗漏了同步的模板文件。
3. **`api/core/agent_sdk/exceptions.py` 整体保留**：`AppInstance*` / `PathOutsideApp` / `CredentialNotFoundError` 等被新链 preview_sessions / local_file_store / credentials 直接依赖；`Adapter*` 异常虽属旧链语义，但与保留异常共享继承链且被新链契约测试断言，不做超范围拆解。
4. **`api/controllers/console/agent/error.py` 保留**：新旧共享（新链 preview_sessions 使用 `AppInstance*HTTPError`）。

## 验证结果

- 活代码关键符号残留 **0**：`ClaudeAdapter` / `AGENT_TASK_QUEUE` / `agent_tasks` / `event_translator` / `AgentAppService` / `entrypoints.agent_worker` / `agent_sdk.worker`/`.adapter`/`.types`/`.workspace` 全部 0 命中（测试目录外）。
- 单元测试：`api/tests/unit_tests/core/agent_sdk/` + 新链 `test_create_agent_app_instance_task.py` 共 **205 passed**，无 collection error。
- 新链入口 `entrypoints/agent_node.py`、`entrypoints/agent_runner.py`、`core.agent_sdk`、两个 controllers 包均可导入。
- `docker-compose.yaml` 语法有效（`docker compose config` 通过）；`dev/ty-check` 通过。
- **既有问题（与本次无关）**：`api/tests/unit_tests/controllers/` 下有一批既有 collection error（引用早已不存在的 `core.app.apps.agent_app`、`controllers.console.app.workflow`），经 `git stash` 对比确认删除前即存在。

## 遗留 / 后续

- **主聊天链路切换到 app-runtime**：本次未做，需单独推进（依赖 [agent-app-runtime-release-gate](../01-需求池/agent-app-runtime-release-gate.md)）。删除旧链后，原三个 chat 端点已下线。
- **数据模型去留**：`Conversation`/`Message`/`MessageAgentThought` 表本身与历史数据未处理（`MessageAgentThought` 仍被 Dify 基座多处引用），属另一需求范围。
- 以上结论以 2026-09-03 代码为准，后续引用需回查当前代码验证。
