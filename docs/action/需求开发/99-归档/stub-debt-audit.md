# Stub 债务审计报告

> 状态: 已归档  
> 审计日期：2026-08-06  
> 对应路线图阶段：阶段 B

## 审计摘要

| 类别 | 数量 | 处置 |
|------|------|------|
| 后删除 fail-fast stub（"X removed"） | 33 处 | 按引用关系分为 保留/加固/删除 |
| 合法抽象基类 NotImplementedError | 30+ 处 | 保留（RAG/Storage/OAuth 接口契约） |
| 编译断裂（缺失 import） | 1 处 | P0 修复 |
| fail-fast 不完整（AttributeError 而非 NotImplementedError） | 2 模块 | P0 加固 |
| 可安全删除的无引用 stub | 5 文件 | 删除 |
| 旧测试覆盖已删代码 | 20+ 文件 | 删除 |
| 前端 workflow-shared 待删模块 | 1 文件 | 删除 |
| 前端 workflow-shared 活跃模块 | 10 目录 | 保留 + 归属标记 |

---

## P0：紧急问题（运行时断裂或 fail-fast 不完整）

### P0-1：`schedule/workflow_schedule_task.py` 编译断裂

**问题**：第 6 行 `from tasks.workflow_schedule_tasks import run_schedule_trigger` — 目标模块已删除（仅残留 `.pyc`），Celery beat 加载时 ImportError。

**文件**：`api/schedule/workflow_schedule_task.py`

**建议**：创建 `api/tasks/workflow_schedule_tasks.py` fail-fast stub，或将 `schedule/workflow_schedule_task.py` 整体 stub 化。

### P0-2：`core/model_manager.py` — ModelManager fail-fast 不完整

**问题**：`ModelManager` 类无 `__init__`，`ModelManager(provider_manager=...)` 可成功实例化，后续调用方法时产生 `AttributeError` 而非预期的 `NotImplementedError`。被 `core/plugin/impl/model_runtime_factory.py:104` 实例化。

**影响**：30+ 文件引用 `ModelManager`，包括 RAG、indexing、embedding、TTS 等核心路径。

**建议**：在 `ModelManager.__init__` 中调用 `_removed()`，或添加 `__getattr__` 统一 fail-fast。

### P0-3：`core/trigger/trigger_manager.py` — 空 class 导致 AttributeError

**问题**：`class TriggerManager: pass` — 30+ 调用者在运行时遇到 `AttributeError` 而非有意义的错误消息。

**建议**：改为 fail-fast stub 模式（所有方法 raise NotImplementedError with 退出条件）。

---

## P1：后删除 fail-fast stub（已正确 raise，需审计可达性）

### 分类规则

- **raise + 活跃路由可达** = 保留，API 层需返回 501/503 而非 500
- **raise + 无调用者** = 可删除
- **raise + 仅内部调用** = 保留，确保退出条件明确

### Workflow Engine Removed（14 处）

| 文件 | 行号 | 方法 | 调用者 | 决策 |
|------|------|------|--------|------|
| `services/app_generate_service.py` | 158 | `_dispatch_generate` | 全部 generate() 路由 | **preserve** — AgentForge runtime 替换点 |
| `services/app_generate_service.py` | 192 | `generate_single_iteration` | console controller | **preserve** |
| `services/app_generate_service.py` | 205 | `generate_single_loop` | console controller | **preserve** |
| `services/app_generate_service.py` | 216 | `_get_workflow` | 内部 | **preserve** |
| `services/app_generate_service.py` | 224 | `get_response_generator` | 无直接调用 | **investigate** |
| `services/app_dsl_service.py` | 501 | DSL import sync | DSL import 路径 | **preserve** |
| `services/app_dsl_service.py` | 596 | DSL export | DSL export 路径 | **preserve** |
| `core/app/apps/base_app_generator.py` | 53 | `_DebuggerDraftVariableSaver.save` | base generator | **preserve** |
| `core/tools/tool_manager.py` | 340 | workflow tool provider | tool listing | **preserve** |
| `core/plugin/backwards_invocation/node.py` | 33,56 | node invoke | plugin daemon | **preserve** |
| `core/plugin/backwards_invocation/app.py` | 109,124 | app invoke | plugin daemon | **preserve** |
| `tasks/trigger_processing_tasks.py` | 433 | trigger execution | Celery task | **preserve** |

