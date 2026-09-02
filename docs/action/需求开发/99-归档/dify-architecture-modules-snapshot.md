<!-- 历史快照：Dify legacy 架构整理产物（Agent/Workflow 删除前）-->
<!-- 部分内容可能已过时，请结合当前代码验证 -->

<!-- STATUS: DONE -->
# Dify 功能模块（模块×层融合）

> 状态: 已归档 | 日期: 2026-09-02
>
> 本文档为历史归档（Dify 架构快照（modules）），仅作追溯参考，不代表当前架构或待办。

## 1. 应用管理（App Management）

### 功能边界
- 包含：应用 CRUD、应用模式配置（Chat/Completion/Workflow/Agent）、对话管理、消息管理、App DSL 导入导出、应用统计、站点发布、Workflow 编辑器、应用副本
- 不包含：对话执行引擎（属 Phase 2 链路）、Agent 策略逻辑、Workflow 节点运行时

### 文件索引
| 层 | 路径 | 核心类/函数 | 说明 |
|----|------|------------|------|
| Controller | `api/controllers/console/app/app.py` | `AppListApi`, `AppApi`, `AppCopyApi`, `AppExportApi` | 应用 CRUD |
| Controller | `api/controllers/console/app/conversation.py` | 对话管理 | 对话列表、删除 |
| Controller | `api/controllers/console/app/message.py` | 消息管理 | 消息列表、反馈 |
| Controller | `api/controllers/console/app/workflow.py` | Workflow 管理 | 草稿/发布/运行 |
| Controller | `api/controllers/console/app/completion.py` | 对话调试 | Debug 模式对话 |
| Controller | `api/controllers/console/app/statistic.py` | 应用统计 | 使用统计 |
| Controller | `api/controllers/console/app/site.py` | 站点发布 | WebApp 配置 |
| Service | `api/services/app_service.py` | `AppService` (未找到独立 class, 使用函数集合) | 应用业务逻辑 |
| Service | `api/services/app_dsl_service.py` | `AppDslService` | DSL 导入/导出 |
| Service | `api/services/app_generate_service.py` | `AppGenerateService` | 对话生成入口 |
| Service | `api/services/conversation_service.py` | `ConversationService` | 对话查询/删除 |
| Service | `api/services/workflow_app_service.py` | `WorkflowAppService` | Workflow 执行服务 |
| Core | `api/core/app/apps/` | `chat/`, `completion/`, `workflow/`, `agent_chat/`, `agent_app/`, `advanced_chat/`, `pipeline/` | 各模式 App 运行器 |
| Core | `api/core/app/task_pipeline/` | 任务流水线 | 流式输出管道 |
| Core | `api/core/workflow/` | `workflow_entry.py`, `nodes/` | Workflow 执行引擎 |
| Task | `api/tasks/remove_app_and_related_data_task.py` | `remove_app_and_related_data_task` (queue=app_deletion) | 应用删除异步清理 |
| Model | `api/models/model.py:406` | `App` | 应用主表 |
| Model | `api/models/model.py:1162` | `Conversation` | 对话表 |
| Model | `api/models/model.py:1527` | `Message` | 消息表 |
| Model | `api/models/model.py:1020` | `InstalledApp` | 已安装应用 |
| Model | `api/models/model.py:2289` | `Site` | 站点发布配置 |
| Model | `api/models/workflow.py:176` | `Workflow` | 工作流定义 |
| Model | `api/models/workflow.py:760` | `WorkflowRun` | 工作流运行记录 |
| Model | `api/models/workflow.py:939` | `WorkflowNodeExecutionModel` | 节点执行记录 |
| 前端页面 | `web/app/(commonLayout)/apps/` | | 应用列表 |
| 前端页面 | `web/app/(commonLayout)/app/` | `(appDetailLayout)/` | 应用详情(含 Workflow 编辑器) |
| 前端组件 | `web/app/components/app/` | store.ts, 各子目录 | 应用管理 UI |
| 前端请求 | `web/service/apps.ts` | | 应用 CRUD API |
| 前端请求 | `web/service/debug.ts` | | 调试对话 API |

### 核心数据表
| 表名 | Model 类 | 用途 | 关键字段 |
|------|----------|------|----------|
| `apps` | `App` | 应用主表 | id, tenant_id, name, mode(chat/workflow/agent/completion), workflow_id, maintainer |
| `conversations` | `Conversation` | 对话记录 | id, app_id, model_provider, model_id, status |
| `messages` | `Message` | 消息记录 | id, conversation_id, query, answer, tokens, provider_response_latency |
| `installed_apps` | `InstalledApp` | 探索市场安装 | tenant_id, app_id, position |
| `sites` | `Site` | WebApp 发布 | app_id, code, title, status |
| `workflows` | `Workflow` | 工作流定义 | app_id, type, graph(JSON), features(JSON), version |
| `workflow_runs` | `WorkflowRun` | 工作流运行 | workflow_id, triggered_from, status, elapsed_time, total_tokens |

### 通信
| 从 → 到 | 方式 | 数据格式 | 场景 |
|----------|------|----------|------|
| Browser → API | HTTP + SSE | REST JSON + EventStream | 对话/Workflow 流式输出 |
| API → Worker | Celery (queue=app_deletion) | JSON Task | 应用删除异步清理 |
| API → Agent Backend | HTTP SSE | Bearer Token + JSON | Agent V2 执行 |

### 扩展点
| 扩展点 | 代码位置 | 扩展方式 | 当前适配器 |
|--------|----------|----------|------------|
| App 模式 | `api/models/model.py` `AppMode` 枚举 | 新增枚举值 + `api/core/app/apps/` 对应 runner | chat, completion, workflow, agent-chat, advanced-chat |
| Workflow 节点 | `api/core/workflow/nodes/` | 新增 Node 类 + `node_factory.py` 注册 | 30+ 节点类型 |

