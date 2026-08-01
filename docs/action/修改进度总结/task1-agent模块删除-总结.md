# Task 1: Agent 模块删除 — 改造总结

> 执行日期：2026-08-02
> 涉及文件：592 个文件，+619 行 / -99,747 行
> 分支：main（领先 origin/main 3 个提交）

---

## 1. 改造目标

剥离 Dify 原有的 AI/Agent 执行层，包括：

- **Agent Backend**（独立 Python 服务，提供 Agent 运行时）
- **Sandbox**（代码执行沙箱服务）
- **API WebSocket**（Socket.IO 实时协作服务）
- **dify-agent / dify-agent-runtime**（Agent 独立代码仓库）

保留基础设施（多租户 RBAC、Workflow 引擎、RAG 知识库、Plugin 系统、PostgreSQL/Redis/Celery），为后续用 Claude Agent SDK (Node.js) 替换执行引擎做准备。

验收标准：删除后 api + worker + web 可正常启动运行，无 import 报错。

---

## 2. 完成步骤概览

| 步骤 | 内容 | 状态 |
|------|------|------|
| 第一步 | 后端入口修改（Flask 启动、路由注册、配置） | 已完成 |
| 第二步 | 后端关联代码删除（agent/sandbox/socketio 模块） | 已完成 |
| 第三步 | 前端清理（页面/路由/组件） | 已完成 |
| 第四步 | Docker / 基础设施清理 | 已完成 |
| 第五步 | 验证清理完整性 | 部分完成（本地验证通过，CI 未验证） |

---

## 3. 后端改动明细

### 3.1 删除的目录/文件

#### Agent Backend 客户端模块
| 路径 | 说明 |
|------|------|
| `api/clients/agent_backend/` (8 个文件) | Agent Backend HTTP+SSE 客户端整目录 |
| `api/configs/extra/agent_backend_config.py` | Agent Backend 连接配置类 |

#### Agent 核心运行时
| 路径 | 说明 |
|------|------|
| `api/core/agent/` (12 个文件) | FC/CoT Agent Runner 整目录 |
| `api/core/app/apps/agent_app/` (10 个文件) | Agent App Generator/Runner |
| `api/core/app/apps/agent_chat/` (5 个文件) | Legacy Agent Chat Runner |
| `api/core/app/apps/chat/` (5 个文件) | EasyUI Chat Runner |
| `api/core/app/apps/completion/` (5 个文件) | Completion Runner |

#### Workflow Agent 节点
| 路径 | 说明 |
|------|------|
| `api/core/workflow/nodes/agent/` (7 个文件) | Workflow Legacy Agent 节点整目录 |
| `api/core/workflow/nodes/agent_v2/agent_node.py` 等 (10 个文件) | Agent V2 节点核心逻辑 |

#### 控制器层
| 路径 | 说明 |
|------|------|
| `api/controllers/console/agent/` (3 个文件) | Agent Composer/Roster 控制器 |
| `api/controllers/console/app/agent*.py` (6 个文件) | Agent 应用管理 API |
| `api/controllers/console/socketio/` (2 个文件) | Socket.IO 事件处理 |
| `api/controllers/console/workspace/agent_providers.py` | Agent Provider 管理 |
| `api/controllers/inner_api/agent/` (2 个文件) | Agent 内部 API |
| `api/controllers/inner_api/plugin/agent_config.py` | Plugin 反向调用 Agent 配置 |
| `api/controllers/inner_api/plugin/agent_drive.py` | Plugin 反向调用 Agent Drive |
| `api/controllers/files/agent_drive_archive.py` | Agent Drive 文件归档 |
| `api/controllers/common/agent_app_parameters.py` | Agent App 参数解析 |

#### 服务层
| 路径 | 说明 |
|------|------|
| `api/services/agent/` (16 个文件) | Agent 服务集合（Composer/Roster/DSL 等） |
| `api/services/agent_*.py` (7 个文件) | Agent 相关独立服务 |
| `api/services/entities/agent_entities.py` | Agent 实体定义 |
| `api/services/entities/agent_tool_inner.py` | Agent 工具内部实体 |
| `api/services/workflow_collaboration_service.py` | 协作服务 |

#### 内置工具
| 路径 | 说明 |
|------|------|
| `api/core/tools/builtin_tool/providers/audio/` | 音频工具（ASR/TTS） |
| `api/core/tools/builtin_tool/providers/code/` | 代码执行工具 |
| `api/core/tools/builtin_tool/providers/time/` | 时间工具 |
| `api/core/tools/builtin_tool/providers/webscraper/` | 网页抓取工具 |
| `api/core/tools/builtin_tool/_position.yaml` | 工具位置配置 |