### RAG Pipeline Removed（3 处）

| 文件 | 行号 | 方法 | 调用者 | 决策 |
|------|------|------|--------|------|
| `services/dataset_service.py` | 494 | `create_empty_rag_pipeline_dataset` | 无直接调用者 | **delete** |
| `services/dataset_service.py` | 1069 | knowledge_configuration | 无直接调用者 | **investigate** |
| `tasks/retry_document_indexing_task.py` | 111 | retry task 内部分支 | Celery task | **preserve** |

### Legacy Model Manager Removed（1 模块）

| 文件 | 类 | 调用者 | 决策 |
|------|------|--------|------|
| `core/model_manager.py` | `ModelInstance` | import 类型注解 | **preserve** + 加固 |
| `core/model_manager.py` | `ModelManager` | 30+ 文件 | **preserve** + P0 加固 |
| `core/model_manager.py` | `LBModelManager` | `services/model_load_balancing_service.py` | **preserve** |

### Other Removed Stubs

| 文件 | 类/方法 | 调用者 | 决策 |
|------|---------|--------|------|
| `core/external_data_tool/external_data_fetch.py` | `ExternalDataFetch.fetch` | `base_app_runner.py` | **preserve** |
| `core/external_data_tool/factory.py` | `validate_config` / `create` | `variables/manager.py` | **preserve** |
| `core/external_data_tool/base.py` | `ExternalDataTool.query` | extension system | **preserve** |
| `core/moderation/factory.py` | `validate_config` / `create` | `sensitive_word_avoidance/manager.py` | **preserve** |
| `core/moderation/base.py` | `moderation_for_inputs/outputs` | extension system | **preserve** |
| `core/moderation/input_moderation.py` | `InputModeration.check` | `base_app_runner.py` | **preserve** |
| `core/moderation/output_moderation.py` | `OutputModeration.moderation_completion` | `task_pipeline` | **preserve** |
| `core/memory/token_buffer_memory.py` | `TokenBufferMemory.__init__` | 8 文件 | **preserve** |
| `core/tools/builtin_tool/provider.py` | 4 methods | plugin system | **preserve** |
| `core/tools/builtin_tool/tool.py` | `_invoke` | plugin system | **preserve** |
| `core/app/app_config/.../agent/manager.py` | `AgentConfigManager.convert` | 无生产调用者 | **delete** |

---

## P2：兼容占位（pass / return None / no-op）

### 合法抽象基类（保留）

以下为标准 Python 抽象接口模式，子类必须实现：

| 模块 | 数量 | 状态 |
|------|------|------|
| `core/rag/datasource/vdb/vector_base.py` | 10 methods | 活跃接口 |
| `core/rag/datasource/keyword/keyword_base.py` | 6 methods | 活跃接口 |
| `core/rag/embedding/embedding_base.py` | 6 methods | 活跃接口 |
| `core/rag/index_processor/index_processor_base.py` | 7 methods | 活跃接口 |
| `core/rag/splitter/text_splitter.py` | 1 method | 活跃接口 |
| `core/rag/extractor/extractor_base.py` | 1 method | 活跃接口 |
| `core/rag/cleaner/cleaner_base.py` | 1 method | 活跃接口 |
| `core/rag/rerank/rerank_base.py` | 1 method | 活跃接口 |
| `extensions/storage/base_storage.py` | 8 methods | 活跃接口 |
| `libs/oauth.py` / `oauth_data_source.py` | 6 methods | 活跃接口 |
| `configs/app_config.py` / `remote_settings_sources/base.py` | 2 methods | 活跃接口 |
| `libs/broadcast_channel/redis/_subscription.py` | 6 methods | 活跃接口 |
| `core/app/apps/base_app_generate_response_converter.py` | 4 methods | 活跃接口 |
| `core/app/apps/base_app_queue_manager.py` | 1 method | 活跃接口 |