### 模块间依赖
- → 依赖：模型管理（LLM 调用）、工具系统（Agent/Workflow 工具节点）、知识库（检索节点）、插件系统（Agent 策略插件）
- ← 被依赖：MCP Server（暴露 App 为 MCP Tool）、定时任务（Workflow Schedule Trigger）

---

## 2. 知识库（Knowledge Base / Dataset）

### 功能边界
- 包含：知识库 CRUD、文档上传/解析/分段/索引全流程、向量检索/全文检索/混合检索、召回测试、元数据管理、外部知识库 API、RAG Pipeline、数据源同步（Notion/网站爬取）
- 不包含：LLM 推理（委托模型管理）、应用层对话逻辑

### 文件索引
| 层 | 路径 | 核心类/函数 | 说明 |
|----|------|------------|------|
| Controller | `api/controllers/console/datasets/datasets.py` | 知识库 CRUD + 权限 | |
| Controller | `api/controllers/console/datasets/datasets_document.py` | 文档管理 | |
| Controller | `api/controllers/console/datasets/datasets_segments.py` | 分段/子块 CRUD | |
| Controller | `api/controllers/console/datasets/hit_testing.py` | 召回测试 | |
| Controller | `api/controllers/console/datasets/data_source.py` | Notion 数据源 | |
| Controller | `api/controllers/console/datasets/website.py` | 网站爬取 | |
| Controller | `api/controllers/console/datasets/external.py` | 外部知识库 API | |
| Controller | `api/controllers/console/datasets/rag_pipeline/` | RAG Pipeline | |
| Service | `api/services/dataset_service.py` | `DatasetService`, `DocumentService`, `SegmentService`, `DatasetCollectionBindingService`, `DatasetPermissionService` | 核心业务服务 |
| Core | `api/core/indexing_runner.py` | `IndexingRunner.run()` | 文档索引协调器 |
| Core | `api/core/rag/extractor/` | `ExtractProcessor`, 各 `*Extractor` | 文档解析（PDF/Word/Excel/MD/HTML 等 19 种） |
| Core | `api/core/rag/splitter/` | `TextSplitter`, `FixedRecursiveCharacterTextSplitter` | 文本分块 |
| Core | `api/core/rag/index_processor/` | `IndexProcessorFactory`, `ParagraphIndexProcessor`, `QAIndexProcessor`, `ParentChildIndexProcessor` | 索引处理器 |
| Core | `api/core/rag/datasource/vdb/` | `BaseVector`, `AbstractVectorFactory`, `vector_backend_registry` | 向量数据库抽象层 |
| Core | `api/core/rag/retrieval/` | `DatasetRetrieval`, `RetrievalService` | 检索编排 |
| Core | `api/core/rag/rerank/` | `RerankRunnerFactory`, `RerankModelRunner`, `WeightRerankRunner` | 重排序 |
| Core | `api/core/rag/embedding/` | `Embeddings`(ABC), `CacheEmbedding` | Embedding 抽象 |
| Task | `api/tasks/document_indexing_task.py` | `document_indexing_task` (queue=dataset) | 文档异步索引 |
| Task | `api/tasks/clean_dataset_task.py` | `clean_dataset_task` | 知识库清理 |
| Task | `api/tasks/create_segment_to_index_task.py` | | 分段索引 |
| Model | `api/models/dataset.py:166` | `Dataset` | 知识库主表 |
| Model | `api/models/dataset.py:534` | `Document` | 文档表 |
| Model | `api/models/dataset.py:905` | `DocumentSegment` | 分段表 |
| Model | `api/models/dataset.py:1207` | `DatasetQuery` | 查询记录 |
| 前端页面 | `web/app/(commonLayout)/datasets/` | | 知识库管理页面 |
| 前端组件 | `web/app/components/datasets/` | | 知识库 UI 组件 |
| 前端请求 | `web/service/datasets.ts` | `fetchDatasets`, `createDocument`, `fetchIndexingStatus` | |

### 核心数据表
| 表名 | Model 类 | 用途 | 关键字段 |
|------|----------|------|----------|
| `datasets` | `Dataset` | 知识库主表 | tenant_id, name, embedding_model, embedding_model_provider, indexing_technique |
| `documents` | `Document` | 文档 | dataset_id, data_source_type, indexing_status(waiting→parsing→splitting→indexing→completed/error) |
| `document_segments` | `DocumentSegment` | 分段 | document_id, content, tokens, position, index_node_id |
| `dataset_keyword_tables` | `DatasetKeywordTable` | 关键字索引 | dataset_id, keyword_table(JSON) |
| `embeddings` | `Embedding` | 嵌入缓存 | model_name, hash, embedding(bytes) |
| `dataset_collection_bindings` | `DatasetCollectionBinding` | 向量集合绑定 | provider_name, model_name, collection_name |

### 通信
| 从 → 到 | 方式 | 数据格式 | 场景 |
|----------|------|----------|------|
| API → Worker | Celery (queue=dataset/priority_dataset) | JSON Task | 文档索引/清理 |
| Worker → Vector DB | TCP/HTTP | 各 DB 协议 | 向量写入/检索 |
| Worker → LLM (via Model Manager) | HTTPS | Provider API | Embedding 生成 |
| TenantIsolatedTaskQueue → Redis | Redis List | JSON | 租户级并发控制 |

### 扩展点
| 扩展点 | 代码位置 | 扩展方式 | 当前适配器 |
|--------|----------|----------|------------|
| 向量数据库 | `api/core/rag/datasource/vdb/vector_backend_registry.py` | `importlib.entry_points("dify.vector_backends")` | 30 种（Qdrant/Milvus/PgVector/ES 等） |
| 文档解析器 | `api/core/rag/extractor/` | 继承 `BaseExtractor` | 19 种（PDF/Word/Excel/MD/HTML 等） |
| 索引处理器 | `api/core/rag/index_processor/` | 继承 `BaseIndexProcessor` | Paragraph/QA/ParentChild |
| 检索方式 | `api/core/rag/retrieval/` | `RetrievalMethod` 枚举 | Semantic/FullText/Hybrid/Keyword |

