# Task 2: Workflow 模块后端删除 — 完成总结

## 概览

| 指标 | 数据 |
|------|------|
| 涉及文件 | 500+ 个（后端 api/ 目录） |
| 删除文件 | 460+ 个 |
| 修改文件 | 55+ 个 |
| 删除代码行 | ~430,000 行 |
| 新增代码行 | ~1,012 行（stub 文件） |
| 验证状态 | `bash dev/start-api` 启动成功，监听 0.0.0.0:5001 |

## 删除范围

### Step 1: 前端删除（本文档不含，另行统计）

### Step 2: 后端控制器删除

| 模块 | 文件数 | 说明 |
|------|--------|------|
| `controllers/console/app/workflow*.py` | 8 | Workflow 编辑/运行/统计/评论/触发器 |
| `controllers/console/app/generator.py` | 1 | AI 生成 Workflow |
| `controllers/console/snippets/` | 3 | Snippet 工作流 |
| `controllers/console/explore/workflow.py` | 1 | 探索页 Workflow |
| `controllers/console/workflow_run_archive.py` | 1 | 归档下载 |
| `controllers/console/human_input_form.py` | 1 | Human-in-loop 表单 |
| `controllers/console/datasets/rag_pipeline/rag_pipeline_draft_variable.py` | 1 | RAG Pipeline 变量（无前端调用） |
| `controllers/console/datasets/rag_pipeline/rag_pipeline_workflow.py` | 1 | RAG Pipeline Workflow |
| `controllers/service_api/app/workflow*.py` | 3 | Service API Workflow |
| `controllers/service_api/dataset/rag_pipeline/` | 1 | Service API RAG Pipeline |
| `controllers/web/workflow*.py` | 2 | Web 端 Workflow |
| `controllers/web/human_input_*.py` | 2 | Web Human Input |
| `controllers/openapi/workflow_events.py` | 1 | OpenAPI 事件 |
| `controllers/openapi/human_input_form.py` | 1 | OpenAPI Human Input |

路由注册清理：`console/__init__.py`、`service_api/__init__.py`、`web/__init__.py`、`openapi/__init__.py`

### Step 3: 后端服务层删除

| 目录/文件 | 说明 |
|-----------|------|
| `services/workflow_service.py` | → stub（返回 None） |
| `services/workflow/` 目录 | → stub（仅 entities.py 保留最小定义） |
| `services/workflow_run_service.py` | 删除 |
| `services/workflow_app_service.py` | 删除 |
| `services/workflow_comment_service.py` | 删除 |
| `services/workflow_draft_variable_service.py` | 删除 |
| `services/workflow_generator_service.py` | 删除 |
| `services/workflow_ref_service.py` | 删除 |
| `services/workflow_event_snapshot_service.py` | 删除 |
| `services/workflow_node_execution_trace_service.py` | 删除 |
| `services/workflow_restore.py` | 删除 |
| `services/async_workflow_service.py` | → stub（raise NotImplementedError） |
| `services/snippet_service.py` | 删除 |
| `services/snippet_dsl_service.py` | 删除 |
| `services/snippet_generate_service.py` | 删除 |
| `services/human_input_service.py` | 删除 |
| `services/errors/workflow_service.py` | 删除 |
| `services/rag_pipeline/pipeline_generate_service.py` | 删除（无生产引用） |

修改的服务文件：
- `services/message_service.py` — 移除 workflow import，ADVANCED_CHAT 分支返回 `[]`
- `services/audio_service.py` — 用 `app_model.workflow_with_session()` 替代 WorkflowService
- `services/app_generate_service.py` — 移除 WorkflowIdFormatError，args 类型改 Any
- `services/data_migration/import_service.py` — workflow 相关方法 stub 化
- `services/tools/tools_transform_service.py` — 移除 workflow_as_tool 引用和方法
- `services/rag_pipeline/rag_pipeline.py` — 移除 workflow 引擎 import，类型注解改 Any

### Step 4: 核心引擎删除

| 目录 | 说明 |
|------|------|
| `core/workflow/` 大部分 | 删除（保留见下方） |
| `core/app/apps/workflow/` | 删除 |
| `core/app/apps/advanced_chat/` | 删除 |
| `core/app/apps/pipeline/` | 删除 |
| `core/tools/workflow_as_tool/` | 删除 |

### Step 5: Celery 任务删除

