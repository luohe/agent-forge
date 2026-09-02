<!-- 历史快照：Dify legacy 架构整理产物（Agent/Workflow 删除前）-->
<!-- 部分内容可能已过时，请结合当前代码验证 -->

<!-- STATUS: DONE -->
# Dify 主链路追踪

> 状态: 已归档 | 日期: 2026-09-02
>
> 本文档为历史归档（Dify 架构快照（traces）），仅作追溯参考，不代表当前架构或待办。

## 链路 1: Chat 对话（含 Agent 循环）

### 触发条件
用户在 Chat 类应用中发送消息，或通过 Service API `POST /v1/chat-messages` 发起对话。

### 序列图

```mermaid
sequenceDiagram
    participant Browser
    participant Controller as ChatApi Controller
    participant Service as AppGenerateService
    participant Generator as ChatAppGenerator
    participant Runner as ChatAppRunner
    participant LLM as ModelInstance (LLM)
    participant Redis

    Browser->>Controller: POST /chat-messages (SSE)
    Controller->>Service: generate(app_model, user, args, streaming=true)
    Service->>Service: _dispatch_generate() match AppMode.CHAT
    Service->>Generator: ChatAppGenerator().generate()
    Generator->>Generator: 解析配置 → ChatAppConfig
    Generator->>Generator: 创建 Conversation + Message
    Generator->>Generator: spawn worker thread
    Generator-->>Browser: SSE stream 开始
    Generator->>Runner: run(application_generate_entity, queue_manager)
    Runner->>Runner: organize_prompt_messages(inputs, query, memory, files)
    Runner->>Runner: moderation check
    Runner->>LLM: invoke_llm(prompt_messages, stream=true)
    LLM->>LLM: PluginModelRuntime → Plugin Daemon HTTP
    loop 流式 Token
        LLM-->>Runner: yield LLMResultChunk
        Runner-->>Generator: queue_manager.publish(QueueLLMChunkEvent)
        Generator-->>Browser: SSE data: {"event":"message", "answer":"..."}
    end
    Runner->>Runner: 保存 Message answer
    Runner-->>Generator: queue_manager.publish(QueueMessageEndEvent)
    Generator-->>Browser: SSE data: {"event":"message_end", ...}
```

### 关键文件 + 函数
| 步骤 | 文件 | 函数/类 | 说明 |
|------|------|---------|------|
| 1 | `api/controllers/service_api/app/completion.py:313` | `ChatApi.post()` | Service API 入口 |
| 2 | `api/services/app_generate_service.py:92` | `AppGenerateService.generate()` | 统一生成入口 |
| 3 | `api/services/app_generate_service.py:161` | `_dispatch_generate()` match AppMode | 策略分发 |
| 4 | `api/core/app/apps/chat/app_generator.py:37` | `ChatAppGenerator.generate()` | Chat 生成器 |
| 5 | `api/core/app/apps/chat/app_runner.py:32` | `ChatAppRunner.run()` | 运行主体 |
| 6 | `api/core/app/apps/chat/app_runner.py` | `organize_prompt_messages()` | Prompt 组装 |
| 7 | `api/core/model_manager.py` | `ModelInstance.invoke_llm()` | 模型调用 |
| 8 | `api/core/plugin/impl/model.py` | `PluginModelClient.invoke_llm()` | HTTP 到 Plugin Daemon |

### 通信穿越
| 从 → 到 | 方式 | 数据格式 | 说明 |
|----------|------|----------|------|
| Browser → API | HTTP POST + SSE | JSON + EventStream | 长连接流式 |
| API → Plugin Daemon | HTTP POST + SSE | JSON (X-Api-Key) | LLM 推理 |
| API → Redis | TCP | Redis Protocol | Memory 读取 + 消息缓存 |

### 关键分支
- `_dispatch_generate()`: match `effective_mode` — 若 app 绑定 Agent 则走 `AGENT_CHAT`，否则按 app.mode 分发
- Agent 模式分支: `AgentChatAppRunner` 进入 Workflow 执行（advanced-chat）包含工具调用循环
- `AppMode.AGENT`: 走独立 Agent V2 后端（见链路 5）

### 异常处理
- LLM 调用超时 → `InvokeConnectionError` → 返回错误事件到 SSE
- 内容审核拦截 → `ModerationException` → 返回预设回复
- 限流 → `RateLimitError` → 429 响应

---

## 链路 2: 文档上传 → 向量化

