<!-- 历史快照：Dify legacy 架构整理产物（Agent/Workflow 删除前）-->
<!-- 部分内容可能已过时，请结合当前代码验证 -->

<!-- STATUS: DONE -->
# Dify 整体架构

> 状态: 已归档 | 日期: 2026-09-02
>
> 本文档为历史归档（Dify 架构快照（overview）），仅作追溯参考，不代表当前架构或待办。

## 1. 一级目录职责

| 目录 | 语言/框架 | 职责 | 独立进程? | 入口文件 |
|------|-----------|------|-----------|----------|
| `api/` | Python 3.12 / Flask 3.x | 后端 API 服务 + Celery Worker + Beat 调度 | 是（API/Worker/Beat 各自独立） | `api/app.py`（API）、`api/celery_entrypoint.py`（Worker） |
| `web/` | TypeScript / Next.js (React 19) | 前端 SPA 应用 | 是（Node.js SSR 进程） | `web/app/layout.tsx` |
| `dify-agent/` | Python 3.12 / FastAPI + Pydantic-AI | Agent V2 后端服务（独立于 Flask API） | 是 | `dify-agent/src/dify_agent/` |
| `dify-agent-runtime/` | Go 1.26 | Agent 本地沙箱运行时（shellctl、CLI runner） | 是（容器 `local_sandbox`） | `dify-agent-runtime/cmd/` |
| `docker/` | YAML + Shell | Docker Compose 编排 + Nginx + SSRF Proxy | — | `docker/docker-compose.yaml` |
| `cli/` | TypeScript | difyctl CLI 命令行工具 | 否（本地 CLI） | `cli/` |
| `e2e/` | TypeScript / Playwright | 端到端测试套件 | 否 | `e2e/` |
| `packages/` | TypeScript | Monorepo 内部共享包（contracts、dify-ui、tsconfig 等） | 否 | 各子包 |
| `sdks/` | Node.js / PHP | Dify 开放 API 客户端 SDK | 否 | `sdks/nodejs-client/`、`sdks/php-client/` |
| `scripts/` | Shell / Python | 构建脚本、代码生成 | 否 | `scripts/` |
| `dev/` | YAML + Makefile | 本地开发环境配置 | — | `dev/` |

## 2. 服务拓扑图

### 文字描述

- **Nginx** 作为统一入口反向代理，将请求路由到 Web（前端 SSR）和 API 服务
- **API**（Flask + Gunicorn/Gevent）处理所有 REST 请求，通过 SSE 推送流式响应
- **Worker**（Celery）消费 Redis 队列中的异步任务（文档处理、邮件等）
- **Worker Beat**（Celery Beat）负责定时任务调度
- **Plugin Daemon**（Go/独立镜像）管理插件生命周期，API 通过 HTTP 内部调用
- **Agent Backend**（FastAPI）Agent V2 执行引擎，API 通过 HTTP 调用
- **Local Sandbox**（Go Runtime）为 Agent 提供隔离的 shell 执行环境
- **Sandbox**（DifySandbox）代码执行沙箱，API 通过 HTTP 调用
- **SSRF Proxy**（Squid）所有外部 HTTP 请求经此代理，防止 SSRF 攻击
- **PostgreSQL/MySQL** 持久化存储
- **Redis** 缓存 + Celery Broker + 分布式锁 + 限流

### Mermaid 图

```mermaid
graph TD
    Browser[浏览器] -->|HTTP/HTTPS| Nginx
    Nginx -->|/api/*| API[API Service<br/>Flask:5001]
    Nginx -->|/*| Web[Web Service<br/>Next.js:3000]
    
    API -->|HTTP:5050| AgentBackend[Agent Backend<br/>FastAPI:5050]
    API -->|HTTP:5002| PluginDaemon[Plugin Daemon<br/>Go:5002]
    API -->|HTTP:8194| Sandbox[DifySandbox:8194]
    API -->|Redis Broker| Worker[Celery Worker]
    API -->|TCP| PostgreSQL[(PostgreSQL)]
    API -->|TCP| Redis[(Redis)]
    
    Worker -->|TCP| PostgreSQL
    Worker -->|TCP| Redis
    Worker -->|HTTP:5050| AgentBackend
    
    WorkerBeat[Celery Beat] -->|Redis Broker| Worker
    
    AgentBackend -->|HTTP:5004| LocalSandbox[Local Sandbox<br/>Go:5004]
    AgentBackend -->|HTTP:5002| PluginDaemon
    AgentBackend -->|HTTP:5001| API
    AgentBackend -->|TCP| Redis
    
    LocalSandbox -->|HTTP:3128| AgentSSRF[Agent SSRF Proxy]
    API -->|HTTP:3128| SSRFProxy[SSRF Proxy<br/>Squid:3128]
    
    PluginDaemon -->|HTTP:5001| API
    PluginDaemon -->|TCP| PostgreSQL
    
    API -->|HTTPS| LLMProviders[LLM Providers<br/>OpenAI/Anthropic/...]
    API -->|TCP/HTTP| VectorDB[Vector DB<br/>Qdrant/Weaviate/...]
```

