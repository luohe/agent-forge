> 状态: 已确认 | 日期: 2026-10-11 | 实现: 未开始。索引执行体替换仍往后放；向量配额、索引用量、失败原因转写不迁。

# 普通库索引编排迁入上游 DocumentIndexingService

## 关联文档

- 需求来源: [agent-rag-retrieval-tool](../01-需求池/agent-rag-retrieval-tool.md)
- 参考材料: [知识库录入的两种方式](../04-架构设计/agent-rag-retrieval-tool-ingestion.md)
- 架构梳理: [Agent RAG 知识库编排层现状梳理](../04-架构设计/agent-rag-retrieval-tool-topology.md)
- 上游对照树: `/Users/xiazhiqiang14/o2o/dify-main`

## 背景

本仓库普通库的录入页面和 `DocumentService` 仍可用，异步索引执行体是 `api/core/indexing_runner.py` 的 `IndexingRunner`。上游 `dify-main` 已删除该类，普通库的后继是 `DocumentIndexingService`（`api/services/knowledge/indexing/execution.py`）。它仍读 `dataset_process_rules` 和文档 `doc_form`，下面仍调用 `IndexProcessor`、`Vector` 和关键词表。

上游没有同名的「新 IndexingRunner」。预估是另一个类 `IndexingEstimateApplicationService`，不在 `DocumentIndexingService` 上。

## 决策

后面做，现在不改代码。范围只限普通库（`runtime_mode = general`）的异步索引执行。

1. 迁入 `DocumentIndexingService` 这条执行闭环，替换 worker 里的 `IndexingRunner.run` / `run_in_splitting_status` / `run_in_indexing_status`。
2. 不搬 `api/services/knowledge/` 整棵树，不替换 `DocumentService`，不恢复 RAG Pipeline。
3. 普通库前端交互不改。
4. Pipeline 的创建、画布、跑图和重试分支保持现状。
5. 不迁上游索引执行上多出来的三道闸。文档型知识库的录入方式和检索能力与当前仓库相同，这三项不改变知识库能做什么：
   - 向量空间配额准入（`VectorSpaceAdmissionService`）：写入前按向量条数估算存储并拒绝超限索引。
   - 索引用量记账（`with_credit_usage_created_by(KNOWLEDGE_INDEXING)`）。
   - 失败原因转写（`describe_error`）：把供应商、配额、限流、插件错误收成可展示说明。

   当前仓库继续用文档上传数量配额，索引失败仍保存原始异常文本。以后若替换执行体，这三项保持空缺，不随文件拷贝带入。

### 整文件可以拷

拷贝后只改 import，不把文件里的其它子系统带进来。

| 上游文件 | 作用 |
|---|---|
| `api/services/knowledge/indexing/execution.py` | 阶段状态机。从 `indexing/estimate.py` 引用的 `StoredSource` 要拆出来单独放，不拷整个预估文件 |
| `api/services/knowledge/indexing/errors.py` | 暂停、文档已删除 |
| `api/services/knowledge/indexing/adapters/execution.py` | 调 `IndexProcessor`、`Vector`、关键词表。`IndexProcessorFactory` 在本仓库的 `index_processor_factory.py`，导入路径要改。去掉 `ensure_admission` 和 `describe_error` 的上游行为：不调用向量配额，失败信息保持原始异常文本 |
| `api/services/knowledge/indexing/adapters/cleanup.py` | 重试前清向量和切片 |
| `api/services/knowledge/resource_scope.py` | `DocumentRef` |
| `api/repositories/knowledge/upload_file_repository.py` | 按文件 id 取上传文件 |

不拷 `api/core/credit_usage.py`、`api/core/model_context.py` 的索引用量装饰器，也不拷 `api/services/vector_space_admission_service.py`。

### 功能需要，但必须拆开再迁

