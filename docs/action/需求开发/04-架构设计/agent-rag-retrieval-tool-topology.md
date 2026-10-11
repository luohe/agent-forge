# Agent RAG 知识库编排层现状梳理 — 编排能力清单与接入缺口

> 状态: 草稿 | 日期: 2026-10-08

## 关联文档

- 需求来源: [agent-rag-retrieval-tool](../01-需求池/agent-rag-retrieval-tool.md)
- 需求来源: [agent-tool-bridge](../01-需求池/agent-tool-bridge.md)（工具桥接伞需求）
- 决策记录: [agent-tool-bridge-decisions](../10-决策记录/agent-tool-bridge-decisions.md)（四类工具桥接选型）
- 决策记录: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)（决策 18 — knowledge.sets/RAG）
- 架构设计: [Agent Dify 工具桥接拓扑](./agent-tool-bridge-topology.md)
- 参考材料: [知识库录入的两种方式](./agent-rag-retrieval-tool-ingestion.md)（上游普通库与 RAG Pipeline 录入细节，2026-10-10）
- 相关决策: [普通库索引编排迁入上游 DocumentIndexingService](../10-决策记录/agent-rag-retrieval-tool-indexing.md)（已确认，实现未开始；向量配额、索引用量、失败原因转写不迁）

---

## 一句话结论

知识库侧存在**两条独立编排链路**（写入 indexing / 检索 retrieval），它们从来不是统一的"图节点"，而是各自独立编排。当前 AgentForge 迁移中：

- **检索引擎 + 检索编排**（`DatasetRetrieval`）**完整保留**，但尚未与 Agent SDK tool 桥打通；
- **写入编排层发生形态回退**：`services/knowledge/` 目录被整体删除（含 dify-main 的新 `DocumentIndexingService` + `IndexingBackend` adapter），当前退回到更老的 `core/indexing_runner.py` 的 `IndexingRunner`；
- **写入/检索的"引擎"层（IndexProcessor / Processor / Vector / Embedding / DatasetRetrieval）全程未动**——与"执行层换成 Agent SDK"这件事其实无关，写入是 Celery 异步批处理，不该变成 Claude 的交互式工具。

核心结论：**要接入 Agent SDK 的只有"检索"侧，且要补的是"桥"，不是引擎；写入侧只需核对扁平化过程没丢编排能力。**

---

## 一、原来的"知识库编排层"设置了什么（对照 dify-main 上游）

### 1. 写入编排层 — 三层结构

```
Celery task (document_indexing_task)               ← 异步入口 + 租户队列隔离 + 配额检查
  └─ DocumentIndexingService (indexing/execution.py)  ← 编排核心：分阶段状态机
       └─ IndexingBackend (indexing/adapters/execution.py) ← 适配旧 processor
            ├─ extract:        选 extractor → 抽取文本
            ├─ transform:      选 embedding model → 切块/建块 → 计 token
            ├─ load:           选 Vector → 写向量库（ECONOMY 建 keyword）
            └─ ensure_admission: 向量空间配额准入
```

编排层"设置"的横切能力（这些**不在 IndexProcessor / Vector 里**，扁平化时最容易丢）：

| 能力 | 上游实现 | 作用 |
|---|---|---|
| 分阶段状态机 | `DocumentIndexingService._run(start=...)` | 支持 `parsing`/`splitting`/`indexing` 三个断点续跑，决定从 extract 开始还是从 load 恢复 |
| 暂停/续跑 | `check_paused`（redis `document_{id}_is_paused`） | extract/load 之间都检查，支持中途暂停 |
| 租户队列隔离 | `TenantIsolatedTaskQueue` | 一个租户文档按 FIFO 排队 + 并发控制（`TENANT_ISOLATED_TASK_CONCURRENCY`） |
| 向量空间配额准入 | `VectorSpaceAdmissionService` | 写入前检查 quota、batch upload limit |
| 错误翻译 | `describe_error` | 把 LLM/Provider/Plugin 异常翻译成可持久化错误信息 |
| 摘要索引级联 | `generate_summary_index_task.delay` | 索引完成后按需触发摘要生成 |
| 并发写向量 | `ThreadPoolExecutor(max_workers=10)` | 按 hash 分 10 组并行 load，多模态走 `create_multimodal` |
| credit 统计 | `with_credit_usage_created_by(KNOWLEDGE_INDEXING)` | 用量计费钩子 |