## 3. 技术栈清单

| 层 | 选型 | 版本 | 用途 |
|----|------|------|------|
| 前端框架 | Next.js (App Router) | catalog (最新) | SSR + 路由 + 页面渲染 |
| 前端 UI | React | 19 | 组件体系 |
| 前端状态 | Zustand + SWR | catalog | 全局状态 + 请求缓存 |
| 前端样式 | Tailwind CSS | catalog | 原子化 CSS |
| 后端框架 | Flask | 3.1.3 | REST API |
| 后端 WSGI | Gunicorn + Gevent | 26.x | 并发处理 |
| 异步任务 | Celery | 5.6.3 | 任务队列 |
| 数据库 ORM | SQLAlchemy + Flask-Migrate (Alembic) | — | 持久化 + 迁移 |
| 数据库 | PostgreSQL | 15 | 主存储 |
| 数据库(备选) | MySQL | 8.0 | 可选主存储 |
| 缓存/队列 | Redis | 6 | Broker + 缓存 + 锁 |
| Agent V2 | Pydantic-AI + FastAPI | 1.x / 0.136.0 | Agent 编排引擎 |
| Agent Runtime | Go + gRPC | 1.26 | 沙箱隔离执行 |
| 插件 Daemon | Go | — | 插件生命周期管理 |
| 沙箱 | DifySandbox (Go) | 0.2.15 | 代码安全执行 |
| 反向代理 | Nginx | latest | 统一入口 + SSL |
| SSRF 防护 | Squid | latest | 出站代理过滤 |
| 可观测性 | OpenTelemetry | 0.62b1 | 分布式追踪 |
| 模型运行时 | graphon (model_runtime) | 0.6.0 | 多模型 Provider 抽象层 |
| WebSocket | python-socketio + gevent-websocket | 5.13 / 0.10.1 | 实时协作 |
| Monorepo | pnpm workspace | — | 多包管理 |

## 4. Docker Compose 编排

### 服务列表

| 服务名 | 镜像 | 依赖 | 端口 | 说明 |
|--------|------|------|------|------|
| `init_permissions` | busybox | — | — | 初始化存储目录权限 |
| `api` | langgenius/dify-api:1.16.0 | db_postgres, redis, agent_backend | 5001 | Flask API 服务 (MODE=api) |
| `api_websocket` | langgenius/dify-api:1.16.0 (profile: collaboration) | db_postgres, redis | 5001 | WebSocket 协作服务 |
| `worker` | langgenius/dify-api:1.16.0 | db_postgres, redis, agent_backend | — | Celery Worker (MODE=worker) |
| `worker_beat` | langgenius/dify-api:1.16.0 | db_postgres, redis | — | Celery Beat (MODE=beat) |
| `web` | langgenius/dify-web:1.16.0 | — | 3000 | Next.js 前端 |
| `db_postgres` | postgres:15-alpine | — | 5432 | PostgreSQL 数据库 |
| `db_mysql` | mysql:8.0 (profile: mysql) | — | 3306 | MySQL 数据库(可选) |
| `redis` | redis:6-alpine | — | 6379 | Redis 缓存/队列 |
| `sandbox` | langgenius/dify-sandbox:0.2.15 | — | 8194 | 代码执行沙箱 |
| `local_sandbox` | langgenius/dify-agent-local-sandbox:1.16.0 | — | 5004 | Agent shell 沙箱 |
| `plugin_daemon` | langgenius/dify-plugin-daemon:0.6.3-local | db_postgres, redis | 5002(内)/5003(调试) | 插件守护进程 |
| `agent_backend` | langgenius/dify-agent-backend:1.16.0 | redis, plugin_daemon, local_sandbox | 5050 | Agent V2 后端 |
| `ssrf_proxy` | ubuntu/squid | — | 3128 | API 出站 SSRF 代理 |
| `agent_ssrf_proxy` | ubuntu/squid | — | 3128 | Agent 沙箱出站代理 |
| `nginx` | nginx:latest | api, web | 80/443 | 反向代理入口 |
| `weaviate` | semitechnologies/weaviate:1.27.0 (profile) | — | — | 向量数据库(可选) |