### 后删除 no-op 层（保留 + 退出条件）

| 文件 | 状态 | 退出条件 |
|------|------|---------|
| `core/app/layers/conversation_variable_persist_layer.py` | pass（GraphEngineLayer 实现） | AgentForge 变量持久化系统实现后替换或删除 |

---

## P3：旧测试覆盖已删代码（待清理）

### 测试对应生产代码已删除

以下测试文件对应的生产代码目录/模块已不存在：

| 测试文件 | 对应生产代码 | 生产状态 | 决策 |
|----------|-------------|---------|------|
| `tests/unit_tests/core/agent/test_base_agent_runner.py` | `core/agent/` | 已删 | **delete** |
| `tests/unit_tests/core/agent/test_cot_agent_runner.py` | `core/agent/` | 已删 | **delete** |
| `tests/unit_tests/core/agent/test_cot_chat_agent_runner.py` | `core/agent/` | 已删 | **delete** |
| `tests/unit_tests/core/agent/test_cot_completion_agent_runner.py` | `core/agent/` | 已删 | **delete** |
| `tests/unit_tests/core/agent/test_fc_agent_runner.py` | `core/agent/` | 已删 | **delete** |
| `tests/unit_tests/core/app/apps/agent_chat/test_agent_chat_app_config_manager.py` | `core/app/apps/agent_chat/` | 已删 | **delete** |
| `tests/unit_tests/core/app/apps/agent_chat/test_agent_chat_app_generator.py` | `core/app/apps/agent_chat/` | 已删 | **delete** |
| `tests/unit_tests/core/app/apps/agent_chat/test_agent_chat_app_runner.py` | `core/app/apps/agent_chat/` | 已删 | **delete** |
| `tests/unit_tests/core/app/apps/agent_chat/test_agent_chat_generate_response_converter.py` | `core/app/apps/agent_chat/` | 已删 | **delete** |
| `tests/unit_tests/core/app/apps/agent_app/test_resolve_agent.py` | `core/app/apps/agent_app/` | 已删 | **delete** |
| `tests/unit_tests/services/test_agent_app_feature_service.py` | `services/agent_app_feature_service.py` | 已删 | **delete** |
| `tests/unit_tests/services/test_agent_app_sandbox_service.py` | `services/agent_app_sandbox_service.py` | 已删 | **delete** |
| `tests/unit_tests/services/test_agent_config_service.py` | `services/agent_config_service.py` | 已删 | **delete** |
| `tests/unit_tests/services/test_agent_drive_service.py` | `services/agent_drive_service.py` | 已删 | **delete** |
| `tests/unit_tests/services/test_agent_file_request_service.py` | `services/agent_file_request_service.py` | 已删 | **delete** |
| `tests/unit_tests/services/test_agent_tool_inner_service.py` | `services/agent_tool_inner_service.py` | 已删 | **delete** |
| `tests/unit_tests/controllers/console/agent/test_agent_controllers.py` | `controllers/console/agent/` | 已删 | **delete** |
| `tests/unit_tests/controllers/console/app/test_agent_app_sandbox.py` | `controllers/console/app/agent_app_sandbox.py` | 已删 | **delete** |
| `tests/unit_tests/controllers/console/app/test_agent_config_inspector.py` | 对应 controller 已删 | 已删 | **delete** |
| `tests/unit_tests/controllers/console/app/test_agent_drive_inspector.py` | 对应 controller 已删 | 已删 | **delete** |
| `tests/unit_tests/controllers/console/app/test_agent_manage_guard.py` | 对应 controller 已删 | 已删 | **delete** |
| `tests/unit_tests/controllers/console/app/test_agent_skills.py` | 对应 controller 已删 | 已删 | **delete** |
| `tests/unit_tests/controllers/console/workspace/test_agent_providers.py` | `controllers/console/workspace/agent_providers.py` | 已删 | **delete** |
| `tests/unit_tests/controllers/inner_api/plugin/test_agent_config.py` | `controllers/inner_api/plugin/agent_config.py` | 已删 | **delete** |
| `tests/unit_tests/controllers/inner_api/plugin/test_agent_drive.py` | `controllers/inner_api/plugin/agent_drive.py` | 已删 | **delete** |
| `tests/unit_tests/controllers/inner_api/test_agent_tools.py` | `controllers/inner_api/agent_tools.py` | 已删 | **delete** |
| `tests/unit_tests/tasks/test_agent_backend_session_cleanup_task.py` | `tasks/agent_backend_session_cleanup_task.py` | 已删 | **delete** |
| `tests/unit_tests/tasks/test_resume_agent_app_task.py` | `tasks/resume_agent_app_task.py` | 已删 | **delete** |
| `tests/unit_tests/core/app/app_config/easy_ui_based_app/test_agent_manager.py` | 对应生产代码为 stub | stub | **delete** |
| `tests/unit_tests/clients/agent_backend/` | `clients/agent_backend/` | 已删 | **delete** |
| `tests/test_containers_integration_tests/services/test_agent_service.py` | `services/agent_service.py` (即 agent/) | 已删 | **delete** |
| `tests/unit_tests/core/entities/test_entities_agent_entities.py` | `core/entities/agent_entities.py` | 存在 | **investigate** |
| `tests/unit_tests/core/prompt/test_agent_history_prompt_transform.py` | `core/prompt/agent_history_prompt_transform.py` | 存在 | **preserve** |
| `tests/unit_tests/core/callback_handler/test_agent_tool_callback_handler.py` | `core/callback_handler/agent_tool_callback_handler.py` | 存在（活跃） | **preserve** |
| `tests/unit_tests/services/agent/test_agent_dsl_service.py` | `services/agent/` | 已删 | **delete** |
| `tests/unit_tests/services/agent/test_agent_composer_entities.py` | `services/agent/` | 已删 | **delete** |
| `tests/unit_tests/services/agent/test_agent_observability_service.py` | `services/agent/` | 已删 | **delete** |
| `tests/unit_tests/services/agent/test_agent_services.py` | `services/agent/` | 已删 | **delete** |
| `tests/unit_tests/models/test_agent.py` | `models/agent.py` | 存在 | **preserve** |
| `tests/unit_tests/models/test_agent_config_entities.py` | 待确认 | — | **investigate** |
| `tests/unit_tests/migrations/test_agent_drive_skill_metadata_refactor.py` | migration | 存在 | **preserve** |