### 2. 检索编排层 — `DatasetRetrieval`（单类三合一）

`core/rag/retrieval/dataset_retrieval.py`（2127 行）是检索编排核心，同时承担"编排 + 引擎调用 + tool 封装"三职。编排能力：

| 能力 | 方法 |
|---|---|
| 单库/多库路由 | `single_retrieve` / `multiple_retrieve` |
| 检索方式选择（语义/全文/混合） | 由 vector_type 决定（`services/knowledge/datasets/retrieval.py` 的映射表） |
| 多模型 router（function call / ReAct 让 LLM 选库） | `router/multi_dataset_function_call_router.py` |
| 检索后处理（段重排） | `data_post_processor/reorder.py` |
| rerank / 权重打分 | `rerank/`、`calculate_keyword_score`、`calculate_vector_score` |
| 元数据过滤（自动/手动 + 变量替换） | `_automatic_metadata_filter_func`、`process_metadata_filter_func`、`_replace_metadata_filter_value` |
| 结果封装成检索 tool | `to_dataset_retriever_tool` |

**关键**：检索编排的最终产物是 `DatasetRetrieverTool`（tool 形态），本来就是给"语言模型当作 tool 调用"设计的，天然适合被 Agent SDK 的 `@tool` 直接包一层。

---

## 二、当前仓库（AgentForge 迁移中）现状 vs 目标

| 层 | dify-main | 当前仓库 | 是否"换执行层" |
|---|---|---|---|
| 写入编排 | `DocumentIndexingService` + `IndexingBackend`（`services/knowledge/indexing/`） | **回退到 `IndexingRunner`**（`core/indexing_runner.py` 913 行）；`services/knowledge/` 整目录删除，扁平化为 `dataset_service.py`/`knowledge_service.py`/`vector_service.py` 等 | ❌ 非 Agent SDK，是回退到老 runner |
| 检索编排 | `DatasetRetrieval` | **完整保留** | ✅ 未动 |
| Celery tasks | `document_indexing_task` 调 `DocumentIndexingService` | 保留，但调 `IndexingRunner` | 异步壳没动，内部编排体换了 |
| Agent SDK tool 桥 | 无 | 新增 `core/agent_sdk/adapters/dify_tool_bridge.py` + `node_dify_tool_invoker.py` | **新接入层**（四类工具桥接） |

### 关键事实（实证）

1. `dify_tool_bridge.resolve_dify_tool_descriptors` 只桥接**四种通用 provider**（内置/API/插件/MCP），走 `ToolManager.get_agent_tool_runtime`。**不含数据集检索 tool**（`DATASET_RETRIEVAL` 是 `ToolProviderType` 的独立枚举，虽在 `tool_manager` 有专门分支，但不在这四条桥接路径内）。
2. 数据集检索目前仍是旧形态：`core/tools/utils/dataset_retriever_tool.py` 的 `DatasetRetrieverTool` 归属内建 provider，靠 `ToolManager` 分发，与 `dify_tool_bridge` 是两个**并行未打通**的工具系统。
3. `api/core/agent_sdk/` 全目录仅有 `node/runner_proxy.py` 中一行注释碰巧含 "knowledge" 字样，**知识检索与 Agent SDK 当前零连接**。

---

## 三、要把编排能力接入 Agent SDK — 要补的能力清单

按依赖顺序分四块。引擎层一律不动，补的是"桥"。

### 块 A：检索 tool 接入（最优先、改动最小）

`DatasetRetrieval.to_dataset_retriever_tool()` 已能产出 `DatasetRetrieverTool`，缺的是让它成为 Agent SDK 可见的 tool：

