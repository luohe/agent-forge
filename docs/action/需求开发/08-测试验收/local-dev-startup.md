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

### 长服务（需用户明确要求才启动）

| 脚本 | 用途 | 关键行为 |
|------|------|---------|
| [`dev/start-docker-compose`](dev/start-docker-compose) | 起中间件栈（db / redis 等）：`docker-compose.middleware.yaml` | **api/worker 的前置依赖**，先起它 |
| [`dev/start-api`](dev/start-api) | 起后端 API：先 `flask db upgrade` 自动迁移，再 `python -m app` | 监听 `http://localhost:5001`，会自动执行 DB 迁移 |
| [`dev/start-web`](dev/start-web) | 起前端：`pnpm install` 后 `pnpm --dir web dev:vinext` | 默认 `http://localhost:3000`，以启动日志实际输出为准 |
| [`dev/start-worker`](dev/start-worker) | 起 Celery worker，处理异步任务 | 默认队列含 `agent_app`（Agent SDK App 容器运行时相关）；支持 `-q/--queues`、`-c/--concurrency`、`-e/--env-file` |
| [`dev/start-beat`](dev/start-beat) | 起 Celery Beat 定时调度器 | 按计划把周期任务投递到 worker 队列 |

## 典型验证流程

**首次准备（新环境）：**
1. `dev/setup` — 拷贝 `.env` 模板 + 安装 api/web 依赖。
2. 按需修改 `api/.env`、`web/.env.local`、`docker/middleware.env`。

**跑起完整栈做端到端验证（用户明确要求启动时）：**
1. `dev/start-docker-compose` — 起中间件（后台 `-d`）。
2. `dev/start-api` — 起后端（自动迁移 + 监听 5001）。
3. `dev/start-worker` — 起异步 worker（如验证涉及数据集、插件、agent_app 等异步链路）。
4. `dev/start-web` — 起前端（3000），在浏览器验证功能。
5. 如涉及定时任务，另起 `dev/start-beat`。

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