### 启动顺序

```
init_permissions → (完成后)
  ├── db_postgres (healthcheck)
  ├── redis (started)
  ├── plugin_daemon (依赖 db_postgres, redis)
  ├── local_sandbox (无依赖)
  └── agent_backend (依赖 redis, plugin_daemon, local_sandbox)
       └── api (依赖 db_postgres, redis, agent_backend)
            └── worker (同 api 依赖)
                 └── worker_beat (同 worker 依赖)
                      └── nginx (依赖 api, web)
```

## 5. 核心通信总览

| 从 | 到 | 方式 | 协议/格式 | 场景 |
|----|---|------|-----------|------|
| Browser | Nginx | HTTP/HTTPS | TCP:80/443 | 统一入口 |
| Nginx | Web (Next.js) | HTTP | TCP:3000 | 页面 SSR 渲染 |
| Nginx | API | HTTP | TCP:5001 | REST 请求代理 |
| Web (Browser) | API | HTTP + SSE | REST JSON + EventStream | 管理操作 + 对话流 |
| Web (Browser) | API | WebSocket | Socket.IO | 工作流协作编辑 |
| API | PostgreSQL | TCP | SQL (SQLAlchemy ORM) | 持久化存储 |
| API | Redis | TCP | Redis Protocol | 缓存/队列/锁/限流 |
| API → Worker | Celery Queue | Redis Broker | JSON Task Message | 异步任务分发 |
| API → Plugin Daemon | HTTP | REST JSON (内部 API Key 认证) | 插件调用/管理 |
| API → Agent Backend | HTTP | REST JSON + SSE (Bearer Token) | Agent V2 执行 |
| API → Sandbox | HTTP | REST JSON (API Key) | 代码执行 |
| API → Vector DB | TCP/HTTP | 各 DB 原生协议 | 向量存储/检索 |
| API → LLM Provider | HTTPS (经 SSRF Proxy) | 各 Provider SDK/REST | 模型推理调用 |
| Agent Backend → Local Sandbox | HTTP | shellctl REST (Auth Token) | Shell 命令执行 |
| Agent Backend → Plugin Daemon | HTTP | REST JSON | Agent 工具调用 |
| Agent Backend → API | HTTP | 内部 REST (Inner API Key) | 回调/状态更新 |
| Agent Backend → Redis | TCP | Redis Protocol | 状态/队列 |
| Plugin Daemon → API | HTTP | 内部 REST (Inner API Key) | 反向调用 Dify API |
| Plugin Daemon → PostgreSQL | TCP | SQL | 插件元数据存储 |
| Local Sandbox → Agent SSRF Proxy | HTTP | Squid Forward Proxy | 出站网络过滤 |

## 6. 核心扩展点总览

| 扩展点 | 代码位置 | 扩展方式 | 当前适配器数量 | 示例 |
|--------|----------|----------|--------------|------|
| 模型 Provider | `api/core/plugin/impl/model_runtime.py` + Plugin 方式 | 插件注册（通过 Plugin Daemon） | 通过插件动态加载 | OpenAI, Anthropic, Google, Azure 等 |
| 向量数据库 | `api/core/rag/datasource/vdb/` + `providers/vdb/` | Workspace Provider 包（uv sources） | 30 个 | Qdrant, Weaviate, Milvus, PgVector, Elasticsearch 等 |
| 存储后端 | `api/extensions/storage/` | 适配器模式（`base_storage.py` 基类） | 13 个 | AWS S3, Azure Blob, 阿里云 OSS, 腾讯 COS, Google Cloud 等 |
| 工具 | `api/core/tools/` | 多类型：builtin_tool / custom_tool / plugin_tool / mcp_tool / workflow_as_tool | 5 种类型 | 搜索、计算、HTTP 请求、自定义 API |
| 插件 | Plugin Daemon + `api/core/plugin/` | 独立进程插件（Plugin Daemon 管理生命周期） | 动态加载 | 模型提供者、工具、扩展 |
| MCP | `api/core/mcp/` | MCP 客户端 + MCP 服务端 | — | MCP Server/Client 双向支持 |
| 代码执行 | Sandbox + Local Sandbox | HTTP API 调用隔离容器 | 2 个（通用/Agent 专用） | Python/JS 代码运行 |
| 追踪/日志 | `api/core/ops/` + `providers/trace/` | OpenTelemetry + 可插拔 trace provider | — | Langfuse, LangSmith 等 |