### 触发条件
用户在知识库中上传文档（POST `/console/api/datasets/<id>/documents`）。

### 序列图

```mermaid
sequenceDiagram
    participant Browser
    participant Controller as DatasetsDocumentApi
    participant Service as DocumentService
    participant Celery as Celery Worker
    participant Runner as IndexingRunner
    participant Extractor as ExtractProcessor
    participant Splitter as TextSplitter
    participant Embedding as CacheEmbedding
    participant VectorDB as BaseVector

    Browser->>Controller: POST /datasets/{id}/documents (file/URL)
    Controller->>Service: DocumentService.save_document_with_dataset_id()
    Service->>Service: 创建 Document 记录 (status=waiting)
    Service->>Celery: document_indexing_task.delay(dataset_id, document_ids)
    Service-->>Browser: 202 Accepted + document_ids
    
    Note over Celery: 异步执行
    Celery->>Runner: IndexingRunner.run(dataset_documents)
    Runner->>Runner: update status → "parsing"
    Runner->>Extractor: extract(file) → raw text
    Extractor->>Extractor: 按文件类型分发(PDF/Word/MD/...)
    Runner->>Runner: update status → "cleaning"
    Runner->>Runner: _document_clean(text, rules)
    Runner->>Runner: update status → "splitting"
    Runner->>Splitter: split(text) → Document chunks
    Runner->>Runner: _load_segments() → 写入 DocumentSegment 表
    Runner->>Runner: update status → "indexing"
    
    par 关键字索引
        Runner->>Runner: _process_keyword_index(documents)
    and 向量索引
        Runner->>Runner: _process_chunk(documents)
        Runner->>Embedding: embed_documents(texts)
        Embedding->>Embedding: 查缓存(Embedding表) / 调用模型
        Embedding-->>Runner: vectors
        Runner->>VectorDB: create(texts, embeddings)
    end
    
    Runner->>Runner: update status → "completed"
```

### 关键文件 + 函数
| 步骤 | 文件 | 函数/类 | 说明 |
|------|------|---------|------|
| 1 | `api/controllers/console/datasets/datasets_document.py` | Controller POST | 文档上传入口 |
| 2 | `api/services/dataset_service.py:1474` | `DocumentService.save_document_with_dataset_id()` | 创建 Document + 分发任务 |
| 3 | `api/tasks/document_indexing_task.py:32` | `document_indexing_task()` (queue=dataset) | Celery 异步任务 |
| 4 | `api/core/indexing_runner.py:70` | `IndexingRunner.run()` | 索引协调器主循环 |
| 5 | `api/core/rag/extractor/extract_processor.py` | `ExtractProcessor` | 按文件类型分发解析 |
| 6 | `api/core/rag/splitter/fixed_text_splitter.py` | `EnhanceRecursiveCharacterTextSplitter` | 文本分块 |
| 7 | `api/core/rag/embedding/cached_embedding.py` | `CacheEmbedding.embed_documents()` | 带缓存的 Embedding |
| 8 | `api/core/rag/datasource/vdb/vector_factory.py` | `Vector.create()` | 向量写入 |

### 通信穿越
| 从 → 到 | 方式 | 数据格式 | 说明 |
|----------|------|----------|------|
| API → Worker | Celery (Redis Broker, queue=dataset) | JSON Task | 异步分发 |
| Worker → Plugin Daemon | HTTP + SSE | JSON | Embedding 模型调用 |
| Worker → Vector DB | TCP/HTTP | 各 DB 协议 | 向量写入 |
| Worker → PostgreSQL | TCP SQL | ORM | 分段记录持久化 |

### 关键分支
- `IndexProcessorFactory`: 按 `indexing_technique` 选择处理器 — Paragraph/QA/ParentChild
- `ExtractProcessor`: 按 `data_source_type` + 文件扩展名分发到对应 Extractor
- 优先级: `priority_document_indexing_task` vs `normal_document_indexing_task`

### 异常处理
- 解析失败 → Document.indexing_status = "error" + error 消息记录
- 暂停检查 → `_check_document_paused_status()` 在每个阶段检查用户暂停操作
- 重试 → `retry_document_indexing_task` 允许用户对失败文档重试

---

## 链路 3: Workflow 执行

### 触发条件
用户在 Workflow 应用中点击运行/调试，或通过 API `POST /v1/workflows/run` 触发。

### 序列图

