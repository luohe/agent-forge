# Task 1: 整体架构删除 — 保证删除后项目可正常启动运行

> 状态：待执行
> 前置条件：无
> 验收标准：`docker compose up` 启动 api + worker + web + plugin_daemon + 中间件，无报错；前端可正常登录和使用知识库等保留功能

---

## 概述

删除 5 个容器服务 + 2 个网络 + 2 个代码目录，以及所有 Flask API 和前端中对它们的引用。按「修改入口 → 清理引用 → 删除目录」的顺序执行，确保每一步后项目仍可启动。

---

## 第一步：后端入口修改（保证 Flask 能启动）

### 1.1 `api/app_factory.py` — 去掉 Socket.IO 包装

当前 Flask 应用被包在 `socketio.WSGIApp` 里，删除 ext_socketio 后会崩。

修改：
- [ ] 移除 `import socketio`
- [ ] 移除 `from extensions.ext_socketio import sio`
- [ ] 将 `create_app()` 返回值从 `tuple[socketio.WSGIApp, DifyApp]` 改为 `DifyApp`
- [ ] 删除 `sio.app = app` 和 `socketio_app = socketio.WSGIApp(sio, app)` 行
- [ ] 调整所有调用 `create_app()` 的地方（`api/app.py` 等）适配新签名

### 1.2 `api/controllers/console/__init__.py` — 移除 agent/socketio 路由注册

- [ ] 移除 `from .socketio import workflow as socketio_workflow` 及注册
- [ ] 移除 `from .agent import composer as agent_composer` 及注册
- [ ] 移除 `from .agent import roster as agent_roster` 及注册
- [ ] 移除 `agent`, `agent_app_access`, `agent_app_feature`, `agent_app_sandbox`, `agent_config_inspector`, `agent_drive_inspector` 的 import 和 `__all__` 注册

### 1.3 `api/configs/feature/__init__.py` — 移除已删服务的配置项

- [ ] 移除 `CODE_EXECUTION_ENDPOINT` 及相关 sandbox 配置
- [ ] 保留 `AGENT_BACKEND_*` 配置项暂时（后续 Agent Engine 复用这些 key）

### 1.4 `api/core/workflow/node_factory.py` — 移除 agent 节点注册和 CodeExecutor

- [ ] 移除 agent/agent_v2 节点类的 import 和注册
- [ ] 移除 `from core.helper.code_executor.code_executor import CodeExecutor` 相关
- [ ] 移除 `DefaultWorkflowCodeExecutor` 类
- [ ] 移除 `CodeExecutorJinja2TemplateRenderer` 引用

### 1.5 `api/core/prompt/advanced_prompt_transform.py` — 替换 Jinja2 依赖

- [ ] 将 `from core.helper.code_executor.jinja2.jinja2_formatter import Jinja2Formatter` 改为直接使用 Python 标准 Jinja2 库（`from jinja2 import Template`），或者保留 `code_executor/jinja2/jinja2_formatter.py` 这一个文件

### 1.6 `api/services/app_generate_service.py` — 移除已删 AppMode 分支

- [ ] 移除 `case AppMode.AGENT:` 分支（AgentAppGenerator 引用）
- [ ] 移除 `case AppMode.AGENT_CHAT:` 分支（AgentChatAppGenerator 引用）
- [ ] 移除 `case AppMode.COMPLETION:` 分支（CompletionAppGenerator 引用）
- [ ] 移除 `case AppMode.CHAT:` 分支（ChatAppGenerator 引用）
- [ ] 暂时保留 `case AppMode.ADVANCED_CHAT:` 和 `case AppMode.WORKFLOW:`（后续改造）
- [ ] 移除对应的 import 语句

---

## 第二步：后端关联代码删除

### 2.1 随 `agent_backend` 删除的模块