**统计**：30 个测试文件/目录建议删除，4 个保留，3 个需调查。

---

## Trigger 执行链路决策

### 决策总结

| 链路 | 当前状态 | 决策 | 退出条件 |
|------|---------|------|---------|
| Webhook 路由 + 数据模型 | 活跃 | **preserve** | AgentForge runtime 对接后恢复执行 |
| Webhook 执行（`trigger_workflow_execution`） | raise NotImplementedError | **preserve** stub | AgentForge 事件系统实现 |
| Schedule poller | 编译断裂 | **fix** — 创建 stub 或移除 | — |
| Plugin trigger 接收 | TriggerManager pass class | **fix** — fail-fast 加固 | AgentForge 事件系统实现 |
| Subscription 管理 API | 路由活跃但下游崩 | **preserve** | 加固 TriggerManager 后返回 501 |
| OAuth 流程 | 代码完整 | **preserve** | 独立于 workflow engine |
| Trigger log 写入 | 完整活跃 | **preserve** | — |
| App 删除清理 | 完整活跃 | **preserve** | — |
| `core/trigger/` stub 模块 | pass class | **fix** fail-fast | AgentForge 事件系统实现 |

### 可安全删除

- `core/workflow/nodes/trigger_plugin/entities.py`（无活跃引用，4 行 stub）
- `tasks/__pycache__/workflow_schedule_tasks.cpython-312.pyc`（孤立 .pyc）

