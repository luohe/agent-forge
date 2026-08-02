# Task 2: Workflow 模块全删方案

## 背景

AgentForge 项目 Task 1 已完成 Agent 模块删除（~99,000 行）。Task 2 目标是**整个 Workflow 引擎全删**，包括：
- 前端 Workflow 编辑器（1520 文件）+ Snippet 模块
- 后端 Workflow 控制器、服务层、Celery 任务
- 核心引擎 `core/workflow/`
- 关联的 Advanced Chat 模式、RAG Pipeline workflow 部分

删除后 AgentForge 将只保留：多租户 RBAC、知识库（RAG 基础索引/检索）、Plugin 系统、MCP 连接、Celery 队列基础设施。Workflow 执行能力后续由 Claude Agent SDK 的动态工作流替代。

### 策略（同 Task 1）
1. 先前端页面 → 确定接口
2. 再后端控制器 → 服务层 → 核心引擎
3. 外部引用 no-op/stub
4. models 暂不删（避免 migration 冲突）
5. 验证启动

---

## Step 1: 前端删除

### 1.1 删除 Workflow 编辑器核心组件

| 目标 | 路径 | 文件数 |
|------|------|--------|
| Workflow 编辑器 | `web/app/components/workflow/` | ~1520 |
| Workflow App 容器 | `web/app/components/workflow-app/` | ~52 |
| Workflow 日志组件 | `web/app/components/app/workflow-log/` | 5 |
| Workflow Tool 组件 | `web/app/components/tools/workflow-tool/` | ~10 |

### 1.2 删除 Snippet 模块

| 目标 | 路径 | 说明 |
|------|------|------|
| Snippet 页面路由 | `web/app/(commonLayout)/snippets/` | 列表+详情+编排页 |
| Snippet 侧边栏 | `web/app/(commonLayout)/@detailSidebar/snippets/` | 详情侧边栏 |
| Snippet 编辑器组件 | `web/app/components/snippets/` | 核心编辑器 |
| Snippet 列表组件 | `web/app/components/snippet-list/` | 列表卡片等 |
| Snippet 侧边栏信息 | `web/app/components/app-sidebar/snippet-info/` | 侧边栏展示 |

### 1.3 删除/清理页面路由

| 目标 | 路径 | 操作 |
|------|------|------|
| Workflow App 页面 | `web/app/(commonLayout)/app/(appDetailLayout)/[appId]/workflow/` | 删除 |
| Workflow 侧边栏 | `web/app/(commonLayout)/@detailSidebar/app/[appId]/workflow/` | 删除 |
| Workflow 分享页 | `web/app/(shareLayout)/workflow/[token]/` | 删除 |
| Human Input 页面 | `web/app/(humanInputLayout)/` | 删除（Workflow human-input 节点专用） |

### 1.4 删除 Service 层

| 文件 | 说明 |
|------|------|
| `web/service/workflow.ts` | Workflow CRUD + 运行 |
| `web/service/use-workflow.ts` | React Query hooks |
| `web/service/use-snippet-workflows.ts` | Snippet workflow 操作 |
| `web/service/use-snippets.ts` | Snippet CRUD |
| `web/service/workflow-generator.ts` | AI 生成 Workflow |

### 1.5 修改外部引用

| 文件 | 改动 |
|------|------|
| `web/app/components/main-nav/routes.ts` | 如有 snippets 导航项则移除 |
| `web/app/components/apps/app-type-filter.tsx` | 移除 `AppModeEnum.WORKFLOW` 筛选选项（隐藏 UI 入口，不删枚举） |
| `web/app/components/apps/list.tsx` | 移除 `useWorkflowOnlineUsers` import |
| `web/app/components/apps/app-card.tsx` | 移除 `useExportWorkflowAppDsl` 和 workflow 发布检查 |
| `web/app/components/app/create-app-modal/` | 移除 workflow 类型选项 |
| `web/app/components/app/type-selector/` | 移除 workflow 类型 |
| `web/app/components/app/switch-app-modal/` | 移除 workflow 切换逻辑 |
| `web/app/components/app/text-generate/item/workflow-body.tsx` | 删除或 stub |
| `web/app/components/app/use-export-app-dsl.ts` | 移除 workflow DSL 导出逻辑 |
| `web/app/components/app/app-publisher/` | 移除 workflow 发布分支 |
| `web/app/components/app/overview/workflow-hidden-input-fields.tsx` | 删除 |