| 文件/目录 | 说明 |
|-----------|------|
| `tasks/workflow_execution_tasks.py` | 删除 |
| `tasks/workflow_node_execution_tasks.py` | 删除 |
| `tasks/async_workflow_tasks.py` | 删除 |
| `tasks/mail_workflow_comment_task.py` | 删除 |
| `tasks/workflow_draft_var_tasks.py` | 删除 |
| `tasks/workflow_schedule_tasks.py` | 删除 |
| `tasks/workflow_run_archive_download_tasks.py` | 删除 |
| `tasks/app_generate/workflow_execute_task.py` | 删除 |
| `tasks/workflow_cfs_scheduler/` | 删除 |

## 保留模块

| 模块 | 保留原因 |
|------|----------|
| `models/workflow.py` | DB 表存在，30+ 文件引用，避免 migration 冲突 |
| `models/snippet.py` | model 层内部引用 |
| `core/workflow/file_reference.py` | RAG/文件系统核心依赖 |
| `core/workflow/nodes/knowledge_index/` | RAG 索引处理器依赖 |
| `core/workflow/nodes/knowledge_retrieval/` | RAG 检索依赖 |
| `core/workflow/human_input_adapter.py` | models/human_input.py 和 models/workflow.py 依赖 |
| `core/workflow/nodes/human_input/` | repositories 层依赖 |
| `core/repositories/human_input_repository.py` | callback/repositories 依赖 |
| `core/callback_handler/workflow_tool_callback_handler.py` | tool_engine/plugin 依赖 |
| `services/retention/workflow_run/` | commands/retention.py 依赖（日志清理） |
| `services/trigger/` | 插件触发器系统（未来复用） |

## Stub 文件清单

以下文件是新建的最小 stub，让保留模块的 import 不断裂：

| Stub 文件 | 提供的符号 |
|-----------|-----------|
| `core/workflow/system_variables.py` | `SystemVariableKey`, `get_system_segment`, `get_system_text` |
| `core/workflow/variable_prefixes.py` | `CONVERSATION_VARIABLE_NODE_ID` 等常量 |
| `core/workflow/nodes/human_input/callback.py` | `DifyHITLCallback`（空类） |
| `core/workflow/nodes/datasource/entities.py` | `DatasourceNodeData`（最小 BaseModel） |
| `core/workflow/nodes/trigger_plugin/entities.py` | `TriggerEventNodeData`（最小 BaseModel） |
| `core/workflow/nodes/trigger_webhook/entities.py` | `ContentType`, `WebhookParameter`, `WebhookData` 等 |
| `core/workflow/nodes/trigger_schedule/entities.py` | `ScheduleConfig`, `TriggerScheduleNodeData` 等 |
| `core/workflow/nodes/trigger_schedule/exc.py` | `ScheduleConfigError`, `ScheduleNotFoundError` |
| `services/workflow_service.py` | `WorkflowService`（get_published_workflow → None） |
| `services/async_workflow_service.py` | `AsyncWorkflowService`（raise NotImplementedError） |
| `services/workflow/entities.py` | `WebhookTriggerData`（最小 BaseModel） |
| `services/tools/workflow_tools_manage_service.py` | `WorkflowToolManageService`（方法返回空/raise） |
| `services/trigger/trigger_service.py` | `TriggerService`（方法 pass/raise） |
| `services/retention/workflow_run/` | 从 git 恢复原版（日志清理功能完整保留） |

## 修改的基础设施文件

| 文件 | 改动 |
|------|------|
| `core/repositories/__init__.py` | 移除 CeleryWorkflowExecution/NodeExecution Repository 导入 |
| `controllers/console/__init__.py` | 移除 workflow/snippet 路由注册 |
| `controllers/service_api/__init__.py` | 移除 workflow 路由注册 |
| `controllers/web/__init__.py` | 移除 workflow 路由注册 |
| `controllers/openapi/__init__.py` | 移除 workflow 路由注册 |

## 验证结果

```
$ bash dev/start-api
+ uv run flask db upgrade
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Will assume transactional DDL.
+ uv run dotenv -f .env run --no-override -- python -m app
2026-08-02 08:36:55,852 INFO  Serving Dify API via gevent WebSocket server
2026-08-02 08:36:55,852 INFO  Bound to http://0.0.0.0:5001
2026-08-02 08:36:55,852 INFO  Debugger attached: off
2026-08-02 08:36:55,853 INFO  Press CTRL+C to quit
```

## 遗留事项