### 模块间依赖
- → 依赖：模型管理（Embedding + Rerank 模型）、存储后端（文件存储）、Redis（队列+锁）
- ← 被依赖：应用管理（Workflow 检索节点）、工具系统（Dataset Retrieval Tool）

---

## 3. 模型管理（Model Management）

### 功能边界
- 包含：多模型 Provider 统一抽象（LLM/Embedding/Rerank/TTS/STT/Moderation）、Provider 凭证管理、负载均衡、默认模型配置、模型参数规则、与 Plugin Daemon 的双向通信
- 不包含：具体模型推理实现（在 Plugin 中）、应用层对话编排

### 文件索引
| 层 | 路径 | 核心类/函数 | 说明 |
|----|------|------------|------|
| Controller | `api/controllers/console/workspace/model_providers.py` | Provider 凭证 CRUD + 验证 | |
| Controller | `api/controllers/console/workspace/models.py` | 模型 CRUD + 默认模型 + 参数规则 | |
| Service | `api/services/model_provider_service.py` | `ModelProviderService` | Provider/模型业务服务 |
| Service | `api/services/model_load_balancing_service.py` | `ModelLoadBalancingService` | 负载均衡配置 |
| Core | `api/core/model_manager.py` | `ModelManager`, `ModelInstance`, `LBModelManager` | 模型实例获取 + 负载均衡 |
| Core | `api/core/provider_manager.py` | `ProviderManager` | 租户维度 Provider 配置组装 + 缓存 |
| Core | `api/core/plugin/impl/model_runtime.py` | `PluginModelRuntime` | 通过 Plugin Daemon 的模型运行时 |
| Core | `api/core/plugin/impl/model_runtime_factory.py` | `create_plugin_provider_manager()` | 运行时工厂 |
| Core | `api/core/plugin/impl/model.py` | `PluginModelClient` | HTTP 客户端与 Plugin Daemon 通信 |
| Core | `api/core/entities/provider_configuration.py` | `ProviderConfiguration`, `ProviderModelBundle` | Provider 配置实体 |
| Model | `api/models/provider.py:34` | `Provider` | Provider 主表 |
| Model | `api/models/provider.py:118` | `ProviderModel` | 已添加模型 |
| Model | `api/models/provider.py` | `TenantDefaultModel`, `TenantPreferredModelProvider`, `ProviderModelSetting`, `LoadBalancingModelConfig` | 配置表 |
| 前端组件 | `web/app/components/header/account-setting/model-provider-page/` | | 模型管理页面 |
| 前端请求 | `web/service/use-models.ts` | React Query hooks | |

### 核心数据表
| 表名 | Model 类 | 用途 | 关键字段 |
|------|----------|------|----------|
| `providers` | `Provider` | 租户 Provider 记录 | tenant_id, provider_name, provider_type(system/custom), quota_type |
| `provider_models` | `ProviderModel` | 已添加模型 | tenant_id, provider_name, model_name, model_type, encrypted_config |
| `tenant_default_models` | `TenantDefaultModel` | 默认模型 | tenant_id, model_type, provider_name, model_name |
| `provider_model_settings` | `ProviderModelSetting` | 模型启用/LB开关 | tenant_id, provider_name, model_name, load_balancing_enabled |
| `load_balancing_model_configs` | `LoadBalancingModelConfig` | 负载均衡配置 | tenant_id, provider_name, model_name, name, encrypted_config |

### 通信
| 从 → 到 | 方式 | 数据格式 | 场景 |
|----------|------|----------|------|
| API → Plugin Daemon | HTTP + SSE | JSON (X-Api-Key 认证) | 模型调用/Schema 获取/凭证验证 |
| Plugin Daemon → API (反向) | HTTP POST | JSON (Inner API Key) | 插件反向调用模型 |
| ProviderManager → Redis | Redis GET/SET/INCR | 压缩 JSON + 版本号 | 配置缓存 + 失效 |

### 扩展点
| 扩展点 | 代码位置 | 扩展方式 | 当前适配器 |
|--------|----------|----------|------------|
| 模型 Provider | Plugin 体系 | 开发 Provider Plugin 注册到 Plugin Daemon | 通过插件动态加载（OpenAI/Anthropic/Google 等） |
| 模型类型 | `graphon.model_runtime.entities.model_entities.ModelType` | 枚举扩展 | LLM, TEXT_EMBEDDING, RERANK, SPEECH2TEXT, TTS, MODERATION |
| 配置方式 | `ConfigurateMethod` 枚举 | | predefined-model, customizable-model, fetch-from-remote |
| 负载均衡策略 | `api/core/model_manager.py` `LBModelManager` | Round Robin (Redis INCR) | 单策略，可替换 |

### 模块间依赖
- → 依赖：插件系统（Plugin Daemon 通信）、Redis（缓存+LB计数）
- ← 被依赖：应用管理（LLM 调用）、知识库（Embedding/Rerank）、工具系统（内置工具用 LLM）

---

## 4. 工具系统（Tool System）

### 功能边界
- 包含：5 类工具 Provider 统一抽象（Builtin/Plugin/Api/Workflow/MCP）、工具执行引擎、工具凭据管理、工具标签、工具文件管理
- 不包含：插件生命周期（属插件系统）、MCP 协议通信细节（属 MCP 模块）、Agent 决策逻辑