### 1.6 风险与处理

- **TypeScript 编译错误**：大量组件 import workflow 类型/枚举。需要保留 `types.ts` 中的 `BlockEnum` 等基础类型定义（作为 stub 文件），或在引用方逐个移除
- **AppModeEnum.WORKFLOW / ADVANCED_CHAT**：数据库中已有记录，枚举值不能删，但 UI 入口要隐藏
- **pnpm build 验证**：每步完成后 `pnpm build` 确认无编译错误

---

## Step 2: 后端控制器删除

### 2.1 Console App Workflow 控制器（8 个文件）

| 文件 | API 数 | 说明 |
|------|--------|------|
| `api/controllers/console/app/workflow.py` | 27 | 核心 workflow 编辑/运行 |
| `api/controllers/console/app/workflow_run.py` | 8 | 运行记录 |
| `api/controllers/console/app/workflow_statistic.py` | 4 | 统计 |
| `api/controllers/console/app/workflow_comment.py` | 6+ | 评论 |
| `api/controllers/console/app/workflow_app_log.py` | 2 | 日志 |
| `api/controllers/console/app/workflow_trigger.py` | 3 | 触发器 |
| `api/controllers/console/app/workflow_draft_variable.py` | 7+ | 变量 |
| `api/controllers/console/app/workflow_node_output_inspector.py` | 8 | 输出检查 |

### 2.2 其他 Workflow 控制器

| 文件 | 说明 |
|------|------|
| `api/controllers/console/workflow_run_archive.py` | 归档下载 |
| `api/controllers/console/snippets/` | 整个目录（3 文件） |
| `api/controllers/console/explore/workflow.py` | 探索模块 workflow |
| `api/controllers/console/app/generator.py` | AI 生成 Workflow |
| `api/controllers/service_api/app/workflow.py` | 对外 Service API |
| `api/controllers/service_api/app/workflow_events.py` | SSE 事件 |
| `api/controllers/web/workflow.py` | Web 端运行 |
| `api/controllers/web/workflow_events.py` | Web SSE |
| `api/controllers/openapi/workflow_events.py` | OpenAPI 事件 |
| `api/controllers/console/human_input_form.py` | Human-in-loop 表单 |

### 2.3 RAG Pipeline Workflow 控制器

| 文件 | 操作 |
|------|------|
| `api/controllers/console/datasets/rag_pipeline/rag_pipeline_workflow.py` | 删除 |
| `api/controllers/service_api/dataset/rag_pipeline/rag_pipeline_workflow.py` | 删除 |

### 2.4 修改 `__init__.py` 路由注册

清理以下文件中的 workflow/snippet import 和路由注册：
- `api/controllers/console/__init__.py`
- `api/controllers/console/app/__init__.py`（如存在）
- `api/controllers/service_api/__init__.py`
- `api/controllers/web/__init__.py`
- `api/controllers/openapi/__init__.py`

---

## Step 3: 后端服务层删除

### 3.1 直接删除的服务文件

| 文件 | 说明 |
|------|------|
| `api/services/workflow_service.py` | 核心 Workflow 服务 |
| `api/services/workflow/` 目录 | 子服务（converter, dispatcher, scheduler 等） |
| `api/services/workflow_run_service.py` | 运行记录服务 |
| `api/services/workflow_app_service.py` | Workflow App 日志 |
| `api/services/workflow_comment_service.py` | 评论服务 |
| `api/services/workflow_draft_variable_service.py` | 变量服务 |
| `api/services/workflow_generator_service.py` | AI 生成服务 |
| `api/services/workflow_ref_service.py` | 引用服务 |
| `api/services/workflow_event_snapshot_service.py` | 事件快照 |
| `api/services/workflow_node_execution_trace_service.py` | 执行跟踪 |
| `api/services/workflow_restore.py` | 恢复服务 |
| `api/services/async_workflow_service.py` | 异步 Workflow |
| `api/services/snippet_service.py` | Snippet 服务 |
| `api/services/snippet_dsl_service.py` | Snippet DSL |
| `api/services/snippet_generate_service.py` | Snippet 生成 |
| `api/services/tools/workflow_tools_manage_service.py` | Workflow 工具管理 |
| `api/services/retention/workflow_run/` 目录 | 归档保留 |
| `api/services/human_input_service.py` | Human Input 服务 |
| `api/services/errors/workflow_service.py` | 异常定义 |

