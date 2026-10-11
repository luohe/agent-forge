# 知识库录入的两种方式 — 普通库与 RAG Pipeline

> 状态: 草稿 | 日期: 2026-10-10
>
> 参考材料。描述上游 `dify-main` 里知识库数据如何录入。当前仓库路径单独放在文末，避免和上游混读。行号对应当时读到的源码，后续改动以代码为准。

## 关联文档

- 需求来源: [agent-rag-retrieval-tool](../01-需求池/agent-rag-retrieval-tool.md)
- 架构梳理: [Agent RAG 知识库编排层现状梳理](./agent-rag-retrieval-tool-topology.md)（当前仓库编排缺口）
- 上游对照树: `/Users/xiazhiqiang14/o2o/dify-main`
- 相关决策: [普通库索引编排迁入上游 DocumentIndexingService](../10-决策记录/agent-rag-retrieval-tool-indexing.md)（已确认，实现未开始）

## 一句话

两种库都把原文变成可检索的切片，检索时都读 `Dataset` 上已经写好的索引，不会把录入流程再跑一遍。差别只在「切片是谁产出来的」：普通库用固定的三段程序，RAG Pipeline 用一张可编辑、需先发布的流程图，最后一跳仍调用同一套索引引擎。

## 共用事实

读任何一种录入方式之前，先记住这些，避免把录入和检索当成一条链路。

| 事实 | 说明 |
|---|---|
| 库的身份 | 都是 `datasets` 表的一行。`runtime_mode` 区分：`general` 或 `rag_pipeline`（`api/models/enums.py` 的 `DatasetRuntimeMode`） |
| 索引引擎 | `IndexProcessor` 负责按 `doc_form` 抽取、切块、加载。高质量走向量库，经济模式走关键词表 |
| 检索不跑录入 | 查询使用 `Dataset.retrieval_model`（`top_k`、分数阈值、rerank、`search_method`）。Pipeline 发布时把知识库节点上的这些字段抄到这一列 |
| 异步 | 用户点击创建或导入后，接口先落库再入 Celery，然后返回。向量写入在 worker 里完成 |
| 租户排队 | 普通索引用队列名 `document_indexing`，Pipeline 用 `pipeline`。都走 `TenantIsolatedTaskQueue`，付费档可走优先级队列 |
| 文档状态 | 普通库用 `IndexingStatus`：`waiting` → `parsing` → `splitting` → `indexing` → `completed`，另有 `paused` / `error`。Pipeline 正式跑图时，进度是工作流节点执行记录，重试仍会把文档先标回 `parsing` |

高质量（`high_quality`）必须有 embedding 模型，写入向量库，可以开摘要索引。经济（`economy`）不做 embedding，建关键词表。经济库查询时强制关键词检索，不使用存下来的 `search_method`。

---

## 方式一：普通库（`runtime_mode = general`）

固定程序。用户在三步向导里填来源和规则，后台永远是「抽取 → 切块 → 写入」。中间不能插入自定义节点。

### 1. 页面交互

创建页是 `web/app/components/datasets/create/index.tsx` 的三步向导。

**第一步，选来源。** 本地上传、Notion 导入，或网页抓取。这一步只产生文件 id、Notion 页面或 URL，还不创建知识库，也不写向量。

**第二步，定规则。** 用户同时配置三类东西：

- 切分：分段符、每段最大 token、重叠、预处理（去 URL、去多余空白等）。父子分段时还有父级模式（全文 / 段落）和子段规则。文档形态三选一：`text_model`、`hierarchical_model`、`qa_model`。处理模式：`automatic`（内置规则）、`custom`、`hierarchical`。
- 索引：`high_quality` 或 `economy`。高质量要选 embedding 的 provider 和模型名。可选摘要索引（`enable`、摘要模型名和 provider）。
- 检索：`search_method`（语义 / 全文 / 混合）、`top_k`、`score_threshold` 及是否启用、rerank 模型或加权。这些是库的默认检索策略，不是这次上传专用的。

第二步可以先做分段预估（`POST /datasets/indexing-estimate`），只返回切出来的预览和 token 估计，不写库。

**第三步，看进度。** 创建接口返回后，页面按 batch 轮询每份文档的 `indexing_status`。用户可以暂停、恢复、对失败文档重试。

追加文档走同一套第二步（规则可以按这次提交带上），不再新建 `Dataset`。单文档设置可以改该文档的分块规则并重新索引。库设置页改的是索引方式、embedding 和检索参数，不改历史文档的分块规则。索引方式发布后只能从经济升到高质量，不能退回。