### 文件索引
| 层 | 路径 | 核心类/函数 | 说明 |
|----|------|------------|------|
| Controller | `api/controllers/console/workspace/tool_providers.py` | 30+ Resource 类 | 工具管理全部 REST API |
| Service | `api/services/tools/tools_manage_service.py` | `ToolCommonService` | 聚合列表 |
| Service | `api/services/tools/api_tools_manage_service.py` | `ApiToolManageService` | 自定义 API 工具 CRUD |
| Service | `api/services/tools/workflow_tools_manage_service.py` | `WorkflowToolManageService` | Workflow 工具 |
| Service | `api/services/tools/mcp_tools_manage_service.py` | `MCPToolManageService` | MCP 工具 |
| Core | `api/core/tools/tool_manager.py` | `ToolManager` | 全局工具管理器 |
| Core | `api/core/tools/tool_engine.py` | `ToolEngine.agent_invoke()`, `.generic_invoke()` | 执行引擎 |
| Core | `api/core/tools/__base/tool.py` | `Tool(ABC)._invoke()` | 工具抽象基类 |
| Core | `api/core/tools/__base/tool_provider.py` | `ToolProviderController` | Provider 抽象基类 |
| Core | `api/core/tools/builtin_tool/` | `BuiltinToolProviderController`, `BuiltinTool` | 内置工具 |
| Core | `api/core/tools/plugin_tool/` | `PluginToolProviderController`, `PluginTool` | 插件工具 |
| Core | `api/core/tools/custom_tool/` | `ApiToolProviderController`, `ApiTool` | 自定义 API |
| Core | `api/core/tools/workflow_as_tool/` | `WorkflowToolProviderController`, `WorkflowTool` | Workflow 工具 |
| Core | `api/core/tools/mcp_tool/` | `MCPToolProviderController`, `MCPTool` | MCP 工具 |
| Model | `api/models/tools.py` | `BuiltinToolProvider`, `ApiToolProvider`, `WorkflowToolProvider`, `MCPToolProvider`, `ToolFile` | |
| 前端请求 | `web/service/use-tools.ts` | React Query hooks | |
| 前端组件 | `web/app/components/tools/` | | 工具管理 UI |

### 核心数据表
| 表名 | Model 类 | 用途 | 关键字段 |
|------|----------|------|----------|
| `tool_builtin_providers` | `BuiltinToolProvider` | 内置/插件工具凭据 | tenant_id, provider, encrypted_credentials |
| `tool_api_providers` | `ApiToolProvider` | 自定义 API 工具 | name, schema(OpenAPI), credentials_str |
| `tool_workflow_providers` | `WorkflowToolProvider` | Workflow 工具 | name, app_id, tenant_id |
| `tool_mcp_providers` | `MCPToolProvider` | MCP 工具 | name, server_url, encrypted_credentials, tools(JSON) |
| `tool_files` | `ToolFile` | 工具输出文件 | file_key, mimetype, size |

### 通信
| 从 → 到 | 方式 | 数据格式 | 场景 |
|----------|------|----------|------|
| ToolEngine → Plugin Daemon | HTTP (httpx) | JSON | 插件工具执行 |
| ToolEngine → 外部 MCP Server | SSE/StreamableHTTP | JSON-RPC 2.0 | MCP 工具调用 |
| ToolEngine → 外部 HTTP | HTTP (httpx + ssrf_proxy) | OpenAPI 请求 | 自定义 API 工具 |
| ToolEngine → AppGenerateService | 本进程同步 | Python 对象 | Workflow-as-Tool |

### 扩展点
| 扩展点 | 代码位置 | 扩展方式 | 当前适配器 |
|--------|----------|----------|------------|
| 工具类型 | `ToolProviderType` 枚举 | 新增枚举 + match case | BUILT_IN, PLUGIN, API, WORKFLOW, MCP |
| 工具实现 | `api/core/tools/__base/tool.py` | 继承 `Tool` 实现 `_invoke()` | 5 种具体实现 |

### 模块间依赖
- → 依赖：插件系统、MCP 集成、模型运行时、文件存储
- ← 被依赖：应用管理（Agent/Workflow 工具节点）

---

## 5. 插件系统（Plugin System）

### 功能边界
- 包含：插件安装/卸载/升级/列表管理、与 Plugin Daemon 双向通信（正向管理 + 反向调用）、插件权限控制、自动升级策略、Endpoint 管理、静态资源获取
- 不包含：具体工具/模型运行时执行逻辑（属各子系统）

### 文件索引
| 层 | 路径 | 核心类/函数 | 说明 |
|----|------|------------|------|
| Controller | `api/controllers/console/workspace/plugin.py` | `PluginListApi`, `PluginInstallFromMarketplaceApi`, `PluginUninstallApi` | 插件管理 API |
| Controller (Inner) | `api/controllers/inner_api/plugin/plugin.py` | `PluginInvokeLLMApi`, `PluginInvokeToolApi` | Plugin Daemon 反向调用入口 |
| Core | `api/core/plugin/plugin_service.py` | `PluginService` | 核心服务+缓存 |
| Core | `api/core/plugin/impl/base.py` | `BasePluginClient` | Daemon HTTP 通信基类 |
| Core | `api/core/plugin/impl/plugin.py` | `PluginInstaller` | 插件 CRUD |
| Core | `api/core/plugin/impl/tool.py` | `PluginToolManager` | 工具插件调度 |
| Core | `api/core/plugin/impl/model.py` | `PluginModelClient` | 模型插件调度 |
| Core | `api/core/plugin/backwards_invocation/` | `model.py`, `tool.py`, `app.py`, `encrypt.py` | 反向调用实现 |
| Service | `api/services/plugin/plugin_permission_service.py` | `PluginPermissionService` | 权限管理 |
| Service | `api/services/plugin/plugin_auto_upgrade_service.py` | `PluginAutoUpgradeService` | 自动升级策略 |
| Model | `api/models/account.py` | `TenantPluginPermission` | 权限表 |
| Task | `api/tasks/install_default_plugins_task.py` | (queue=plugin) | 默认插件安装 |
| 前端请求 | `web/service/use-plugins.ts` | React Query hooks | |
| 前端组件 | `web/app/components/plugins/` | | 插件管理 UI |
| 前端页面 | `web/app/(commonLayout)/plugins/` | | 插件页面 |