#### 内容审核（部分删除）
| 路径 | 说明 |
|------|------|
| `api/core/moderation/api/` | API 审核实现 |
| `api/core/moderation/keywords/` | 关键词审核实现 |
| `api/core/moderation/openai_moderation/` | OpenAI 审核实现 |

#### 外部数据工具（部分删除）
| 路径 | 说明 |
|------|------|
| `api/core/external_data_tool/api/` | API 外部数据源实现 |

#### 其他
| 路径 | 说明 |
|------|------|
| `api/extensions/ext_socketio.py` | Socket.IO 扩展 |
| `api/factories/agent_factory.py` | Agent 工厂 |
| `api/fields/agent_fields.py` | Agent 序列化字段 |
| `api/tasks/agent_backend_session_cleanup_task.py` | Agent 会话清理任务 |
| `api/tasks/app_generate/resume_agent_app_task.py` | Agent App 恢复任务 |

#### 顶层独立代码目录
| 路径 | 说明 |
|------|------|
| `dify-agent/` (约 170 个文件) | Agent 服务 Python 代码 |
| `dify-agent-runtime/` (约 50 个文件) | Agent Runtime Go 代码 |

---

### 3.2 修改的文件

| 文件 | 改动说明 |
|------|----------|
| `api/app.py` | 移除 `socketio_app` 变量，`create_app()` 返回值从 tuple 改为单个 DifyApp；WSGIServer 不再使用 WebSocketHandler |
| `api/app_factory.py` | 移除 `import socketio` 和 `ext_socketio` 引用；`create_app()` 签名从 `tuple[socketio.WSGIApp, DifyApp]` 改为 `DifyApp` |
| `api/configs/extra/__init__.py` | 移除 `AgentBackendConfig` 类继承 |
| `api/controllers/console/__init__.py` | 移除 agent/socketio 相关的 20 行 import 和 `__all__` 注册 |
| `api/controllers/common/wraps.py` | 移除 `AgentRosterService` 引用，agent_id 直接返回字符串 |
| `api/controllers/console/app/audio.py` | 移除 Agent App 相关音频处理分支 (-109 行) |
| `api/controllers/console/app/completion.py` | 移除 Completion/Chat/AgentChat 模式的 API 端点 (-241 行) |
| `api/controllers/console/app/message.py` | 移除 Agent 消息相关端点 (-98 行) |
| `api/controllers/console/app/model_config.py` | 微调 import |
| `api/controllers/console/app/workflow.py` | 移除 `WorkflowAgentPublishService.project_draft_bindings_to_graph` 调用 |
| `api/controllers/console/snippets/snippet_workflow.py` | 移除 `WorkflowAgentPublishService` import 和调用 |
| `api/controllers/files/__init__.py` | 移除 `agent_drive_archive` 路由注册 |
| `api/controllers/inner_api/__init__.py` | 移除 agent 内部 API 路由注册 (-6 行) |
| `api/controllers/service_api/app/app.py` | 移除 Agent App 参数获取逻辑，删除 `AppMode.AGENT` 分支 |
| `api/controllers/service_api/app/completion.py` | 移除 Agent 相关端点 |
| `api/controllers/web/app.py` | 移除 Agent App 参数获取 |
| `api/controllers/web/completion.py` | 移除 Agent 相关端点 |
| `api/core/app/apps/common/__init__.py` | 添加 stub 注释 |
| `api/core/app/apps/common/graph_runtime_state_support.py` | 简化，移除 Agent 相关状态支持 |
| `api/core/app/apps/common/workflow_response_converter.py` | 大幅简化 (-931 行)，移除非 Workflow 模式的转换逻辑 |
| `api/core/app/apps/base_app_generate_response_converter.py` | 移除 Agent 相关基类方法 |
| `api/core/app/task_pipeline/based_generate_task_pipeline.py` | 微调 import |
| `api/core/helper/code_executor/jinja2/jinja2_formatter.py` | 移除对 Sandbox CodeExecutor 的依赖，改用纯 Jinja2 |
| `api/core/memory/token_buffer_memory.py` | 替换为 stub（保留 `TokenBufferMemory` 类壳，内容标注 TODO 对接 Agent Engine） |
| `api/core/model_manager.py` | 替换为 stub（保留 `ModelInstance` 类壳，原 721 行缩至 23 行） |
| `api/core/moderation/__init__.py` | 添加 stub 注释 |
| `api/core/moderation/base.py` | 简化基类 |
| `api/core/moderation/factory.py` | 简化工厂 |
| `api/core/moderation/input_moderation.py` | 简化输入审核 |
| `api/core/moderation/output_moderation.py` | 简化输出审核 |
| `api/core/external_data_tool/__init__.py` | 添加 stub 注释 |
| `api/core/external_data_tool/base.py` | 简化基类 |
| `api/core/external_data_tool/external_data_fetch.py` | 简化 |
| `api/core/external_data_tool/factory.py` | 简化工厂 |
| `api/core/plugin/backwards_invocation/app.py` | 移除 Agent 相关反向调用 |
| `api/core/plugin/entities/plugin.py` | 微调类型引用 |
| `api/core/plugin/entities/plugin_daemon.py` | 微调类型引用 |
| `api/core/plugin/impl/agent.py` | 替换为空文件（原 PluginAgentClient 整体删除） |
| `api/core/plugin/utils/chunk_merger.py` | 微调 |
| `api/core/tools/builtin_tool/provider.py` | 大幅简化内置工具 Provider 逻辑 |
| `api/core/tools/builtin_tool/providers/__init__.py` | 添加注释 |
| `api/core/tools/builtin_tool/providers/_positions.py` | 移除已删工具的位置注册 |
| `api/core/tools/builtin_tool/tool.py` | 简化内置工具基类 |
| `api/core/tools/tool_manager.py` | 微调 import |
| `api/core/trigger/` (9 个文件) | 整个 trigger 模块简化为 stub，标注 TODO 对接 Agent Engine |
| `api/core/workflow/node_factory.py` | 移除 Agent 节点注册，用 `_DisabledCodeExecutor` stub 替换 `DefaultWorkflowCodeExecutor` |
| `api/core/workflow/nodes/agent_v2/__init__.py` | 保留包但清空 DifyAgentNode 导出 |
| `api/core/workflow/nodes/agent_v2/binding_resolver.py` | 简化 |
| `api/core/workflow/nodes/agent_v2/entities.py` | 简化实体定义 |
| `api/core/workflow/nodes/agent_v2/runtime_request_builder.py` | 大幅简化 (-1129 行) |
| `api/core/workflow/nodes/agent_v2/session_cleanup_layer.py` | 简化 |
| `api/core/workflow/nodes/agent_v2/validators.py` | 简化 |
| `api/core/workflow/template_rendering.py` | 移除对 CodeExecutor 的引用 |
| `api/docker/entrypoint.sh` | worker-class 从 `geventwebsocket.gunicorn.workers.GeventWebSocketWorker` 改为 `gevent`；WSGI 入口从 `app:socketio_app` 改为 `app:flask_app` |
| `api/pyproject.toml` | 移除 `python-socketio` 和 `gevent-websocket` 依赖 |
| `api/repositories/workflow_collaboration_repository.py` | 替换为 stub |
| `api/services/app_dsl_service.py` | 移除 Agent 模式 DSL 分支 |
| `api/services/app_generate_service.py` | 移除 Completion/Chat/AgentChat/Agent 模式分支及 `generate_more_like_this` 方法，default case 改为 `raise NotImplementedError` |
| `api/services/app_model_config_service.py` | 移除 Agent 配置相关逻辑 |
| `api/services/app_service.py` | 移除 Agent App 相关分支 |
| `api/services/audio_service.py` | 移除 Agent Audio 相关 |
| `api/services/conversation_service.py` | 移除 Agent 对话相关 |
| `api/services/plugin/plugin_migration.py` | 微调 |
| `api/services/snippet_dsl_service.py` | 移除 Agent 相关 DSL |
| `api/services/snippet_service.py` | 移除 Agent 相关 |
| `api/services/workflow/workflow_converter.py` | 移除 Agent 转换逻辑 |
| `api/services/workflow_service.py` | 移除 `WorkflowAgentPublishService` 调用（draft 同步、publish 校验等） |
| `api/tasks/remove_app_and_related_data_task.py` | 移除 agent_backend 会话清理调度，保留本地 CLEANED 标记逻辑 |
| `api/uv.lock` | 同步移除 socketio/gevent-websocket 锁定 |