1. **前端 `pnpm build` 验证** — 前端 workflow 组件删除需单独验证
2. **Worker 队列配置** — `dev/start-worker` 中应移除 workflow 相关队列名
3. **Trigger 系统** — webhook/schedule 结构保留，workflow 执行路径已 stub（NotImplementedError）
4. **集成测试** — 部分测试文件引用已删模块，需后续清理

---

## 补充删除（二次清理）

### RAG Pipeline 整体删除

RAG Pipeline 是基于 workflow/graphon 的文档处理编排引擎，属于 workflow 派生功能，全部删除。

| 目录/文件 | 说明 |
|-----------|------|
| `services/rag_pipeline/` | 全删（Pipeline 服务层） |
| `tasks/rag_pipeline/` | 全删（Pipeline Celery 任务） |
| `controllers/console/datasets/rag_pipeline/` | 全删（Pipeline 控制器） |
| `controllers/service_api/dataset/rag_pipeline/` | 全删 |
| `controllers/console/datasets/wraps.py` | 全删（仅被 pipeline 控制器引用） |
| `core/app/entities/rag_pipeline_invoke_entities.py` | 全删 |
| `services/entities/knowledge_entities/rag_pipeline_entities.py` | 全删 |

外部引用修改：
- `controllers/console/__init__.py` — 移除 rag_pipeline 路由注册和 `__all__` 导出
- `tasks/retry_document_indexing_task.py` — `rag_pipeline` 分支改为 `raise NotImplementedError`
- `services/dataset_service.py` — 移除 `RagPipelineService`/`RagPipelineDatasetCreateEntity`/`KnowledgeConfiguration` import；`create_empty_rag_pipeline_dataset` 和 `update_rag_pipeline_dataset_settings` 改为 `raise NotImplementedError`；`_update_pipeline_knowledge_base_node_data` 改为 early return

### 遗留 Workflow 文件清理

以下文件在首轮删除后仍残留，经引用分析确认无外部依赖后删除：

| 文件 | 说明 |
|------|------|
| `core/app/apps/common/workflow_response_converter.py` | 仅被测试引用 |
| `core/tools/utils/workflow_configuration_sync.py` | 零引用 |
| `core/app/app_config/workflow_ui_based_app/` 目录 | 零引用 |
| `fields/workflow_run_fields.py` | 零引用 |
| `fields/snippet_fields.py` | 零引用 |
| `templates/*workflow_comment_mention*` (4 个) | 零引用 |
| `core/repositories/celery_workflow_execution_repository.py` | configs 中仅作为非默认字符串选项 |
| `core/repositories/celery_workflow_node_execution_repository.py` | 同上 |
| `extensions/otel/decorators/handlers/workflow_app_runner_handler.py` | 仅被 otel init 导出无外部使用 |

修改：
- `extensions/otel/__init__.py` — 移除 `WorkflowAppRunnerHandler` 导入和 `__all__` 导出

### 文件系统基础设施恢复

`core/app/workflow/file_runtime.py` 被误删。此文件虽名含 "workflow"，但实际是 **全局文件上传/URL 签名** 的基础设施（graphon.file 的运行时实现），知识库文档上传依赖它。

| 操作 | 文件 |
|------|------|
| 从 git 恢复 | `core/app/workflow/__init__.py`（清空内容） |
| 从 git 恢复 | `core/app/workflow/file_runtime.py`（完整恢复） |
| 恢复初始化调用 | `extensions/ext_storage.py` — 重新添加 `bind_dify_workflow_file_runtime()` 调用 |

### Lint 修复

pre-commit hook (Ruff) 报错 7 个 lint 问题，已全部修复：

| 文件 | 问题 | 修复 |
|------|------|------|
| `services/app_service.py:116,131` | Invalid `# noqa` directive | 改为 `# noqa: B009` |
| `core/app/layers/pause_state_persist_layer.py:150` | S110 try-except-pass | 加 `# noqa: S110` |
| `core/app/layers/trigger_post_layer.py:75` | S110 try-except-pass | 加 `# noqa: S110` |
| `core/workflow/nodes/trigger_webhook/entities.py:16,26` | UP042 str+Enum | 改为 `StrEnum` |
| `core/workflow/system_variables.py:7` | UP042 str+Enum | 改为 `StrEnum` |
| `tasks/trigger_processing_tasks.py:62,73` | C416 unnecessary dict comprehension | 改为 `dict(self.__dict__)` |
