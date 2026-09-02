# Claude Agent SDK Client 迁移（App 容器运行时）— 测试验收

> 状态: 已完成（核心链路真实验证）| 日期: 2026-08-30

## 2026-08-30 收尾更新

第一期功能主体已收尾并经真实浏览器 E2E 验证，本节为准，下方 08-29 记录保留备查（部分描述已过时，见「已过时项」）。

- **真实 E2E 已跑通**：浏览器 ↔ Console API ↔ Node Agent ↔ Runner 三段链路在本机真实容器上验证通过 —— 冷启动、多轮、Stop（中性保留文本）、刷新恢复、会话 resume（Runner 重启后复用持久会话）、删除资源回收（容器 + 本地目录 + DB 行 + Redis 键全清）。
- **Task 15 旧运行时清理（新链路部分）已完成**：`DifySessionStore` / `redis_session_streams` / `sqlalchemy_agent_session_repository` / `owner_generation` / `XREADGROUP` 在 `api/core/agent_sdk`、`api/controllers/console` 全 0 命中；`dify_session_store.py`、`redis_session_streams.py` 已删。

### 已过时项（08-29 阻塞项现已不成立）

- 阻塞项 1「`build_node_client()` 仍 `raise NotImplementedError`」**已不成立**：`api/controllers/console/agent/preview_sessions.py:111` 的 `build_node_client` 已接线为从可信 `nodes` 表读 `internal_url` + 构造真实 `NodeAgentClient(NodeHttpTransport())`。

### 后续项（不阻塞第一期收尾）

- **旧全局 Worker 链退役**（Task 15 剩余）：`entrypoints/agent_worker.py` → `core/agent_sdk/worker.py` → `adapter.py`（`ClaudeAdapter`）+ `event_translator.py` 仍存在，且 `agent_worker` 入口仍挂在 `api/docker/entrypoint.sh:66` 与 `docker/docker-compose.yaml` service。新 Preview 链路（Node Agent + 容器内 Runner）已不依赖这条链，但退役它牵连 entrypoint 分派与 compose service，需按引用图独立处置，不在本次收尾范围。判定：`investigate` → 旧全局 Worker 整条链待独立退役，非漏删。
- **目标环境发布门禁**：storage-opt xfs pquota 核对、节点不可用场景 E2E hook 仍需生产级目标环境，见下方 08-29 记录第 3/4 项。

---

## 2026-08-29 记录（保留备查）

> 状态: 进行中 | 日期: 2026-08-29

## 关联文档

- 任务拆解: [claude-agent-sdk-client-migration](../07-任务拆解与排期/claude-agent-sdk-client-migration.md)

## 验收范围

App 容器运行时发布门禁：浏览器 ↔ Console API ↔ Node Agent ↔ Runner 三段 SSE，每 App 一个容器 + 本地文件空间，每 Session 一个 ClaudeSDKClient。本文件记录 Task 14 的部署配置与真实 E2E 门禁的验证证据与遗留。

## 部署形态

- **控制面**（compose 默认栈）：api / worker / agent_worker / web / db / redis / plugin_daemon / nginx。**不含** App 节点。
- **App 节点**（生产：独立主机 + systemd）：`docker/agent-node/agent-node.service` 运行 `MODE=agent_node`（dify-api 镜像，已内置 claude-code CLI），经本机 Docker daemon 起 App 容器，绑 `AGENT_NODE_BIND_PORT`（默认 8100，仅内网 G-12）。
- **App 节点**（单机/开发）：compose `agent_node` service，`profiles: [agent-node]` 门控，默认不启动；`COMPOSE_PROFILES=agent-node` 开启（需挂 docker.sock，仅可信主机）。
- **App 容器**（每 App 一个）：`MODE=agent_runner`，Runner 绑容器内 127.0.0.1:8080，仅 workspace/claude 为 bind 挂载，非 root uid=1001，cap_drop ALL、no-new-privileges、无 docker.sock、storage-opt 层配额。

新增 `entrypoint.sh` 分支：`agent_runner` / `agent_node`（镜像入口按 `$MODE` 分派，样式对齐既有 `agent_worker`）。

## 自动化验证（本地可跑）