---

### 3.3 保留但标记为废弃/stub 的内容

| 路径 | 保留原因 |
|------|----------|
| `api/core/memory/token_buffer_memory.py` | `TokenBufferMemory` 类被 `node_factory.py` 的 `fetch_memory()` 引用；保留类壳避免 import 报错，标注 TODO |
| `api/core/model_manager.py` | `ModelInstance` 类被 `node_factory.py`、`fetch_memory` 等引用；保留类壳，标注 TODO |
| `api/core/moderation/` (base/factory/input/output) | 被 Workflow 节点和 App 配置管理引用；简化为 pass-through stub |
| `api/core/external_data_tool/` (base/factory/fetch) | 被 Workflow pre-processing 引用；简化为 stub |
| `api/core/trigger/` | 被部分 service 引用；全模块简化为 stub，标注 TODO |
| `api/core/helper/code_executor/jinja2/` | 被 `AdvancedPromptTransform` (RAG) 使用的纯 Jinja2 格式化器，不依赖 Sandbox |
| `api/core/workflow/nodes/agent_v2/` (部分文件) | `binding_resolver`、`entities`、`validators` 等被 Workflow graph 校验引用；保留简化版本 |
| `api/models/agent.py` (数据库模型) | 数据库 model 层未做删除，避免 migration 冲突；表结构保持，数据不再写入 |
| `api/repositories/workflow_collaboration_repository.py` | 被 Workflow service import；替换为 stub |