### 3.2 修改的服务文件（移除 workflow 引用）

| 文件 | 改动 |
|------|------|
| `api/services/app_service.py` | 移除 `from models.workflow import Workflow` 和 workflow 相关分支 |
| `api/services/app_dsl_service.py` | 移除 workflow 模式的 import/export/convert 逻辑 |
| `api/services/message_service.py` | 移除 `WorkflowService` 引用 |
| `api/services/audio_service.py` | 移除 `WorkflowService` 引用 |
| `api/services/dataset_service.py` | 移除更新 pipeline workflow 节点的逻辑块 |
| `api/services/app_generate_service.py` | 移除 workflow/advanced-chat 模式分支 |
| `api/services/clear_free_plan_tenant_expired_logs.py` | 移除 `WorkflowAppLog` 引用 |
| `api/services/knowledge_retrieval_inner_service.py` | 评估是否需要保留（RAG 检索核心） |

---

## Step 4: 核心引擎删除

### 4.1 直接删除的目录

| 路径 | 说明 |
|------|------|
| `api/core/workflow/` | 整个 Workflow 引擎（WorkflowEntry, NodeFactory, nodes, generator 等） |
| `api/core/app/apps/workflow/` | Workflow App Generator/Runner |
| `api/core/app/apps/advanced_chat/` | Advanced Chat Runner（依赖 workflow） |
| `api/core/app/apps/pipeline/` | Pipeline Generator |
| `api/core/tools/workflow_as_tool/` | Workflow 作为 Tool 暴露 |
| `api/core/callback_handler/workflow_tool_callback_handler.py` | Workflow Tool 回调 |

### 4.2 修改的核心文件

| 文件 | 改动 |
|------|------|
| `api/core/plugin/backwards_invocation/app.py` | 移除 `invoke_workflow_app()` 和 WorkflowAppGenerator 引用 |
| `api/core/plugin/backwards_invocation/node.py` | 移除 `WorkflowService` 引用，stub 或删除 |
| `api/core/plugin/backwards_invocation/tool.py` | 移除 `DifyWorkflowCallbackHandler` 引用 |
| `api/core/plugin/entities/request.py` | 移除 `"workflow"` tool_type（保留 builtin/api/mcp） |
| `api/core/ops/ops_trace_manager.py` | 移除 workflow 追踪逻辑 |
| `api/core/llm_generator/llm_generator.py` | 移除 `WorkflowNodeExecutionModel` 引用 |
| `api/core/rag/index_processor/index_processor.py` | 移除 `core.workflow.nodes.knowledge_index` 引用，stub |
| `api/core/rag/retrieval/dataset_retrieval.py` | 移除 `core.workflow.file_reference` 等引用 |

### 4.3 RAG Pipeline 处理策略

**方案 B（stub）**：保留 `api/services/rag_pipeline/` 目录结构，但：
- 移除对 `core/workflow/` 的直接 import
- Pipeline run 方法改为 `raise NotImplementedError("Pipeline engine removed, pending Claude Agent SDK integration")`
- 保留 Pipeline CRUD（创建/列表/删除），只是不能执行

---

## Step 5: Celery 任务删除

### 5.1 直接删除