| 上游文件 | 只取这些 | 不要带上 |
|---|---|---|
| `repositories/knowledge/document_repository.py` | 按文档 id 读 `DatasetProcessRule`，把状态写成 splitting / completed / error | `Pipeline`、`get_pipeline_dataset`、`document_sync` |
| `repositories/knowledge/segment_repository.py` | `clear_for_indexing`、`save_for_indexing`、`resume_indexing`、`complete_indexing_segments` | 分段列表、分页、签名 URL，以及 `services.knowledge.segments.application` |
| `indexing/estimate.py` | 其中的 `StoredSource` | 同文件后半的预估应用服务（依赖本仓库没有的 `machinery`、`services.data_source`） |

Notion 和网页抽取继续用现在 `IndexingRunner._extract` 里已有的解析。不搬 `services/data_source/` 和 `extensions/application_services/data_sources.py`。

### 要改的调用点

创建向导、`POST /datasets/init`、`DocumentService` 入队不动。只改这 8 处，把 `IndexingRunner` 的 run 系列换成 `DocumentIndexingService.run(document_refs)`（或对应的 splitting / indexing 入口）：

- `api/tasks/document_indexing_task.py`
- `api/tasks/retry_document_indexing_task.py`（仅 general 分支）
- `api/tasks/recover_document_indexing_task.py`
- `api/tasks/document_indexing_update_task.py`
- `api/tasks/duplicate_document_indexing_task.py`
- `api/tasks/sync_website_document_indexing_task.py`
- `api/tasks/document_indexing_sync_task.py`
- `api/events/event_handlers/create_document_index.py`

分段预览留在 `IndexingRunner.indexing_estimate`。这三个接口不改：

- `api/controllers/console/datasets/datasets.py` 的 indexing-estimate
- `api/controllers/console/datasets/datasets_document.py` 的文档预估
- `api/controllers/console/datasets/data_source.py` 的 Notion 预估

### 前端

普通库三步向导、`POST /datasets/init`、`POST /datasets/indexing-estimate`、`GET /datasets/{id}/batch/{batch}/indexing-status` 都不改。进度页认的 `indexing_status`（`waiting` / `parsing` / `cleaning` / `splitting` / `indexing` / `paused` / `completed` / `error`）以及 `completed_segments`、`total_segments` 保持不变。新编排写回的是同一组状态。暂停仍走现有接口和 Redis 键 `document_{id}_is_paused`。

不改 `web/app/components/rag-pipeline`。

### Pipeline

不恢复 Pipeline，不调用 `RagPipelineService`。`create_empty_rag_pipeline_dataset` 和 `update_rag_pipeline_dataset_settings` 继续抛 `NotImplementedError`。

`retry_document_indexing_task.py` 里 `runtime_mode == "rag_pipeline"` 时先抛 `NotImplementedError` 的分支保留。不要拷上游重试里调用 `RagPipelineService.retry_error_document` 的那段。

`pipeline_id`、`runtime_mode` 列不动。新建、恢复、更新、同步任务只处理普通库入队的文档，不把 Pipeline 文档送进这些任务。

## 后果

普通库仍用现有扁平字段和分块规则。worker 改为按独立事务走完抽取、切块、写入。经济模式关键词索引失败时，文档会记成 `error`，而不是被线程 `join` 吞掉。

预览和正式索引会暂时各用一套实现，直到以后单独决定要不要迁预估服务。向量空间配额准入、索引用量记账、失败原因转写不迁，也不能做成空操作挂在索引路径上。

## 验收

- 走现有 `/datasets/create` 向导，文档仍能从 `parsing` 到 `completed`，页面无改动。
- 停在 `indexing` 的文档恢复后只补未完成切片；停在 `splitting` 的仍是清切片后重抽。
- `runtime_mode = rag_pipeline` 的重试仍抛 `NotImplementedError`，不出现对 `services.rag_pipeline` 的导入。
- 分段预览接口的请求和响应与现在一致。