### 2. 请求里有什么

第一次带文档创建走 `POST /datasets/init`。控制器是 `DatasetInitApi.post`（`api/controllers/console/datasets/datasets_document.py`），调用 `initialize_dataset`（`api/services/knowledge/documents/adapters.py`）。追加文档走 `POST /datasets/<id>/documents`。

请求体是 `KnowledgeConfig`（`api/services/knowledge/entities/knowledge_entities.py`）。

| 字段 | 作用 |
|---|---|
| `data_source.info_list.data_source_type` | `upload_file` / `notion_import` / `website_crawl` |
| `data_source.info_list.file_info_list.file_ids` | 已上传文件 |
| `data_source.info_list.notion_info_list` | credential、workspace、页面列表 |
| `data_source.info_list.website_info_list` | provider、job_id、urls |
| `indexing_technique` | `high_quality` 或 `economy`。第一份文档必填，之后可沿用库上的值 |
| `embedding_model` / `embedding_model_provider` | 高质量必填 |
| `process_rule.mode` | `automatic` / `custom` / `hierarchical` |
| `process_rule.rules.segmentation` | `separator`（也接受别名 `delimiter`）、`max_tokens`、`chunk_overlap` |
| `process_rule.rules.pre_processing_rules` | `{id, enabled}` 列表 |
| `process_rule.rules.parent_mode` | `full-doc` 或 `paragraph` |
| `process_rule.rules.subchunk_segmentation` | 子段的分段符和长度 |
| `doc_form` | `text_model` / `hierarchical_model` / `qa_model`，默认 `text_model` |
| `doc_language` | 默认 `English` |
| `retrieval_model` | 见上表检索项，另可带 metadata 过滤条件 |
| `summary_index_setting` | `enable`、`model_name`、`model_provider_name` |
| `original_document_id` | 有值时表示替换已有文档，而不是新建 |
| `is_multimodal` | 服务端按 embedding 模型能力写回，调用方不必自己判断 |

空库创建是另一个接口 `POST /datasets`，payload 只有名称、描述、权限、可选的索引方式。embedding 和检索参数要等 `POST /datasets/init` 或后续 `PATCH /datasets/<id>` 才写上。

### 3. 同步阶段写了什么

`initialize_dataset` 在返回前只做这些事：

1. 高质量时检查 embedding 模型能取到实例，并据此设置 `is_multimodal`。
2. `DocumentService.prepare_document_creation` 检查批量上传限额。云版还会看文档数配额。
3. 新建 `Dataset`（若是 init）和若干 `Document`。文档初始状态是等待索引。
4. 把 `indexing_technique`、embedding、`collection_binding_id`、`retrieval_model`、`summary_index_setting` 写到 `Dataset`。
5. 插入一条 `DatasetProcessRule`（`mode` + `rules` JSON），文档记下 `dataset_process_rule_id`。`doc_form` 写在文档上。
6. 同一库加文档时持有 Redis 锁 `add_document_lock_dataset_id_{id}`。
7. `DocumentService.dispatch_document_indexing` 入队。入队点在 `api/services/knowledge/dataset_service.py` 里对 `DocumentIndexingTaskProxy.delay()` 的调用。

接口返回库 id、文档列表和 batch。此时向量库还是空的。

`Dataset` 上和录入相关的列：`indexing_technique`、`embedding_model`、`embedding_model_provider`、`collection_binding_id`、`retrieval_model`、`summary_index_setting`、`keyword_number`、`data_source_type`、`runtime_mode`（保持 `general`）、`is_multimodal`。`pipeline_id` 和 `chunk_structure` 在这条路径上不填。文档形态以 `documents.doc_form` 为准。

### 4. 异步阶段怎么跑

Celery 任务在 `api/tasks/document_indexing_task.py`。

- `normal_document_indexing_task` 队列 `dataset`。
- `priority_document_indexing_task` 队列 `priority_dataset`。
- 沙箱走普通租户队列；其他付费计划走优先级租户队列；计费关闭时直接进优先级队列、不做租户隔离。代理类是 `DocumentIndexingTaskProxy`。

任务体先做准入，再改状态，再调用编排：