| 路径 | 说明 |
|------|------|
| `api/clients/agent_backend/` | 整目录 — Agent Backend HTTP+SSE 客户端 |
| `api/configs/extra/agent_backend_config.py` | Agent Backend 连接配置 |
| `api/core/app/apps/agent_app/` | 整目录 — Agent App Generator/Runner |
| `api/core/app/apps/agent_chat/` | 整目录 — Legacy Agent Chat Runner |
| `api/core/app/apps/chat/` | 整目录 — EasyUI Chat Runner |
| `api/core/app/apps/completion/` | 整目录 — Completion Runner |
| `api/core/app/apps/common/` | 整目录 — 上述 Runner 的共享辅助逻辑 |
| `api/core/agent/` | 整目录 — FC/CoT Agent Runner |
| `api/core/workflow/nodes/agent_v2/` | 整目录 — Workflow Agent V2 节点 |
| `api/core/workflow/nodes/agent/` | 整目录 — Workflow Legacy Agent 节点 |
| `api/controllers/console/app/agent.py` | Agent 控制器 |
| `api/controllers/console/app/agent_app_access.py` | Agent App 权限 |
| `api/controllers/console/app/agent_app_feature.py` | Agent App 功能配置 |
| `api/controllers/console/app/agent_app_sandbox.py` | Agent App 沙箱配置 |
| `api/controllers/console/app/agent_config_inspector.py` | Agent 配置检查 |
| `api/controllers/console/app/agent_drive_inspector.py` | Agent Drive 检查 |
| `api/controllers/inner_api/agent/` | 整目录 — Agent 内部 API |
| `api/controllers/inner_api/plugin/agent_config.py` | Plugin 反向调用 Agent 配置 |
| `api/controllers/inner_api/plugin/agent_drive.py` | Plugin 反向调用 Agent Drive |
| `api/services/agent_app_feature_service.py` | Agent App 功能服务 |
| `api/services/agent_app_sandbox_service.py` | Agent App 沙箱服务 |
| `api/services/agent_config_service.py` | Agent 配置服务 |
| `api/services/agent_drive_service.py` | Agent Drive 服务 |
| `api/services/agent_file_request_service.py` | Agent 文件请求服务 |
| `api/services/agent_tool_inner_service.py` | Agent 工具内部服务 |
| `api/services/agent/` | 整目录 — Agent 服务集合 |
| `api/tasks/agent_backend_session_cleanup_task.py` | Agent 会话清理任务 |

### 2.2 随 `sandbox` 删除的模块

| 路径 | 说明 |
|------|------|
| `api/core/helper/code_executor/code_executor.py` | Sandbox HTTP 调用客户端 |
| `api/core/helper/code_executor/code_node_provider.py` | Code 节点 Provider |
| `api/core/helper/code_executor/template_transformer.py` | 模板转换器 |
| `api/core/helper/code_executor/javascript/` | 整目录 — JS 代码转换 |
| `api/core/helper/code_executor/python3/` | 整目录 — Python 代码转换 |

**保留**：`api/core/helper/code_executor/jinja2/` — 纯 Jinja2 模板格式化器，被 RAG 的 AdvancedPromptTransform 使用，不依赖 Sandbox HTTP 调用

### 2.3 随 `api_websocket` 删除的模块

| 路径 | 说明 |
|------|------|
| `api/extensions/ext_socketio.py` | Socket.IO 扩展初始化 |
| `api/controllers/console/socketio/` | 整目录 — Socket.IO 事件处理 |
| `api/repositories/workflow_collaboration_repository.py` | 协作仓储 |
| `api/services/workflow_collaboration_service.py` | 协作服务 |

### 2.4 同步删除的其他模块

| 路径 | 说明 | 原因 |
|------|------|------|
| `api/core/model_manager.py` | 多模型调度+负载均衡 | 只用 Claude SDK |
| `api/core/provider_manager.py` | Provider 配置解析 | 同上 |
| `api/core/llm_generator/` | 整目录 — LLM 辅助生成 | 对话命名/摘要由 Claude SDK 直接做 |
| `api/core/moderation/` | 整目录 — 内容审核模块 | Claude SDK 自带安全机制 |
| `api/core/memory/` | 整目录 — 对话历史 TokenBufferMemory | Claude SDK 自管理对话上下文 |
| `api/core/callback_handler/` | 整目录 — LLM 回调 | 不需要 |
| `api/core/external_data_tool/` | 整目录 — 外部数据注入 | MCP Tool 替代 |
| `api/core/tools/builtin_tool/` | 整目录 — 内置工具定义 | Claude SDK 内置 18+ 工具 |
| `api/core/trigger/` | 整目录 — 触发器系统 | AgentForge 用 Hooks 替代 |
| `api/core/hosting_configuration.py` | 托管模型配置 | 不需要 |

---

## 第三步：前端清理

### 3.1 页面/路由删除

| 路径 | 说明 |
|------|------|
| `web/app/(shareLayout)/` | 整目录 — WebApp 分享页面（含 agent/chat/chatbot/completion/workflow） |
| `web/app/(humanInputLayout)/` | 整目录 — HIL 独立布局 |

### 3.2 前端组件清理（不删目录，删引用）

Workflow 组件中的 collaboration 和 agent-v2 节点深度嵌入 `web/app/components/workflow/` 主组件中，**整体删除风险高**。Task 1 阶段采取**降级策略**：

- [ ] `web/app/components/workflow/collaboration/` — 保留目录但将 `collaborationManager` 所有方法改为 no-op（空实现），不触发 WebSocket 连接
- [ ] `web/app/components/workflow/nodes/agent-v2/` — 保留目录但节点注册时跳过（或 UI 上隐藏）
- [ ] `web/app/components/workflow/nodes/agent/` — 同上

### 3.3 前端 Agent 页面处理

`web/app/(commonLayout)/agents/` 和 `web/features/agent-v2/` 是 Agent V2 的前端入口。由于后续 Agent Engine 仍需要 Agent 页面，**暂时保留这些页面**，但其 API 调用会 404（后端已删）。