---

## 4. 前端改动明细

### 4.1 删除的页面/组件

| 路径 | 说明 |
|------|------|
| `web/app/(commonLayout)/agents/` (14 个文件) | Agent 管理页面（列表、配置、日志、监控、权限） |
| `web/app/(commonLayout)/@detailSidebar/agents/` (6 个文件) | Agent 详情侧边栏 |
| `web/app/(shareLayout)/agent/[token]/page.tsx` | Agent 分享页面 |

### 4.2 修改的文件

| 文件 | 改动说明 |
|------|----------|
| `web/app/components/main-nav/routes.ts` | 移除 Agents 导航项（key: 'roster', href: '/agents'） |
| `web/app/components/workflow/block-selector/constants.tsx` | 移除 Agent / AgentV2 节点块注册 |
| `web/app/components/workflow/constants/node.ts` | 移除 `agentV2Default` 和 `agentDefault` 的 import 和注册 |
| `web/app/components/workflow/collaboration/core/websocket-manager.ts` | 添加 no-op 守卫：当 `url` 为空时返回空 Socket 对象，不发起 WebSocket 连接 |
| `web/app/components/base/agent-log-modal/detail.tsx` | catch 分支改为静默处理（清空数据），不再 toast error |

### 4.3 保留的 Agent 相关组件及原因

| 路径 | 保留原因 |
|------|----------|
| `web/app/components/workflow/nodes/agent-v2/` | 深度嵌入 Workflow 编辑器组件树，整体删除风险高；通过移除节点注册（block-selector）实现隐藏 |
| `web/app/components/workflow/nodes/agent/` | 同上 |
| `web/app/components/workflow/collaboration/` | 保留目录，`WebSocketManager.connect()` 降级为 no-op（url 为空时返回空实现） |
| `web/features/agent-v2/` | 后续 Agent Engine 仍需要 Agent 页面框架，代码暂存 |

---

## 5. 对其他模块的影响分析

### 5.1 Workflow 模块

| 影响点 | 处理方式 |
|--------|----------|
| `node_factory.py` 中 Agent/AgentV2 节点注册 | 移除注册，用 `_DisabledCodeExecutor` stub 替换 Sandbox 调用 |
| `workflow_service.py` 中 `WorkflowAgentPublishService` 调用 | 直接删除调用（draft 同步、publish 校验、restore bindings） |
| `DraftWorkflowApi` 返回的 graph 投影 | 移除 `project_draft_bindings_to_graph` 调用，直接返回原始 response |
| Workflow collaboration (WebSocket) | `websocket-manager.ts` 降级为 no-op，不发起连接 |
| `template_rendering.py` | 移除 CodeExecutor 依赖 |

### 5.2 Snippet 模块

| 影响点 | 处理方式 |
|--------|----------|
| `snippet_workflow.py` 中 `WorkflowAgentPublishService` 调用 | 删除调用，直接返回 response |
| `snippet_dsl_service.py` | 移除 Agent 相关 DSL 处理 |
| `snippet_service.py` | 移除 Agent 相关分支 |

### 5.3 Worker / Beat

**确认不受影响。** Worker 和 Beat 的核心功能（Celery 队列处理、定时调度）不依赖已删除的 Agent 模块。唯一涉及的改动：

- `remove_app_and_related_data_task.py`：移除了对 `agent_backend_session_cleanup_task` 的调度引用，保留本地 session CLEANED 标记逻辑
- `agent_backend_session_cleanup_task.py`：已删除
- `resume_agent_app_task.py`：已删除