1. **知识检索 tool descriptor 解析器** — 仿照 `dify_tool_bridge.resolve_dify_tool_descriptors`，但输入是 App 配置里的 dataset retriever 资源（而非 `AgentSoulDifyToolConfig`），产出 SDK 可见的 name/description/json_schema。
2. **知识检索 tool invoker** — 对应 `node_dify_tool_invoker`，把 SDK 发来的 tool call 参数还原出 metadata filter 变量、dataset_ids、retrieve_config，再调 `DatasetRetrieval.retrieve()`，把 `Source` 转成 tool 结果。
3. 两个桥都要走 `retrieve_config` 的 LLM 可见参数 + schema，不把检索配置裸暴露给模型。

> 注意：`DatasetRetrieval` 依赖 Flask `current_app` 与 session 上下文，而 Agent SDK tool 执行发生在 Node 进程，invoker 须复用 `node_dify_tool_invoker` 已有的"重建 app context + 凭 tenant 重建 credential"模式，不能裸调。

### 块 B：写入编排形态决策（架构决策，非"接入 SDK"）

写入是 Celery 异步批处理，**不该做成 Agent SDK tool**。要补的不是接 SDK，而是核对扁平化是否丢能力：

- **选项 1（推荐）**：写入编排留在 `IndexingRunner` + Celery，Agent 侧不直接触发 indexing，只经已有 service 接口间接触发 Celery。
- **选项 2**：若认为 `IndexingRunner` 太老、staged 状态机恢复能力丢失，重新迁回 `services/knowledge/indexing/execution.py` + `adapters/`（纯编排抽象，不依赖图引擎、与 Agent SDK 无关）。

### 块 C：编排层"非引擎"能力清单核对（容易误以为要重建）

这些是"编排层的设置"，不在 IndexProcessor/Vector 里，扁平化后易漏。逐项核对是否仍在：

| 能力 | 当前落点 | 状态 |
|---|---|---|
| 暂停/续跑 | `IndexingRunner._check_document_paused_status` | ✅ 在 |
| 租户任务队列隔离 | `document_indexing_task._document_indexing_with_tenant_queue` | ✅ 在 |
| 向量空间配额准入、索引用量记账、失败原因转写 | dify-main 在写入前有这三道闸 | 不迁。文档型知识库的录入和检索与当前仓库相同，见索引迁入决策 |
| 摘要索引级联 | `generate_summary_index_task` | ✅ 在 |
| metadata filter 变量替换 | `DatasetRetrieval` | ✅ 在（仅检索侧；Agent 触发时须接通"变量从 inputs 注入"链路） |
| 多数据集 router（function call/ReAct） | `DatasetRetrieval` | ✅ 在；Agent SDK 模式下或可弃用（"选哪个库"职责从 LLM router 移交 Claude 决定调哪个 tool） |

### 块 D：检索 HTTP 入口与 SDK 入口不可三份独立实现

`core/rag/datasource/retrieval_service.py` 与 `controllers/inner_api/knowledge/retrieval.py` 是检索 HTTP 入口。Agent SDK tool 走 Node 进程执行，不经过这些入口而直调 `DatasetRetrieval`。需确认 `retrieval_service.py` 的高层封装是否也能被 Agent SDK 复用，避免出现三份独立实现。

---

## 四、下一步待拍板（启动 PRD 前）

1. **Agent SDK 检索工具的形态**：
   - 复用老 `DatasetRetrieverTool`（改造包裹一层 `@tool`）——改动小，但 schema 偏老、返回是字符串拼接；
   - 新建 Agent SDK 专属检索工具（走 `DifyToolDescriptor` 协议，返回结构化 JSON，metadata filter 走 `retrieve_config`）——更贴新形态，但要新建 invoker。
2. **写入编排形态**（块 B 的选项 1 vs 选项 2）。
3. 检索参数（top_k / score 阈值 / rerank）是 agent 级配置还是沿用知识库默认（需求池已列为待澄清问题 3）。

---

## 附：数据录入（写入）配置形态现状 — 流水线已移除，配置只剩扁平字段

> 补充于 2026-10-08，回答"数据录入配置怎么弄"。

### 1. 老仓库的流水线是什么