### 核心数据表
| 表名 | Model 类 | 用途 | 关键字段 |
|------|----------|------|----------|
| `account_plugin_permissions` | `TenantPluginPermission` | 租户级插件权限 | tenant_id, install_permission, debug_permission |
| `tenant_plugin_auto_upgrade_strategies` | `TenantPluginAutoUpgradeStrategy` | 自动升级策略 | tenant_id, category, strategy_setting |

注：插件安装数据存储在 Plugin Daemon 进程内部数据库。

### 通信
| 从 → 到 | 方式 | 数据格式 | 场景 |
|----------|------|----------|------|
| Dify API → Plugin Daemon | HTTP (httpx, max_connections=100) | JSON (X-Api-Key) | 正向管理 |
| Dify API → Plugin Daemon | HTTP + SSE 流 | JSON 行流 | 模型推理/工具执行 |
| Plugin Daemon → Dify Inner API | HTTP POST | JSON (Inner API Key) | 反向调用 LLM/Tool/App |
| Plugin Daemon → Marketplace | HTTP | 二进制包 | 插件包下载 |

### 扩展点
| 扩展点 | 代码位置 | 扩展方式 | 当前适配器 |
|--------|----------|----------|------------|
| 插件分类 | `PluginCategory` 枚举 | 扩展 StrEnum | Tool, Model, Extension, AgentStrategy, Datasource, Trigger |
| 安装来源 | `PluginInstallationSource` | 扩展 StrEnum | Github, Marketplace, Package, Remote |
| 反向调用 | `api/core/plugin/backwards_invocation/` | 新增 Request 类 + Inner API 路由 | LLM, Tool, App, Encrypt, Node |

### 模块间依赖
- → 依赖：Redis（缓存+锁）、Plugin Daemon 进程、Marketplace 服务
- ← 被依赖：工具系统、模型管理、Agent 系统

---

## 6. MCP 集成（MCP Integration）

### 功能边界
- 包含：MCP Client（连接外部 MCP Server 导入工具）、MCP Server（暴露 Dify App 为 MCP Tool）、SSE/StreamableHTTP 双传输、OAuth 认证流程
- 不包含：工具管理 CRUD UI（属工具系统）

### 文件索引
| 层 | 路径 | 核心类/函数 | 说明 |
|----|------|------------|------|
| Controller(Server) | `api/controllers/mcp/mcp.py` | `MCPAppApi.post()` | MCP Server 入口 POST `/mcp/server/<code>/mcp` |
| Controller(Client) | `api/controllers/console/app/mcp_server.py` | `AppMCPServerController` | App MCP Server 配置 |
| Core Client | `api/core/mcp/mcp_client.py` | `MCPClient` | MCP Client 主类 |
| Core Client | `api/core/mcp/auth_client.py` | `MCPClientWithAuthRetry` | OAuth 重试增强 Client |
| Core Transport | `api/core/mcp/client/sse_client.py` | `sse_client()` | SSE 传输 |
| Core Transport | `api/core/mcp/client/streamable_client.py` | `streamablehttp_client()` | StreamableHTTP 传输 |
| Core Server | `api/core/mcp/server/streamable_http.py` | `handle_mcp_request()` | MCP Server 请求处理 |
| Core Auth | `api/core/mcp/auth/auth_flow.py` | `auth()`, `register_client()` | OAuth 流程 |
| Core Types | `api/core/mcp/types.py` | MCP 协议类型 | JSON-RPC 2.0 相关 |
| Tool Bridge | `api/core/tools/mcp_tool/` | `MCPToolProviderController`, `MCPTool` | 桥接工具系统 |
| Model | `api/models/tools.py:300` | `MCPToolProvider` | MCP Provider 存储 |
| 前端组件 | `web/app/components/tools/mcp/` | | MCP 工具 UI |

### 核心数据表
| 表名 | Model 类 | 用途 | 关键字段 |
|------|----------|------|----------|
| `tool_mcp_providers` | `MCPToolProvider` | 外部 MCP Server 连接 | server_url, tools(JSON), identity_mode |
| `app_mcp_servers` | `AppMCPServer` | Dify App 暴露为 MCP Server | app_id, server_code, status, parameters |

### 通信
| 从 → 到 | 方式 | 数据格式 | 场景 |
|----------|------|----------|------|
| 外部 Client → Dify MCP Server | HTTP POST | JSON-RPC 2.0 | 外部调用 Dify App |
| Dify Client → 外部 MCP Server | SSE / StreamableHTTP | JSON-RPC 2.0 | 连接外部 MCP Server |
| MCP OAuth → Redis | Redis SET/GET | JSON (5min TTL) | OAuth state 临时存储 |

### 扩展点
| 扩展点 | 代码位置 | 扩展方式 | 当前适配器 |
|--------|----------|----------|------------|
| 传输层 | `api/core/mcp/client/` | 新 context manager 工厂函数 | sse_client, streamablehttp_client |
| 协议版本 | `SUPPORTED_PROTOCOL_VERSIONS` | 添加版本字符串 | 2024-11-05, 2025-03-26, 2025-06-18 |
| 身份转发 | `IdentityMode` 枚举 | | OFF, IDP_TOKEN(企业版) |

### 模块间依赖
- → 依赖：工具系统（Tool 基类）、应用管理（MCP Server 调用 App）、Redis（OAuth state）、SSRF Proxy
- ← 被依赖：工具系统（MCP 工具类型）

---

## 7. 多租户与权限（Multi-Tenancy & RBAC）

### 功能边界
- 包含：账号管理、租户（工作区）管理、成员邀请/角色分配、5 级内置角色、企业 RBAC（40+ 细粒度权限点）、OAuth/邮箱登录、Token 认证、所有权转让
- 不包含：企业 SSO 具体实现（闭源 dify-enterprise 服务）