---

## 前端 workflow-shared 二次归类

### 归类标准

- **共享类型 / RAG 依赖**：被知识库、dataset、agent-v2、prompt-editor 等活跃功能引用
- **待删**：零引用且仅服务旧 workflow 运行时
- **待替换**：有引用但应迁移到 AgentForge 新方案

### 归类结果

| 子目录/文件 | 引用数 | 主要引用者 | 归类 | 备注 |
|-------------|--------|-----------|------|------|
| `nodes/` | 759 | workflow-app, panel, run, agent-v2 | **共享 — preserve** | 节点类型、配置、渲染组件 |
| `run/` | 213 | workflow-app, log, chat | **共享 — preserve** | 执行记录展示 |
| `store/` | 166 | workflow-app, context | **共享 — preserve** | Zustand store |
| `panel/` | 125 | workflow-app | **共享 — preserve** | 面板组件 |
| `utils/` | 103 | nodes, hooks, panel | **共享 — preserve** | 工具函数 |
| `operator/` | 88 | workflow-app | **共享 — preserve** | 操作面板 |
| `hooks/` | 85 | workflow-app, nodes | **共享 — preserve** | React hooks |
| `block-selector/` | 59 | workflow-app, panel | **共享 — preserve** | 节点选择器 |
| `collaboration/` | 32 | workflow-app | **待替换** | 旧 Socket.IO 协作，AgentForge 需重新设计 |
| `comment/` | 27 | workflow-app | **待替换** | 旧画布评论系统 |
| `workflow-generator/` | 10 | workflow-app, __tests__ | **共享 — preserve** | AI 生成工作流 |
| `hooks-store/` | 7 | workflow-app | **共享 — preserve** | hooks store |
| `plugin-dependency/` | 6 | workflow-app | **共享 — preserve** | 插件依赖展示 |
| `note-node/` | 6 | workflow-app | **共享 — preserve** | 笔记节点 |
| `shortcuts/` | 5 | workflow-app | **共享 — preserve** | 快捷键 |
| `help-line/` | 3 | workflow-app | **共享 — preserve** | 对齐辅助线 |
| `workflow-preview/` | 2 | workflow-app | **共享 — preserve** | 预览组件 |
| `variable-inspect/` | 2 | workflow-app | **共享 — preserve** | 变量检查器 |
| `simple-node/` | 2 | workflow-app | **共享 — preserve** | 简单节点渲染 |
| `datasets-detail-store/` | 1 | workflow-app | **RAG 依赖 — preserve** | 数据集详情 |
| `block-icon.tsx` | 30+ | agent-v2, log, plugins, chat | **共享 — preserve** | 被 AgentForge 功能活跃使用 |
| `context.tsx` | 5 | workflow-app, log | **共享 — preserve** | WorkflowContext |
| `constants.ts` | 10+ | nodes, preview, config | **共享 — preserve** | 常量 |
| `types.ts` | 1 | 内部 | **共享 — preserve** | 类型定义 |
| `dsl-export-confirm-modal.tsx` | 2 | app-card, app-info | **共享 — preserve** | DSL 导出确认 |
| `update-dsl-modal.tsx` | 1 | app-info | **共享 — preserve** | DSL 更新 |
| `goto-anything-search.ts` | 1 | goto-anything | **共享 — preserve** | 全局搜索 |
| `custom-connection-line.tsx` | 1 | workflow-preview | **共享 — preserve** | 连接线渲染 |
| `custom-edge-linear-gradient-render.tsx` | 1 | workflow-preview | **共享 — preserve** | 渐变边渲染 |
| `workflow-history-store.ts` | 0 | 无 | **待删** | 零引用 |
| `style.css` | 3 | 内部样式 | **共享 — preserve** | CSS |