1. 计费开启时：沙箱拒绝一次多文件；超过 `BATCH_UPLOAD_LIMIT` 拒绝；`vector_space.limit <= size` 时拒绝。失败把每份文档标成 `error` 并返回。
2. 把文档标成 `parsing`，提交，避免后面的慢操作占着行锁。
3. `build_document_indexing_service(..., enforce_vector_space_admission=True)` 得到 `DocumentIndexingService`，对每份文档 `run()`，起点是 `parsing`。
4. 全部成功后，若库是高质量且 `summary_index_setting.enable`，并且文档 `doc_form` 不是 QA、`need_summary` 为真，再 `generate_summary_index_task.delay`。

`DocumentIndexingService`（`api/services/knowledge/indexing/execution.py`）只排阶段，不读文件、不连向量库。三个入口：

| 方法 | 起点 | 行为 |
|---|---|---|
| `run` | `parsing` | 抽取、切块、配额准入、存切片、写入 |
| `run_in_splitting_status` | `splitting` | 先删已有切片，再从抽取重来 |
| `run_in_indexing_status` | `indexing` | 只加载状态不是 completed 的切片，再写入 |

`_run` 的顺序：检查暂停 →（非 indexing 起点）抽取 → 标 `splitting` → 切块 → 仅 `parsing` 起点且调用方打开开关时做向量空间准入 → 计 token → 存切片并标 `indexing` → 再检查暂停 → `load` → 标 `completed`。暂停抛 `DocumentIsPausedError`。其他异常经 `describe_error` 写成文档的 `error`。

具体工作在 `IndexingExecutionAdapter`（`api/services/knowledge/indexing/adapters/execution.py`）：

| 方法 | 行为 |
|---|---|
| `extract` | 按数据源解析出原文，`IndexProcessorFactory(doc_form).extract` |
| `transform` | 高质量时取出 embedding 模型实例，`processor.transform` 按 `process_rule` 切块 |
| `ensure_admission` | `VectorSpaceAdmissionService`。只在云版、高质量、TiDB-on-Qdrant 时估算字节并占水位，其他部署直接返回 |
| `load` | 高质量：按内容哈希分 10 组，`ThreadPoolExecutor(10)` 调用 `Vector.create`；多模态再 `create_multimodal`。经济且非父子分段：单线程池建关键词表，线程里的异常会冒出来 |
| `check_paused` | Redis 键 `document_{id}_is_paused` |
| `describe_error` | 模型、配额、插件、HTTP 异常用 `error.description`，其余用 `str(error)` |

三个方法都套了 `@with_credit_usage_created_by(KNOWLEDGE_INDEXING)`，用于云积分统计。

恢复任务 `recover_document_indexing_task` 按当前状态选上面三个入口之一。`waiting` / `parsing` / `cleaning` 等价于从头跑。`cleaning` 没有单独入口。重试会先清向量和切片，把状态设回 `parsing`，再 `run()`。更新文档、网站同步、Notion 同步也调用同一个 service，但这几条默认不做向量空间字节准入。

暂停：`DatasetService.pause_document` 把 `is_paused` 写成真，并 `SETNX document_{id}_is_paused`。允许暂停的状态是 waiting、parsing、cleaning、splitting、indexing。恢复删掉 Redis 键并投递 recover 任务。

### 5. 和检索的边界

录入读 `process_rule`、`indexing_technique`、embedding。它不读 `retrieval_model` 来决定怎么切。`retrieval_model` 只在查询、命中测试、以及多库检索的打分阶段使用。经济库在 `DatasetRetrieval` 里会把检索方法改成 `keyword_search`，忽略库上存的 `semantic_search`。

---

## 方式二：RAG Pipeline（`runtime_mode = rag_pipeline`）

录入流程是一张图。用户先画完并发布，之后每份文件都跑这张已发布的图。图的最后一跳才调用索引引擎。

### 1. 页面交互

创建入口是 `POST /rag/pipeline/empty-dataset`（`api/controllers/console/datasets/rag_pipeline/rag_pipeline_datasets.py`）。`create_empty_rag_pipeline_dataset`（`api/services/knowledge/dataset_service.py`）同时插入：

- `Pipeline`：`tenant_id`、名称、描述、`created_by`。此时还没有 `workflow_id`，`is_published` 为假。
- `Dataset`：`runtime_mode = rag_pipeline`，`pipeline_id` 指向上面的 Pipeline，`provider = vendor`。名称空则生成 `Untitled N`。

