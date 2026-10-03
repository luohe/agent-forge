# 本地启动与验证 — dev 目录脚本指南

> 状态: 已完成 | 日期: 2026-08-29

## 背景

本地构建、启动、校验统一收敛到仓库根目录的 [`dev/`](dev/) 目录。每次需要真实启动项目做验证时，**先到 `dev/` 找现成脚本，不要手敲零散命令**。这些脚本已封装好路径切换、`.env` 加载、依赖安装、数据库迁移等前置步骤，避免遗漏和环境漂移。

## 范围

覆盖 `dev/` 下所有可执行脚本的用途、运行方式、前置依赖，以及一次典型的本地验证流程。仅描述本地开发环境；生产部署形态见对应需求的发布运维文档。

## 运行约定

- **一律从仓库根目录运行**，脚本内部会自行 `cd` 到 `api/` 或仓库根。例如：`dev/start-api`、`dev/reformat`。
- 脚本会自动处理路径，不要在 `dev/` 目录内直接 `cd dev && ./start-api`（虽然也能跑，但统一从根目录调用更一致）。
- **长服务脚本（start-*）会占用终端持续运行**。根 `CLAUDE.md` 约束：不要把启动长服务当作常规 agent 工作，除非用户明确要求。日常验证优先用一次性校验脚本（见下）。

## 脚本清单

### 一次性命令（可日常运行）

| 脚本 | 用途 | 前置依赖 |
|------|------|---------|
| [`dev/setup`](dev/setup) | 首次初始化：复制三份 `.env` 模板（api / web / middleware），并安装依赖（`uv sync --group dev` + `pnpm install`） | 干净 checkout 后先跑一次 |
| [`dev/sync-uv`](dev/sync-uv) | 校验 `uv.lock` 与 `pyproject.toml` 是否同步（`uv lock --project api`） | 改动依赖后 |
| [`dev/update-uv`](dev/update-uv) | 升级并刷新锁文件（`uv lock --upgrade` + `--check`） | 需要升级依赖时 |
| [`dev/reformat`](dev/reformat) | 代码格式化与静态检查：`lint-imports` + `ruff check --fix` + `ruff format` + `dotenv-linter` + `pyrefly` | 提交前 |
| [`dev/ty-check`](dev/ty-check) | 运行 `ty` 类型检查（`uv run --directory api --dev ty check`） | 类型验证 |
| [`dev/pyrefly-check-local`](dev/pyrefly-check-local) | 本地 `pyrefly` 类型检查，支持只检查指定路径（如 `dev/pyrefly-check-local api/services/xxx.py`） | 类型验证 |
| [`dev/build-agent-app`](dev/build-agent-app) | 构建 Agent App 运行时镜像 `agentforge-app:latest`；自动注入 PyPI 镜像源+超时放宽，构建后还原 `api/Dockerfile` | `dev/start-agent-node` 的前置 |

### 长服务（需用户明确要求才启动）

| 脚本 | 用途 | 关键行为 |
|------|------|---------|
| [`dev/start-docker-compose`](dev/start-docker-compose) | 起中间件栈（db / redis 等）：`docker-compose.middleware.yaml` | **api/worker 的前置依赖**，先起它 |
| [`dev/start-api`](dev/start-api) | 起后端 API：先 `flask db upgrade` 自动迁移，再 `python -m app` | 监听 `http://localhost:5001`，会自动执行 DB 迁移 |
| [`dev/start-web`](dev/start-web) | 起前端：`pnpm install` 后 `pnpm --dir web dev:vinext` | 默认 `http://localhost:3000`，以启动日志实际输出为准 |
| [`dev/start-worker`](dev/start-worker) | 起 Celery worker，处理异步任务 | 默认队列含 `agent_app`（Agent SDK App 容器运行时相关）；支持 `-q/--queues`、`-c/--concurrency`、`-e/--env-file` |
| [`dev/start-beat`](dev/start-beat) | 起 Celery Beat 定时调度器 | 按计划把周期任务投递到 worker 队列 |
| [`dev/start-agent-node`](dev/start-agent-node) | 起 App Node Agent（`entrypoints.agent_node`）：用 host docker socket 管理每个 Agent app 的容器、代理 Runner 的 SSE、向 Redis/PG 上报心跳 | **Agent preview / App 容器运行时的前置依赖**；监听 `127.0.0.1:8100`（loopback，G-12）；见下方专节 |

### Agent Node Agent（`start-agent-node`）专节

Agent preview 会话（`/agents/<id>/configure` 的预览面板）走「浏览器 ↔ Console API ↔ **Node Agent** ↔ 容器内 Runner」三跳。前四个长服务只起到 Console API 这一层；**要真正跑通 preview 对话（发消息、mid-turn、子 agent、旁观），必须另起 Node Agent**，否则 api 找不到可用节点，preview 一直停在 initializing 或报实例不可用。

**前置：先构建 App 运行时镜像**（Node Agent 为每个 app 拉起的容器用它，默认 tag `agentforge-app:latest`）：

```bash
# 推荐方式：用封装脚本，自动注入国内 PyPI 镜像源 + 超时放宽，构建完自动还原 Dockerfile
dev/build-agent-app

# 或手动（注意：国内网络下 uv 默认走 PyPI，拉 91MB 的 claude-agent-sdk 容易超时；
# 若要换源需把 UV_INDEX_URL 内联到 RUN 命令前，--build-arg 会被静默丢弃，
# 因为 api/Dockerfile 没声明对应 ARG）
docker build -f api/Dockerfile --target agent-runner -t agentforge-app:latest .
```