### 前端测试

| 测试文件 | 对应功能 | 决策 |
|----------|---------|------|
| `web/__tests__/workflow/workflow-generator/use-gen-graph.test.ts` | `workflow-generator` | **preserve** — 功能活跃 |

---

## 可安全删除的文件清单

### 后端 stub / 无引用代码

| 文件 | 理由 |
|------|------|
| `api/core/app/app_config/easy_ui_based_app/agent/manager.py` | 仅含 `raise NotImplementedError`，无生产调用者 |
| `api/tasks/__pycache__/workflow_schedule_tasks.cpython-312.pyc` | 孤立 .pyc，对应 .py 已删 |

### 旧测试文件（30 个文件/目录）

```
api/tests/unit_tests/core/agent/
api/tests/unit_tests/core/app/apps/agent_chat/
api/tests/unit_tests/core/app/apps/agent_app/
api/tests/unit_tests/core/app/app_config/easy_ui_based_app/test_agent_manager.py
api/tests/unit_tests/services/test_agent_app_feature_service.py
api/tests/unit_tests/services/test_agent_app_sandbox_service.py
api/tests/unit_tests/services/test_agent_config_service.py
api/tests/unit_tests/services/test_agent_drive_service.py
api/tests/unit_tests/services/test_agent_file_request_service.py
api/tests/unit_tests/services/test_agent_tool_inner_service.py
api/tests/unit_tests/services/agent/
api/tests/unit_tests/controllers/console/agent/
api/tests/unit_tests/controllers/console/app/test_agent_app_sandbox.py
api/tests/unit_tests/controllers/console/app/test_agent_config_inspector.py
api/tests/unit_tests/controllers/console/app/test_agent_drive_inspector.py
api/tests/unit_tests/controllers/console/app/test_agent_manage_guard.py
api/tests/unit_tests/controllers/console/app/test_agent_skills.py
api/tests/unit_tests/controllers/console/workspace/test_agent_providers.py
api/tests/unit_tests/controllers/inner_api/plugin/test_agent_config.py
api/tests/unit_tests/controllers/inner_api/plugin/test_agent_drive.py
api/tests/unit_tests/controllers/inner_api/test_agent_tools.py
api/tests/unit_tests/tasks/test_agent_backend_session_cleanup_task.py
api/tests/unit_tests/tasks/test_resume_agent_app_task.py
api/tests/unit_tests/clients/agent_backend/
api/tests/test_containers_integration_tests/services/test_agent_service.py
```

### 前端待删

| 文件 | 理由 |
|------|------|
| `web/app/components/workflow-shared/workflow-history-store.ts` | 零引用 |

---

## 清理计划

### 第一步：P0 修复（不删除，只加固）

1. 创建 `api/tasks/workflow_schedule_tasks.py` stub：

```python
"""Fail-fast stub for removed workflow schedule execution."""
from celery import shared_task

@shared_task(queue="triggered_workflow_dispatcher")
def run_schedule_trigger(schedule_id: str) -> None:
    raise NotImplementedError(
        "Workflow engine removed: schedule trigger execution requires AgentForge runtime"
    )
```

2. 加固 `core/model_manager.py` — 给 ModelManager 加 `__init__`：

```python
class ModelManager:
    def __init__(self, *args, **kwargs) -> None:
        _removed()
```

3. 加固 `core/trigger/trigger_manager.py` — 改为 fail-fast。

### 第二步：删除无引用 stub 和旧测试

1. 删除上面"可安全删除"清单中的文件
2. 运行验证：`uv run --project api pytest api/tests/ -x --co -q` 确认收集不报错

### 第三步：workflow-shared 归属标记

在 `web/app/components/workflow-shared/` 下创建 `OWNERS.md` 标记每个子目录的归属。

---

## 验证命令