打开库时，若已有 `pipeline_id`，`web/app/components/rag-pipeline/index.tsx` 用工作流编辑器渲染图。若没有 `pipeline_id`，显示转换界面，把一个已有普通库变成 Pipeline。

画布上用户做的事：

1. 从模板开始，或从空白图开始。模板分 built-in 和 customized，由 `RagPipelineService.get_pipeline_templates` 拉取。
2. 放至少一个数据源节点（`type = datasource`）。来源是插件：本地文件、Notion、网页、网盘，不限于普通库的三种。
3. 用中间节点把原文变成切片。可用文档提取器、切块工具、条件分支、变量聚合、代码、LLM、HTTP。
4. 用 `knowledge-index` 节点收口。这个节点上配置切片结构、索引方式、embedding、检索参数、摘要，以及「切片变量从哪个上游节点来」（`index_chunk_variable_selector`）。
5. 试跑。调试器里知识库节点只预览，不入库。
6. 发布。未发布时页面会提示还不能正式导入。

内置「本地文件 + 一般文本 + 高质量」模板（`api/services/rag_pipeline/transform/file-general-high-quality.yml`）的主干是：

```text
datasource（File / upload-file，插件 langgenius/file）
  → document-extractor（文档提取器，输入是数据源的 file）
  → tool（General Chunker：delimiter、chunk_overlap、是否删除 URL 和邮箱）
  → knowledge-index（标题 Knowledge Base，indexing_technique=high_quality）
```

图里还有 `if-else` 和 `variable-aggregator`，用来应付不同文件形态。父子分段、经济模式、Notion、网页抓取各有一份对应 YAML，转换普通库时按 `doc_form + datasource_type + indexing_technique` 选择。

发布之后，导入文件不再走三步向导。用户按图里声明的数据源提交文件或在线文档。正式运行用已发布版本。失败重试用当时记下的输入，从原来的数据源节点再跑。

普通库可以转成 Pipeline：`RagPipelineTransformService` 读对应 YAML，把库上已有的 embedding、检索参数写进图里的 `knowledge-index` 节点，创建 Pipeline，把 `dataset.runtime_mode` 改成 `rag_pipeline` 并填上 `pipeline_id`。段落索引写成 `chunk_structure = text_model`，父子索引写成 `hierarchical_model`。QA 不在这条转换里。

### 2. 草稿和发布

图存在 `workflows` 表，`type = rag_pipeline`，`app_id` 存的是 `Pipeline.id`（不是 Dataset id）。

| | 草稿 | 已发布 |
|---|---|---|
| `workflows.version` | 固定字符串 `draft` | 发布时间戳 |
| 谁在改 | 画布保存 | `POST /rag/pipelines/<pipeline_id>/workflows/publish` |
| 试跑 | `InvokeFrom.DEBUGGER`，当前请求里直接跑 | 不用于试跑 |
| 正式导入 | 不使用 | `pipeline.workflow_id` 指向这一行 |

保存草稿：`RagPipelineService` 按 `tenant_id + app_id=pipeline.id + version=draft` 查找。没有则创建，并在当时把 `pipeline.workflow_id` 设成草稿 id。已有草稿则更新 `graph`，并用 `unique_hash` 做冲突检查。

发布（控制器 `PublishedRagPipelineApi.post`，`rag_pipeline_workflow.py`）：

1. `publish_workflow` 复制草稿的 `graph`、`features`、环境变量、`rag_pipeline_variables`，插入新 `Workflow`。
2. 遍历节点，找到 `type == knowledge-index`，用 `KnowledgeConfiguration` 校验后调用 `DatasetService.update_rag_pipeline_dataset_settings`。
3. 控制器把 `pipeline.is_published = True`，`pipeline.workflow_id = 新 workflow.id`，然后提交。

`update_rag_pipeline_dataset_settings` 的规则：

- 尚未发布过：把 `chunk_structure`、`indexing_technique`、embedding、`collection_binding_id`、`keyword_number`（经济）、`retrieval_model`、`summary_index_setting`、`is_multimodal` 写到 `Dataset`。
- 已经发布过：禁止修改 `chunk_structure`；禁止从高质量改回经济；允许经济升到高质量并补 embedding。检索参数仍可按节点配置更新（函数后半段继续写 `retrieval_model`）。

因此检索侧永远读 `Dataset` 列，不读图。图只决定以后新文件怎么变成切片。

