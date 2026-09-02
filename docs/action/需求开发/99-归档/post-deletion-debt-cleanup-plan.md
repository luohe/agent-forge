# 删除后债务清理计划

> 状态: 已归档 | 日期: 2026-09-02
>
> 本文档为历史归档（阶段 A 删除后债务清理计划（历史，活跃继任见 ../01-需求池/post-deletion-debt.md）），仅作追溯参考，不代表当前架构或待办。

## 当前目标

在 Dify legacy Agent / Workflow 执行层删除后，优先清理会影响启动、运行边界和后续 AgentForge 接入的债务。

本阶段不继续按名称大规模删除 `workflow`、`agent`、`tool` 文件，而是先把残留分成三类：

1. **仍被保留基础设施使用**：例如历史模型、迁移、日志归档、RAG 依赖、触发器元数据。
2. **兼容边界**：保留 import 入口，但运行时必须显式失败。
3. **可删除残留**：已无生产引用的任务、队列、测试和前端入口。

## 已处理项

### Worker 默认队列

- `dev/start-worker` 默认队列移除了 legacy workflow 执行队列。
- `api/docker/entrypoint.sh` 默认 worker 队列移除了 legacy workflow 执行队列。
- 保留 dataset、pipeline、mail、plugin、conversation、schedule、trigger refresh、retention 等仍属于平台基础设施的队列。

已移除的默认队列包括：

- `workflow`
- `workflow_professional`
- `workflow_team`
- `workflow_sandbox`
- `workflow_storage`
- `triggered_workflow_dispatcher`
- `workflow_based_app_execution`

### 已删任务导出

- `api/tasks/app_generate/__init__.py` 不再导出已删除的 `workflow_execute_task`。
- 保留包可导入，避免 `import tasks.app_generate` 直接失败。

### 高风险 stub 显式失败

以下兼容入口不再静默 `pass`、`return None` 或 `return []`：

- `services.workflow_service.WorkflowService`
- `services.trigger.trigger_service.TriggerService`
- `services.tools.workflow_tools_manage_service.WorkflowToolManageService`
- `core.model_manager.ModelInstance`
- `core.model_manager.ModelManager`
- `core.model_manager.LBModelManager`
- `core.memory.token_buffer_memory.TokenBufferMemory`

这些入口被保留为 import 兼容边界；如果运行时触达，说明仍有 legacy 路径未迁移，应显式报错。

## 下一批建议

### P0：清理触发器执行链路

`tasks.trigger_processing_tasks`、`schedule.workflow_schedule_task` 和 `services.trigger.webhook_service` 仍保留 workflow trigger 执行语义。后续需要判断：

- 如果 AgentForge 暂不复用 Dify trigger 执行链路，则移除这些任务注册与路由入口。
- 如果要复用 trigger 元数据和 webhook/schedule 入口，则应重命名为 AgentForge trigger，并将执行端改接 AgentForge runtime。

### P1：测试债务

旧 Agent / Workflow 测试大量保留。建议按生产代码存在性分批删除或迁移：

1. `api/tests/unit_tests/clients/agent_backend/`
2. `api/tests/unit_tests/core/agent/`
3. `api/tests/unit_tests/core/app/apps/agent_app/`
4. `api/tests/unit_tests/core/app/apps/agent_chat/`
5. 已删除 workflow execution task 相关测试

### P2：前端 workflow-shared 二次归类

`web/app/components/workflow-shared/` 是删除后的过渡共享区。建议继续拆成：

- 真共享类型和变量模型；
- RAG / Knowledge 仍需要的组件；
- 旧 workflow UI 专属残留；
- 等待 AgentForge MVP 替换的临时组件。

## 验收命令

```bash
PYTHONPATH=api uv run --project api python -c "import tasks.app_generate"
PYTHONPATH=api uv run --project api python -c "from services.workflow_service import WorkflowService; from services.trigger.trigger_service import TriggerService; from services.tools.workflow_tools_manage_service import WorkflowToolManageService; from core.model_manager import ModelManager; from core.memory.token_buffer_memory import TokenBufferMemory"
rg -n "workflow_based_app_execution|workflow_professional|workflow_team|workflow_sandbox|workflow_storage|triggered_workflow_dispatcher" dev api/docker/entrypoint.sh
rg -n "pass$|return None|return \\\[\\\]|return \\\{\\\}" api/services/workflow_service.py api/services/trigger/trigger_service.py api/services/tools/workflow_tools_manage_service.py api/core/model_manager.py api/core/memory/token_buffer_memory.py
```

## 不处理范围

本阶段不删除：

- DB migrations；
- `models/workflow.py` 等历史数据模型；
- retention / archive 相关历史日志清理代码；
- RAG、文件引用、知识检索仍依赖的 `core/workflow` 子模块；
- 未完成影响面扫描的前端 `workflow-shared` 大目录。