```mermaid
sequenceDiagram
    participant Browser
    participant Service as AppGenerateService
    participant Generator as WorkflowAppGenerator
    participant Runner as WorkflowAppRunner
    participant Entry as WorkflowEntry
    participant Engine as GraphEngine
    participant Workers as WorkerPool
    participant Dispatcher as Dispatcher

    Browser->>Service: generate(streaming=true)
    Service->>Service: _dispatch_generate() match WORKFLOW
    
    alt 异步模式(streaming)
        Service->>Celery: workflow_based_app_execution_task.delay()
        Service-->>Browser: SSE stream (消费 Redis pub/sub)
        Celery->>Generator: generate()
    else 同步模式
        Service->>Generator: generate()
    end
    
    Generator->>Generator: 解析 WorkflowAppConfig
    Generator->>Generator: spawn _generate_worker thread
    Generator->>Runner: run(workflow, inputs)
    Runner->>Runner: 构建 VariablePool(system_vars + user_inputs)
    Runner->>Runner: _init_graph(workflow.graph)
    Runner->>Entry: WorkflowEntry(graph, variable_pool, layers)
    Entry->>Engine: GraphEngine(graph, runtime_state, layers)
    
    Engine->>Engine: emit GraphRunStartedEvent
    Engine->>Workers: start WorkerPool
    Engine->>Workers: enqueue root_node
    Engine->>Dispatcher: start Dispatcher thread
    
    loop DAG 执行
        Workers->>Workers: pull node from ready_queue
        Workers->>Workers: node.run() → yield events
        Workers->>Dispatcher: push NodeRunSucceededEvent
        Dispatcher->>Dispatcher: EventHandler: store outputs → traverse edges
        Dispatcher->>Dispatcher: enqueue ready downstream nodes
    end
    
    Engine->>Engine: emit GraphRunSucceededEvent
    Engine-->>Runner: yield events
    Runner-->>Generator: queue_manager.publish(events)
    Generator-->>Browser: SSE events
```

### 关键文件 + 函数
| 步骤 | 文件 | 函数/类 | 说明 |
|------|------|---------|------|
| 1 | `api/services/app_generate_service.py:294` | `_dispatch_generate()` case WORKFLOW | 分发到 Workflow 模式 |
| 2 | `api/core/app/apps/workflow/app_generator.py:150` | `WorkflowAppGenerator.generate()` | 准备配置 |
| 3 | `api/core/app/apps/workflow/app_runner.py:73` | `WorkflowAppRunner.run()` | 构建 Graph + Entry |
| 4 | `api/core/workflow/workflow_entry.py:164` | `WorkflowEntry.__init__()` | 创建 GraphEngine + Layers |
| 5 | `api/core/workflow/workflow_entry.py:250` | `WorkflowEntry.run()` | 启动执行 |
| 6 | graphon `graph_engine.py` | `GraphEngine.run()` | DAG 核心编排 |
| 7 | graphon `worker.py` | `Worker._execute_node()` | 节点执行 |
| 8 | graphon `dispatcher.py` | `GraphDispatcher` | 事件处理 + 图遍历 |

### 通信穿越
| 从 → 到 | 方式 | 数据格式 | 说明 |
|----------|------|----------|------|
| Service → Worker | Celery task (异步 streaming) | JSON | 工作流异步执行 |
| Engine → Nodes | Thread pool (ready_queue) | Python 对象 | 节点并行执行 |
| Nodes → Dispatcher | event_queue (threading.Queue) | GraphNodeEvent | 事件收集 |
| External → Engine | CommandChannel (Redis pub/sub) | abort/pause 命令 | 外部控制 |
| Runner → Browser | AppQueueManager → SSE | EventStream | 流式输出 |

### 关键分支
- **条件分支 (IF/Else Node)**: `execution_type=BRANCH` → `EdgeProcessor.handle_branch_completion(selected_handle)` → 未选中分支 `SkipPropagator` 级联跳过
- **并行分支**: 多出边节点的下游节点同时入队 WorkerPool，通过 `is_node_ready()` 判断是否所有前驱已完成
- **错误策略**: retry / fail-branch / default-value 三种，由 `ErrorHandler.handle_node_failure()` 决定

### 异常处理
- 节点执行超时 → `ExecutionLimitsLayer` 触发 abort
- 用户停止 → `CommandChannel` 发送 abort 命令 → `GraphRunAbortedEvent`
- 节点失败 + retry 配置 → 重试 N 次后按 error_strategy 处理
- Warm shutdown → `workflow_warm_shutdown.py` 标记活跃 run 避免丢失