```bash
# 1. API 启动验证
cd /Users/xiazhiqiang14/o2o/dify && uv run --project api flask run --port 5001

# 2. Worker 启动验证
uv run --project api celery -A app_factory.celery_app worker --loglevel=info

# 3. 测试收集（确认删除后无 import error）
uv run --project api pytest api/tests/ --co -q 2>&1 | tail -5

# 4. 前端 typecheck
cd web && npx tsc --noEmit

# 5. 前端 build
cd web && npm run build

# 6. 检查 stub fail-fast 完整性
uv run --project api python -c "
from core.model_manager import ModelManager
try:
    ModelManager()
    print('FAIL: ModelManager should raise')
except NotImplementedError as e:
    print(f'OK: {e}')
"
```

---

## 手动检查与风险

1. **ModelManager 路径确认**：需验证 RAG indexing/embedding 路径是否完全通过 plugin model runtime 绕过 ModelManager，还是仍在运行时调用。如果 RAG 功能仍活跃使用，ModelManager 加固会中断 RAG。

2. **Trigger console API**：需确认前端是否仍调用 trigger 管理相关 API（如 subscription、provider 管理）。如果前端已移除相关页面，console 路由可降级处理。

3. **`core/entities/agent_entities.py` 的测试**：生产文件存在，需确认测试是否仍能通过。

4. **`services/dataset_service.py:1069`**：需确认该方法（RAG Pipeline removed）是否被任何 controller 调用。

5. **P0 级空 class 运行时 AttributeError**（后端扫描 agent 发现）：
   - `core/callback_handler/workflow_tool_callback_handler.py` — `DifyWorkflowCallbackHandler` 空 class，`tool_engine.py:175,194,202` 调用 `on_tool_start/on_tool_execution/on_tool_error` 不存在
   - `core/workflow/nodes/human_input/callback.py` — `DifyHITLCallback` 空 class，`repositories/sqlalchemy_execution_extra_content_repository.py:169` 调用 `render_form_content_with_outputs` 不存在
   - `core/trigger/debug/event_bus.py` — `TriggerDebugEventBus` 空 class，`controllers/trigger/webhook.py:128` 调用 `dispatch()` 不存在
   - `core/trigger/debug/events.py` — `WebhookDebugEvent` / `PluginTriggerDebugEvent` 不接受构造参数，调用方传参会 TypeError

6. **仍有 collection error 的测试**（约 50 个文件）：这些测试文件对应的生产代码仍存在，但 import 链中有已删除依赖。需逐个修复而非删除：
   - `tests/unit_tests/core/app/apps/common/test_graph_runtime_state_support.py` — import `core.workflow.variable_pool_initializer`
   - `tests/unit_tests/core/variables/test_segment.py` — 同上
   - `tests/unit_tests/controllers/service_api/app/test_hitl_service_api.py` — 部分 lazy import 已删除模块
   - `tests/unit_tests/services/rag_pipeline/` — 多个 import 可能断裂
   - `tests/unit_tests/core/trigger/` — 待确认

---

## 退出条件汇总

| Stub 模块 | 退出条件 | 依赖阶段 |
|-----------|---------|---------|
| `app_generate_service._dispatch_generate` | AgentForge runtime 实现 generate 链路 | 阶段 D |
| `app_dsl_service` workflow 导入/导出 | AgentForge 定义新 DSL 格式或移除 workflow app type | 阶段 D |
| `core/model_manager.py` | AgentForge 模型路由通过 plugin runtime | 阶段 D |
| `core/trigger/*` | AgentForge 事件系统实现 | 阶段 E |
| `webhook_service.trigger_workflow_execution` | AgentForge webhook 执行器 | 阶段 E |
| `trigger_processing_tasks` | AgentForge 异步触发执行 | 阶段 E |
| `conversation_variable_persist_layer` | AgentForge 变量持久化或删除 | 阶段 D |
| `external_data_tool` / `moderation` | AgentForge 输入/输出处理链或删除 | 阶段 E |
| `token_buffer_memory` | AgentForge Memory 系统 | 阶段 E |