`KnowledgeConfiguration`（`api/services/entities/knowledge_entities/rag_pipeline_entities.py`）字段：`chunk_structure`、`indexing_technique`、`embedding_model_provider`、`embedding_model`、`keyword_number`、`retrieval_model`、`summary_index_setting`。

`KnowledgeIndexNodeData`（`api/core/workflow/nodes/knowledge_index/entities.py`）另外还有 `index_chunk_variable_selector`，指向图中产出切片的那个变量。节点类型常量是 `knowledge-index`。

### 3. 正式导入时图怎么跑

`PipelineGenerateService.generate` 取已发布 workflow（调试则取草稿）。若请求带 `original_document_id`，先把该文档状态拨回处理中。然后交给 `PipelineGenerator`。

`PipelineGenerator.generate`（`api/core/app/apps/pipeline/pipeline_generator.py`）对每个要处理的对象：

1. 写 `document_pipeline_execution_logs`：`pipeline_id`、`document_id`、`datasource_type`、`datasource_info`、`datasource_node_id`、`input_data`。这是重试的凭据。
2. 组装 `RagPipelineGenerateEntity`：dataset id、document id、batch、起始节点、数据源、用户输入、`invoke_from`。
3. 调试或重试：当前请求里调用 `_generate`，不入队。
4. 已发布的正式导入：把实体放进列表。循环结束后 `session.commit()`，再 `RagPipelineTaskProxy(...).delay()`。

代理把整批实体序列化成 JSON，经 `FileService.upload_text` 存成文件，队列里只传 file id（`rag_pipeline_task_proxy.py`）。这样大批量参数不进 Celery 消息体。

| 条件 | 队列 |
|---|---|
| 默认 / 沙箱租户隔离 | `pipeline` 上的 `rag_pipeline_run_task` |
| 付费优先级 | `priority_pipeline` 上的 `priority_rag_pipeline_run_task` |

`rag_pipeline_run_task`：读出 JSON，最多 10 个线程各跑一份。每份在 Flask app context 里加载 Account、Tenant、Pipeline，以及 `pipeline.workflow_id` 指向的已发布 Workflow，再调用 `PipelineGenerator._generate`。跑完在 `finally` 里从 `TenantIsolatedTaskQueue(tenant_id, "pipeline")` 拉下一批，并删除参数文件。

图的执行就是 Dify 工作流运行时（`WorkflowEntry` / graphon）。和对话工作流共用节点机制，但 `WorkflowType` 是 RAG pipeline，触发来源是 `RAG_PIPELINE_RUN` 或 `RAG_PIPELINE_DEBUGGING`。

数据源节点（`api/core/workflow/nodes/datasource/datasource_node.py`）是图的根。它按 `plugin_id`、`provider_name`、`provider_type` 调 `DatasourceManager`，输出文件或文档内容。

知识库节点（`KnowledgeIndexNode._run`）：

1. 从系统变量取 `dataset_id`、`document_id`、`batch`。
2. 用 `index_chunk_variable_selector` 从变量池取出 `chunks`。没有切片则节点失败。
3. `invoke_from == debugger` 时只 `get_preview_output`，不写库。
4. 正式运行调用 `IndexProcessor.index_and_clean(dataset_id, document_id, original_document_id, chunks, batch, summary_index_setting)`，提交后再 `SummaryIndex.generate_and_vectorize_summary`。这一段包在 credit usage 元数据里。

切片的形状由 `chunk_structure` 决定。一般结构是 `general_chunks` 加数据源信息；父子结构是 `parent_child_chunks`（父内容 + 子内容列表）加数据源信息。中间的切块工具负责产出这个结构，知识库节点不再按 `dataset_process_rules` 重切一遍。

### 4. 失败、重试、暂停

重试在 `retry_document_indexing_task` 里分支：`runtime_mode == rag_pipeline` 时不调用 `DocumentIndexingService`。它清掉旧切片后，用 `RagPipelineService.retry_error_document`。该方法读取 `DocumentPipelineExecutionLog`，找到 pipeline 和已发布 workflow，用日志里的 `input_data`、`datasource_node_id`、`datasource_type` 再调用 `PipelineGenerator.generate`。没有执行日志会直接失败。

调试跑和重试跑在请求线程内执行。只有「已发布且不是重试」的批量导入才进 `pipeline` 队列。

Pipeline 文档的暂停没有普通库那套三档续跑。图是一次工作流运行；中断后的恢复依赖执行日志重放，而不是从 splitting / indexing 状态接着 `load`。

### 5. 和普通库共享、以及不共享的部分