---

## 链路 4: 工具调用（含 Plugin + MCP）

### 触发条件
Workflow ToolNode 执行时调用工具，或 Agent 循环中决定调用工具。

### 序列图

```mermaid
sequenceDiagram
    participant Node as ToolNode / Agent
    participant Engine as ToolEngine
    participant Manager as ToolManager
    participant Tool as Tool Instance

    alt Plugin 工具
        participant Daemon as Plugin Daemon
        Node->>Engine: generic_invoke(tool_parameters)
        Engine->>Manager: get_tool_runtime(provider_type=PLUGIN)
        Manager->>Manager: PluginToolManager.fetch_tool_providers()
        Manager-->>Engine: PluginTool instance
        Engine->>Tool: _invoke(tool_parameters)
        Tool->>Daemon: HTTP POST /plugin/{tenant}/dispatch/tool/invoke
        Daemon-->>Tool: SSE response (结果流)
        Tool-->>Engine: ToolInvokeMessage[]
    else MCP 工具
        participant MCP as External MCP Server
        Node->>Engine: generic_invoke(tool_parameters)
        Engine->>Manager: get_tool_runtime(provider_type=MCP)
        Manager-->>Engine: MCPTool instance
        Engine->>Tool: _invoke(tool_parameters)
        Tool->>Tool: MCPClient.__enter__() → 协议协商
        Tool->>MCP: JSON-RPC tools/call (SSE/StreamableHTTP)
        MCP-->>Tool: CallToolResult
        Tool-->>Engine: ToolInvokeMessage[]
    else API 工具
        participant Ext as External HTTP API
        Node->>Engine: generic_invoke(tool_parameters)
        Engine->>Manager: get_tool_runtime(provider_type=API)
        Manager-->>Engine: ApiTool instance
        Engine->>Tool: _invoke(tool_parameters)
        Tool->>Ext: HTTP request (via SSRF Proxy)
        Ext-->>Tool: HTTP response
        Tool-->>Engine: ToolInvokeMessage[]
    end
    
    Engine->>Engine: _extract_tool_response_binary_and_text()
    Engine->>Engine: _create_message_files() (if binary)
    Engine-->>Node: tool_response (text + files)
```

### 关键文件 + 函数
| 步骤 | 文件 | 函数/类 | 说明 |
|------|------|---------|------|
| 1 | `api/core/tools/tool_engine.py:160` | `ToolEngine.generic_invoke()` | Workflow 工具调用入口 |
| 1b | `api/core/tools/tool_engine.py:49` | `ToolEngine.agent_invoke()` | Agent 工具调用入口 |
| 2 | `api/core/tools/tool_manager.py:94` | `ToolManager.get_tool_runtime()` | 按类型获取工具实例 |
| 3a | `api/core/tools/plugin_tool/tool.py` | `PluginTool._invoke()` | Plugin 工具执行 |
| 3b | `api/core/tools/mcp_tool/tool.py` | `MCPTool._invoke()` | MCP 工具执行 |
| 3c | `api/core/tools/custom_tool/tool.py` | `ApiTool._invoke()` | API 工具执行 |
| 4 | `api/core/mcp/mcp_client.py` | `MCPClient.invoke_tool()` | MCP 协议通信 |

### 通信穿越
| 从 → 到 | 方式 | 数据格式 | 说明 |
|----------|------|----------|------|
| API → Plugin Daemon | HTTP + SSE | JSON (X-Api-Key) | 插件工具调用 |
| API → MCP Server | SSE / StreamableHTTP | JSON-RPC 2.0 | MCP 工具调用 |
| API → External API | HTTP (via SSRF Proxy) | OpenAPI 格式 | 自定义 API 调用 |
| API → App (WorkflowTool) | 本进程同步 | Python 对象 | Workflow-as-Tool |

### 关键分支
- `ToolManager.get_tool_runtime()`: match `ToolProviderType` → 分发到对应 Provider Controller
- `MCPClient`: 自动传输回退 — 先尝试 StreamableHTTP，失败则回退到 SSE
- `ToolEngine._invoke()`: 超时配置 `TOOL_INVOKE_MAX_EXECUTION_TIMEOUT` (默认 180s)

### 异常处理
- 工具调用超时 → `ToolInvokeError` → Agent 收到错误文本继续决策
- MCP 认证失败 → `MCPAuthError` → 触发 OAuth 刷新重试
- SSRF Proxy 拦截 → 请求被阻止 → 返回连接错误