### 文件索引
| 层 | 路径 | 核心类/函数 | 说明 |
|----|------|------------|------|
| Controller | `api/controllers/console/auth/login.py` | `LoginApi`, `LogoutApi`, `RefreshTokenApi` | 认证 |
| Controller | `api/controllers/console/auth/oauth.py` | `OAuthLogin`, `OAuthCallback` | OAuth 登录 |
| Controller | `api/controllers/console/workspace/members.py` | `MemberListApi`, `MemberInviteEmailApi` | 成员管理 |
| Controller | `api/controllers/console/workspace/rbac.py` | 30+ RBAC Resource 类 | RBAC 管理(企业版) |
| Decorator | `api/controllers/console/wraps.py` | `login_required`, `edit_permission_required`, `is_admin_or_owner_required` | 权限装饰器 |
| Decorator | `api/controllers/common/wraps.py` | `rbac_permission_required`, `enforce_rbac_access` | 企业 RBAC 装饰器 |
| Service | `api/services/account_service.py` | `AccountService`, `TenantService`, `RegisterService` | 核心服务 |
| Service | `api/services/enterprise/rbac_service.py` | `RBACService` (嵌套类: Roles, CheckAccess, AppAccess 等) | 企业 RBAC 调用 |
| Core | `api/core/rbac/entities.py` | `RBACPermission`(40+权限点), `RBACResourceScope` | RBAC 实体 |
| Model | `api/models/account.py:89` | `Account` | 账号表 |
| Model | `api/models/account.py:260` | `Tenant` | 租户表 |
| Model | `api/models/account.py:299` | `TenantAccountJoin` | 用户-租户关联 |
| Model | `api/models/account.py:327` | `AccountIntegrate` | OAuth 绑定 |
| 前端页面 | `web/app/signin/` | | 登录页 |
| 前端组件 | `web/app/components/header/account-setting/members-page/` | | 成员管理 |
| 前端状态 | `web/context/workspace-state.ts` | Jotai atom | 工作区/角色状态 |

### 核心数据表
| 表名 | Model 类 | 用途 | 关键字段 |
|------|----------|------|----------|
| `accounts` | `Account` | 用户账号 | email, password_hashed, status(pending/active/banned/closed) |
| `tenants` | `Tenant` | 租户/工作区 | name, encrypt_public_key, plan, status |
| `tenant_account_joins` | `TenantAccountJoin` | 多对多关联 | tenant_id, account_id, role(owner/admin/editor/normal/dataset_operator), current |
| `account_integrates` | `AccountIntegrate` | OAuth 绑定 | provider(github/google), open_id |

### 通信
| 从 → 到 | 方式 | 数据格式 | 场景 |
|----------|------|----------|------|
| API → Redis | Redis SET/GET/INCR | JWT 相关 | Refresh Token 存储 + 限频计数 |
| API → dify-enterprise | HTTP (Inner API) | JSON | 企业 RBAC 检查/角色管理 |
| API → Worker | Celery (queue=mail/app_rbac) | JSON Task | 邀请邮件/RBAC 初始化 |

### 扩展点
| 扩展点 | 代码位置 | 扩展方式 | 当前适配器 |
|--------|----------|----------|------------|
| OAuth Provider | `api/libs/oauth.py` | 新增 OAuth 类 + `get_oauth_providers()` | GitHub, Google |
| 权限模式 | `RBAC_ENABLED` 开关 | 旧式角色 ↔ 企业 RBAC 切换 | 双模式 |
| 角色 | `TenantAccountRole` 枚举 | | owner/admin/editor/normal/dataset_operator |

### 模块间依赖
- → 依赖：Redis（Token+锁+限频）、dify-enterprise（RBAC 服务）、Celery（异步邮件）
- ← 被依赖：所有模块（认证+鉴权装饰器）

---

## 8. 监控与日志（Observability & Ops Trace）

### 功能边界
- 包含：分布式追踪（OpenTelemetry）、Ops Trace 集成（Langfuse/LangSmith 等第三方）、应用级追踪配置、追踪数据异步发送
- 不包含：应用统计（属应用管理）、系统监控（Prometheus 等基础设施）

### 文件索引
| 层 | 路径 | 核心类/函数 | 说明 |
|----|------|------------|------|
| Controller | `api/controllers/console/app/ops_trace.py` | Ops Trace 配置 API | 应用追踪配置管理 |
| Core | `api/core/ops/ops_trace_manager.py` | `OpsTraceManager`, `TraceTask`, `TraceQueueManager` | 追踪管理器核心 |
| Core | `api/core/ops/base_trace_instance.py` | `BaseTraceInstance` | 追踪实例基类 |
| Core | `api/core/telemetry/events.py` | | 遥测事件定义 |
| Core | `api/core/telemetry/gateway.py` | | 遥测网关 |
| Task | `api/tasks/ops_trace_task.py` | `process_trace_tasks` (queue=ops_trace) | 异步追踪任务 |
| Provider | `api/providers/trace/` | | 第三方追踪 Provider |
| Extension | `api/extensions/ext_enterprise_telemetry.py` | | 企业遥测扩展 |

### 核心数据表
| 表名 | Model 类 | 用途 | 关键字段 |
|------|----------|------|----------|
| `trace_app_config` | [待确认] | 应用追踪配置 | app_id, tracing_provider, tracing_config(加密 JSON) |

### 通信
| 从 → 到 | 方式 | 数据格式 | 场景 |
|----------|------|----------|------|
| API/Worker → Trace Provider | Celery (queue=ops_trace) → HTTPS | Provider SDK 格式 | 追踪数据异步发送 |
| OTel SDK → Collector | OTLP (gRPC/HTTP) | Protobuf/JSON | 分布式追踪上报 |