`services/rag_pipeline/` 是知识库的"图执行引擎"：`Pipeline`（一个 `Workflow` 图，草稿/发布版本）用 DSL 定义"数据源 → 分段 → 清洗 → 索引 → 检索"的可编辑节点链。核心为 `RagPipelineService`（71KB）+ `RagPipelineDslService`（DSL 导入导出）+ `RagPipelineTransformService`。它和老的扁平配置（`processing_rule` + `indexing_technique` + `embedding_model` + `retrieval_model` + `summary_index_setting`）是**两套并行体系**，流水线是后来推出的、面向知识库的可视化流程编排。

### 2. 当前仓库流水线被移除的证据（实证）

| 层 | 状态 | 证据 |
|---|---|---|
| 服务源码 | ❌ 全删 | `services/rag_pipeline/*.py` 只剩 `.pyc` 残渣，无任何 `.py`；`dataset_service.py` 的 `create_empty_rag_pipeline_dataset` / `update_rag_pipeline_dataset_settings` 直接 `raise NotImplementedError("RAG Pipeline removed")` |
| 服务守卫 | ⚠️ 死代码 | `_update_pipeline_knowledge_base_node_data` 已退化为空函数（`if runtime_mode != RAG_PIPELINE: return` 后直接 `return`） |
| 数据模型 | ✅ 全保留 | `models/dataset.py` 仍定义 `Pipeline`、`PipelineBuiltInTemplate`、`PipelineCustomizedTemplate`、`DocumentPipelineExecutionLog`、`PipelineRecommendedPlugin` 等 ORM 类与表 |
| Dataset 字段 | ✅ 全保留 | `datasets.pipeline_id`、`runtime_mode`、`chunk_structure`、`summary_index_setting`、`built_in_field_enabled` 等流水线字段仍在 |
| 前端配置 UI | ❌ 空壳 | `web/app/components/rag-pipeline/index.tsx` 退化为 `return null`；pipeline 路由/组件目录残留但无功能 |

### 3. 结论：数据录入配置现在落在哪里

流水线移除后，**没有专门的"录入流程编排器"了**，数据录入配置退回并仅保留**扁平字段驱动**这一条路径：

- **配置落点 = `Dataset` 表扁平字段**：`indexing_technique`（high_quality/economy）、`embedding_model` + `embedding_model_provider`、`retrieval_model`（top_k/score_threshold）、`summary_index_setting`（摘要索引）、`chunk_structure`、`doc_form`。
- **分块规则落点 = `dataset_process_rules` 表**（`pre_processing_rules` + `segmentation` 规则），由 `latest_process_rule` 取最新一条。
- **写入执行 = `IndexingRunner` + Celery**：`document_indexing_task` → `IndexingRunner.run` 读这些扁平字段驱动 extract/transform/load。
- **配置写入入口 = `dataset_service.py`**：`create_dataset_with_documents` / `update_dataset`，其中 `_handle_indexing_technique_change` / `_configure_embedding_model_for_high_quality` 是仍在活跃的配置变更逻辑（切 economy 会清 embedding，切 high_quality 会配 embedding + collection binding）。

**一句话**：写入侧没有"流水线"可迁移，也不需要重建——它本来就是扁平配置驱动的；流水线只是 later 加的可视化编排，删掉后配置能力无损回落到扁平字段。当前真正缺的是**数据录入配置的前端 UI**（流水线 UI 删了，扁平配置的录入/编辑界面是否完备需要单独核对），以及**块 A 的检索 tool 接入**。

---

## 变更记录

- 2026-10-08：初稿。基于 dify-main 上游源码 + 当前仓库实证，梳理知识库编排层能力清单与 Agent SDK 接入缺口。
- 2026-10-08：补充"数据录入（写入）配置形态现状"一节。确认流水线（`services/rag_pipeline/`）源码全删、前端 UI 退化为 `return null`，数据模型与扁平配置字段全保留，写入配置回落为 `Dataset` 扁平字段 + `dataset_process_rules` 驱动。
- 2026-10-10：录入两种方式的详细说明另见 [agent-rag-retrieval-tool-ingestion.md](./agent-rag-retrieval-tool-ingestion.md)。
- 2026-10-11：向量空间配额准入、索引用量记账、失败原因转写不迁。文档型知识库的录入和检索与当前仓库相同。