---

## 链路 5: Agent V2（dify-agent）

### 触发条件
用户对 Agent 类应用发送消息（`AppMode.AGENT`），触发 Agent V2 后端执行。

### 序列图

```mermaid
sequenceDiagram
    participant Browser
    participant API as Dify API
    participant Generator as AgentAppGenerator
    participant Runner as AgentAppRunner
    participant Backend as Agent Backend (FastAPI:5050)
    participant Sandbox as Local Sandbox (Go:5004)
    participant Daemon as Plugin Daemon

    Browser->>API: POST /chat-messages (Agent App)
    API->>Generator: AgentAppGenerator().generate()
    Generator->>Generator: _resolve_agent() → 获取 Agent 配置
    Generator->>Generator: _run_input_guards() (审核+标注)
    Generator->>Generator: spawn _generate_worker thread
    Generator->>Runner: AgentAppRunner.run(dify_context, agent_soul, query)
    Runner->>Backend: HTTP POST /runs (Bearer Token + SSE)
    
    loop Agent 循环
        Backend->>Backend: Pydantic-AI Agent 决策
        Backend->>Daemon: 工具调用 (via Agent Stub)
        Daemon-->>Backend: 工具结果
        Backend->>Sandbox: shellctl HTTP (shell 命令执行)
        Sandbox-->>Backend: 执行结果
        Backend-->>Runner: SSE event: agent_thought / tool_call / text
    end
    
    Backend-->>Runner: SSE event: run_completed
    Runner-->>Generator: queue_manager.publish(events)
    Generator-->>Browser: SSE stream events
```

### 关键文件 + 函数
| 步骤 | 文件 | 函数/类 | 说明 |
|------|------|---------|------|
| 1 | `api/services/app_generate_service.py:161` | `_dispatch_generate()` case AGENT | 分发到 Agent 模式 |
| 2 | `api/core/app/apps/agent_app/app_generator.py:135` | `AgentAppGenerator.generate()` | Agent 生成器 |
| 3 | `api/core/app/apps/agent_app/app_generator.py:412` | `_generate_worker()` | 工作线程 |
| 4 | `api/core/app/apps/agent_app/app_generator.py:535` | `_build_runner()` | 构建 AgentAppRunner |
| 5 | `api/core/app/apps/agent_app/app_runner.py` | `AgentAppRunner.run()` | 与 Agent Backend 通信 |
| 6 | `dify-agent/src/dify_agent/server/app.py:41` | `create_app()` | Agent Backend FastAPI 应用 |
| 7 | `dify-agent/src/dify_agent/server/sse.py` | `sse_event_stream()` | SSE 事件流 |
| 8 | `dify-agent/src/dify_agent/runtime/` | Agent 运行时 | Pydantic-AI 执行 |

### 通信穿越
| 从 → 到 | 方式 | 数据格式 | 说明 |
|----------|------|----------|------|
| Dify API → Agent Backend | HTTP POST + SSE (Bearer Token) | JSON + EventStream | Agent 执行请求 |
| Agent Backend → Plugin Daemon | HTTP | JSON | Agent 工具调用 |
| Agent Backend → Local Sandbox | HTTP :5004 (shellctl Auth Token) | JSON | Shell 命令执行 |
| Agent Backend → Dify API (Inner) | HTTP (Inner API Key) | JSON | 状态回调/文件访问 |
| Agent Backend → Redis | TCP | Redis Protocol | 状态存储/队列 |
| Local Sandbox → Agent SSRF Proxy | HTTP :3128 | Squid Forward Proxy | 出站网络过滤 |

### 关键分支
- `_resolve_agent()`: 区分 published snapshot / debug draft / 指定 snapshot_id
- `_generate_worker()`: resume (恢复暂停) vs 新执行 — resume 跳过 input guards
- Agent Backend 内部: Pydantic-AI Agent 循环决策 — 调用工具 or 生成最终回复

### 异常处理
- Agent Backend 超时 → `AGENT_BACKEND_STREAM_READ_TIMEOUT_SECONDS` (默认 30s) → 重连最多 3 次
- Agent 运行超时 → `AGENT_BACKEND_RUN_TIMEOUT_SECONDS` (默认 1200s) → 强制终止
- Human Input 暂停 → Agent 发出 `human_input_required` 事件 → 前端展示表单 → 用户填写后 resume