| 文件 | 队列 |
|------|------|
| `api/tasks/workflow_execution_tasks.py` | workflow_storage |
| `api/tasks/workflow_node_execution_tasks.py` | workflow_storage |
| `api/tasks/async_workflow_tasks.py` | workflow_professional/team/sandbox |
| `api/tasks/mail_workflow_comment_task.py` | mail |
| `api/tasks/workflow_draft_var_tasks.py` | workflow_draft_var |
| `api/tasks/workflow_schedule_tasks.py` | schedule_executor |
| `api/tasks/workflow_run_archive_download_tasks.py` | archive |
| `api/tasks/app_generate/workflow_execute_task.py` | workflow_based_app_execution |
| `api/tasks/workflow_cfs_scheduler/` | 整目录 |

### 5.2 修改的任务

| 文件 | 改动 |
|------|------|
| `api/tasks/trigger_processing_tasks.py` | 移除 workflow 引用 |
| `api/tasks/remove_app_and_related_data_task.py` | 移除 workflow 相关清理逻辑 |
| `api/tasks/human_input_timeout_tasks.py` | 删除或移除 workflow 引用 |
| `api/tasks/rag_pipeline/rag_pipeline_run_task.py` | stub（raise NotImplementedError） |

### 5.3 Worker 队列配置

修改 `dev/start-worker` 中的默认队列列表，移除：
- `workflow`、`workflow_professional`、`workflow_team`、`workflow_sandbox`
- `workflow_storage`、`workflow_based_app_execution`
- `schedule_poller`、`schedule_executor`

---

## Step 6: 外部引用处理汇总

### 6.1 保留不动的（models 策略同 Task 1）

| 内容 | 原因 |
|------|------|
| `api/models/workflow.py` | 30+ 文件引用，数据库表存在，避免 migration 冲突 |
| `api/models/snippet.py` | 被 model 层内部引用 |
| `AppMode.WORKFLOW` / `AppMode.ADVANCED_CHAT` 枚举 | 数据库已有记录 |

### 6.2 关键外部引用风险评估

| 影响模块 | 风险等级 | 处理方式 |
|----------|----------|----------|
| RAG Pipeline | 高 | stub 处理：CRUD 保留，run 改为 NotImplementedError |
| Plugin backwards_invocation | 中 | 移除 workflow 调用方法，保留 chat/completion 调用 |
| Dataset Service | 中 | 移除更新 pipeline 节点的代码块 |
| Ops Trace | 低 | 移除 workflow trace provider 逻辑 |
| App DSL import/export | 中 | workflow 模式 case 改为 pass 或 raise |

---

## Step 7: 验证

### 7.1 后端验证

```bash
# 启动 API 无 import 错误
bash dev/start-api

# Worker 正常启动（移除 workflow 队列后）
bash dev/start-worker

# Beat 正常启动
bash dev/start-beat
```

### 7.2 前端验证

```bash
# TypeScript 编译通过
pnpm --dir web build

# 开发服务器正常启动
bash dev/start-web
```

### 7.3 功能验证矩阵

| 检查项 | 预期结果 |
|--------|---------|
| `/apps` 列表页正常 | 不显示 workflow 类型筛选，已有 workflow app 仍在列表 |
| 创建应用对话框 | 不含 workflow/advanced-chat 选项 |
| `/snippets` 路由 | 404 |
| `/app/xxx/workflow` 路由 | 404 |
| `/(shareLayout)/workflow/[token]` | 404 |
| 知识库列表/详情 | 正常加载（Pipeline 编辑入口可灰化） |
| 集成/Marketplace | 不受影响 |
| Plugin 安装/调用 | 正常（workflow tool 类型不可用） |
| API 服务正常 | Chat/Completion 模式 app 的 Service API 正常 |

---

## 执行顺序建议

按风险递增、每步可验证的原则：

1. **Step 1** — 前端删除（影响最小，可独立验证 `pnpm build`）
2. **Step 2** — 后端控制器（删路由后 API 404，不影响其他路由）
3. **Step 3** — 后端服务层（控制器已删，服务无入口调用）
4. **Step 4** — 核心引擎（服务已删，引擎无入口调用）
5. **Step 5** — Celery 任务 + Worker 配置
6. **Step 6** — 外部引用统一收尾
7. **Step 7** — 全量验证

每步完成后运行 `bash dev/start-api` 确认无 import 错误。