### 扩展点
| 扩展点 | 代码位置 | 扩展方式 | 当前适配器 |
|--------|----------|----------|------------|
| Trace Provider | `api/providers/trace/` | 继承 `BaseTraceInstance` | Langfuse, LangSmith 等 |
| OpenTelemetry Instrumentation | `api/pyproject.toml` | OTel SDK 自动注入 | Flask, Celery, Redis, SQLAlchemy, httpx |

### 模块间依赖
- → 依赖：Redis（追踪配置缓存）、Celery（异步发送）
- ← 被依赖：应用管理（对话/Workflow 执行时触发追踪）

---

## 9. 定时任务（Scheduled Tasks）

### 功能边界
- 包含：Celery Beat 定时调度（15+ 系统维护任务）、用户可配置的 Workflow Schedule Trigger（Cron 触发工作流）、Trigger Provider 订阅刷新
- 不包含：一次性异步任务（属各业务模块 Celery Task）

### 文件索引
| 层 | 路径 | 核心类/函数 | 说明 |
|----|------|------------|------|
| 配置中心 | `api/extensions/ext_celery.py` | `init_app()` 内 beat_schedule 注册 | Beat 调度注册 |
| Schedule Tasks | `api/schedule/` (13 个文件) | 各 `@app.celery.task` 函数 | 系统维护定时任务 |
| Workflow Schedule | `api/schedule/workflow_schedule_task.py` | `poll_workflow_schedules()` | 轮询到期工作流触发 |
| Schedule Executor | `api/tasks/workflow_schedule_tasks.py` | `run_schedule_trigger()` | 执行调度触发 |
| Trigger Refresh | `api/schedule/trigger_provider_refresh_task.py` | | Provider 订阅刷新 |
| Config | `api/configs/feature/__init__.py` | `CeleryScheduleTasksConfig` | 所有任务开关 |
| Model | `api/models/trigger.py` | `WorkflowSchedulePlan`, `AppTrigger`, `WorkflowTriggerLog` | 调度计划/触发器 |
| Service | `api/services/trigger/schedule_service.py` | `ScheduleService` | 调度 CRUD |
| 前端组件 | `web/app/components/workflow/nodes/trigger-schedule/` | | Cron 调度 UI |

### 核心数据表
| 表名 | Model 类 | 用途 | 关键字段 |
|------|----------|------|----------|
| `workflow_schedule_plans` | `WorkflowSchedulePlan` | 工作流定时计划 | app_id, node_id, cron_expression, timezone, next_run_at |
| `app_triggers` | `AppTrigger` | 应用触发器 | app_id, trigger_type(webhook/schedule/plugin), status |
| `workflow_trigger_logs` | `WorkflowTriggerLog` | 触发日志 | trigger_type, status, workflow_run_id |

### Celery Beat 定时任务清单

| 任务名 | 频率 | 队列 | 默认开关 |
|--------|------|------|----------|
| `clean_embedding_cache_task` | 每 N 天凌晨 2 点 | dataset | False |
| `clean_unused_datasets_task` | 每 N 天凌晨 3 点 | dataset | False |
| `clean_messages` | 每 N 天凌晨 4 点 | retention | False |
| `clean_oauth_access_tokens_task` | 每 N 天凌晨 5 点 | retention | True |
| `clean_workflow_runlogs_precise` | 每天凌晨 2 点 | retention | False |
| `clean_workflow_runs_task` | 每天午夜 | retention | False |
| `check_upgradable_plugin_task` | 每 15 分钟 | plugin | True |
| `human_input_form_timeout` | 每 1 分钟 | schedule_executor | True |
| `workflow_schedule_task` | 每 1 分钟 | schedule_poller | True |
| `trigger_provider_refresh` | 每 1 分钟 | trigger_refresh_publisher | True |
| `batch_update_api_token_last_used` | 每 30 分钟 | api_token | True |
| `datasets-queue-monitor` | 每 30 分钟 | monitor | False |
| `community_telemetry_heartbeat` | 可配置 | schedule_executor | 自托管 |

### 通信
| 从 → 到 | 方式 | 数据格式 | 场景 |
|----------|------|----------|------|
| Beat → Redis Broker → Worker | Celery 标准消息队列 | JSON Task Message | 定时任务分发 |
| Poller → Executor | Celery group() 并行分发 | | 批量调度触发 |
| Schedule Tasks → Redis | `redis_client.lock()` | 分布式锁 | 防并发执行 |

### 扩展点
| 扩展点 | 代码位置 | 扩展方式 | 当前适配器 |
|--------|----------|----------|------------|
| Feature Flag 开关 | `CeleryScheduleTasksConfig` | 每个任务独立 bool 配置 | 15+ 开关 |
| 队列拆分 | `CELERY_WORKER_QUEUES` 环境变量 | 不同队列分配不同 Worker Pod | 22+ 逻辑队列 |
| CFS 调度器 | `api/tasks/workflow_cfs_scheduler/` | 按租户等级公平调度 | Cloud 3 级 / 社区统一 |
| Warm Shutdown | `api/extensions/workflow_warm_shutdown.py` | 信号处理 | 优雅关停 |

### 模块间依赖
- → 依赖：Redis（Broker+锁）、PostgreSQL（调度计划表）、应用管理（Workflow 执行）
- ← 被依赖：无（底层基础设施）

---

## 跨模块视图 A：前端架构

### 路由分组
| 路由组 | 路径 | 布局 | 包含页面 |
|--------|------|------|----------|
| `(commonLayout)` | `/` | 控制台主布局（侧边栏+顶栏） | apps, agents, datasets, plugins, marketplace, explore, tools, deployments |
| `(shareLayout)` | `/chat/`, `/chatbot/`, `/workflow/`, `/completion/` | 分享页面布局 | 公开对话/工作流页面 |
| `(humanInputLayout)` | | 人工输入布局 | HIL 交互页面 |
| 独立页面 | `/signin`, `/signup`, `/install`, `/activate`, `/oauth-callback` | 无全局布局 | 认证相关 |