共享：`Dataset` 行、embedding 与向量库、关键词表、`retrieval_model` 的查询语义、`IndexProcessor`、摘要索引、租户隔离队列这套思想、多租户和 RBAC。

不共享：`dataset_process_rules` 不是 Pipeline 的切分来源；`DocumentIndexingService` 不跑 Pipeline 文档；录入编排是 `Workflow` 图，依赖工作流引擎、数据源插件和 `document_pipeline_execution_logs`。

---

## 对照

| | 普通库 | RAG Pipeline |
|---|---|---|
| `runtime_mode` | `general` | `rag_pipeline` |
| 创建 | 三步向导，`POST /datasets/init` | 先空库 `POST /rag/pipeline/empty-dataset`，画布编辑后再导入 |
| 切分配置 | `dataset_process_rules` | 图中的提取器、切块工具、代码或 LLM |
| 索引与检索配置 | 向导写入 `Dataset` 列 | 配在 `knowledge-index` 节点，发布时抄到 `Dataset` |
| 未发布能否导入 | 向导提交即入队 | `is_published` 为假时正式导入不走已发布图 |
| 执行体 | `DocumentIndexingService` + `IndexingExecutionAdapter` | 已发布 `Workflow`，队列 `pipeline` |
| 入队载荷 | dataset id + document id 列表 | 一批调用实体写成 JSON 文件，消息里只带 file id |
| 写向量 | adapter 的 `load` → `Vector.create` | `KnowledgeIndexNode` → `IndexProcessor.index_and_clean` |
| 进度 | 文档 `indexing_status` 五档 | 工作流节点执行记录；文档行仍会标 parsing / error |
| 断点 | recover 按 parsing / splitting / indexing 续跑 | 凭 `document_pipeline_execution_logs` 整图重放 |
| 查询 | 读 `Dataset.retrieval_model` 和已写入的索引 | 相同，不重跑图 |

---

## 当前仓库里这两条还剩什么

本节是本仓库（AgentForge 迁移中的 Dify）对照，不是上游行为。接入时先看这里，再决定复用哪一层。

**普通库的录入仍可用，编排类比上游更旧。** 控制台向导还在：`web/app/(commonLayout)/datasets/create/page.tsx`。`POST /datasets/init` 仍进 `DocumentService.save_document_without_dataset_id`，追加文档仍 `DocumentIndexingTaskProxy.delay()`。Celery 仍有租户队列、批量限额、计费下的文档数配额、摘要级联。执行体是 `api/core/indexing_runner.py` 的 `IndexingRunner.run`（抽取、切块、写切片、加载），不是 `DocumentIndexingService`。`api/services/knowledge/indexing/` 在本仓库不存在。因此上游的 `describe_error` 白名单、TiDB 字节级 `VectorSpaceAdmissionService`、`with_credit_usage` 不在本仓库。经济模式关键词索引仍用 `threading.Thread`，工作线程异常不会像上游那样冒泡。recover 仍按 waiting/parsing/cleaning、splitting、indexing 三档调用 `IndexingRunner` 的三个方法。

**RAG Pipeline 的运行时已删除。** `DatasetService.create_empty_rag_pipeline_dataset` 和 `update_rag_pipeline_dataset_settings` 直接 `raise NotImplementedError("RAG Pipeline removed")`。`api/services/rag_pipeline/` 无源码。重试任务见到 `runtime_mode == rag_pipeline` 也会抛 `NotImplementedError`。`Pipeline`、`DocumentPipelineExecutionLog` 等模型和 `datasets.pipeline_id`、`runtime_mode`、`chunk_structure` 列还在。前端 `web/app/components/rag-pipeline/index.tsx` 返回 `null`，但未发布的 pipeline 卡片、侧栏和导出仍会打开 `/datasets/<id>/pipeline`。

**检索引擎还在，没有接到 Agent SDK。** `DatasetRetrieval` 与 `knowledge_retrieval` 仍在。`AgentSoulConfig.knowledge.sets` 能保存每个 set 的 dataset id 和检索参数，provisioning 不读它。工具桥只解析 builtin、API、插件、MCP。

接入时的用法：普通库的「配置落在 `Dataset` + `dataset_process_rules`、执行落在 Celery」可以当作现成写入路径。Pipeline 的图执行、数据源插件和工作流发布不能当作现成能力。检索接入读的是已经入库的 `Dataset`，与当时用哪种方式录入无关。