- [ ] 在前端路由中暂时隐藏 agents 入口（导航菜单移除链接），不删代码
- [ ] 后续 Task 中重写这些页面对接 Agent Engine

### 3.4 前端环境变量

- [ ] `web/env.ts` — `NEXT_PUBLIC_SOCKET_URL` 保留但不再使用（collaboration 已 no-op）

---

## 第四步：Docker / 基础设施清理

### 4.1 `docker/docker-compose.yaml`

- [ ] 删除 `agent_backend` service 定义段
- [ ] 删除 `sandbox` service 定义段
- [ ] 删除 `local_sandbox` service 定义段
- [ ] 删除 `agent_ssrf_proxy` service 定义段
- [ ] 删除 `api_websocket` service 定义段
- [ ] 删除 `api` service 的 `depends_on.agent_backend`
- [ ] 删除 `worker` service 的 `depends_on.agent_backend`
- [ ] 删除 `api` + `worker` 环境变量中 `AGENT_BACKEND_*` 相关行
- [ ] 删除 `nginx` 环境变量中 `NGINX_SOCKET_IO_UPSTREAM` 行
- [ ] 删除底部 `networks:` 中 `agent_sandbox_network` 和 `local_sandbox_proxy_network`

### 4.2 Docker 辅助文件

- [ ] 删除 `docker/envs/core-services/dify-agent.env`（如存在）
- [ ] 删除 `docker/envs/core-services/local-sandbox.env`（如存在）
- [ ] 删除 `docker/envs/core-services/sandbox.env`（如存在）
- [ ] 删除 `docker/ssrf_proxy/squid-agent.conf.template`
- [ ] 删除 `docker/ssrf_proxy/docker-agent-entrypoint.sh`

### 4.3 Nginx 配置

- [ ] `docker/nginx/nginx.conf.template` — 删除 Socket.IO upstream 和 location 段

### 4.4 代码目录

- [ ] 删除 `dify-agent/` 整目录
- [ ] 删除 `dify-agent-runtime/` 整目录

---

## 第五步：验证清理完整性

### 5.1 后端验证

```bash
cd api/
# 检查无悬空 import
uv run python -c "from app_factory import create_app; app = create_app(); print('OK')"

# 检查无引用已删模块
grep -rn "from core.agent\|from core.app.apps.chat\|from core.app.apps.completion\|from core.app.apps.agent" . --include="*.py" | grep -v __pycache__ | grep -v test

# 检查无引用 code_executor 的 Sandbox 客户端
grep -rn "from core.helper.code_executor.code_executor\|CodeExecutor" . --include="*.py" | grep -v __pycache__ | grep -v test

# 检查无引用 ext_socketio
grep -rn "ext_socketio\|from extensions.ext_socketio" . --include="*.py" | grep -v __pycache__ | grep -v test

# 检查无引用 agent_backend client
grep -rn "from clients.agent_backend\|import agent_backend" . --include="*.py" | grep -v __pycache__ | grep -v test
```

### 5.2 前端验证

```bash
cd web/
pnpm build  # 确认 TypeScript 编译通过，无 import 错误
```

### 5.3 Docker 验证

```bash
cd docker/
docker compose config  # 确认 YAML 语法正确
docker compose up -d db_postgres redis  # 启动中间件
docker compose up api  # 启动 API，检查无 import 报错
docker compose up web  # 启动前端，检查无构建错误
```

---

## 删除后保留的服务（7+1）

| 服务 | 端口 | 说明 |
|------|------|------|
| `api` | 5001 | Flask 管理层 |
| `worker` | — | Celery Worker |
| `worker_beat` | — | Celery Beat |
| `web` | 3000 | Next.js 前端 |
| `plugin_daemon` | 5002 | 数据源 + 插件管理 |
| `nginx` | 80/443 | 反向代理 |
| `db_postgres` | 5432 | PostgreSQL |
| `redis` | 6379 | Redis |

后续 Task 新增：`agent_engine` (Node.js:5050)

---

## 删除后网络拓扑

```
default network (可出站)
├── nginx
├── web
├── api
├── worker / worker_beat
├── plugin_daemon
├── redis
├── db_postgres
└── ssrf_proxy

ssrf_proxy_network (internal, 不可直接出站)
├── api
├── worker
├── plugin_daemon
└── ssrf_proxy (唯一出口)
```

---

## 风险点与缓解

| 风险 | 缓解 |
|------|------|
| 前端 Workflow 编辑器中 collaboration 引用很深 | 降级为 no-op 而非删除，避免级联修改 |
| `AdvancedPromptTransform` 依赖 Jinja2Formatter | 保留 `code_executor/jinja2/` 子目录 |
| `app_generate_service.py` 移除多个 AppMode 后可能有未覆盖 case | 添加 default case raise NotImplementedError |
| Agent 页面暂时 404 | 导航隐藏入口，不影响其他功能 |