### 状态管理
| 方案 | 使用位置 | 职责 |
|------|----------|------|
| TanStack React Query + @orpc | `web/service/use-*.ts` | 服务端数据（新标准，旧 REST helper 已标注 deprecated） |
| Zustand (slice 模式) | Workflow 编辑器、App 配置、Snippets、Agent Composer | 复杂 UI 本地状态 |
| Jotai + jotai-tanstack-query | `web/context/` | 轻量全局状态（workspace/account/features/i18n） |
| React Context (use-context-selector) | `web/context/provider-context.ts`, `modal-context.ts` | 传统 Context（性能优化选择性订阅） |

### 请求层封装
- **底层 HTTP 客户端**：`web/service/fetch.ts` — 基于 **ky** 库（lightweight fetch wrapper）
- **业务封装**：`web/service/base.ts` — 标准 `get/post/put/del/patch` + SSE 流处理（`ssePost/sseGet/handleStream`）
- **认证 Token 注入**：Cookie-based（Console，HttpOnly Cookie + CSRF header）；Bearer Token（WebApp 分享页）
- **Token 刷新**：`web/service/refresh-token.ts` — `POST /refresh-token` + localStorage 跨标签页锁防并发
- **SSE 流式处理**：`handleStream()` 支持 30+ 事件类型（message/agent_thought/workflow_*/node_*/reasoning_chunk/human_input 等）
- **类型安全客户端**：`web/service/client.ts` — @orpc/openapi-client 契约驱动（新一代）
- **错误处理**：401 → refreshToken → 重试；其他 → toast 通知

---

## 跨模块视图 B：数据层

### 核心表分组
| 分组 | 核心表 | 关键外键 |
|------|--------|----------|
| 账号/租户 | accounts, tenants, tenant_account_joins | tenant_account_joins → accounts + tenants |
| 应用 | apps, sites, installed_apps | apps.tenant_id → tenants |
| 对话 | conversations, messages | conversations.app_id → apps; messages.conversation_id |
| 工作流 | workflows, workflow_runs, workflow_node_executions | workflows.app_id → apps |
| 知识库 | datasets, documents, document_segments | datasets.tenant_id; documents.dataset_id |
| 模型 | providers, provider_models, tenant_default_models | providers.tenant_id |
| 工具 | tool_builtin_providers, tool_api_providers, tool_mcp_providers | *.tenant_id |
| 触发器 | app_triggers, workflow_schedule_plans, workflow_trigger_logs | app_triggers.app_id |

### 迁移管理
- 工具：**Alembic** (通过 Flask-Migrate)
- 文件位置：`api/migrations/versions/`（205 个迁移文件）
- 命令：`uv run --project api flask db migrate/upgrade`

---

## 跨模块视图 C：异步基础设施

### Celery 队列
| 队列名 | 主要任务 | 说明 |
|--------|---------|------|
| `dataset` | 文档索引/清理/向量同步 | 最繁忙队列（32 个任务） |
| `priority_dataset` | 优先级文档索引 | 高优先处理 |
| `mail` | 邮件发送（注册/邀请/通知） | 16 个邮件任务 |
| `workflow_storage` | 执行记录持久化 | |
| `workflow` / `workflow_professional` / `workflow_team` / `workflow_sandbox` | 工作流异步执行 | Cloud 按计划分队列 |
| `conversation` | 对话删除 | |
| `plugin` | 插件安装/升级检查 | |
| `app_deletion` | 应用删除清理 | |
| `app_rbac` | RBAC 初始化 | |
| `ops_trace` | 追踪数据发送 | |
| `retention` | 数据保留/清理 | |
| `schedule_executor` / `schedule_poller` | 定时任务执行/轮询 | |
| `trigger_refresh_executor` / `trigger_refresh_publisher` | 触发器刷新 | |
| `monitor` | 队列监控 | |
| `pipeline` / `priority_pipeline` | RAG Pipeline 执行 | |
| `api_token` | Token 维护 | |

### Redis 用途
| 用途 | Key 模式/说明 | 模块 |
|------|--------------|------|
| Celery Broker | celery task messages | 全局 |
| Refresh Token | `refresh_token:{token}` → account_id | 认证 |
| 分布式锁 | `redis_client.lock(name, timeout)` | 多模块（索引/清理/邀请） |
| 限频 | ZSET 滑动窗口（login/email/api） | 认证 |
| 模型 Provider 缓存 | zstd 压缩 + 分代键 + INCR 版本号 | 模型管理 |
| Pub/Sub | BroadcastChannel（standard/sharded/streams） | 实时通知 |
| API Token 活跃 | `api_token_active:{id}` SET | 定时任务 |
| OAuth State | MCP OAuth 临时 state (5min TTL) | MCP |
| 账号活跃度 | 10 分钟节流 last_active_at 更新 | 认证 |
| 索引状态 | 文档索引进度 cache | 知识库 |

### 定时任务
| 任务名 | 周期 | 说明 |
|--------|------|------|
| `workflow_schedule_task` | 1 分钟 | 轮询到期工作流调度 |
| `human_input_form_timeout` | 1 分钟 | 人工输入超时检查 |
| `trigger_provider_refresh` | 1 分钟 | Trigger 订阅刷新 |
| `check_upgradable_plugin_task` | 15 分钟 | 插件升级检查 |
| `batch_update_api_token_last_used` | 30 分钟 | API Token 活跃度持久化 |
| `datasets-queue-monitor` | 30 分钟 | 队列长度监控告警 |
| `clean_embedding_cache_task` | N 天凌晨 2 点 | 清理 Embedding 缓存 |
| `clean_messages` | N 天凌晨 4 点 | 清理过期消息 |
| `clean_oauth_access_tokens_task` | N 天凌晨 5 点 | 清理过期 OAuth Token |
| `clean_workflow_runlogs_precise` | 每天凌晨 2 点 | 清理工作流日志 |
| `community_telemetry_heartbeat` | 可配置 | 社区遥测 |