| 验证项 | 命令 | 期望 | 本次结果 |
|---|---|---|---|
| compose 生成 | `cd docker && python3 generate_docker_compose` | 生成成功 | ✅ PASS（agent_node service 就位） |
| compose 语法（默认栈） | `cd docker && docker compose -f docker-compose.yaml config` | 有效 | ✅ PASS |
| compose 语法（agent-node profile） | `cd docker && COMPOSE_PROFILES=agent-node docker compose -f docker-compose.yaml config` | 有效 | ✅ PASS |
| profile 门控（默认不启 agent_node） | `docker compose config --services`（默认） | 无 agent_node | ✅ PASS（仅 api/agent_worker 等） |
| profile 门控（启用后出现） | `COMPOSE_PROFILES=agent-node docker compose config --services` | 含 agent_node | ✅ PASS |
| E2E step 解析 | `cd e2e && npx tsx ./node_modules/@cucumber/cucumber/bin/cucumber.js --config ./cucumber.config.ts --tags "@preview-app-runtime" --dry-run` | 无 undefined step | ✅ PASS（3 scenarios / 42 steps 全部绑定） |
| entrypoint 语法 | `bash -n api/docker/entrypoint.sh` | 无语法错误 | ✅ PASS |

## 发布门禁（需目标环境 = 遗留）

真实三段 SSE 与 App 节点门禁只能在具备 Docker 节点 + Claude 端点 + 控制面 Redis/PG 的目标环境执行。命令：

```bash
E2E_START_AGENT_BACKEND=1 pnpm -C e2e e2e -- --tags "@agent-v2 and @preview-app-runtime"
```

期望：PASS，且覆盖 Task 0 Probe #1、冷启动、多轮、mid-turn、Stop（中性保留文本）、刷新恢复、节点不可用 409、双 App 隔离、容器规格断言（非 root 固定 UID / 仅 workspace+claude 为 -v 挂载 / 非只读 rootfs / drop ALL caps / 无 docker.sock / storage-opt 生效 / Runner 端口仅 127.0.0.1）。

**本次结果: ⏳ 未执行 —— 本机无目标节点环境（Docker App 节点 + 真实 Claude 端点未就绪）。** 按任务约定，环境不可用则本任务的发布门禁不得判定为完成，此处如实留空待目标环境执行。

### 阻塞项（Task 14 目标环境待接线）

> **进度更正（代码核实 2026-09-02）**：下方第 1 条已过时——`build_node_client` 已接线（commit `9667a4ed`，8-29），本条记录的是更早基线，非当前事实。第 2 条已拆为独立需求。第 3、4 条仍是目标环境遗留。

1. ~~**后端 `build_node_client()` 仍 `raise NotImplementedError`**~~ → **✅ 已接线**（`preview_sessions.py:111`）：从 `nodes` 表读 node `internal_url` → 构造 `NodeAgentClient(transport=NodeHttpTransport(), ...)`，已被 5 处 preview 端点调用；`agent_node.py:147` 亦已用真实 `RunnerHttpClient`。接线于 commit `9667a4ed`（"wire console-to-node http transport for preview sessions"，8-29），本文写于 8-30 但沿用了更早基线的描述。
2. **前端 orpc 契约生成**：本地缺 libmagic 无法安全跑契约生成（Task 12 遗留）。契约生成后，前端 `session-transport.ts` 的 list/get/stop/create/upload 迁 `consoleClient`（doc-comment 已记退出条件）。**仍成立**（`session-transport.ts` 仍手写，退出条件未满足）→ 已拆为独立需求 [contracts-regeneration-fix](../01-需求池/contracts-regeneration-fix.md)。
3. **App 容器镜像 storage-opt 配额**：依赖 overlay2 + xfs pquota，目标环境需核对存储驱动支持（Task 7 遗留）。**仍是目标环境遗留**（非代码缺口）。
4. **节点不可用场景 E2E**：`the bound App node is unavailable` step 需目标环境的节点下线钩子（停 node agent / Redis 标记 offline），当前显式抛错而非 skip。**仍是目标环境遗留**（非代码缺口）。

## 结论

部署配置（compose 模板 + .env + systemd unit + entrypoint 分支）与可执行 E2E 场景（feature + steps，dry-run 全绑定）已就位并本地验证；真实发布门禁（`E2E_START_AGENT_BACKEND=1` 三段 SSE + 容器规格 + 双 App/节点不可用）是**目标环境遗留**，未执行不判定完成。**Task 15（清理旧运行时）门禁 = 本门禁真实 E2E 全绿，未满足前不得执行。**

> **遗留去向（2026-09-02）**：主体核心链路已本地 E2E 验证、代码就位；剩余遗留已拆为独立需求，不再阻塞主体收尾：
> - 真实发布门禁 E2E + storage-opt 配额 + 节点不可用场景 → [agent-app-runtime-release-gate](../01-需求池/agent-app-runtime-release-gate.md)（目标环境遗留）。
> - 旧全局 Worker 链退役（Task 15） → [remove-legacy-agent-runtime](../01-需求池/remove-legacy-agent-runtime.md)（以上门禁通过为前置）。
> - 前端 consoleClient 迁移（契约生成） → [contracts-regeneration-fix](../01-需求池/contracts-regeneration-fix.md)。