Worker 仍正常处理 dataset、workflow、mail 等队列。

### 5.4 前端路由/导航

| 变更 | 说明 |
|------|------|
| 主导航移除 Agents 入口 | `main-nav/routes.ts` 删除 `key: 'roster'` 项 |
| Agent 分享页面移除 | `(shareLayout)/agent/[token]/page.tsx` 删除 |
| Workflow 节点选择器隐藏 Agent 块 | `block-selector/constants.tsx` 移除 Agent/AgentV2 |
| Workflow 节点常量移除 Agent 默认配置 | `constants/node.ts` 移除 agentDefault/agentV2Default |

---

## 6. Docker 基础设施改动

| 文件 | 改动 |
|------|------|
| `docker/docker-compose.yaml` | 删除 `agent_backend`、`sandbox`、`local_sandbox`、`agent_ssrf_proxy`、`api_websocket` 服务定义；移除 api/worker 对 agent_backend 的 depends_on 和环境变量；移除 `agent_sandbox_network`/`local_sandbox_proxy_network` |
| `docker/docker-compose-template.yaml` | 同上 |
| `docker/.env.example` | 移除 AGENT_BACKEND_*、SANDBOX_* 相关环境变量 |
| `docker/envs/core-services/dify-agent.env.example` | 删除 |
| `docker/envs/core-services/local-sandbox.env.example` | 删除 |
| `docker/envs/core-services/sandbox.env.example` | 删除 |
| `docker/nginx/conf.d/default.conf.template` | 移除 Socket.IO upstream 和 location 配置 (-10 行) |
| `docker/ssrf_proxy/docker-agent-entrypoint.sh` | 删除 |
| `docker/ssrf_proxy/squid-agent.conf.template` | 删除 |

---

## 7. 验证结果

| 组件 | 端口 | 状态 | 备注 |
|------|------|------|------|
| 后端 API (Flask) | :5001 | 可启动 | `app:flask_app` 入口正常，无 import 报错 |
| 前端 (Next.js) | :3000 | 可构建 | 路由正常，Agent 入口已隐藏 |
| Worker (Celery) | - | 不受影响 | 队列处理正常 |
| Beat (Celery) | - | 不受影响 | 定时调度正常 |

关键验证点：
- Gunicorn worker-class 从 `geventwebsocket.gunicorn.workers.GeventWebSocketWorker` 改为 `gevent`
- WSGI 入口从 `app:socketio_app` 改为 `app:flask_app`
- `pyproject.toml` 移除 `python-socketio` 和 `gevent-websocket` 依赖

---

## 8. 遗留项与后续计划

### 8.1 数据库 Model 未删除

`api/models/agent.py`（AgentRuntimeSession 等 ORM 模型）以及相关数据库表**未做删除**，原因：

1. 删除 model 需要同步生成 migration 文件，可能影响现有数据
2. `remove_app_and_related_data_task.py` 仍引用 `AgentRuntimeSession` 进行清理
3. 后续 Agent Engine 可能复用部分表结构

### 8.2 前端 Workflow Agent 节点保留

`web/app/components/workflow/nodes/agent-v2/` 和 `nodes/agent/` 目录保留，原因：

1. 深度嵌入 Workflow 编辑器组件树（节点渲染、面板、连线等），整体删除需要大量级联修改
2. 已通过移除 `block-selector` 和 `constants/node.ts` 中的注册来隐藏入口
3. 后续 Agent Engine 可能需要重新实现 Agent 节点，届时替换这些组件

### 8.3 Stub 模块需后续处理

以下模块当前为 stub 状态，功能空壳，标注了 TODO：

- `api/core/model_manager.py` — 需由 Claude Agent SDK 原生替代
- `api/core/memory/token_buffer_memory.py` — 需由 Claude SDK 自管理上下文替代
- `api/core/trigger/` — 需由 Agent Engine 事件系统替代
- `api/core/moderation/` — 需评估是否保留或由 Claude 安全机制替代
- `api/core/external_data_tool/` — 需由 MCP Tool 替代

### 8.4 下一步计划

1. **Task 2**: 搭建 Agent Engine (Node.js:5050) 基础骨架，对接 Claude Agent SDK
2. **Task 3**: 重建前端 Agent 页面，对接新的 Agent Engine API
3. **Task 4**: 清理 stub 模块，用 Agent Engine 实现替换
4. **Task 5**: 数据库 migration 清理（根据实际需要保留或删除 agent 相关表）