> **为什么有 `dev/build-agent-app`**：`api/Dockerfile` 的 `RUN uv sync`（第 28/154 行）没有声明 `UV_INDEX_URL` 的 `ARG`，所以 `docker build --build-arg UV_INDEX_URL=...` 会被 Docker 静默丢弃，`uv` 仍走默认 PyPI，国内网络拉 `claude-agent-sdk`(91MB) 必然超时。脚本把镜像源 + `UV_HTTP_TIMEOUT=300` 内联注入 `RUN` 命令前，不依赖 `ARG`；用 `trap` 保证无论成败都还原 Dockerfile，不污染仓库。可用 `PYPI_MIRROR=` / `TAG=` / `UV_HTTP_TIMEOUT=` 环境变量覆盖默认值。

**dev 默认（脚本内置，可用 shell 环境变量覆盖）：**

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `AGENT_NODE_ID` | `node-local` | 节点标识；启动时注册进 PG `nodes` 表 |
| `AGENT_NODE_INTERNAL_URL` | `http://127.0.0.1:8100` | api/worker 找到本节点的地址；单机 dev 即 localhost |
| `AGENT_NODE_BIND_HOST` / `AGENT_NODE_BIND_PORT` | `127.0.0.1` / `8100` | 绑定 loopback（G-12：不暴露公网） |
| `AGENT_APP_IMAGE` | `agentforge-app:latest` | 每个 app 容器的镜像 |
| `AGENT_NODE_APPS_ROOT` | `$HOME/.agentforge/agent-apps` | 每个 app 的 `{workspace,claude}` 宿主目录（须在 Docker Desktop 共享路径内） |
| `AGENT_NODE_CONTROL_TOKEN` | `dev-node-control-token` | API、Worker 与 Node Agent 之间的本地控制面凭证；三个启动脚本共同加载 `dev/_agent-node-control-token`，调用方已导出的值优先 |

Runner credential 不再提供部署级示例值；Node 按 App instance 与 generation 自动生成并仅注入目标容器。`dev/start-agent-node` 不再导出失效的 `AGENT_RUNNER_TOKEN`。

**凭证（关键）：** Agent 容器不再读取或继承 `api/.env`/启动 shell 中的 `ANTHROPIC_API_KEY`、`ANTHROPIC_AUTH_TOKEN`、真实 `ANTHROPIC_BASE_URL` 等 Provider key 或真实上游 URL；启动脚本也不再把这些变量作为容器凭据说明或导出。容器只持 Node 模型代理地址、逻辑模型名和无权限占位认证值；Node 从当前完整 Snapshot 的 `credential_ref` 解析并解密 Provider 凭据。保存输入可省略 ref，但后端必须在写入 Snapshot 前固化；运行时不会猜测默认凭据。

**Docker socket（macOS）：** 脚本在 `DOCKER_HOST` 未设时自动解析当前 docker context 的 endpoint（Docker Desktop 的 socket 不在 `/var/run/docker.sock`）。需要 Docker Desktop 正在运行。

**启动：**

```bash
dev/start-agent-node
```

## 典型验证流程

**首次准备（新环境）：**
1. `dev/setup` — 拷贝 `.env` 模板 + 安装 api/web 依赖。
2. 按需修改 `api/.env`、`web/.env.local`、`docker/middleware.env`。

**跑起完整栈做端到端验证（用户明确要求启动时）：**
1. `dev/start-docker-compose` — 起中间件（后台 `-d`）。
2. `dev/start-api` — 起后端（自动迁移 + 监听 5001）。
3. `dev/start-worker` — 起异步 worker（如验证涉及数据集、插件、agent_app 等异步链路）。
4. `dev/start-agent-node` — 起 Node Agent（**验证 Agent preview / App 容器运行时时必起**；需先构建 `agentforge-app:latest` 镜像，见上方专节）。
5. `dev/start-web` — 起前端（3000），在浏览器验证功能。
6. 如涉及定时任务，另起 `dev/start-beat`。

> **Agent preview 端到端最小集**：中间件 + api + worker + **agent-node** + web 五个服务缺一不可。少了 worker，实例 provision/refresh 的 Celery 任务不执行；少了 agent-node，Console API 找不到节点，preview 起不来。

**只做代码正确性校验（无需起服务）：**
- `dev/reformat` — 格式化 + lint。
- `dev/ty-check` 或 `dev/pyrefly-check-local <路径>` — 类型检查。

## 风险与注意

- `start-api` 会自动执行 `flask db upgrade`，在共享数据库上运行前需确认迁移安全。
- 长服务会持续占用终端；agent 环境下不要作为常规步骤自行拉起，遵守根 `CLAUDE.md` 约束。
- 端口以启动日志为准；本文档记录的 5001/3000 可能因本地 `.env` 覆盖而不同。
- 脚本内容可能随代码演进变化，引用前若有疑问回查 `dev/` 下实际脚本。

## 关联参考

- 脚本目录: [`dev/`](dev/)
- 工作约束: 根 [`CLAUDE.md`](CLAUDE.md)（后端命令从根目录运行；不把启动长服务当常规 agent 工作）
- Agent App 容器运行时验收: [claude-agent-sdk-client-migration](docs/action/需求开发/08-测试验收/claude-agent-sdk-client-migration.md)
